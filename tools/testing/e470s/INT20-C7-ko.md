# SHV-E470S MagMa-NX 3.10 INT20-C7 · RPM 응답 경로

## 첫 부팅 판독

C4, C5, C6의 각 LogKit TAR와 동봉 SHA-256이 일치했다. C6 TAR은 76,288바이트이며 SHA-256은 `b2fe28657375c2c4c2fb885fad70d7b630a28db5c3f0e8f3f5b061d2145db6bc`다. status.tsv와 대조한 last_kmsg는 72,824바이트이고 pstore는 마운트되지 않았다. 다음 부트로더 3,413행부터는 제외했다. 분석한 65,125바이트의 SHA-256은 `763827809d124a1e2659a918565d2c6d08d25b4b01922b0bbe97c6209a215ea7`다.

| 첫 부팅 | 확인한 기록 |
|---|---|
| C6 0625db1f84e | 263행 I20C6_BUILD, 세션 00001d4d. S1 정리 후 -362=0, +363. 1~35번 클럭이 반환했다. |
| 3,370~3,396행 | 36번 OCMEMGX_MSMBUS_A_CLK → ocmemgx_a_clk. 활성 peer가 있고 부모 목표 0, RPM 요청 1이다. 리소스는 MEM 0x326b6c63의 2번이다. 요청값으로 실제 주파수를 판단할 수 없다. |
| 3,402~3,412행 | X3_QUEUE 158, X3_WRITTEN 40, X3_SEND_RET 158, X3_LOOKUP 158, X3_ACK_LOCK 158, X3_ACK_WAIT 158. 마지막 표식은 RT mutex 획득 후 wait_for_completion 호출 직전이다. |
| C4 7eba9fdefca와 C5 1d32e31338c | 빌드 표식과 세션 ID를 정규화하면 위까지 766개 행 번호·표식·값이 일치한다. 두 기록 모두 3,414~3,424행에서 DATA, TASK, RX, MATCH, WOKE, WAIT_RET 0이 이어지고 3,464행 36번 반환, 4,428행 C20_DONE, 4,441행 INIT_TRY에 도달했다. C5는 E5_OPEN_RET 0까지 확인했다. |

C6에서는 요청 151~157의 일치와 복귀 기록이 있다. 158의 응답 여부, 전원 상태, 패닉, C6의 /init 실행 여부를 마지막 행만으로 판정할 수 없다. C5의 /init 열기와 C6에서 추가한 PID 1 표식은 이 구간 뒤에 있다.

## 구현과 이력

* 삼성 E470S 3.4 부팅 기준 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78의 arch/arm/mach-msm/smd.c 1326·1340·1397행 및 rpm-smd.c 657·853·763·1176행에서 DATA가 data_ready를 깨우고 수신 스레드가 응답을 해석해 해당 요청을 완료한다. 이 파일들의 로컬 이력은 [M_2.8 가져오기](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/arch/arm/mach-msm/rpm-smd.c#L657)까지다.
* LG G2 CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f의 [SMD](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/soc/qcom/smd.c#L1436) 및 [RPM](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/soc/qcom/rpm-smd.c#L703)은 현재 분기의 바탕이다. 703행에서 tasklet을 예약하고 901~906행에서 읽기 락을 잡아 패킷을 읽는다. 809행에서 ID가 일치한 항목의 complete를 호출한다. 1224~1225행의 RT mutex는 대기자 쪽에 있다. RX는 읽기 락과 대기 목록 락을 사용한다.
* LG 이력의 [cdff4645fd8](https://github.com/CAFans/android_kernel_lge_msm8974/commit/cdff4645fd863386aec06394e3a09cdfa82a95ac)은 수신을 tasklet으로 바꿨다. 81dbe1ffdf3과 e55f6868eaa는 ACK와 송신 버퍼 대기 우선순위를 각각 다룬다. 18c0bdf9d16과 7353e83d2ad는 채널 재개방 시 이전 패킷 상태를 정리한다. 다섯 변경 모두 비교한 LG 기준에 포함된다. C6 기록에 채널 재개방 증거는 없다.
* Nexus 5 2063d180f1aab4f86d14f3ed53e7bdaead705e2a의 [SMD](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/soc/qcom/smd.c#L1334)는 drivers/soc/qcom에 있고 [RPM](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/arch/arm/mach-msm/rpm-smd.c#L671)은 arch/arm/mach-msm에 있다. 671·868·777·1191행에서 삼성처럼 별도 수신 스레드를 사용한다. 저장소의 [a71c9396a14a](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/a71c9396a14a42d49658abddaa0977aa5044bd31)는 noirq 중 다른 CPU의 응답 처리, 2f89903e40e8은 noirq 대기, bd5f442ceef9는 절전 진입 전 회수에 관한 변경이다.
* 세 SMD 구현 모두 열린 채널의 HEAD 또는 TAIL 변화로 DATA를 통지할 수 있고 IRQ 이외의 재탐색 경로가 있다. 메인라인 [smd-rpm.c](https://github.com/torvalds/linux/blob/master/drivers/soc/qcom/smd-rpm.c)는 수신 콜백과 completion의 구분만 참고했다. 이번과 같은 E470S 실기기 증상을 고쳤다는 사례는 확인하지 못했다.

## 변경과 판정

`5607cf0c4cd`에서 E470S의 동기식 단일 값 RPM 클럭 인계에 기존 송신 검사 범위를 확장했다. ARM C6의 대기 항목 할당 실패에서는 전송한 뒤 항목 없이 성공이 반환됐다. 전송 -5에서는 부호 없는 크기와의 비교 때문에 4294967291을 응답 번호로 해석하고 성공이 반환되며 대기 항목 하나가 남았다. C7은 할당 실패 시 해당 요청을 전송하지 않고, 음수 전송 실패 시 대기 항목을 정리한다. 기존 실패 ID 0 규약을 사용해 상위 호출에 -12가 반환되고 원래 오류는 X3_WRITE_ERR 등으로 구분된다. 실기기 C6에는 대기 등록과 40바이트 쓰기가 확인돼 두 오류 중 어느 것도 그 멈춤을 설명하지 않는다.

`3c40ae8f85f836172f8806bcd36cd4d53459216d`에서 I20C7_BUILD와 수신 경계를 추가했다. 기존 대상인 처음 48개 중 E470S RPM 인계 경로에서만 전송 직전 발급된 ID를 추적한다. MMSS AHB 전용 M2 경로는 유지한다. 보드·요청을 특정 번호로 고정하지 않는다. IRQ 또는 태스크릿에서 printk, 강제 대기, 시간 제한을 추가하지 않는다.

| 표식 | 읽는 방법 |
|---|---|
| R7_IRQ | 초기화된 RPM 에지 IRQ에 진입했다. 동일 ID의 패킷 도착을 보장하지 않는다. |
| R7_EVENT → X3_DATA | SMD DATA 콜백 진입과 tasklet_schedule 복귀. 이미 대기 중인 작업과 합쳐질 수 있다. |
| X3_TASK | tasklet이 읽기 락을 얻기 전이다. |
| R7_EMPTY 또는 R7_AGAIN | 첫 검사에서 사용 가능한 패킷이 없거나 읽기 준비가 되지 않아 -EAGAIN이 반환됐다. 이후 응답이 올 수 있다. |
| R7_PACKET, R7_OTHER | 패킷을 읽었고 OTHER가 있으면 관측 중 다른 번호도 수신했다. 둘 다 감시 중인 요청 번호를 표시한다. |
| X3_RX → X3_MATCH 또는 X3_ORPHAN | 감시 ID 일치 후 목록에서 찾아 complete 호출을 마쳤거나 대응 항목이 없었다. noirq 경로가 먼저 읽을 수도 있다. |
| R7_WAKE → X3_WOKE → X3_WAIT_RET | completion 복귀, RT mutex 해제, 호출자 결과 순이다. MATCH는 목록 락 해제 후 기록하므로 다른 CPU에서 WAKE가 먼저 보일 수 있다. NACK도 대기를 깨운다. |
| R7_LOG_LOST | X3·R7 기록 실패 후 다음 성공 시 누적 건수 보고를 시도한다. 마지막 실패, 리셋과 링 덮어쓰기 등은 검출할 수 없다. |

채널 단계별 표식은 같은 감시 ID에서 한 번씩만 기록한다. 여러 이벤트를 하나의 패킷 흐름으로 해석하지 않는다. 정상 응답은 실제 ID의 X3_MATCH, X3_WOKE, X3_WAIT_RET 0과 해당 C20_F로 확인한다. C20_DONE과 -363=0은 클럭 정리 완료, E5_OPEN_RET 0은 파일 열기 성공이다. PID 1 실행과 사용자 공간은 INIT_EXEC, U5_TID, U5_EARLY 및 마운트 기록으로 별도 판정한다.

## 검증과 재현

깨끗한 3c40ae8f85f에서 ARM GCC 4.8, jactivelteskt_defconfig, HOSTCC="gcc -fcommon", KCFLAGS=-g0, KAFLAGS=-g0로 zImage, 모듈 17개와 두 DTB를 새로 빌드했다. 단독 이미지에 모듈 파일을 따로 넣지 않았다. 기존 호스트 도구와 ARM return_address.c의 경고가 남는다. 전압, 열, 워치독, 주파수 설정, RPM 응답 대기, RD1 및 ROM에 변경이 없다.

| 파일 또는 영역 | SHA-256 |
|---|---|
| SHV-E470S-MagMa-NX-3.10-INT20-C7-RPM-RX-BOOT.img, 10,102,800바이트 | `bfc44d1e407f7ce50bfa0cd8a387877c460c044b16150a4446ef7f1db88b768c` |
| zImage | `10f1da789aff25c8c40932f8064553072e492b099ea54bbeb4adec4046885d2b` |
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| QCDT | `566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd` |
| MagMa RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| C6 기준 이미지 | `d31e24a140086e549340a8de23e63a3327e241e262004dcbf9dce846b47f955a` |
| 3.4 5cc10ab0 원복본 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |

두 칩 0x7e015201·0xb8015201과 r00·r03의 네 조합을 재분해했다. 헤더에서 커널 길이와 이미지 식별값을 제외한 필드, 명령행, RD1과 QCDT가 C6와 일치했다. zImage의 압축 해제 결과가 Image 및 vmlinux의 이진 변환과 같았다. 비공개 Library에서 회수한 파일도 바이트 대조와 ARM 진입, PID 1, RPM 회귀를 통과했다.

C6와 C7 각각 공통 ARM 코드 13조건 × 4조합으로 정상·다른 ID·조기 응답·빈 작업·부분 데이터·링 경합·재탐색·작업 합치기·NACK·할당 실패·음수 쓰기·짧은 쓰기·보드 외 대조를 실행했다. 두 항목으로 축소한 인계와 합성 peer를 사용했고, 36번 시작부터 완료까지의 정상 표식은 번호를 맞춰 C4·C5와 대조했다. 실패한 요청의 뒤에 별개 부모 해제 요청이 있는 경우 이전 ID가 새 요청을 깨우지 못하고 새 ID로만 복귀했다. C7의 일반 실패에서는 대기 항목이 남지 않았다. 수신이 없는 구간은 제한된 모의 명령 수만큼 대기가 유지되는 것을 확인했다. 무한 대기를 증명하지 않는다.

check_boot_ring.py에서 S1·RPM 교차 처리와 846개 슬롯 순서·TWRP 회수 모의를 확인했다. MMSS AHB, CXO_A2, CNOC, PID 1 및 초기 주소 공간, ADSP 재시작과 프레임버퍼 범위 회귀도 통과했다. IRQ 진입과 DATA 콜백은 개별 실행했다. 실제 채널 스캔, 전송, 인터럽트 시점, CPU 간 동시 실행과 기기 부팅은 미검증이다.

저장소 루트에서 기존 ARM 시험 환경으로 실행한다. 원본 캡처는 선택 사항이며 저장소에 포함하지 않는다.

```sh
T=tools/testing/e470s
python3 -B "$T/check_rpm_rx.py" "$C6_BUILD" "$C6_IMG" --c6
python3 -B "$T/check_rpm_rx.py" "$C7_BUILD" "$C7_IMG" --captures "$C4_TAR" "$C5_TAR" "$C6_TAR"
python3 -B "$T/check_integrated20c3.py" "$C7_BUILD" "$C7_IMG" "$ROLLBACK" "$BOOT10_KIT" "$C6_IMG" "$RD1" --c7 --enter
python3 -B "$T/check_pid1.py" "$C7_BUILD" "$C7_IMG" "$C6_IMG" "$ROLLBACK"
python3 -B "$T/check_exec_window.py" "$C7_BUILD" "$C7_IMG"
python3 -B "$T/read_int20c1.py" "$CAPTURE" --first --c7
```
