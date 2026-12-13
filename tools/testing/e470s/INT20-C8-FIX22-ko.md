# SHV-E470S MagMa-NX 3.10.84 · 22차 소스 수정

기준은 통합 브랜치 `e470s/3.10-magma-jactive`의 21차 점검 `8273bcc05282db9419f4102960b9e975f27eb6f5`이다. 대상은 jactivelteskt r00과 r03, 칩 ID `0x7e015201`과 `0xb8015201`이다. C8 실기기 로그가 추가되기 전의 수정이다. 배포한 C8과 3.4 복귀용 파일은 그대로 뒀다.

## 원인과 조치

| 경로 | 수정 전 확인 | 이번 변경과 한계 |
|---|---|---|
| DSI 제거 | 등록에서 받은 전원 참조 5개에 제거 시 5개를 추가했다. | 정상적으로 꺼진 상태에서는 5개를 역순 반납한다. 패널 활성, ULPS 유지, 코어 전원, 클럭 전환, 버스·링크 참조 중 하나라도 남으면 경고하고 기존 요청을 유지한다. 활성 중 강제 분리와 재연결의 완전한 자원 회수는 보장하지 않는다. |
| SLIMbus NGD 제거 | 오디오 컨트롤러 제거 후에도 연결 상태에 따라 BAM 등록과 메시지 큐 2개, DMA 버퍼 4개가 남았다. 드라이버 코어는 제거 함수의 실패만으로 장치 분리를 취소하지 않는다. | 내장 E470S 경로에서만 작업과 인터럽트, 버스 등록을 정리한 뒤 큐, 데이터 포트, BAM 순으로 반납한다. 실패 시 남은 소유자와 매핑을 보존한다. 같은 장치의 다음 등록에서 정리가 끝나야 새 할당으로 넘어간다. 재등록이 없거나 계속 실패하면 자원이 남는다. |
| QPNP RGB | 삼성 3.4의 배선을 적용한 뒤 기존 C8 ARM 드라이버에 녹색 공급자 지연을 주면 빨강이 점유된 채 -517이 반환됐다. 재시도는 -16이 됐다. 두 번째 LED의 sysfs 등록 실패 때는 LED 클래스 하나도 남았다. | 등록된 클래스와 작업을 먼저 정리하고 확보한 PWM만 반납한다. 패턴 변경 중에는 PWM을 계속 소유한다. LED 설정에 실패해도 원래 오류 코드를 전달한다. |
| LED 장치 트리 | C8의 19개 QPNP LED 부모에는 하위 설정이 없었다. | 부팅 확인 3.4 `5cc10ab0` 최종 트리와 대조해 RGB 3개와 WLED 1개를 복원했다. LPG 채널 6·5·4는 3.10에서 PM8941 PWM 7·6·5의 0번 출력을 쓴다. 기본 상태는 모두 꺼짐이다. 나머지 빈 부모 17개는 비활성화했다. 패널 밝기는 기존 DCS 경로를 유지한다. |

23차 정정. E470S 3.4의 카메라는 MAX77803 LED 제어와 후면 센서 GPIO를 쓴다. 앞서 근거로 든 별도 외부 충전기 분기는 E470S 빌드에서 선택되지 않았다. [23차의 실제 연결 대조](INT20-C8-FIX23-ko.md)를 따른다. 22차의 d300과 트리거 보류는 유지한다. BCMDHD는 빌드 설정에서 계속 꺼져 있다.

## 확인 범위

- ARM 링크 결과의 함수와 실제 DTB를 사용했다. PWM·SPMI·전원·IRQ·장치 코어·원격 프로세서 등 외부 동작은 시험별로 모의했다. 칩 ID 두 개는 보드별로 같은 DTB와 공통 ARM 코드를 사용한다.
- DSI는 고정·가변 전원 각각에서 유휴 및 보호 조건 여섯 개를 확인했다. 0번 패널 등록과 1번 -19가 함께 있는 경우를 유지했다. 해당 기록만으로 주 패널 실패를 판정할 수 없다.
- NGD는 미사용, 정상 연결, 절전, RX 또는 TX 정리 대기, 수신·송신 분리 거절, 엔드포인트 반납 실패, BAM 반납 실패, 데이터 포트 두 상태, 포트 분리 재시도, ADSP 종료 후 제거를 포함한 조합당 12건을 확인했다. 재등록 시험은 기존 소유자 정리가 끝나고 새 장치의 자원을 조회하는 시점까지 실행했다.
- LED 외 노드는 숫자가 다시 매겨진 phandle의 연결 대상과 인자를 대조했다. 공급자·클럭·전원·인터럽트 연결의 의도하지 않은 변경을 검사했다.
- PID 1 배정 뒤 실제 재개 및 첫 화면 전송은 현장 기록에서 확인되지 않았다. 드라이버 제거 오류와 검은 화면의 인과관계도 확인되지 않았다. 다음 판정 기준은 기존 C8 첫 세션의 S8_COMPLETE 또는 S8_CREDIT, S8_SWITCH, S8_WAIT_OUT, S8_GAP과 이후 메모리 준비 단계다. 진단 빌드 표식은 그대로이므로 이 소스의 후속 기기용 패키지에는 고유 식별자가 필요하다.

## 빌드와 시험

마지막 동작 변경은 `c8c3b6dfce0`이다. DSI `f8e03e91e53`, NGD `61fb9c96a82`, RGB 소유권 `16feb84deb3`, 배선과 비교 시험 `c8c3b6dfce0` 순서다. ARM EABI GCC 4.8로 zImage, 모듈 17개, 두 DTB를 빌드했다. 커널 내장 설정을 꺼내 C8 설정과 바이트 단위로 확인했다. 기존 Kconfig 호스트 도구의 cv_stack 경고와 ARM return_address의 unwind 안내가 남아 있다.

RGB 세 채널 각각에서 공급자 지연, LUT 설정 실패, 클래스 등록 실패, sysfs 그룹 등록 실패를 시험했다. 4조합에서 총 48건 모두 원래 오류 코드와 정리 후 정상 재등록을 확인했다. 별도로 패턴 변경 성공과 실패, 정상 분리 후 재등록도 통과했다. 실제 밝기와 전류, 동시 sysfs 쓰기는 검증하지 않았다.

총 29개 검사 스크립트가 통과했다. 아래 목록은 `check_`와 `.py`를 생략했다. 이름에 포함된 ARM은 격리된 코드 실행을 뜻한다. 단일 모의 실행이 실제 보드 4대의 검증을 대신하지 않는다.

- `ngd_cleanup`, `ngd_restart`, `ngd_sps`, `ngd_stop`, `ngd_watch`
- `ssr_probe`, `qmi_connect`, `sysmon_lifetime`, `sysmon_qmi`, `slim_qmi_rx`
- `clock_handoff`, `clock_late`, `mmss_wire`, `mmss_chain`, `uart8_probe`
- `framebuffer`, `dsi_release`, `ngd_release`, `ice4`, `driver_logic`
- `smd_arm`, `dsi_pair`, `mmss_ahb`, `xo_handoff`, `cnoc_handoff`
- `rpm_rx`, `exec_window`, `stop_resume`, `jactive_leds`

드라이버 로직 검사의 세부 결과는 호스트 37건, ARM 16건이다. 연결한 커널에서 MMSS 14개, XO 11개, CNOC 13개, RPM 수신 13개, exec 메모리 준비 16개, PID 1 완료 처리 8개 조건을 조합별로 실행했다. `check_source22.py`는 램디스크·주소·명령줄 없이 메모리 안에서만 QCDT 검사 입력을 만든다. 새 기기용 부트 이미지는 포함하지 않는다.

### 소스 재현

패치 묶음은 위 기준 커밋이 있는 저장소에서 번호 순으로 적용한다. 복원은 수정 전 기준을 별도 작업 트리에서 선택하거나 이 패치만 역순으로 되돌린다. `COMMITS.txt`는 원본 로컬 커밋을 기록하며 별도 저장소에서 적용한 커밋 ID는 달라질 수 있다.

아래 명령은 저장소 루트에서 실행한다. ARM GCC 4.8과 Python 3 및 Unicorn을 사용했다. 환경 변수 OUT은 새 출력 디렉터리, BASE는 원래 C8 Kbuild 출력, C8과 BOOT10 및 ROLLBACK은 각각 기존 이미지 파일 경로다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_dsi_release.py" "$BASE" "$C8" --comparison "$OUT"
python3 -B "$T/check_ngd_release.py" "$OUT" "$BOOT10" --before "$BASE"
python3 -B "$T/check_jactive_leds.py" "$OUT" "$C8" "$ROLLBACK" --before "$BASE"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$ROLLBACK"
```

### SHA-256

빌드 시각과 호스트명 등이 포함된 산출물의 해시는 이번 작업방에서 생성한 파일을 기준으로 한다.

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `2980f6e80b012d311c0d58a7518590ab0e8be54558dfbf2ca48503bc5a19c7fa` |
| zImage | `383a90063ae1ca1721448e74032f5fd528ad9566c6c352f603ea5ae4a067581c` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| SHV-E470S-MagMa-NX-3.10-INT20-C8-PID1-RESUME-BOOT.img | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| SHV-E470S-MagMa-PCE-3.10.84-9370bbb0-rd1-ramdisk.cpio.gz | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| SHV-E470S-MagMa-NX-3.4-ROLLBACK-5cc10ab0-BOOT.img | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
