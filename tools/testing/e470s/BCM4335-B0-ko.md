# E470S BCM4335 B0 전원 및 Bluetooth UART 점검

2026년 12월 12일. 삼성 SHV-E470S r00/r03의 부팅 확인본 3.4 `5cc10ab0`과 MagMa RD1용 3.10.84 CD1 `a2f3292a`를 비교했다. 삼성 보드 코드의 GPIO 번호가 가리키는 대상과 3.10에서 누락된 UART 연결을 확인했다. 이번 변경은 테스트와 점검 기록에 한정된다.

## 삼성 3.4에서 실제로 실행되는 경로

| 기능 | 확인한 제어 경로 |
|---|---|
| Wi-Fi의 B0 보정 | 드라이버의 전원 래퍼가 보드 콜백에 B0 값 1을 전달한다. 켜는 시점에 시스템 GPIO 4가 낮으면 이를 높이고 50 ms 기다린다. 자신이 올린 상태이고 bt_is_running이 0이면 100 ms 뒤 시스템 GPIO 4를 내린다. 이 커널의 JACTIVE 핀 설정표는 해당 패드를 BLSP2 UART TX로 지정한다. |
| WLAN_EN | ICE4 I²C 주소 0x6c, 출력 레지스터 0xfc의 비트 3이다. Wi-Fi 보드 콜백이 이를 올린 뒤 SDIO 호스트의 전원을 요청한다. 전원 콜백 성공 시 래퍼가 추가로 200 ms 기다린다. |
| BT_EN과 BT_WAKE | Samsung rfkill은 ICE4 비트 5(BT_WAKE), 4(BT_EN) 순서로 켠다. 끌 때는 4, 5 순서다. SoC GPIO 44는 HOST_WAKE 입력이다. 3.4에서 SoC GPIO 칩의 시작 번호는 0, ICE4 GPIO 칩은 300이므로 ICE4 비트 4의 전역 번호는 304다. |
| LG G2 비교 | 같은 계열 3.10 소스의 G2 rfkill은 보드의 GPIO_BT_RESET_N을 직접 구동한다. E470S의 실제 BT_EN은 ICE4에 연결돼 있다. 두 보드의 저수준 전원 제어를 그대로 교환할 수 없다. |

부팅 확인된 rollback/3.4-5cc10ab0-boot.img의 zImage가 로컬 3.4 빌드와 바이트 단위로 일치했다. 그 이미지에서 ARM 코드를 추출해 Wi-Fi 래퍼, 보드 전원 콜백, Bluetooth rfkill 콜백을 실행했다. GPIO·I²C·SDIO 호스트 전원·잠금·지연 등 외부 호출은 모의 처리했다. M_2.8 원본 54ec8a5와 5cc10ab0 사이에서 해당 삼성 Wi-Fi, Bluetooth, ICE4, JACTIVE 핀 설정 소스가 동일한 것도 확인했다.

- GPIO 4의 초기값, ICE4 BT_EN, bt_is_running을 독립적으로 바꾼 여덟 조합에서 Wi-Fi의 보정이 시스템 GPIO 4를 구동하는 것과 WLAN_EN이 ICE4 비트 3만 구동하는 것을 관측했다. 이 시험으로 실기기 칩 리비전이나 전기적 필요성을 판정할 수는 없다.
- 원본 래퍼는 공유 잠금 타임아웃 후에도 보드 전원 콜백을 실행했다. WLAN_EN 쓰기에 실패하면 원본 보드 콜백은 호스트 전원 함수를 호출하고 오류를 반환했다.
- rfkill의 BT_EN 끄기만 실패하도록 주입했다. 다음 BT_WAKE 끄기가 성공하자, 모의 출력의 BT_EN이 높은 상태에서 콜백이 성공을 반환하고 bt_is_running을 0으로 바꿨다. 이 값 하나를 근거로 다른 드라이버가 공유 전원을 끄는 로직은 이식 근거가 부족하다.

## 3.10 CD1과 MagMa RD1

두 칩 ID 0x7e015201, 0xb8015201 각각의 r00/r03, 총 네 QCDT 항목에서 아래 결과가 같았다.

| 항목 | 삼성 3.4 | 3.10 CD1 |
|---|---|---|
| Bluetooth 고속 UART8 | /soc/uart@f995e000 활성. TX/RX/CTS/RFR은 SoC GPIO 45/46/47/48. BAM 주소 0xf9944000, TX/RX 파이프 2/3 | 해당 고속 노드 누락. 같은 주소의 저속 serial 노드는 비활성 |
| 콘솔 | serial0이 /soc/serial@f991e000 선택 | 동일한 별칭. Bluetooth UART와 주소가 다름 |

3.10의 최종 설정에는 SERIAL_MSM_HS가 들어 있고 일반 msm_serial_hs.o가 빌드됐다. 8974 클럭 표에서 UART8 코어 및 인터페이스 이름에 연결된 기존 장치 문자열은 f995e000.serial이다. UART8 고속 노드를 복원할 때는 해당 노드에서 실제 두 클럭이 해결되는지 확인해야 한다. CD1의 bluetooth-power 드라이버의 OF 매치는 QCA용이다. RD1에 실제 내장된 init.rc는 /dev/ttyHS0와 /sys/class/rfkill/rfkill0/state 권한을 설정한다. 권한을 지정한 것만으로 이 장치들이 생성되지는 않는다.

CD1은 WLAN_EN만 소유한다. 실제 ICE4 probe/remove, 호스트 등록·해제, suspend/resume 콜백을 사용한 호스트 및 ARMv7 시험에서 출력 뱅크의 256가지 초기값을 검사했다. 절전 중 BT_EN과 BT_WAKE를 변경한 뒤 복귀 시 첫 확인에 실패하도록 주입했다. 재시도를 포함한 모든 SMBus 쓰기에서 WLAN_EN 외의 비트가 보존됐다. 동시에 동작하는 두 하드웨어 쓰기 주체, 실제 UART 송수신과 Wi-Fi/BT 동시 동작은 이 시험의 관측 범위 밖이다.

이후 UART8 후보를 검증할 기준은 콘솔과 고속 UART 장치의 구분, 45–48 핀의 active/sleep 상태, 두 클럭과 BAM 2/3, RD1이 기대하는 ttyHS0 생성이다. 전원 쪽은 E470S rfkill이 ICE4 출력의 유일한 쓰기 경로와 잠금을 공유하고 쓰기 실패를 호출자에게 반환하는지 별도로 확인해야 한다. 이번 결과로 로고 뒤 검은 화면이나 재부팅의 원인을 판정하지 않았다.

## 재현

기존 CD1 배포 ZIP에는 3.4 원복 이미지와 3.10 CD1 이미지가 함께 있다. 첫 명령은 두 이미지의 SHA-256을 고정해 올바른 바이너리에서 실행되는지 확인한다. 두 번째 명령은 3.10 드라이버의 실제 C 함수를 컴파일한다. ARM 시험은 GCC 크로스 툴체인과 Python unicorn이 필요하다.

```sh
python3 -B tools/testing/e470s/check_bcm4335_b0.py /path/to/SHV-E470S-MagMa-PCE-3.10-a2f3292a-SDCC2-CD1.zip
python3 -B tools/testing/e470s/check_ice4.py --arm
```

소스 대조 위치는 삼성의 arch/arm/mach-msm/board-8974-wifi.c(brcm_wlan_power), board-bluetooth-bcm4335.c(bcm4335_bt_rfkill_set_power), include/linux/barcode_emul.h, drivers/barcode_emul/barcode_emul_ice4.c, drivers/net/wireless/bcmdhd/dhd_linux_platdev.c(wifi_platform_set_power)다. 3.10에서는 drivers/i2c/busses/i2c-e470s-ice4.c, drivers/mmc/host/e470s-sdio.c, drivers/tty/serial/msm_serial_hs.c, arch/arm/mach-msm/clock-gcc-8974.c와 LG의 arch/arm/mach-msm/lge/8974-g2/board-8974-g2-rfkill.c를 대조했다.
