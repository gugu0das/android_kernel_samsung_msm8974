# E470S MagMa RD1 Bluetooth UART8 시험본

대상은 SHV-E470S r00/r03과 jactivelteskt_defconfig다. 부팅을 확인한 삼성 3.4의 5cc10ab0에서 고속 UART8 배선을 대조했다. 3.10 CD1 a2f3292a에는 이 노드가 없었다. UART8 후보는 같은 MagMa-NX VX PCE E470 R5 기반 RD1 램디스크를 사용한다. RD1의 init.rc가 권한을 설정하는 장치 이름은 /dev/ttyHS0다. 하드웨어 부팅, 첫 화면과 무선 연결 결과는 아직 없다.

| 항목 | 최종 이미지에서 확인한 값 |
|---|---|
| 고속 UART 번호 | /aliases/uart0 → /soc/uart@f995e000. 드라이버가 uart 별칭에서 line 0을 읽고 ttyHS0 등록을 요청한다. serial0 콘솔은 f991e000이다. |
| UART와 BAM | UART 0xf995e000 + 0x1000, BAM 0xf9944000 + 0x19000. GIC SPI 114와 239. RX는 BAM source 3이고 TX는 destination 2다. |
| 클럭 | GCC BLSP2 UART2 apps와 BLSP2 AHB를 DT로 지정했다. 시험한 커널의 OF 공급자 테이블에서 각 ID를 이름까지 확인했다. |
| TLMM | GPIO 45 TX, 46 RX, 47 CTS, 48 RFR. 삼성 rfkill의 통신 설정과 같은 기능 2, 8 mA, pull 없음. 고속 UART의 기본·절전 상태는 모두 이 배선을 유지한다. |
| 대조 대상 | 3.4 DT에는 깨우기 IRQ가 없다. 3.10에서도 core·BAM 두 IRQ만 등록한다. UART7, 같은 주소의 저속 UART, 참조 보드 SPI는 비활성이다. |
| 보드 전원 | ICE4는 0x19에서 프로그래밍하고 출력은 0x6c의 0xfc 레지스터를 사용한다. CD1 공급자는 WLAN_EN 비트 3만 쓴다. 삼성 rfkill의 BT_EN 비트 4와 BT_WAKE 비트 5에 대한 새 쓰기 경로는 없다. |

r03만으로 BCM4335의 B0 실리콘을 판별할 수 없다. 삼성 3.4 보드 코드의 전원 우회에서 읽는 시스템 GPIO 4는 ICE4의 비트 4와 다르다. 부팅 확인본의 ARM 보드 콜백에서는 잠금 실패 후 전원 동작을 계속할 수 있었고, 전원 쓰기 실패와 소프트웨어 상태 불일치도 확인됐다. 이 우회는 후보에서 사용하지 않는다. 삼성 rfkill의 완전 전원 차단용 GPIO 설정도 UART 런타임 절전에 적용하지 않았다.

## 고친 오류

고속 UART 드라이버는 공급자 준비 지연 후 같은 tty 번호를 다시 얻을 수 있다. 작업 스레드·DMA·포트 등록 실패 때 획득한 자원만 해제한다. 디스크립터 해제에는 할당 당시 CPU 주소와 DMA 주소를 전달한다. 공유 BAM의 레지스터 매핑은 SPS가 소유하고 UART는 자기 엔드포인트를 해제한다. 플랫폼이 매핑한 고정 포트에는 serial core의 release_port 콜백이 있다. 깨우기 IRQ가 없는 포트의 닫기 및 열기 실패 경로에서 미소유 IRQ를 해제하지 않는다.

## 검증한 경계

* 실제 ARM vmlinux의 msm_hs_probe와 uart_ops.startup/shutdown을 Unicorn에서 실행했다. DT 값과 구조체 오프셋은 각각 빌드 산출물과 같은 컴파일 명령에서 얻었다. 클럭 테이블 조회에는 실제 공급자 함수와 링크된 GCC 테이블을 사용했다. 물리 I/O, 태스크, DMA, 인터럽트, 런타임 전력 관리, tty 등록과 SPS 연결은 시험 대역을 사용했다.
* 보드별 probe 실패 17종에서 할당한 DMA·스레드·엔드포인트 반환과 재등록을 검사했다. 열기 실패 5종과 두 번의 열기·닫기에서 DMA·IRQ 소유권을 검사했다. 별도 ICE4 회귀에서 WLAN 전원 확인을 기다리는 사이 BT_EN이 켜지고 WLAN의 두 시도가 모두 실패해도 BT_EN이 유지되는지 검사했다.
* r00/r03과 두 칩 ID의 네 QCDT를 원래 이미지에서 읽었다. 후보의 두 DTB가 빌드 산출물과 일치하는지, CD1에 있던 노드·속성이 동일한지 비교했다. DTC가 다시 부여한 phandle은 가리키는 경로로 비교한다.
* 다음 RF 전원 단계에는 ICE4 공급자 내부에 공유 뱅크의 단일 소유권과 잠금, 갱신 실패 전파를 먼저 마련해야 한다. 현 후보에는 E470S rfkill·저전력 깨우기 구현과 실물 HCI 송수신 증거가 없다. 기존 UART의 msm_hs_pm_resume은 clk/bus vote 결과를 확인하지 않고 진행한다. 이번 probe의 클럭 실패 검사와 열기 시험 대역으로는 실제 런타임 재개 중 게이트 실패를 보장할 수 없다. 이 경로는 장시간 무선 시험 전 후속 검증 대상이다.

## 다시 확인하는 방법

ARM GCC 4.8 툴체인, Python unicorn과 해당 커널 빌드 디렉터리를 사용한다.

```sh
python3 -B tools/testing/e470s/check_uart8_probe.py "$build"
python3 -B tools/testing/e470s/check_uart8_image.py "$rollback" "$cd1" "$candidate" "$build"
python3 -B tools/testing/e470s/check_ice4.py --arm
E470S_ARM_DISPLAY=1 python3 -B tools/testing/e470s/check_driver_logic.py
```

ZIP의 candidate에는 이번 boot.img, control에는 직전 3.10 CD1, rollback에는 실기기에서 부팅을 확인한 3.4가 들어 있다. ZIP은 이미지 보관용이다. 각 이미지와 별도 RD1 램디스크의 무결성은 SHA256SUMS.txt에서 확인할 수 있다.
