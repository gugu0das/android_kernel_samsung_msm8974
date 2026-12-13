# SHV-E470S · MagMa-NX 3.10.84 · 21차 점검 기록

2026년 12월 14일 KST · INT20-C8 · jactivelteskt · r00/r03 × 0x7e015201, 0xb8015201

## 결론

C4~C7에서 반복된 `DSI_RET=-19`는 주 패널 등록이 성공해도 나타날 수 있다. C8의 ARM 코드에 최종 장치 트리를 넣으면 패널 참조가 있는 0번은 등록 단계까지 가고 1번은 패널 검색에서 -19로 끝난다. C7에서 마지막으로 확인된 것은 PID 1의 CPU 배정이다. 사용자 공간 진입, 첫 프레임, 패닉 여부와 검은 화면 원인은 미확인이다.

별도 ARM 시험에서 화면 컨트롤러 제거 시 참조를 새로 얻는 오류와 오디오 버스 제거 시 남는 큐를 재현했다. 둘 다 정상 제거 경로에서 확인했다. 현장 부팅 중 이 함수들이 실행됐다는 기록은 없다. 화면 제거 함수의 한 줄 비교안만 독립 빌드했으며 C8과 배포용 소스는 유지했다.

## 실기기 근거

각 TAR의 SHA-256과 내부 바이트 수, 첫 세션 빌드 표식을 확인하고 다음 로더 세션부터 제외했다. C4~C8에 사용한 초기화 순번표의 SHA-256은 모두 `fe2a6d1ebf620ad9d88ab2fcc043c0fbf225371d73b455b24f3ee6c08dd34382`였다.

| 첫 세션 | 행 수 | 반환한 초기화 함수 | 마지막 기록 |
|---|---:|---:|---|
| C4 | 4,441 | 846 | INIT_TRY. /init 실행 시도 |
| C5 | 4,447 | 846 | E5_OPEN_RET=0. 파일 열기 성공 |
| C6 | 3,412 | 843 | X3_ACK_WAIT=158. 363번 클럭 정리 중 대기 진입 |
| C7 | 4,589 | 846 | S6_WORK_OUT=2. 이동 콜백 내부에서 읽은 PID 1의 배정 CPU |

C7에서 S1, 클럭 88개, RPM 151~167, 초기화 및 동기화 반환을 확인했다. `S6_STOP_IN=2`는 목표 CPU다. `S6_WORK_OUT=2`만으로 CPU2에서 PID 1이 다시 실행됐다고 볼 수 없다. 새 C8 실기기 기록은 없었다. 기존 C8은 콜백 반환, 완료 처리, 대기 복귀, 실제 전환과 기록 손실을 각각 S8_CB_RET, S8_COMPLETE, S8_WAIT_OUT, S8_SWITCH, S8_GAP으로 구분한다. 대기보다 완료가 빠르면 S8_CREDIT이 정상이다.

| 공통 음수 반환 | 판정 |
|---|---|
| 07c·07d, -1 | drivers/soc/qcom/jtag.c의 ETM·DBG 초기화는 접근이 제한된 경우 -EPERM을 반환한다. 이 기록만으로 구체적인 분기 원인은 확정하지 않았다. |
| 21a, -19 | msm_led_trigger_add_driver는 카메라 플래시용이다. C8에는 qcom,camera-led-flash 노드가 없고 3.4에 한 개가 있다. 연결 기기가 없을 때 drivers/base/platform.c의 platform_driver_probe가 -ENODEV를 반환하는 경로와 맞는다. |
| 33e, -12 | mm/kmemleak.c의 기본 비활성 처리도 kmemleak_error를 설정하고 late_init에서 -ENOMEM을 반환한다. CONFIG_DEBUG_KMEMLEAK_DEFAULT_OFF=y. 시스템 메모리 부족을 입증하지 않는다. |

## 최종 이미지와 설정

C8 빌드 소스 `a16e7d375b49339e8d1737045d2549b9e8c1360c`, 검사 시작점 `cc188b7c265393f108bcc167edf907fa974522d5`, 삼성 3.4 `5cc10ab0f1b`, LG G2 CAFans `251c5495f83`. 아래는 실제 이미지에서 추출한 QCDT 네 항목의 결과다. 칩 ID별 집계는 같은 보드에서 일치한다.

| 검사 | r00 | r03 |
|---|---:|---:|
| 전체 노드 | 1,100 | 1,104 |
| 상위까지 활성이고 compatible이 있는 노드 | 460 | 461 |
| 커널 본체의 OF 일치 표 후보와 대응 | 421 | 422 |
| 모듈 표에서만 대응 | 2 | 2 |
| 커널 문자열만 대응 | 12 | 12 |
| 전체 이름과 일치하는 문자열 없음 | 25 | 25 |
| 검사한 공급자 참조 중 활성 대상 | 216 / 217 | 221 / 222 |

- ARM ELF의 196바이트 of_device_id 형식과 종료 항목을 이용한 1차 분류다. 실제 드라이버 연결이나 동작 완료 수를 뜻하지 않는다. 공급자 검사는 표준 clocks, resets, GPIO, pinctrl, 전원 등 스크립트에 나열한 속성으로 한정했다.
- r03에만 /soc/earjack이 있다. 두 보드 비교에서 개별 속성까지 같다는 의미는 없다.
- 내장 설정 1,174개, 모듈 설정 17개, 빌드된 ko 17개, RD1 내부 ko 0개다. qcrypto와 tspp는 모듈이다. ROM에서 실제 로드되는지는 미확인이다. ICE4와 SDIO 카드 감지는 내장이나 BCMDHD는 꺼져 있다.
- 25개를 모두 누락으로 셀 수 없다. 예를 들어 taiko_codec은 drivers/of/of_slimbus.c가 공급자 접두사를 제거한 이름을 만들고 drivers/mfd/wcd9xxx-core.c의 taiko-slim-pgd와 대응한다. ION 하위 힙은 msm_ion.c가 자식 노드를 순회한다. CPU, 예약 메모리, 별도 전송 계층 등의 개별 동작은 이 수치만으로 판정하지 않았다.

## 화면과 LED

1. drivers/video/msm/mdss/mdss_dsi.c의 mdss_dsi_ctrl_probe부터 실제 ARM 명령을 실행했다. MDP 준비 완료, 명시적 패널 지정 없음, 정상 GPIO 공급을 가정했다. 공급자, 최종 패널 초기화와 등록 결과는 모의했다. 3.4는 패널 노드에 구형 status=disable을 두고 phandle로 선택한다. C8은 기본 활성인 S6D6FA0을 사용한다. 양쪽 모두 0번에만 선호 패널이 연결된다.
2. 조합별 6개 조건에서 0번 성공, 1번 -19, 0번 참조 누락 -19, GPIO 지연 -517, 패널 초기화 실패 -5, 새 호출 정상 복귀를 확인했다. e470s_bootdiag.c는 같은 단계의 최초 성공과 음수 결과를 따로 남긴다. 기록에는 컨트롤러 번호가 없다. 정상 등록과 실제 전송·화면 출력은 별도다.
3. 유일하게 비활성 대상으로 향한 참조는 PM8941 d300의 flash-wa-supply다. C8에서 qcom,leds-qpnp 노드 19개 모두 하위 항목이 없다. 각 노드를 ARM qpnp_leds_probe에 전달하면 공급자 조회 전 -ECHILD로 반환한다. 3.4의 활성 d000, d300, d800을 같은 코드에 넣으면 자식 3·3·1개를 읽고 첫 할당 단계에 도달한다. 실제 장치 19개가 실패했다는 의미는 없다. 두 커널의 패널 밝기 제어는 DCS다. 플래시 전원이나 충전기 연결은 바꾸지 않았다.

## 제거 경로와 비교 시험

- **DSI 전원 공급자 참조**. 초기화 시 5개를 얻는다. 기존 mdss_dsi_ctrl_remove는 msm_dss_config_vreg에 설정 인자 1을 다시 넘겨 5개를 추가 획득하고 반납하지 않는다. 삼성과 LG 비교 소스에도 같은 인자가 있다. 독립 소스에서 제거 함수의 인자만 0으로 바꾸자 추가 획득 없이 기존 5개를 역순 반납했다. 네 조합에서 전압 선택 가능·불가 공급자 모형을 각각 시험했다. 전원 공급자와 물리 출력은 모의했고 실제 출력 전압을 추정하지 않았다. 해제 시 기존 전압 요청을 철회하는 동작도 있으므로, 화면이 켜진 상태의 제거 순서와 다른 사용자에 미치는 영향을 검증하기 전에는 통합을 보류한다.
- **SLIMbus NGD**. drivers/slimbus/slim-msm-ngd.c의 ngd_slim_remove를 미연결, 연결, 절전, RX 또는 TX 해제 대기 상태에서 실행했다. 4조합 × 5조건이다. 미연결은 잔여 자원이 없었다. 나머지는 스레드 종료, IRQ 반납, 컨트롤러 제거와 매핑 해제까지 진행한 뒤에도 모의 공급자에 BAM 등록 1건, 엔드포인트 2개, DMA 버퍼 4개가 남았다. 앞선 종료 실패의 재시도도 없었다. 스레드 종료 요청과 큐 반납을 구분했다.
- 삼성과 LG의 정상 제거에도 최종 SPS 정리 호출이 없다. slim-msm.c는 기존 핸들이 없으면 sps_register_bam_device로 직접 등록한다. 동일 주소 중복 등록은 -EEXIST다. 원격 관리와 로컬 등록은 별개다. ADSP 종료용 sps_exit(false)와 최종 해제는 다르다. sps_exit(true)는 해제 대기 큐를 건너뛴 뒤에도 BAM을 해제할 수 있어 바로 추가하지 않았다. 다음은 양쪽 큐 해제 확인 후 마지막 등록을 반납하는 순서와 실패 시 소유권 보존을 분리 검증하는 것이다.

## 재현과 무결성

기존 검사 28개를 실행했다. 클럭·RPM, S1, 부팅 로그, PID 1, SSR·QMI, NGD, UART8, 프레임버퍼, ICE4, SMD, 이미지 재분해와 ARM 진입 등을 포함한다. 그중 드라이버 로직 검사는 호스트 37건과 ARM 16건을 통과했다. 새 검사 5개 중 NGD 및 DSI 제거는 기존 결함을 확인하는 대조 시험이다.

Kbuild의 jactivelteskt_defconfig, ARM EABI GCC 4.8, KCFLAGS=-g0, KAFLAGS=-g0으로 비교용 vmlinux, 모듈 17개, DTB 2개를 빌드했다. 설정·모듈 목록·DTB가 C8과 일치했다. mdss_dsi.o의 disassembly에서 데이터 재배치 항목을 제외한 명령 차이는 제거 함수의 mov r3, #1 → #0 한 곳이다. 비교본은 휴대폰용으로 패키징하지 않았다.

| 대상 | SHA-256 |
|---|---|
| C8 boot.img | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| 3.4 원복본 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| C8 vmlinux | `eadf9b3730d080266cd7a4219011e4bc99a28fc3f274c18adc9d4e9947d7910c` |
| 독립 비교 vmlinux | `caacfcf96f6b51ce0fc5ca9b09bbe6db8cd14a0d19797ce0a88548de11f8fd82` |

아래 명령은 tools/testing/e470s에서 실행한다. C8_OUT과 COMPARE_OUT은 각각의 Kbuild 출력 폴더다. 비교 소스는 cc188b7c265 사본의 mdss_dsi_ctrl_remove 안에서만 ctrl_pdata->power_data[i].num_vreg 다음의 마지막 인자를 1에서 0으로 변경한다. CAP4~CAP7은 SHA 파일을 같은 폴더에 둔 원본 TAR 경로다.

```sh
python3 -B check_c8_inventory.py "$C8_OUT" "$C8" --output "$TABLE_DIR" --captures "$CAP4" "$CAP5" "$CAP6" "$CAP7"
python3 -B check_dsi_pair.py "$C8_OUT" "$C8" "$ROLLBACK"
python3 -B check_qpnp_led_children.py "$C8_OUT" "$C8" "$ROLLBACK"
python3 -B check_dsi_release.py "$C8_OUT" "$C8" --comparison "$COMPARE_OUT"
python3 -B check_ngd_release.py "$C8_OUT" "$BOOT10"
```
