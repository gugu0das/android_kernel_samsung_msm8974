# SHV-E470S BCM4335 모듈 연결 시험

부팅 진단과 분리한 로컬 ARM 시험이다. 기준 커널은 BOOT10 소스 b973db6fce5다. jactivelteskt_defconfig에는 BCMDHD가 꺼져 있다. 새 선택 항목 E470S_BCMDHD는 시험용 출력 디렉터리에만 켠다. 모듈 단독으로는 BOOT10에 없는 보드 장치와 콜백을 제공할 수 없다.

## 근거와 변경

- 이전 선택 모듈 두 개를 ARM으로 실행했을 때 보드 장치가 없으면 init_module이 모두 네 번 시도한 후 -EINVAL을 반환했다. SDIO 알림과 펌웨어 다운로드 이전에 중단됐다.
- 삼성 3.4 5cc10ab0의 arch/arm/mach-msm/board-8974-wifi.c에서 JACTIVE는 bcmdhd_wlan에 두 콜백과 GPIO 54 입력의 높은 레벨 IRQ를 전달한다. r00과 r03에 구분이 없어 공통 DTS에 바인딩을 추가했다. 실제 인터럽트 번호는 gpio_to_irq로 구한다. 핀 획득 실패나 IRQ 변환 실패 시 자식 장치를 만들지 않는다.
- 전원은 기존 ICE4 출력 뱅크의 WLAN_EN 비트 3만 변경한다. 새 전원 설정이나 GPIO 4, Bluetooth 핀 조작을 추가하지 않았다. 보드 리비전으로 BCM4335 B0 여부를 결정하지 않는다.
- 시험 모드에서는 BCMDHD의 알림 등록이 먼저다. 같은 SDCC2와 ICE4가 준비된 뒤 WLAN_EN을 올리고 200 ms 후 읽어 검증한다. 카드 삽입 직전 다시 읽고 가상 감지를 올린다. SDIO 클래스만 같은 다른 슬롯이 기동 알림을 보내거나 실제 드라이버에 붙는 것을 막는다.
- 실패와 종료 시 가상 감지부터 내리고 MMC 검색을 비운 뒤 출력을 낮춘다. 쓰기 성공 여부가 불명확하면 다음 요청에서 낮은 상태부터 확인한다. 공급자나 호스트가 없으면 이번 적재를 실패로 끝낸다. 늦게 등록되어도 임의로 전원을 켜지 않는다. 재적재 경로를 모의 검증했다.
- 기동한 모듈은 절전 때 MMC와 SDIO 함수 2의 KEEP_POWER 처리를 사용한다. 기존 자동 감지 시험의 강제 제거를 이 모드에서는 수행하지 않는다. 전원만 올린 중간 단계에서 절전에 진입할 경우 보류된 삽입을 취소한다.
- 원본 3.4 커널과 이전 OOB 시험 모듈의 기본 파일명은 /system/etc/wifi/bcmdhd_sta.bin과 /system/etc/wifi/nvram_net.txt다. 이전 일반 시험 모듈의 fw_bcmdhd.bin과 bcmdhd.cal은 다른 기본값이다. RD1은 설치된 /system의 실제 파일이나 실행 시 경로를 입증하지 않는다.

## 재현

ARM EABI GCC 4.8과 binutils가 PATH에 있고 Python 3에서 Unicorn을 가져올 수 있는 환경에서 실행한다. OUT은 새 디렉터리 경로다. BOOT10은 기존 배포 이미지이며 SYMVERS는 그 빌드의 Module.symvers다.

```bash
tools/testing/e470s/check_dhd_lab.sh "$OUT" "$BOOT10" "$SYMVERS"
```

보드, ICE4, MMC 관련 ARM 오브젝트와 bcmdhd.ko, r00/r03 DTB만 만든다. 기존 DT의 참조 대상을 풀고 칩 ID 0x7e015201과 0xb8015201에 대해 비교한다. 모듈 심볼 CRC는 기존 빌드의 내보낸 심볼과 비교한다. 이 검사는 새 커널 전체 링크나 기기 적재를 보증하지 않는다.

check_dhd_module.py는 커널 설정에 맞춰 구조체 오프셋을 추출하고, 보드 오브젝트와 모듈을 임시 링크해 ARM으로 실행한다. 플랫폼 등록, GPIO·ICE4 전기 동작, 외부 커널 서비스, SDIO 함수 출현, 실제 네트워크 버스 등록과 펌웨어, 시간 경과는 모의 처리한다. 모듈 적재·해제, 콜백 연결, 함수 필터, 절전 요청과 실패 정리에서 실제로 실행한 코드와 구분한다. check_ice4.py는 별도로 ICE4 드라이버의 실제 제어 함수를 모의 I²C에서 검사한다.

## 남은 범위

실제 SDIO 열거·HOST_WAKE 전기 신호, 펌웨어 로딩, 무선 통신, 절전 복귀와 소비 전력은 단말에서 확인하지 못했다. 모듈 종료는 버스 등록 해제 뒤에만 카드를 제거한다. 살아 있는 netdev의 Android 비공개 STOP 명령은 자기 자신의 SDIO 제거 완료를 기다릴 위험이 있어 이 시험 구성에서 -EOPNOTSUPP를 돌려준다. MagMa에서 요구하는 실제 Wi-Fi 켜기·끄기 절차와 전원 재인가 순서 확인이 다음 과제다. 이 결과로 BOOT10의 부팅 중단 원인을 판정할 수 없다.
