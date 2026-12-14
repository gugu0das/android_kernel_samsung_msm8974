# SHV-E470S · 33차 카메라 전원 초기화와 실패 후 재시도

2026년 12월 14일 KST · e470s/3.10-magma-jactive

## 부팅 진단의 한계

새 C8 실기기 기록은 없었다. C8 작업 디렉터리의 로그는 C7 파일을 가리키는 링크다. C7의 마지막 이동 작업 표식은 CPU2를 대상으로 한 작업의 진행까지 입증한다. 그 뒤 완료 전달, 실제 스케줄 진입, 기록 중단을 구별하는 독립 자료가 없다. 31차 초기 루트 구성과 32차 ELF 검증은 해당 이동 작업 뒤 PID 1이 돌아왔는지 알려주지 않는다. 이전 검사를 반복하지 않았다.

다음 확인은 C8 빌드와 일치하는 첫 부팅에서 이동 대기 경로를 거쳤다면 S8_WAIT_OUT 후 S6_MM_IN이 이어지는지다. 각각 대기 반환과 초기 메모리 준비 진입을 뜻한다. 실제 할당, 사용자 공간 진입이나 마운트 성공은 별도다.

## 수정 전 증거와 변경

30차 기준 550d636dc7f6b65d77a61b8ddc5ef647a29bda1b의 빌드에서 30차가 모의 응답으로 처리한 전원 함수를 실제 ARM 코드로 실행했다. 카메라 전원에 필요한 자원을 확보하고 되돌리는 경로 하나를 검증했다.

| 로컬 커밋 | 수정 전 관측 | 변경 |
|---|---|---|
| daac2363902 | GPIO 요청이 거절돼도 전원을 켰다. RESET 역할의 두 번째 항목을 거절하면 모의 핀 설정 3회와 해제 1회가 발생했다. 전원 확보 뒤 GPIO 표가 없는 경우에는 전원과 pinctrl 참조가 남았다. | E470S는 gpio_request_array가 성공해야 계속한다. 거절된 경우 이미 받은 항목만 역순으로 반납한다. 전원만 쓰는 EEPROM은 GPIO 없이 동작한다. |
| 5c2900d5ffa | sleep 상태 조회 실패 후 종료해도 pinctrl 참조가 하나 남았다. active 상태 선택 실패 뒤에도 클럭 요청이 진행됐다. | 조회 중간에 실패하면 받은 핸들을 반환한다. 선택할 상태가 있지만 활성화에 실패하면 오류를 반환하고 정리한다. 원래 pinctrl이 선택 사항인 경로는 유지한다. |
| a86654d240f | 레귤레이터 조회 지연이나 활성화 실패 후에도 성공으로 반환하고 ID 조회와 보정 데이터 전송을 시작했다. | 공급자 오류를 보존한다. 실패한 단계의 핸들은 해당 함수가 반납하고 이전에 완료한 단계는 호출자가 역순으로 정리한다. 공통 전원 함수의 오류 반환 변경은 이 함수를 쓰는 다른 카메라 소비자에도 적용된다. |
| 0d9ef0aa2ea | 첫 수정의 배타적 GPIO 요청이 다른 보드에도 적용되는 것을 대조 시험에서 확인했다. | samsung,jactivelteskt에서만 GPIO 배열을 일괄 요청한다. 다른 보드의 기존 요청 함수와 별도 CCI 및 플래시 소비자 호출은 유지한다. |

## 보드별 차이

- 삼성 3.4 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78의 drivers/media/platform/msm/camera/sensor/io/msm_camera_io_util.c는 gpio_request_array를 쓴다. 실제 연결된 요청 함수에 5개 위치별 실패를 모의하자 이전 요청만 반납했다. 삼성 원복본 r00/r03 × 칩 0x7e015201 및 0xb8015201에서 후면 camera@34는 GPIO 5개를 요청하며 전후면 MCLK는 각각 15와 17이다. SPI Fidelix는 전용 GPIO가 없고 cam_vio 하나를 요청한다.
- LG G2 CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f의 drivers/media/platform/msm/camera_v2/sensor/io 아래 msm_camera_dt_util.c와 msm_camera_io_util.c는 수정 전 통합본과 Git blob이 각각 300c31fc4f6 및 41c784a7f7b로 같다. arch/arm/boot/dts/lge/msm8974-lge-g2-common/msm8974-lge-camera.dtsi의 camera@20은 OIS 등을 포함해 GPIO 7개를 요청한다. 해당 결선을 옮기지 않았다. CAF eaae3f3bf99는 8x26 MTP/QRD 전후면의 MCLK 공유 때문에 개별 요청 실패 후에도 계속 진행하도록 했던 변경이다.
- 삼성 include/media/msm_cam_sensor.h에서 qcom,cam-vreg-type의 1은 REG_VS다. 3.10의 같은 파일에서 1은 VREG_TYPE_CUSTOM이다. CAF d4c80c4f080은 별도 전원 이름을 지원한다. 삼성 값 1을 그대로 읽고 별도 이름이 없으면 3.10은 공급자를 부르기 전에 실패한다. 실제 삼성 3.4 SPI 등록에서는 동일 속성으로 cam_vio 확보, 활성화, 비활성화, 반납이 관측됐다. 이전에 기록한 삼성 모델의 제거 후 할당 24·56바이트는 그대로이며 3.4는 수정하지 않았다.
- SPI 모의시험은 이전 회차의 보정 맵·ID 형식 변환을 유지한다. 첫 대조군에서 삼성 전원 속성을 유지했고, 두 번째 대조군에서는 메모리 속성 사본에서만 qcom,cam-vreg-type을 생략해 3.10 기본 이름 경로를 검사했다. 전압, 핀 번호, 장치 트리, 클럭, 워치독이나 열 보호 설정은 변경하지 않았다.

## 격리 시험 결과

최종 커널 기준 0d9ef0aa2ea9763571d8afa5b117b3bc356731dc, 시험 e7d2e9feb3f83fb12f1f50d77ca0c19018abf00c. Python 3.12, Unicorn 2.1.4, arm-eabi GCC 4.8을 사용했다.

| SPI 등록 조건 | 수정 전 반환 / ID 조회 / 보정 전송 | 수정 후 반환 / ID 조회 / 보정 전송 |
|---|---|---|
| 삼성 전원 속성 그대로, 별도 이름 없음 | 0 / 1 / 8 | -19 / 0 / 0 |
| 기본 이름으로 공급자 조회 지연 | 0 / 1 / 8 | -517 / 0 / 0 |
| 기본 이름으로 전원 활성화 실패 | 0 / 1 / 8 | -5 / 0 / 0 |
| 정상 입력으로 다시 등록 | 0 / 1 / 8 | 0 / 1 / 8 |

- 연결된 msm_eeprom_spi_probe에서 보드 정보 파서, 전원 요청, ID 검사, 보정 읽기, 오류 정리와 제거까지 실행했다. ID 불일치·응답 지연과 8개 전송 위치 실패를 각각 넣고 재등록했다. 수정본의 추적 할당, 전원 참조 및 활성 요청은 각 시험 종료 후 0개였다.
- 전원 함수에서 센서 GPIO 5곳의 개별 점유 실패 후 역순 정리와 정상 재시도, 센서 8건·SPI 3건의 초기화 실패와 재시도, 선택적 pinctrl 누락 6건, 공급 요청 후 필요한 GPIO가 없는 경우를 검사했다. 비대상 보드 입력에서 기존 GPIO 함수가 선택됐다.
- 실제 ARM 코드로 주소 공간 안에서 호출했다. 센서 입력은 삼성 후면 표의 순서를 참고한 부분 모형이며 I²C MUX와 CCI 전기적 동작을 포함하지 않는다. GPIO·레귤레이터·pinctrl·클럭 공급자와 SPI 하드웨어, OF 속성 공급, 할당과 등록은 모의했다. 전원 해제 자체가 실패하는 경우와 동시 실기기 사용은 미검증이다.
- 9종 모두 통과했다. 최종 zImage 압축 해제 결과는 빌드 Image와 일치했다. 모듈 17개, 설정, r00/r03 DTB는 30차와 SHA-256이 동일하다. 두 DTB에서 칩 0x7e015201과 0xb8015201을 확인했다. 최종 빌드의 기존 return_address.c 경고는 남았다. checkpatch는 29차의 호스트 Perl 호환 사본으로 검사했다.
- 3.10 DT에는 해당 후면 센서와 SPI EEPROM 노드가 없다. 기기에 적용하거나 새 boot.img를 만들지 않았다. C8 부팅 증상과 이번 수정의 인과관계는 확인되지 않았다.

## 재현

SAM은 3.4 빌드, RB는 3.4 원복본, BASE는 30차 ARM 출력, OUT은 새 빌드 폴더다. 각 빌드는 vmlinux와 System.map, 설정, DTB 및 필요한 ARM 오브젝트를 갖춰야 한다. 소스 패치 파일은 30차 기준 위에 번호순으로 적용한다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B "$T/check_camera_power.py" "$SAM" "$RB" "$BASE" --baseline
for case in camera_power spi_board spi_id spi_cal jactive_camera_path cci_probe
do
    python3 -B "$T/check_$case.py" "$SAM" "$RB" "$OUT"
done
python3 -B "$T/check_cci_users.py" "$OUT" "$RB"
python3 -B "$T/check_cci_recovery.py" "$OUT"
python3 -B "$T/check_cci_seq.py" "$OUT" "$RB"
PYTHONPATH="$T:$PYTHONPATH" python3 -B "$PACKAGE/verify_build.py" "$BASE" "$OUT" "$C8" "$RB" "$BOOT10"
```

커널 빌드 시각과 호스트 표기는 달라질 수 있다. 패키지의 TESTS.txt에 이번 빌드의 해시와 이전 이미지 보존 결과를 기록했다.
