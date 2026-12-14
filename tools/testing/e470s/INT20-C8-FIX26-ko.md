# E470S · MagMa-NX 3.10.84 · 26차 카메라 CCI 복구

2026년 12월 14일 한국 시간 · `e470s/3.10-magma-jactive` · 시작 `bec5472eef74ff9381dfc41d48f56190731f16c8` · 수정 `8a941c487652a87e396a933ea873dba278754bd1`

## 재현한 동작

25차 ARM 커널에서 실제 `msm_camera_cci_i2c_read`와 `msm_camera_cci_i2c_write`로 시작했다. V4L2와 CCI 드라이버, 레지스터 상태 해석과 IRQ 처리 코드를 실행했다. 하드웨어와 인터럽트 시점, 운영체제의 대기·동기화 동작은 모의 처리했다.

| 조건 | 25차에서 확인한 결과 | 26차 ARM 결과 |
|---|---|---|
| 시간 만료 후 전송 완료와 HALT_ACK 동시 도착 | 복구 대기가 리셋 응답 전에 끝났다. 이후 늦은 RESET_ACK 하나로 새 응답이 없는 다음 요청도 0을 반환했다. | 복구 중 같은 마스터는 `-EAGAIN`. 늦은 ACK 뒤 새 응답이 없으면 `-ETIMEDOUT`. 정상 응답으로 재시도하면 성공 |
| HALT_ACK 뒤 RESET_ACK 지연 | 같은 마스터에 리셋 명령 두 번 | 리셋 한 번만 전송. 응답이 오거나 마지막 사용자가 닫을 때까지 해당 마스터의 재사용 보류 |
| 오류와 정상 완료가 한 상태값에 겹치고 HALT_ACK, RESET_ACK 순서로 도착 | 읽기는 성공으로 처리해 FIFO를 읽었다. 쓰기는 오류를 반환했지만 다음 요청에 완료 신호가 남았다. | 읽기와 쓰기 모두 `-EINVAL`. 오류 뒤 FIFO 접근 및 잔여 완료 0회 |

## 수정 범위

- 두 마스터에 각각 대기 중인 작업을 기록한다. 읽기 완료, 쓰기용 Q0 보고, 큐 비우기용 Q0·Q1 보고, 정지 및 리셋 완료를 구분한다. 같은 상태값에 오류가 있으면 오류를 먼저 처리한다. 새로운 명령을 시작하기 전에 이전 완료 신호를 지운다.
- RESET_ACK에는 마스터 번호가 없다. 두 마스터와 추가 INIT의 리셋을 한 번에 하나씩 처리한다. IRQ에서 읽은 응답은 이미 보낸 명령만 완료할 수 있다. 다른 마스터의 일반 전송은 독립적으로 진행한다.
- 마스터별 기존 뮤텍스를 유지하고 IRQ와 공유하는 상태 전환에 짧은 잠금을 둔다. 대기는 이 잠금을 푼 상태에서 한다. 마지막 종료에서는 IRQ 처리가 끝난 뒤 상태를 초기화한다.
- 삼성 3.4 `5cc10ab0`의 `drivers/media/platform/msm/camera/sensor/cci/msm_cci.c`와 Nexus 5 [2063d180](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c)는 인터럽트 가능한 100ms 대기를 사용한다. LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 `drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c`와 이 트리는 500ms 대기를 쓴다. 세 참고 구현에서 전송과 복구에 같은 완료 객체를 사용한다. 기존 500ms와 하드웨어 명령값은 유지했다. 같은 실기기 증상을 해결했다는 근거는 확인하지 못했다.

## 검증 범위

CONFIG_MSM_CCI=y인 ARM 구성에서 r00·r03 DTB 각각의 칩 선택자 `0x7e015201`·`0xb8015201`을 확인했다. 두 칩이 같은 보드 DTB를 공유하므로 전송 시험은 두 보드에서 마스터 0·1, 읽기와 쓰기 각각 실행했다. 각 칩의 전기적 특성이나 실제 동시 실행 속도는 모의하지 않았다.

- 중복·다른 종류의 IRQ, 다른 마스터의 완료, HALT 응답 누락 후 리셋, 두 복구의 순서를 반대로 바꾼 경우, 미완료 INIT과 복구가 겹친 경우, 마지막 종료와 재등록을 검사했다.
- 리셋 응답에 고유 번호가 없어 다음 명령 이후 도착하는 물리적으로 중복된 같은 종류의 응답까지 식별할 수는 없다. 실제 센서 결선, 촬영, 절전 및 SMP 타이밍은 실기기 검증이 필요하다.
- 새 부팅 기록을 확인하지 못했다. C7의 /init 열기 이후 사용자 공간 진입 여부와 검은 화면 원인은 미확인이다. 이번 변경은 CCI 전송 경로로 한정했다. 기존 RD1·전압·클럭 설정·열 보호·워치독은 보존했다. 이 패치 묶음에는 단말용 이미지가 없다.

첫 수정본에서는 만료가 결정된 직후 완료 IRQ가 도착하면 호출이 -110으로 끝나고 정지와 리셋 명령이 모두 생략됐다. 최종본에서는 이 경우 두 마스터 모두 정지와 리셋을 각각 한 번 요청했다. 같은 시점에 오류 복구가 이미 끝났으면 재요청하지 않았다. 실제 FIFO가 비워지는지는 모델로 확인하지 못한다.

ARM 커널, 모듈 17개와 두 DTB를 빌드했다. 25차와 .config 및 보드별 DTB 해시가 일치했다. 활성 노드는 443·444개였고 조사한 공급자 참조는 219·224개로 모두 활성 노드를 가리켰다. CCI 초기화·종료 및 등록 실패 16종, 센서와 플래시 대조 시험을 통과했다. 3.10의 삼성 센서와 플래시 공급자 연결은 계속 미완성이다. DSI·MMSS·XO·CNOC·RPM·exec·PID 1 회귀 7종도 통과했다. ARM return_address의 기존 unwind 관련 빌드 경고는 남아 있다.

## PID 1 후속 판독

호스트 판독과 시험 변경은 `c826a8e4bb5`에 분리했다.

C7 첫 부팅 4,589행의 SHA-256은 `cabdd2c83237b63450ee374c7a77aeb02085042f48f442c3bac664db9bc32249`이다. 원본 TAR 해시와 수집 길이, 다음 로더 경계, I20C7_BUILD와 마지막 네 표식을 검사했다. `S6_STOP_IN=2`는 선택한 CPU, `S6_WORK_OUT=2`는 이동 작업에서 확인한 태스크의 CPU 번호다. 콜백 함수의 실제 반환과 PID 1 실행 재개는 이 로그만으로 알 수 없다.

기존 C8 `a16e7d375b49339e8d1737045d2549b9e8c1360c`과 26차의 kernel/stop_machine.c, kernel/sched/core.c, drivers/soc/qcom/e470s_bootdiag.c, fs/exec.c를 대조했다. 해당 파일에 차이가 없었다. 기존 C8 시험에는 보드·칩 선택자 네 조합에서 완료 신호 8×4건과 초기 메모리 16×4건이 있다. 동일한 시험에 관측 시점을 추가해 공통 ARM 경로에서 한 번씩 비교했다. 실행한 명령은 아래와 같다. C8OUT은 보존한 C8 빌드 폴더다. C7TAR 옆에 원본 해시 파일이 필요하다.

```sh
python3 -B tools/testing/e470s/check_stop_resume.py "$C8OUT" "$C8" --capture "$C7TAR"
python3 -B tools/testing/e470s/read_int20c1.py --first --c7 --pid1 "$C7TAR"
```

| 모의 조건 | 관측한 표식과 한계 |
|---|---|
| 대기열에 들어가기 전 알림 | S8_CB_RET=0, S8_SIG_IN, S8_COMPLETE 뒤 S8_CREDIT=0. 대기자가 없어 완료 횟수가 먼저 증가한다. C8 전용 줄을 제외한 이 구간의 기존 네 표식은 C7과 일치했다. |
| 대기열에 들어간 뒤 알림 | S8_WAKE=1. 이 모델은 대기 중인 태스크의 CPU를 깨울 때 바꿔 S6_WORK_OUT=0이었다. C7 실기기의 실행 순서를 이 차이로 단정할 수 없다. |
| 신호 전달 후 PID 1 실행 보류 | 알림을 보낸 쪽에서 S8_SIG_OUT까지 확인했다. 이후 정상 실행 기록을 같은 길이로 자르면 바이트가 같다. 두 시나리오별 10개 지점에서 온전한 줄과 다음 줄이 일부만 남은 경우, 총 40개 경계를 검사했다. |
| PID 1 재개 | S8_SWITCH는 태스크 전환만 확인해 준다. 대기 함수 반환은 S8_WAIT_OUT, 초기 메모리 준비 진입은 S6_MM_IN으로 확인한다. 작업 스레드의 SIG_OUT이 더 늦게 기록될 수도 있다. |
| 기록 경합 | 한 번 빠진 경우 S8_GAP=1과 S6_LOG_LOST=1은 같은 누적 유실이다. 뒤쪽 14개 기록을 모두 놓친 모의 경로는 초기 메모리 준비가 끝나도 유실 보고가 없었고, 정상 기록이 잘린 경우와 동일하게 S6_WORK_OUT에서 끝났다. |

기존 판독기에 선택 옵션 `--pid1`을 추가했다. 빌드와 첫 세션만 선택하며 대기 반환·메모리 준비·누락 여부를 분리해 표시한다. 같은 기록 경로에 표식을 더 써도 끝부분 전체가 사라지는 경우는 구분할 수 없어 기기 코드와 배포본은 유지했다. 모의 시험에서는 이동 대상·스케줄링·깨움 수락과 잠금을 제어했다. 남은 실기기 확인은 같은 부팅에서 PID 1의 대기 반환 또는 이후 메모리 준비가 관측되는지다.

## 카메라와 기존 기능 재검증

ARM GCC 4.8, Python 3, Unicorn을 사용했다. PREV는 25차, OUT은 26차, SAM은 3.4 출력이다. RB는 3.4 원복본이다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_cci_recovery.py" "$PREV" --baseline
python3 -B "$T/check_cci_recovery.py" "$OUT"
python3 -B "$T/check_cci_users.py" "$OUT" "$RB"
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$PREV" "$OUT" --output "$OUT/audit"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

## 작업 공간

단말용 배포 이미지와 검증용 ARM 출력을 구분해 보존했다. 26차 임시 메모리 빌드 폴더는 최종 산출물 25개의 해시와 별도 비교 오브젝트·모듈 심벌 파일을 대조한 뒤 정리했다. 과거 12개 출력 폴더는 중간 링크 파일과 재생성 가능한 명령 기록만 회차별로 압축했다. 기존 검증 도구가 참조하는 명령 기록, 최종 커널, 모듈, DTB, 설정 및 원본 로그는 유지했다.

## 빌드와 보존 파일의 SHA-256

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `12f1e7c306370a26c400edf4397a6d10dac51533e10318f46dd6f499bdacdfb5` |
| zImage | `6637727ba07937facb8ae590c0d30160f179a0bc8312f80b8b5d4a2e955f6016` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| msm_cci.o | `6ce615c0eeac3d5d25fd9857f3dc2c34fc98b2e10c99f2e4f15214e8746e7d00` |
| SHV-E470S-MagMa-NX-3.10-INT20-C8-PID1-RESUME-BOOT.img | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| BOOT10 | `e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18` |
| SHV-E470S-MagMa-NX-3.4-ROLLBACK-5cc10ab0-BOOT.img | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| 공통 RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
