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

3.4의 drivers/mmc/host/msm_sdcc.c는 status-cb에서 brcm_wifi_status 및 brcm_wifi_status_register를 연결한다. board-8974-wifi.c의 brcm_wlan_set_carddetect가 상태를 저장하고 등록된 호스트에 통지한다. JACTIVE의 WL_REG_ON은 AP GPIO가 아니라 I²C @19의 ICE4 출력 비트 3이다. ice_gpiox_set은 FPGA 펌웨어 준비 전 -EBUSY를 반환한다. 호스트 웨이크 인터럽트는 MSM GPIO 54를 사용한다. 3.4 설정에 기록된 WLAN 펌웨어 및 NVRAM 경로는 /system/etc/wifi/bcmdhd_sta.bin과 /system/etc/wifi/nvram_net.txt다. 설치된 ROM의 파일 내용은 확인하지 못했다.

E에는 해당 레거시 호스트 노드, msm_sdcc.c, ICE4 공급자 및 삼성의 가상 카드 감지 연결이 없고 BCMDHD도 비선택이다. Nexus 5의 MMC 전원관리 변경은 이미 호스트와 Wi-Fi 콜백이 연결된 상태를 전제로 한다. 다음 이식에서 SDCC2 자원·핀·레귤레이터를 검증한 뒤, ICE4 준비와 탐색 재시도 및 전원 해제 때의 통지 순서를 검증해야 한다. [Nexus 5 MMC 변경](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/55d6a317af0f)

## 검증

tools/testing/e470s/check_driver_logic.py는 실제 r00 enable 함수의 속성 부재, GPIO 공급 지연·오류, 선점, 정상 활성화와 극성을 모의 시험한다. check_headset_images.py에 정상 3.4, 기존 E, 새 MagMa boot.img를 순서대로 넘기면 r00의 소비자 핀 및 PMIC 설정을 정상본과 비교하고 이전 E와의 DT 변경 범위를 검사한다. r03에서는 DTB 전체가 E와 같은지 검사한다. check_driver_image.py는 램디스크·부트 ID·파티션 크기와 기존 주변기기 DT 회귀를 검사한다. 이어잭 실동작과 검은 화면 뒤 재부팅의 원인은 실기기에서 확인되지 않았다.
