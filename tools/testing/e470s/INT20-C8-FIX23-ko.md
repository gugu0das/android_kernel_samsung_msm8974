# SHV-E470S · MagMa-NX 3.10.84 · 23차 수정 및 포팅 점검

2026년 12월 14일 한국 시간 · 통합 브랜치 `e470s/3.10-magma-jactive` · 기준 `c3bfae3d08ec8b22a918264fb527b94fe8859d10`

## 이번에 확인한 동작

| 커밋 | 수정 전 ARM 경로 | 수정과 확인 결과 |
|---|---|---|
| `34484292f15` | QPNP RGB와 WLED의 초기화에서 레지스터를 읽지 못해도 쓰기를 계속했다. RGB의 마지막 ATC 설정 결과와 WLED 버전 조회 실패도 사라졌다. | 읽기 실패 때 쓰기 전에 반환하고 실제 오류를 전달한다. 각 조합의 RGB 12곳 중 9곳, WLED 27곳 중 14곳에서 가려지던 오류가 모두 전달됐다. 39곳 × 4조합에서 부분 등록 정리 후 재시도에 성공했다. |
| `95d7591c9f9` | PM8941 WLED 소등 중 원래 전류 제한값을 읽지 못해도 임시값을 썼다. 이후 한 번의 오류로 임시 제한값과 채널 상태가 남는 경로도 확인했다. | 저장한 값이 있을 때만 임시 설정한다. 오류가 나면 원래 제한값, 채널 순으로 복원을 시도한다. 정상 통신 순서와 값은 수정 전과 일치했다. 조합당 34곳의 단일 오류에서 두 레지스터 상태와 다음 소등을 확인했다. |
| `bae2c7dbd1a` | WLED 제거 시 작업을 취소하고 잠금을 파기한 다음 LED 클래스가 LED_OFF를 다시 예약했다. | 클래스 해제 뒤 소등 작업을 마치고 자원을 정리한다. 유휴·대기·점등 상태에서 제거 후 잔여 작업 0건과 재등록을 확인했다. 초기화가 중간에 실패하는 두 경우도 검사했다. |
| `8ae72df9423` | 3.4에서 카메라 제어에 쓰이는 코드의 이전 설명을 재검토했다. | MAX77803 연결을 확인했고 3.10에서 빠진 부분은 아래에 구분했다. 잘못된 주석과 22차 기록을 수정하고 DTB를 다시 빌드해 이전과 바이트 단위 일치를 확인했다. |

시험은 링크된 ARM 함수와 실제 보드별 DTB를 사용했다. SPMI·PWM·GPIO·일정 관리 등 하드웨어 및 커널 외부 의존성은 모의했다. 실측 전류나 전압을 넣지 않았다. 소등 복원 검사는 임시 제한값과 채널에 한정한다. 영구적인 통신 장애에서는 복원을 보장하지 못한다. 제한값 복원이 계속 실패했을 때 출력을 재활성화하는 요청이 뒤따르지 않음을 따로 확인했다. 원래 임계값과 성공 경로의 설정은 바꾸지 않았다.

## 활성 장치 트리 대조

| 보드 | 활성 compatible 노드 | 내장 표 | 모듈 표 | 문자열만 | 문자열 없음 | 활성 공급자 참조 |
|---|---:|---:|---:|---:|---:|---:|
| r00 | 443 | 404 | 2 | 12 | 25 | 219 / 219 |
| r03 | 444 | 405 | 2 | 12 | 25 | 224 / 224 |

각 보드의 `0x7e015201`, `0xb8015201`은 같은 DTB와 ARM 코드를 공유한다. 네 조합의 반복 실행은 서로 다른 물리 단말의 검증을 뜻하지 않는다. 22차와 최종 설정, 두 DTB, 모듈 17개 목록, 장치 분류와 표준 참조 목록이 일치했다. 묶음의 노드 TSV 열은 분류, 경로, compatible, 매칭 심벌 순이다. 참조 TSV는 상태, 경로, 속성, 대상 순이다. 표 또는 문자열 일치만으로 실제 드라이버 연결을 판정하지 않았다. 부모가 직접 처리하는 하위 항목도 있어 문자열 없는 25개를 누락 수로 세지 않는다. 모듈 표에서만 발견한 qcrypto와 tspp는 ROM 로드 미확인이다.

## 검증과 한계

ARM GCC 4.8에서 커널과 모듈 17개, 보드 두 종을 빌드했다. 기존 Kconfig, 호스트 도구와 ARM return_address 관련 경고가 있었고 변경한 드라이버의 컴파일 경고는 없었다. C8용 RGB 재등록·DSI 제거·NGD 해제와 7개 통합 검사도 통과했다. 통합 검사에는 DSI 두 컨트롤러, MMSS, XO, CNOC, RPM 수신, exec 준비, PID 1 완료 신호가 포함된다.

새 C8 실기기 로그는 확인하지 못했다. 이번에 고친 경로가 검은 화면을 일으켰다는 근거는 없다. 화면 밝기는 DCS 경로다. C8의 PID 1 재개, Android 진입, 실제 LED, 카메라와 화면 상태는 미확인이다. 기기용 이미지를 생성하거나 사용자 PC·단말에 접속하지 않았다. 원격에 게시하지 않았다.

## 카메라 플래시 경로 정정

22차 문서에서 E470S 플래시의 필수 조건으로 적은 외부 충전기 분기는 AFYON, ATLANTIC, VASTA, MEGA2LTE KTT용이었다. SHV-E470S의 동작 근거로 사용하지 않는다. 이 회차에서는 카메라와 전원 관련 장치 트리 및 코드를 그대로 두었다.

- 기준은 삼성 `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78`이다. 3.4 복귀 이미지의 zImage SHA-256 `4e0c095ef01cf5febb9c1d6b0f463c03317e5b2feb49cdf0de815ea08eafd78c`가 원래 Kbuild 출력과 일치했다. 같은 출력의 설정은 MACH_JACTIVESKT, LEDS_MAX77803, LEDS_QPNP를 선택한다.
- 원본 두 보드의 후면 센서 `qcom,camera@34`와 `qcom,camera@0`은 `qcom,led-flash-src`에서 같은 카메라 플래시 노드를 참조한다. 센서 GPIO 목록에서 torch는 3번 인덱스, flash는 4번 인덱스다. 두 항목은 각각 PM8941 컨트롤러의 29번과 30번 핀이다. 전역 GPIO 번호로 해석하지 않았다.
- 삼성 빌드에 실제로 들어간 파일은 `drivers/media/platform/msm/camera/sensor/io/msm_camera_dt_util.c`와 같은 트리의 `flash/msm_led_trigger.c`다. 센서 DT 파서가 두 값을 넘기며 LOW와 HIGH는 각각 `max77803_led_en(1, 0)`, `max77803_led_en(1, 1)`을 호출한다. OFF는 둘 다 해제한다. 회수본과 일치하는 3.4 ARM 코드에서 GPIO 출력을 모의하고 확인했다.
- `drivers/leds/leds-max77803.c`는 probe에서 두 GPIO의 준비 여부를 기록한다. 준비되지 않은 상태를 모의하자 LOW·HIGH·OFF 요청은 GPIO 호출 없이 0을 반환했다. 삼성 원본의 반환값만으로 점등을 판정할 수 없다. 실제 기기의 초기화 순서는 미확인이다.
- 3.10은 `camera_v2/sensor/flash/msm_led_trigger.o`에서 `led_trigger_event`를 사용한다. `drivers/power/max77803_monitor.c`는 입력 상태를 읽는다. 3.10의 네 DT 선택에서 CCI는 활성이고 삼성 센서 자식 노드와 카메라 플래시 노드는 없다. LED 전원 공급자 및 GPIO 소유권을 검증하기 전까지 d300과 트리거는 비활성 상태를 유지한다. 삼성 GPIO를 이식하거나 임의로 구동하지 않았다.

## 타 기기와 대조한 부분

LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`와 [Nexus 5 Hammerhead 2063d180](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/leds/leds-qpnp.c)의 `drivers/leds/leds-qpnp.c`에도 읽기 오류 뒤 쓰기 계속, RGB 마지막 쓰기 결과 누락, 등록 해제 전 작업 취소 순서가 있었다. 이번 조치는 E470S ARM 모의 재현에 근거한다. 타 기기에서 같은 부팅 증상을 고친 사례로 확인된 것은 없다.

## 다시 검사하는 방법

다섯 패치는 기준 커밋 `c3bfae3d08ec8b22a918264fb527b94fe8859d10`에 번호 순으로 적용한다. 커밋 ID는 원래 로컬 이력의 값이다. 복구가 필요하면 기준 커밋을 별도 작업 트리에서 사용하거나 해당 패치만 역순으로 되돌린다.

ARM GCC 4.8과 Python 3, Unicorn 환경에서 OUT은 이번 검사 출력, PREV는 22차, SAM은 부팅 확인 삼성 3.4 Kbuild 출력이다. RB는 3.4 복귀 파일, C8과 BOOT10은 원본 이미지, C8BUILD는 C8 빌드 디렉터리다. 하드웨어 모의 시험에는 단말기와 연결하지 않는다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_qpnp_io.py" "$PREV" "$OUT"
python3 -B "$T/check_wled_off.py" "$PREV" "$OUT"
python3 -B "$T/check_wled_detach.py" "$PREV" "$OUT"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$PREV" "$OUT" --output "$OUT/audit"
python3 -B "$T/check_jactive_leds.py" "$OUT" "$C8" "$RB" --before "$C8BUILD"
python3 -B "$T/check_dsi_release.py" "$C8BUILD" "$C8" --comparison "$OUT"
python3 -B "$T/check_ngd_release.py" "$OUT" "$BOOT10" --before "$C8BUILD"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

## 이번 출력의 SHA-256

빌드 시각에 따라 커널 해시는 달라질 수 있다.

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `020d6e8899153ed0e722c2bdb6480fa2bb86ceb4485df44d830a29b150cc9c6f` |
| zImage | `cb41ff0e94edcc328af4261bb2f16881dce2f0a97dc843e2f580dcbc79fb9211` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
