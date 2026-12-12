# SHV-E470S MagMa-NX 3.10 주변기기 수동 점검

부팅이 확인된 3.4의 5cc10ab0과 3.10 E(f93ce9f6)를 비교했다. 양쪽 boot.img에서 QCDT의 칩 ID 0x7e015201 및 0xb8015201의 r00과 r03을 각각 꺼냈다. 빌드의 .config와 System.map, 해당 DT의 공급자와 소비자, 드라이버 호출 순서를 함께 확인했다.

## 이어잭

| 보드 | 정상 3.4 배선과 동작 | E에서 발견한 차이 |
|---|---|---|
| r00 | sound 노드가 PM8941 GPIO 23을 소유한다. 사운드 머신 드라이버가 FSA8038 enable을 High로 설정하고 Taiko MBHC가 삽입 감지를 맡는다. | MBHC는 시작하지만 FSA8038 enable과 PMIC 핀 설정이 없다. |
| r03 | sound의 MBHC 시작 분기를 건너뛴다. 별도 sec_jack이 PM8941 GPIO 22(감지), 34(이어마이크 바이어스), 23(FSA 제어), MSM GPIO 76(버튼)을 쓴다. | 사운드 머신이 MBHC를 시작하며 외부 감지 노드·드라이버가 없다. PM8941 VADC는 있으나 MPP4 1:3 채널 0x23이 빠져 있다. |

r00 수정은 정상 이미지의 핀 모드·풀·전원선 선택·신호원을 복원한다. 사운드 카드 등록 전에 핀 공급자를 조회하고 출력 설정까지 성공해야 진행한다. 공급자가 늦으면 원래의 지연 프로브 오류를 반환한다. 리소스는 장치 수명에 묶인다. r03에서는 이 소비자 속성을 선언하지 않는다. r03의 외부 잭 드라이버와 핀 소유권은 한 변경에서 맞춰야 한다.

3.4의 sec_jack_get_adc_value는 MSM8974 분기에서 NULL 공급자로 ADC를 요청하고, 오류를 기록한 뒤에도 result.physical을 mV로 변환한다. 이 관례를 3.10으로 옮길 수 없다. 3.10의 qpnp_get_vadc는 소비자의 qcom,<이름>-vadc phandle을 해석하며 공급자 등록 전에는 지연 프로브를 반환한다. r03 이식은 명시적인 공급자와 채널 설정, 실패 시 분류 중단, 탈착 중 버튼 release, h2w/send_end와 KEY_MEDIA/VOLUMEUP/VOLUMEDOWN 이벤트까지 함께 검증해야 한다. 기존 r03의 버튼 구간은 0–162, 163–325, 326–645 mV다.

3.10의 PM8941 VADC 채널 조회는 DT에 등록된 개수를 먼저 확인하도록 통일했다. 동기 변환 완료 경로에서 채널이 없으면 결과 레지스터를 읽기 전에 오류를 반환하고 기존 잠금 정리를 거친다. 호스트 시험에서 실제 함수의 정상 채널·미등록 채널, 625 mV 기준 채널 대체, 변환 오류와 잠금 해제를 확인한다. 새 채널이나 측정값 보정, 열 임계값을 추가하지 않는다.

## BCM4335 Wi-Fi

두 리비전에서 실제 Wi-Fi 호스트는 /soc/qcom,sdcc@f98a4000이다. 호환 문자열은 qcom,msm-sdcc, 버스 폭은 4비트, status-cb 값은 2다. 같은 컨트롤러의 SDHCI 별칭 /soc/sdhci@f98a4900은 정상 3.4에서도 비활성이다. 외장 microSD의 /soc/sdhci@f9864900과도 구분된다.

3.4의 drivers/mmc/host/msm_sdcc.c는 status-cb에서 brcm_wifi_status 및 brcm_wifi_status_register를 연결한다. board-8974-wifi.c의 brcm_wlan_set_carddetect가 상태를 저장하고 등록된 호스트에 통지한다. JACTIVE의 WL_REG_ON은 ICE4 출력 비트 3이다. ICE4의 DT 바인딩 주소는 0x19이고 런타임 출력 주소는 0x6c다. ice_gpiox_set은 FPGA 펌웨어 준비 전 -EBUSY를 반환한다. 호스트 웨이크 인터럽트는 MSM GPIO 54를 사용한다. 3.4 설정에 기록된 WLAN 펌웨어 및 NVRAM 경로는 /system/etc/wifi/bcmdhd_sta.bin과 /system/etc/wifi/nvram_net.txt다. 설치된 ROM의 파일 내용은 확인하지 못했다.

E에는 해당 레거시 호스트 노드, msm_sdcc.c, ICE4 공급자 및 삼성의 가상 카드 감지 연결이 없고 BCMDHD도 비선택이다. Nexus 5의 MMC 전원관리 변경은 이미 호스트와 Wi-Fi 콜백이 연결된 상태를 전제로 한다. 다음 이식에서 SDCC2 자원·핀·레귤레이터를 검증한 뒤, ICE4 준비와 탐색 재시도 및 전원 해제 때의 통지 순서를 검증해야 한다. [Nexus 5 MMC 변경](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/55d6a317af0f)

## 검증

tools/testing/e470s/check_driver_logic.py는 실제 r00 enable 함수의 속성 부재, GPIO 공급 지연·오류, 선점, 정상 활성화와 극성을 모의 시험한다. check_headset_images.py에 정상 3.4, 기존 E, 새 MagMa boot.img를 순서대로 넘기면 r00의 소비자 핀 및 PMIC 설정을 정상본과 비교하고 이전 E와의 DT 변경 범위를 검사한다. r03에서는 DTB 전체가 E와 같은지 검사한다. check_driver_image.py는 램디스크·부트 ID·파티션 크기와 기존 주변기기 DT 회귀를 검사한다. 이어잭 실동작과 검은 화면 뒤 재부팅의 원인은 실기기에서 확인되지 않았다.

## r03 이어잭 이식 결과

후속 r03 시험본은 별도 입력 드라이버가 h2w(없음 0, 마이크 포함 1, 헤드폰 2)와 send_end, sec_jack 입력 이벤트를 제공한다. sound 노드가 r03에서만 이 감지기를 참조한다. 코덱의 내부 MBHC 시작과 오류 정리를 같이 건너뛰며 ADSP 알림 등록은 유지한다. r00은 이전 4d31b2cd 이미지의 DTB를 그대로 사용한다.

r03 디바이스 트리에 PM8941 MPP4의 아날로그 경로와 1:3 VADC 채널 0x23을 복원했다. GPIO 22의 원본 qcom,master_en은 양쪽 커널 드라이버가 읽는 이름과 달라, 3.10에서는 qcom,master-en으로 명시한다. 감지는 Low, FSA enable·마이크 바이어스·버튼 누름은 High가 실제 활성 상태다. 3.4의 FSA 초기화는 DT 플래그와 무관하게 실제 출력을 High로 설정했다. MSM GPIO 76은 삼성 보드 핀 설정대로 GPIO 입력, 풀다운, 2 mA로 설정한다.

삽입 후 50 ms 디바운스를 거치고, 정상 ADC 표본이 같은 구간에 11개 모이면 분류한다. 지원 범위의 ADC 표본은 최대 41회이며 오류는 3회에서 종료한다. 분류하지 못하면 마이크 바이어스를 끈다. 새 감지 에지나 절전 복귀 시 다시 판정할 수 있다. 4극 인식 뒤 1초 동안 버튼을 무시하고 이후 30 ms 디바운스를 적용한다. 분리 또는 드라이버 해제 때 눌린 키를 해제한다.

다음 명령으로 실제 드라이버를 모의 GPIO·ADC·IRQ·시간원과 실행하고, 패키지에 들어간 보드별 배선을 대조할 수 있다.

~~~sh
python3 -B tools/testing/e470s/check_r03_headset.py
python3 -B tools/testing/e470s/check_r03_images.py booted-3.4.img previous-4d31b2cd.img candidate.img
~~~

실기기에서 확인이 필요한 항목은 이어폰 탈착, 세 버튼의 단발 눌림·해제, 통화 마이크 오디오, 절전 중 IRQ와 복귀다. 삼성 로고 후 검은 화면 및 재부팅 원인은 별도 진단 대상이다. BCM4335 Wi-Fi, 마이크 녹음 경로와 삼성 공장 점검 앱 전용 sysfs는 이 드라이버에서 검증하지 않았다.


## BCM4335 SDIO 전원과 카드 감지 검증

기준은 3.4.113 부팅 확인 이미지 `5cc10ab0`과 3.10.84 이어잭 이미지 `18f67aa3`이다. 두 칩 ID의 r00/r03 모두 삼성 3.4에서 SDCC2 레거시 호스트가 활성이고, 코어 레지스터는 0xf98a4000이다. 3.10의 SDHCI가 같은 물리 코어를 사용한다. 외장 microSD는 다른 호스트인 0xf9864900에 연결된다.

| 항목 | 삼성 보드에서 확인한 값 | 이번 3.10 상태 |
| --- | --- | --- |
| SDCC2 전원 | VDD와 VDD-IO 모두 PM8941 S3, 1.8 V, 항상 켜짐, 저부하·고부하 요청 2000/16000 µA | 비활성 호스트에 두 공급자와 요청값 기술 |
| CLK/CMD/DATA | 활성 16/10/10 mA, 절전 2/2/2 mA. 두 상태에서 CLK 바이어스 없음, CMD/DATA 풀업 | 각 핀을 3.10 pinctrl 상태에 연결 |
| ICE4 준비 | `barcode_emul_ice4.c`에서 24 MHz 클럭을 사용한다. GPIO 29/30으로 비트스트림과 끝의 200클럭을 전송하고 QUP I²C 기능으로 복귀한다. GPIO 57/58은 리셋 계열, 53은 CDONE이다. | QUP3에 SDA 29, SCL 30이 있지만 ICE4 자식 장치와 공급자 드라이버가 없다. |
| WLAN_EN | DT는 0x19에서 드라이버를 매칭한다. JACTIVE의 ICE_24M 모드에서 실제 쓰기는 같은 버스의 7비트 주소 0x6c, 레지스터 0xfc, 비트 3이다. BT_EN과 BT_WAKE도 같은 출력 바이트를 쓴다. | 펌웨어 완료 확인, 공유 핀 소유권 전환, 출력 바이트 직렬화와 전송 실패 복구가 필요하다. |
| 카드 감지 | `msmsdcc_probe`에서 `status-cb = <2>`로 보드 콜백과 MMC 호스트를 등록한다. 보드가 WL_EN을 올린 뒤 MMC를 켠다. 별도 카드 삽입 통지 뒤 MMC가 스캔한다. 전원을 내릴 때는 MMC 전원을 먼저 내린다. GPIO 54는 호스트 웨이크 IRQ다. | SDHCI 요청·카드 감지 두 경로에 같은 가상 카드 상태가 필요하다. 전원과 감지의 공급자가 준비될 때까지 SDCC2와 BCMDHD를 비활성으로 유지한다. |

3.4의 ICE4 펌웨어 로더는 CDONE 재시도가 소진돼도 0을 반환할 수 있다. `ice_gpiox_set`은 별도로 `fw_dl_complete`를 확인한다. `brcm_wlan_power`는 출력 쓰기가 실패해도 MMC 전원 함수에 도달하고, 그 함수는 전달받은 호스트를 바로 사용한다. 또 `brcm_wlan_set_carddetect`는 통지 수신자가 없어도 0을 반환한다. 후속 이식에서는 양쪽 공급자가 모두 준비된 뒤 전원을 요청하고, 통지 전달에 실패하면 그 오류를 호출자까지 전달해야 한다. 삼성 ROM에서 필요한 펌웨어 파일의 존재와 내용은 실측 과제다.

이번 수정은 DHD의 임시 SDIO 함수 감지 등록을 각 시도의 성공·실패와 짝짓는다. 카드 삽입 요청 실패는 대기 전에 처리한다. 공급자 지연 시에는 등록을 정리해 상위에 오류를 전달한다. 이어지는 어댑터 시작이나 최종 드라이버 연결이 실패하면 이미 시작한 어댑터를 역순으로 해제한다. LG 설정 파일 읽기도 해당 경로를 제공하는 Kconfig 옵션을 따른다.

검증에 사용하는 명령은 아래와 같다. 이미지 비교는 QCDT v1의 두 칩 ID와 두 보드 리비전을 모두 검사한다. 모의 시험은 원본 플랫폼 probe, SDIO 시작, 임시 드라이버 등록 함수에 커널 인터페이스 대역을 연결해 실행한다.

~~~sh
E470S_ARM_DISPLAY=1 python3 -B tools/testing/e470s/check_driver_logic.py
python3 -B tools/testing/e470s/check_sdio_images.py booted-3.4.img previous-18f67aa3.img candidate.img
~~~

대상 defconfig는 `jactivelteskt_defconfig`이다. BCMDHD 모듈은 분리된 ARM 컴파일 설정에서만 켜서 검증했다. 전원 파형, SDIO 열거, 펌웨어 로딩, 무선 통신, 첫 화면과 재부팅 원인은 기기에서 확인이 필요하다.

### 09:47 회차의 ICE4 전원 공급자

부팅 대조본은 9370bbb0 커널에 334bc2dd의 MagMa PCE RD1 램디스크를 결합한 이미지다. 공급자 시험의 릴리스 이름은 `3.10.84-e470s-ice4-supply1`이다. SDC2와 BCMDHD는 이 시험에서 비활성이다.

* r00과 r03 모두 삼성 원본은 BLSP1 QUP6의 I²C 주소 0x19에 FPGA를 기술한다. 셀 인덱스는 3이다. 확장 출력 뱅크는 별도의 7비트 주소 0x6c, 레지스터 0xfc에 있고 WLAN_EN은 비트 3이다. 2019년 LeeG 배포 커널에서 E470S용 32,216바이트 spiword_24m 원문을 찾았다. SHA-256은 `00c6bf9bcec581196b236cf92b4cc72e177eb45aa9182b4478fd5e29a2931a32`이다.
* 원본에서 꺼진 참조 SPI는 GPIO53/54를 MOSI/MISO로 기술한다. E470S는 이 두 핀을 CDONE과 WLAN HOST_WAKE로 쓴다. 참조 eDP의 패널 인에이블 핀 GPIO58은 ICE4 RESET_N과 겹친다. 두 노드를 E470S에서 비활성화했다. 프레임버퍼와 DSI 패널은 이전 설정을 사용한다.
* QUP는 I²C 어댑터 등록 전에만 SDA29/SCL30으로 FPGA를 프로그램한다. MMSS GP0 소스와 게이트를 I²C 자식의 clocks에서 얻는다. 24 MHz 설정과 소스·게이트 주파수 확인에 성공한 뒤에만 리셋·프로그래밍 핀을 구동한다. CDONE이 내려갔다가 전송 뒤 올라와야 완료로 처리한다. 이어서 두 핀을 기능 3으로 복귀시키고 10–12 ms를 기다린다. 이때까지 다른 I²C 클라이언트는 등록될 수 없다.
* 최종 DT에서 두 GPIO의 공급자는 `qcom,msm-gpio`다. 요청과 해제는 `msm_gpiomux_get/put`을 거치며 저장된 핀 설정 유무에 따라 레지스터 쓰기가 달라진다. 이 버스는 두 핀을 어댑터 수명 동안 소유한다. 기존 QUP 런타임 PM에 다시 요청을 맡기면 중복 요청 실패 후 해제될 수 있다. 다른 QUP 버스는 기존 요청·해제를 유지한다.
* 공급자는 0x6c에 별도 I²C 클라이언트를 등록하고 뱅크 읽기가 성공해야 regulator를 등록한다. 출력 변경마다 현재 값을 읽어 다른 비트를 보존한다. 쓰기 뒤 값을 확인하며, 실패 시 클럭을 정리한 뒤 현재 값을 다시 읽는다. 실패한 쓰기 값을 캐시하지 않는다. 실제 등록 성공 시 커널 로그는 `ICE4 ready, WLAN_EN bank readable`이다.
* 다음 Wi-Fi 활성화 시험에는 SDHCI 가상 카드 감지 구현이 필요하다. 이 트리에서 `mmc_start_host()`가 즉시 재검색을 예약하고, MSM SDHCI의 broken-card-detection 설정은 감지 GPIO가 없으면 카드가 있다고 반환한다. SDC2의 status만 바꾸면 FPGA 준비와 WLAN_EN 성공, MMC 등록을 기다릴 수 없다. 실기기의 GP0 파형, CDONE, 출력 뱅크, 카드 열거, Wi-Fi 연결 및 검은 화면의 리셋 원인은 미검증이다.

소스 회귀는 `python3 -B tools/testing/e470s/check_ice4.py --arm`으로 실행한다. ARMv7 모의 실행에는 arm-eabi 크로스 컴파일러와 Python unicorn이 필요하다. 패키징 후 `check_ice4_image.py`에는 LeeG M2.8-1.1 배포 boot.img, 이전 RD1 boot.img, 후보 boot.img와 커널 빌드 디렉터리를 순서대로 전달한다.
