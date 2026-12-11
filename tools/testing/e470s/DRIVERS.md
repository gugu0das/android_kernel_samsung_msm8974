# SHV-E470S 3.10.84 Magma-NX 드라이버 시험

대상은 SHV-E470S(jactivelteskt) r00/r03와 LeeG Magma-NX TouchWiz 램디스크다.
부팅이 확인된 비교 이미지는 3.4의 5cc10ab0이다. 소스 기준인 3.10의 cbfb8082는 로고 뒤 화면이 꺼졌다는 사용자 보고가 있다. 그때 ADB 상태와 커널 로그는 수집되지 않았다.

| 경로 | 이번 변경과 호스트 확인 | 기기에서 확인할 항목 |
|---|---|---|
| S6D6FA0 | DSI0 기본 패널, 1080×1920 60Hz, PHY, 전원 GPIO, 부팅 로고 인계, 냉간 reset 순서, 3.4 일반 밝기표 256단계와 DCS 전송 | 로고 이후 첫 화면, 프레임버퍼와 실제 밝기, 절전 복귀. CABC와 실외 모드는 보류 |
| S5000 | RMI4 드라이버에 QUP2 0x20, IRQ80 하강 에지, PM8941 GPIO9 1.8V 전원·30ms 안정화, GPIO mux 연결 | input 장치 등록, 한 손가락·다중 터치, 화면 복귀. 삼성 전용 제스처와 펌웨어 갱신은 보류 |
| USB | 램디스크의 f_acm/instances 1을 단일 tty에 연결. 할당 실패 및 USB 재연결 시 상태 검증 | 같은 PC에서 ADB 승인·MTP·케이블 재연결 |
| microSD | SDC3, L21 2.95V, GPIO35–40 및 카드 감지 62. PMIC 29는 기존 SDHCI 경로에서 요청하지 않으며 카메라 토치와 겹침 | 카드 식별, 삽입·제거. 기존 데이터로 쓰기 시험하지 말 것 |
| NFC | BCM2079x의 GPIO I²C 및 /dev/bcm2079x, NCI/HCI 프레임 처리, power/wake ioctl, I²C 오류와 분리 처리 | 칩 식별과 Android NFC 서비스, 태그 읽기 및 절전 복귀 |
| 배터리 | SDI 모델 MAX17048 셀 전압과 원시 잔량, MAX77803 유선 입력 감지와 하드웨어 충전 상태의 읽기 전용 포팅 | 3.4와 같은 조건에서 수치 비교. 충전기 제어·셀 온도 연동·Android 통합 배터리 서비스는 미완성 |
| 오디오 | WCD9320 Taiko SLIMbus 핀, CPU 쪽 IRQ·reset, 삼성 카드 이름, micbias 및 마이크 DAPM 경로 | ALSA 카드, 스피커·통화·녹음·이어잭. 외부 증폭기와 리비전별 잭 제어 미검증 |

## 남은 의존성

- BCM4335 Wi-Fi/BT는 Samsung ICE4 FPGA의 WLAN_EN 등 확장 출력을 사용한다. 3.4의 board-8974-wifi.c에는 ice_gpiox_set과 가상 SDIO 카드 감지 콜백이 있다. 3.10의 Qualcomm WCNSS 노드는 이 배선을 제공하지 않는다. FPGA 초기화, SDIO 열거와 Magma 펌웨어·보정 파일 인계가 남았다.
- 카메라는 원본 Makefile에서 IMX135 정적 오브젝트가 주석 처리되어 있고 qcom,camera 슬롯을 통한 사용자 공간 probe 경로도 있다. 3.4와 3.10의 msm_cam_sensor 헤더는 CAM_VAF와 CAM_VANA의 순서, 외부 전원 GPIO 열거값이 다르다. Magma HAL의 ioctl 자료구조·전원 순서를 대조하고 전후면 센서, 액추에이터, 플래시 및 EEPROM 의존성을 함께 맞춰야 한다.
- Atmel SSP 센서허브의 리셋, 펌웨어, 센서 이벤트 ABI와 모뎀·통화는 검증되지 않았다. MAX77803 입력 상태만으로 충전 전류나 배터리 온도를 알 수 없다.
- 이 3.10 트리의 F2FS는 Magma fstab의 inline_xattr 옵션과 3.4의 F2FS 보안 속성 처리를 갖추지 않아 이 이미지에서는 꺼져 있다. 부팅된 3.4에서 /data와 /cache 모두 ext4임을 확인한 경우만 시험한다.

## Windows 관찰

windows/README-한국어.txt를 따른다. 부팅된 3.4에서 같은 Windows PC의 USB 디버깅을 먼저 승인하고 01-baseline.cmd로 파일시스템을 확인한다. 02-test.cmd는 3.10 시작 전부터 실행할 수 있다. 선택 수집 03-test-with-screen.cmd는 화면 내용을 파일로 남긴다.
summary.txt에서 uname과 sys.boot_completed, driver-nodes.txt와 kernel.txt에서 장치 등록 상황을 확인한다. 화면만 검을 때는 그래픽·백라이트·SurfaceFlinger를 대조한다. ADB가 안 열리면 timeline.txt 및 windows-usb.txt로 USB 열거와 인증 상태까지 확인한다.

## 재현

ARM EABI GCC 4.8, ARCH=arm, jactivelteskt_defconfig를 사용한다. zImage 및 qcom/msm8974-sec-jactive-r00.dtb와 r03.dtb를 빌드한다. 아래에서 BUILD는 그 출력 디렉터리다.

    python3 -B tools/testing/e470s/check_driver_logic.py
    python3 -B tools/testing/e470s/pack_magma.py known-good-3.4-boot.img BUILD candidate-boot.img
    python3 -B tools/testing/e470s/check_driver_image.py known-good-3.4-boot.img candidate-boot.img

이 패키지는 boot.img를 담은 일반 ZIP이다. 패키징은 Samsung boot header의 로드 주소·부트 인자와 원래 램디스크를 보존하고 커널과 QCDT만 교체한다. 부트 ID, 페이지 정렬, 20 MiB 파티션 한도 및 SEANDROIDENFORCE 꼬리를 검사한다.


## 85608a58 이후 3.10 패널·USB 시험 후보

`jactivelteskt_defconfig`와 Magma-NX 램디스크를 사용한다. uname 식별자는 `3.10.84-e470s-panel2`다.
패널 GPIO 공급자가 늦으면 probe를 재시도한다. 커널 로그의 `E470S panel registered`와
`first video frame, panel command rc=`로 등록과 첫 프레임을 구별한다. rc=0은 DSI 전송 결과이고 실제 표시 확인은 별도로 필요하다.
DWC3 자식 probe 실패 시 정리하고, 듀얼롤 PHY 초기화 전 전원 속성 처리도 검사한다.
MUIC 진단은 0x25에서 STATUS1/2와 CTRL1을 읽는다. Windows 수집기의 muic.txt에서 순서대로 확인한다.
데이터 케이블 분류, 리비전별 AP/CP 스위치와 SAFEOUT, attach/detach IRQ를 DWC3 PRESENT에 연결하는 작업은 남아 있다.
검증 전 단순 충전 입력(CHGIN_OK)을 USB 데이터 케이블로 보고하거나 현재 AP 경로를 강제하지 않는다.
리커버리 호환 이전 부팅 로그 기록기는 이 후보에 포함되지 않는다.

## b10698b1 이후의 3.10 호환 시험본

식별자는 `3.10.84-e470s-compat1`이다. 실기기에서 사용자 조작 없이 재부팅한 것으로 보고된 빌드는 85608a58이다. 당시 Linux 로그가 없어 아래 수정 중 어느 것이 그 재부팅에 관련됐는지는 미확인이다.

- SMD는 E470S에서 전송 형식 0을 받으면 삼성 3.4와 같이 채널 이름과 ID로 스트림·패킷을 구분한다. 형식 1·2에는 기존 규칙을 쓴다. 펌웨어가 제공하는 실제 채널 목록은 기기에서 확인해야 한다.
- E470S의 PIL은 마지막 인증·리셋이 실패하면 기동 요청자에게 오류를 전달한다. 인증 거부는 유지한다. 호스트 검사는 클럭·전원 참조를 해제하는 순서, 준비 인터럽트와 실패 처리의 순서, 재시도를 포함한다. 이미 작동 중이던 모뎀의 치명적 장애나 재시작 정책은 별도 경로다.
- 보드에 없는 Qualcomm WCNSS WLAN 엔드포인트를 r00/r03에서 비활성화했다. SMEM과 모뎀·Pronto PIL 노드는 최종 DT에서 확인한다. 실제 BCM4335 및 ICE4 제어는 남았다.
- E470S defconfig는 실시간 태스크 예산 소진을 기록하고 스케줄러가 해당 큐를 제한한다. 이때 진단용 BUG 승격을 해제했다. 워치독 및 열 보호 설정은 유지했다.
- Magma의 기존 /data와 /cache가 ext4인 경우가 대상이다. 이 분기의 F2FS에는 SELinux security xattr 핸들러가 없어 defconfig에서 활성화하지 않았다. 기존 파일시스템 타입을 유지한다.

호스트 C 회귀는 `python3 -B tools/testing/e470s/check_driver_logic.py`로 실행한다. ARMv7 명령어 시험은 Python unicorn 2.1.4와 GCC 4.8 도구체인이 필요하다. `CROSS_COMPILE=/path/to/arm-eabi- python3 -B tools/testing/e470s/check_smd_arm.py`는 실제 소스의 SMD 판별 함수를 ARM 코드로 컴파일하고 보드 식별 입력을 모의한다. 실제 모뎀, 패널과 TrustZone 초기화, 전체 단말 부팅은 이 시험 범위 밖이다.
