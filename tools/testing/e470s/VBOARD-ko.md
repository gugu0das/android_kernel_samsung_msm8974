# E470S 가상 보드 1차 검증

같은 MagMa R5 시험을 두 환경에서 나누어 실행한다. ARM 시험은 배포 커널의
특정 구간을 실행한다. QEMU 부팅은 별도 커널에서 INT50의 Android 초기화를
검사한다. 두 결과 사이에 실제 MSM8974의 연속 부팅을 입증하는 연결은 없다.

## 실행

`vboard_int50.json`에 입력 SHA-256과 출처를 고정했다. Linux, Python 3.12,
Unicorn 2.1.4로 검사했다. 아래 변수는 비공개 로컬 파일을 가리킨다.
`INT49`와 `INT50`은 각각 배포한 단독 Boot 이미지다. 입력과 출력은
Git 작업 트리 밖에 둔다. 루트 권한이나 기기 연결은 필요 없다.

```sh
f=tools/testing/e470s/check_vboard.py
python3 -B "$f" "$INT49" "$INT50"
python3 -B "$f" "$INT49" "$INT50" --arm
python3 -B "$f" "$INT49" "$INT50" --full --lab "$LAB" --rom "$ROM" --out "$OUT"
```

- 매시간 새 실기기 첫 부팅 기록을 먼저 확인한 뒤 기본 명령으로 기준을 대조한다.
  같은 작업이 돌고 있으면 중복 실행하지 않는다. 이전 결과와 같으면 다시 게시하지 않는다.
- 절전·IPI·DT 영향은 `--arm`으로 확장한다. 램디스크·초기화·마운트 영향은
  `--full`로 ARM과 두 VM 부팅을 함께 검사한다. 이 명령은 **배포본에 고정**되어
  있다. 다른 소스의 변경이 검증됐다고 판단하려면 그 빌드의 출처를 검토하고
  별도 입력과 기대값을 준비해야 한다. 해시 검사를 끄지 않는다.
- 기본 종료값 0은 알려진 결함까지 포함해 기준선이 재현됐다는 뜻이다.
  `KNOWN FAILURE`는 제품 합격으로 세지 않는다. `--strict`는 이 결함 재현 후
  종료값 2를 준다. 인자 오류도 2이므로 마지막 완료 문구와 함께 읽는다.
  그 밖의 불일치, 자료 부재, 시간 초과로 필수 관측이 없는 경우는 미통과다.
- VM은 기존 `E470S-MagMa-VM-proof.zip`을 푼 디렉터리 `LAB`, 원본
  `MagMa_PCE_XDA_FB.zip` 파일 `ROM`, 아직 없는 결과 경로 `OUT`을 쓴다.
  QEMU ARM system 10.0.13 및 e2fsprogs 1.47.2의 mke2fs와 debugfs가 필요하다.
  2 GiB 가상 SD의 원본과 각 사본은 메모리 파일로만 다룬다. 네트워크와
  호스트 장치를 연결하지 않는다. 가상 직렬 로그와 결과 JSON은 로컬에만 남긴다.

## 코어별 절전 거절 수정본 검사

위의 INT49·50 배포본 검사는 계속 실행한다. 수정본은 별도의 압축 전 ARM
커널과 같은 빌드의 심벌표를 사용한다. ARM GCC 4.8과 호스트 GCC로 아래처럼
준비한다. `SRC`는 해당 커밋을 푼 소스 디렉터리이고 `O`는 별도 빌드
디렉터리다. 스크립트는 수정본 검사가 추가된 통합 트리에서 실행한다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make -C "$SRC" O="$O" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -C "$SRC" O="$O" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    vmlinux modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
arm-eabi-objcopy -O binary -R .comment -S "$O/vmlinux" "$O/arm.raw"
python3 -B tools/testing/e470s/check_cpu_pm_veto.py "$O/arm.raw" "$O/System.map" --profile fixed
```

검사는 내장 설정의 SHA-256을 INT50과 대조하고 커널에서 직접 읽은
kallsyms와 심벌표의 주요 함수 주소를 비교한다. 출력한 커널 해시와 소스
출처도 빌드 기록으로 대조한다. 이 입력으로는 패키지 일치 여부를 판단하지 않는다.

| 기대값 | 별도로 준비하는 소스 | 통지 취소 대상 | 거절 후 절전 호출 |
|---|---|---|---|
| `before` | `19c9b971404` | 불일치 재현 | 진입 |
| `count` | `2658e96a264` | 정확 | 진입 |
| `driver-only` | `9f7c45ccc73`의 별도 사본에서 `kernel/cpu_pm.c`만 `19c9b971404`로 대체 | 불일치 재현 | 중단 |
| `fixed` | `9f7c45ccc73` | 정확 | 중단 |

처음 세 대조군에서 종료값 0은 남은 오류를 재현했다는 뜻이다. 초기화되지
않은 값은 빌드마다 달라질 수 있다. 기본값인 `fixed`만 수정 합격을 판정한다.
거절 앞에서 성공한 수신자에게만 등록 순서대로 취소를 한 번씩 보내야 한다.
거절 시 클러스터 준비, 하위 절전, 정상 종료 통지, 절전 시간 계상이 모두
없고 다음 정상 시도가 성공해야 한다. 타이머를 명시적으로 요청하거나 쓰지
않는 두 추가 조건은 합성 입력이다. 시스템 suspend 대조군은 클러스터와
전원 함수를 모의 처리해 호출 순서만 확인한다.

### 거절 시 방송 타이머와 로컬 타이머 인계

수정본의 고정 입력은 `9f7c45ccc73`에서 빌드한 압축 전 ARM 커널과 같은
빌드의 심벌표다. `fd934436a53`까지 제품 소스 차이가 없다. 이전 절의
일반 빌드와 달리 이 검사는 아래 두 파일의 SHA-256과 INT50 설정 해시가
모두 일치해야 실행된다. 다른 커널 및 다른 심벌표를 각각 거부하는지 확인했다.

```sh
python3 -B tools/testing/e470s/check_veto_timer.py "$O/arm.raw" "$O/System.map"
```

- `arm.raw` SHA-256 `f30b245c62715552b958a0e50b68ce5ebf7d9ea8696a56a4a38760d0a6cd477e`
- `System.map` SHA-256 `3066f586ca654a2931d1c4ca263a193f85480cc5e1b034c68bb211ddc635faec`

CPU2가 로컬 타이머를 정지한 뒤 거절하는 수신자에서 가상 시각을 진행한다.
대기 중인 경우 CPU0에서 먼저 `tick_handle_oneshot_broadcast`를 실행한다.
만료됐지만 아직 전달하지 않은 경우에는 CPU2의 방송 이탈이 끝난 뒤 CPU0을
실행한다. 대기 비트와 강제 전달 비트는 ARM 코드가 설정하고 해제한다.
미래 기한은 같은 시각에 남은 방송 이벤트와 로컬 이벤트의 처리 순서를
교대로 바꾼다. 각 조건에서 CPU1의 별도 기한과 위임 상태도 대조한다.

SGIR 쓰기, GIC 처리 함수, `handle_IPI`, `tick_receive_broadcast`는
연결된 ARM 코드를 사용한다. 시각, 타이머 하드웨어, 인터럽트 전달 시점,
IRQ 진입·이탈의 부수 동작과 최종 콜백은 모의 처리한다. 콜백은 호출을
세고 후속 기한을 요청하지 않는다. 마지막 두 음성 대조는 모의 전달을
누락하거나 중복시켰을 때 정확히 호출 횟수 검사에서 실패해야 통과한다.

### CPU2 방송 타이머와 재스케줄 IPI

앞 절과 같은 수정본의 ARM 커널·심벌표·내장 설정 해시를 먼저 검사한다.

```sh
python3 -B tools/testing/e470s/check_timer_resched.py "$O/arm.raw" "$O/System.map"
```

CPU2의 절전 준비가 거절되는 순간을 기준으로 CPU0의 방송 요청이 이미
발생한 경우(`pending`)와 이탈 시각이 기한과 같아서 이탈 후 방송하는
경우(`equal`)를 나눈다. 각각 송신 순서와 수신 순서를 독립적으로 바꾼다.
타이머만 보낸 경우와 기한 없이 재스케줄만 보낸 경우도 대조한다.

- `resched_task`가 CPU2의 유휴 스레드에 세운 `NEED_RESCHED`와
  `smp_cross_call_common`의 종류별 대기 비트를 별도로 읽는다.
  타이머 번호는 1, 재스케줄 번호는 2다. 두 비트를 함께 세우면 값은 6이다.
- 각 쌍의 첫 거절에서는 한 번의 GIC 처리 루프에 두 요청을 전달하고
  다음 거절에서는 두 번으로 나눠 전달한다. 기존 GIC 코드의 읽기마다
  가상 장치가 다음 번호 또는 1023을 제공한다. 각 처리 중과 다음 읽기에서
  대기 상태, 종료 응답, 콜백 순서, CPU1 위임과 CPU3 별도 대기 비트를 검사한다.
- 시각, CPU 실행 순서, IRQ 전달, 실행 큐 잠금 소유, CPU3 대기와
  타이머 콜백은 합성 조건이다. IRQ 진입과 이탈의 부수 효과는 대체한다.
  `scheduler_ipi`는 깨울 목록과 추가 작업 요청이 없는 경로를 실행한다.
  두 처리 완료 후 플래그 보존을 확인하고 다음 시험을 위해 유휴 스레드의
  재스케줄 요청을 모의 소비한다. 실제 문맥 전환은 검증 범위 밖이다.

### CPU2 절전 거절 뒤 IRQ 복귀와 스케줄러 진입

위의 수정본 `9f7c45ccc73`과 같은 입력 세 가지의 해시를 검사한다.

```sh
python3 -B tools/testing/e470s/check_irq_schedule.py "$O/arm.raw" "$O/System.map"
```

각 조건은 새 ARM 상태에서 시작한다. CPU2는 선점 카운트 1로
`cpu_startup_entry`에서 출발한다. CPU0이 보내는 요청과 CPU2의 거절 후
정리는 앞 절의 코드를 공유한다. 전달 시점은 `lpm_cpuidle_enter` 공통
종료 경로에서 `cpsie i`를 실행한 직후다. 한 번의 예외에 두 IPI를
전달하는 경우와 두 번에 나누는 경우를 각각 실행한다.

- 벡터가 넘기는 r0, 복귀 PC, CPSR을 합성한다. 이어서 `__irq_svc`부터
  `gic_handle_irq`, `handle_IPI`, 예외 복귀까지 연결된 ARM 명령을 실행한다.
  복귀 시 r0–r12, SP, LR, CPSR과 복귀 주소를 원래 값과 대조한다.
- 호스트에서 재스케줄 플래그를 지우지 않는다. CPU가 세운
  `NEED_RESCHED`의 쓰기와 각 경계의 값을 검사한다. 카운트가 1이면
  `svc_preempt`를 건너뛰고, 요청이 있을 때 유휴 루프가
  `tick_nohz_idle_exit`와 `schedule_preempt_disabled`를 실행한다.
  `schedule` 입구에서 카운트 0과 여전히 남은 요청을 확인한다.
  요청이 없으면 다음 `cpuidle_idle_call` 입구에서 멈춘다.
- 별도 SVC 대조는 카운트 0에서 시작한다. 재스케줄 요청이 있으면
  `preempt_schedule_irq`를 거쳐 `__schedule` 입구에서 `PREEMPT_ACTIVE`를
  확인한다. 타이머만 받으면 중단된 위치로 복귀해야 한다.
- CPU별 스택, 실행 큐 잠금 소유, 시각, 거절 수신자, IRQ 전달과 장치 응답은
  합성 조건이다. 유휴 진입 시 tick 상태는 `inidle=1`, `idle_active=0`,
  `tick_stopped=0`으로 둔다. RCU와 아키텍처 유휴 훅, IRQ 부수 처리,
  타이머 콜백은 대체한다. 두 코어는 순차 실행하며 물리적 기상이나
  실제 태스크 선택을 모의 결과에서 추론하지 않는다.

두 SVC 대조가 통과하고 마지막 줄에
`PASS idle IRQ returns 156 schedule entries 102 idle again 6`이 나와야 한다.

### CPU2 CFS 선택과 커널 스택 복원

같은 `9f7c45ccc73` 수정본의 ARM 커널, 심벌표, 내장 설정 해시를 검사한다.

```sh
python3 -B tools/testing/e470s/check_irq_pick.py "$O/arm.raw" "$O/System.map"
```

앞 절의 IRQ 복귀 시험에서 방송 타이머가 이미 대기한 경우를 사용한다.
한 예외에 타이머→재스케줄 순으로 전달하거나 두 예외에 반대로 전달한다.
두 절전 모드와 세 거절 위치를 조합한다. 선택 후보가 둘이면 삽입 순서도
뒤집는다. 각 조건은 별도 상태에서 실행한다.

- CPU2의 초기 실행 태스크는 idle이다. 루트 CFS 그룹, CPU 허용 범위,
  태스크 상태, 큐 계수, 시각과 가상 실행시간을 합성한다. 경쟁 태스크도
  `SCHED_NORMAL`, nice 0이다. 후보가 둘이면 각 `vruntime`에 1 ms와
  40 ms를 번갈아 준다. 트리 삽입은 ARM `__enqueue_entity`가 수행한다.
  송신 측의 락 소유와 IRQ 전달은 합성하며, 선택 시에는 커널의 실행 큐
  잠금과 해제 코드를 실행한다. 스케줄러가 선택할 포인터를 주입하지 않는다.
- `schedule`에서 인라인 `pick_next_task`의 CFS 경로를 따라간다.
  `pick_next_task_fair`의 반환, 기존 태스크의 요청 비트 해제, `rq->curr`
  쓰기, `E44_PICK` 호출의 순서를 검사한다. 첫 표식은 아직 idle 스택에 있다.
- 후보별로 별도 ARM 환경에서 CPU0의 `schedule`을 실행한다. 후보가 다른
  태스크에 실행권을 넘길 때 `__switch_to`가 저장한 8 KiB 스택과
  `thread_info`를 CPU2 시험의 입력으로 사용한다. CPU 간 실제 이동,
  원래 대기 호출자와 시간 관계는 재현하지 않는다. CPU2는 같은 커널의
  `__switch_to`로 r4–r11, SP와 PC를 복원한다. 저장값과 대조한 뒤
  `finish_task_switch`와 실행 큐 잠금 해제를 거쳐 합성 호출자의
  `schedule` 반환 주소에서 멈춘다.
- 기록 창과 링은 메모리에 준비한다. 표식 쓰기는 커널의
  `e470s_slot_stamp`를 실행한다. 전환 직전과 반환 후 각각 8바이트 셀과
  CRC를 확인한다. 창을 열어 둔 경우 PID 1만 `S2`와 `R2`를 남긴다.
  선택 직후 다른 CPU에서 `e470s_slot_end`를 호출하는 대조는 기록 종료
  조건을 주입한 것이다. 실제 링 덮어쓰기나 전원 리셋은 시험하지 않는다.

여섯 행이 각각 12, 12, 24, 24, 12, 12건 통과해야 한다. RCU 부수 작업과
시계, 이전 절의 하드웨어 대체 범위는 유지한다. 실제 기기의 PID 1 대기
복귀나 ELF 적재, Android 사용자 공간 실행은 이 시험의 판정 범위 밖이다.

### PID 1의 stopper 완료 대기와 복귀

같은 수정본 `9f7c45ccc73`의 압축 전 ARM 커널, 심벌표, 내장 설정 해시를
검사한다. 시험별로 새 ARM 상태를 만들며 한 시험 안에서는 하나의 메모리를
유지한다.

```sh
python3 -B tools/testing/e470s/check_stopper_wait.py "$O/arm.raw" "$O/System.map"
```

- CPU0에서 `sched_exec`을 직접 호출한다. 커널의 `stop_one_cpu`가 스택에
  만든 완료 객체의 주소를 작업 큐 등록 때 읽어 두고 `cpu_stop_signal_done`,
  `complete`, `wait_for_completion`에서 같은 주소인지 확인한다. 객체 수명
  안에서만 `done` 쓰기 명령과 값을 대조한다.
- `credit`은 작업 등록 중 선점 요청을 모의 입력으로 준다. 선점 경로로
  PID 1이 전환되고 작업자가 먼저 통지한다. `queued`는 PID 1이 먼저
  배타적 대기 노드를 등록하고 `schedule_timeout(MAX_SCHEDULE_TIMEOUT)`을
  호출한다. 이때 사용한 커널 경로에는 만료 시각이 없다.
- `other`는 별도 초기화한 객체에만 `complete`를 호출하고 `no-signal`은
  작업자 실행을 보류한다. 두 조건 모두 원래 객체의 `completion_done`을
  세 번 호출한다. 매번 미완료, 같은 대기 노드, PID 1의 비실행 상태,
  대기 반환 없음이 확인돼야 한다. 세 번은 시험의 관찰 범위다.
  이후 원래 작업을 처리해 같은 대기에서 정상 복귀하는지 확인한다.
- CPU0의 `__switch_to`가 실제 호출자 스택을 저장하고 CPU2에서 앞 절의
  IRQ 복귀와 CFS 선택, `__switch_to` 복원을 실행한다. 대기 노드를
  등록했다면 한 번 제거한 뒤 완료를 한 번 소비해야 한다. 메모리 링의
  `S8_WAIT_OUT=2`, `S6_STOP_RET=0`, 세 셀 `S2`·`R2`·`W2`의 CRC와
  `sched_exec` 호출자의 시험 반환 주소까지 검사한다.
- CPU0의 교체 대상 스택 진입, 작업자 실행 시점, 실행 큐 구성과 전송 측
  잠금 소유, 시계, RCU, IRQ 전달, `select_task_rq_fair`, `wake_up_process`,
  `__migrate_task`, 기록 허용 상태와 `try_to_wake_up` 결과는 모의 조건이다.
  완료 객체 잠금과 대기열 순회, 통지와 소비는 ARM 코드를 실행한다.
  CPU 간 실제 이동과 기기 부팅, 메모리 링의 재부팅 후 보존은 검증하지 않는다.

두 절전 모드, 세 거절 위치, 두 IPI 전달 방식으로 조건별 12건이 통과해야 한다.
`left`는 `__wake_up_common`의 남은 배타적 깨움 횟수다. 통지 시점의
`done`은 두 경로 모두 1이고 `S8_CREDIT`과 `S8_WAKE`의 인자는 각각
`!left`로 계산한 0과 1이다.

### PID 1의 깨움 대상 선택과 실행 큐 등록

위의 수정본 `9f7c45ccc73`과 동일한 ARM 커널·심벌표·내장 설정 해시를
요구한다. 배포본 기본 검사와 별도로 실행한다.

```sh
python3 -B tools/testing/e470s/check_stopper_wake.py "$O/arm.raw" "$O/System.map"
```

- 이전 시험의 `other`에서 시작한다. CPU2가 절전 거절 통지를 받는 동안
  CPU0에서 `sched_exec`을 호출한다. PID 1이 만든 완료 객체와 커널 스택을
  끝까지 공유한다. 이번에는 `select_task_rq_fair`, `__migrate_task`,
  `try_to_wake_up`을 ARM으로 실행한다. CPU2 실행 큐는 비어 있는 상태에서
  시작한다. 호스트는 PID 1의 깨움 성공, 이동 CPU, 실행 큐 삽입을 대입하지 않는다.
- 동등한 용량의 네 그룹에 초기 부하 2048·1024·0·1024를 준다. CPU1과
  CPU3은 부하만 모의한다. CPU0에서 PID 1이 잠들면 실행 중이던 부하
  한 단위가 빠진다. `sd_init_MC`와 `cpu_attach_domain`을 실행해
  `sd_llc_id`를 얻는다. 실제 루트 도메인 등록은 대체한다.
- MC 기본 플래그 `0x22f`와 `sched_wake_to_idle=0`을 유지한 대조군은
  두 절전 모드와 세 거절 위치에서 6건이다. `sched_exec`은 CPU2를
  선택하지만 잠든 뒤에는 CPU0으로 깨운다. CPU0 등록까지만 검사한다.
- CPU2 등록 48건은 시험용 도메인에서 `SD_WAKE_AFFINE`을 빼고
  `SD_BALANCE_WAKE`를 넣는다. 캐시 공유 플래그와 `TTWU_QUEUE`를 각각
  켜고 끄며 두 IPI 순서도 바꾼다. 기능 비트는 ARM 검사 명령에서,
  캐시 ID는 도메인 등록 뒤에 확인한다. 기능이 켜져야 `cpus_share_cache`의
  실제 비교 피연산자 두 개도 읽힌다. 이 조건은 실기기 설정을 추정한 값이 아니다.
- 캐시 ID가 다르고 기능이 켜진 12건에서만 CPU2의 `wake_list`에
  PID 1의 노드가 하나 남아 있어야 한다. IRQ 전달 후 `scheduler_ipi`가
  `sched_ttwu_pending`을 호출해 목록을 비운다. 나머지 36건은 CPU0이
  CPU2 실행 큐에 바로 등록한다. 양쪽에서 CFS 트리 삽입과 상태 전환은
  한 번씩 일어나야 한다. 다른 객체 통지, 맞지 않는 상태 마스크와
  IRQ 전후 중복 깨움도 검사한다. 등록 직후에는 CPU2의 현재 태스크가
  여전히 idle이다. 이후 태스크 선택, 스택 복원, 대기 반환을 따로 확인한다.
- CPU0의 교체 스택 진입과 작업자 배치, 시계와 RCU 관리, 절전 거절,
  인터럽트 전달 순서와 GIC 레지스터, IRQ 진입·종료 회계는 모의한다.
  두 CPU를 교대로 실행한다. 실제 동시 실행·물리적 깨움·사용자 모드
  진입과 재부팅 뒤 기록 보존은 검증 범위 밖이다.

### CPU0 실행 큐 등록 이후 PID 1 복귀

같은 수정본 `9f7c45ccc73`의 고정 ARM 커널·심벌표·내장 설정을 사용한다.

```sh
python3 -B tools/testing/e470s/check_stopper_local.py "$O/arm.raw" "$O/System.map"
```

앞 절의 `Affine` 대조군이 CPU0 등록을 마친 상태에서 메모리와 완료 객체를
보존한다. CPU2에는 방송 타이머만 전달한다. CPU0은 실행 큐의 현재 태스크에서
스택을 읽어 `schedule_preempt_disabled`를 호출한다. 호출 전 선점 카운트는
1이다. 기존 태스크의 시험 복귀 주소와 PID 1이 저장한 `sched_exec` 호출자의
복귀 주소를 다르게 두고 실제 도착한 PC와 SP를 확인한다.

- 앞 절의 두 보통 우선순위 태스크를 유지한다. 초기 가상 실행 시간은
  기존 태스크 1 ms, PID 1은 40 ms다. 호스트는 경과 시간 0부터 10 ms
  또는 6 ms 간격으로 `rq.clock`과 `rq.clock_task`를 공급한다.
  루트 CPU 사용량 그룹과 비활성 그룹 타이머를 준비하고 ARM의
  `update_curr`와 `cpuacct_charge`가 시간을 반영하는지 확인한다.
  호스트에서 다음 태스크, 가상 실행 시간, 실행 큐나 완료 잔량을
  다시 지정하지 않는다.
- 기존 태스크가 재선택되면 원래 완료 객체와 대기 노드, 미소비 상태가
  유지돼야 한다. PID 1이 선택되면 `rq->curr` 변경, `S0`, `__switch_to`,
  저장한 r4–r11·SP·PC 복원, `finish_task_switch`, `R0`을 순서대로 검사한다.
  `done`은 0→1→0으로만 바뀌고 `W0`과 원래 호출자 복귀가 확인돼야 한다.
- 두 간격에서 각각 6건을 실행한다. 작업자 배치와 이전 태스크의 스택 진입,
  시계, 스케줄 호출 시점, IRQ 전달과 절전 거절은 합성 조건이다.
  이 결과로 실기기 대기 시간, CPU2 전원 복귀 또는 Android 실행을 판단하지 않는다.

### 완료 대기를 시작하기 전 실행 가능한 PID 1의 이동

앞 절과 같은 수정본 `9f7c45ccc73`의 ARM 커널, 심벌표, 내장 설정 해시를 확인한다.

```sh
python3 -B tools/testing/e470s/check_stopper_migrate.py "$O/arm.raw" "$O/System.map"
```

- CPU0의 PID 1과 보조 태스크, 네 코어의 부하 및 MC 도메인은 앞 절과 같다.
  `sched_exec`가 CPU2를 고르고 CPU0에 작업을 등록한다. 작업자의 선점 요청을
  모의하기 위해 해당 `wake_up_process` 호출에서 ARM `resched_cpu`로 진입한다.
  PID 1은 스택을 저장하고 실행 큐에 남는다. CPU0 보조 태스크의 전환 뒷부분과
  작업자 실행 시점을 모의한다. CPU0과 CPU2의 코드는 교대로 실행한다.
- 이동 직전 두 대조군에서만 ARM `set_cpu_active` 또는 `set_cpus_allowed_ptr`를
  호출한다. CPU2의 온라인 상태를 유지하고, 활성 마스크 또는 PID 1의 허용
  마스크 하나만 0xf에서 0xb로 바뀌는지 읽는다. 물리적 핫플러그는 모의하지 않는다.
- 작업자가 실제 `__migrate_task`를 실행할 때 두 실행 큐의 잠금, CFS 트리,
  태스크 수, CPU 번호 쓰기와 함수 반환값을 관측한다. 초기 조건 준비 후
  호스트에서 PID 1의 CPU 번호나 큐 등록을 대입하지 않는다. 이 시험의
  작업자에 한해 두 큐 이동과 SGI 송신을 포함하도록 에뮬레이터의 실행 상한을
  6만 명령으로 잡았다. 커널의 시간 제한과 다른 시험의 상한은 유지한다.
- 절전 모드 2종과 통지 거절 위치 3곳을 조합한다. 이동 성공 시 방송 타이머와
  재스케줄 IPI의 두 전달 순서를 시험한다. 거절 시에는 CPU2에 타이머만
  전달하고 CPU0에 10 ms 간격의 합성 시계를 쓴다. IRQ 도착과 GIC 상태는
  모의한다. 두 경로에서 CFS 선택, 저장된 레지스터·스택 복원, 동일 객체의
  `done` 쓰기 0→1→0, 대기 목록 무변경, 원래 호출자 복귀를 각각 확인한다.
  `S8_CREDIT` 값은 `!left`이며 완료 잔량은 메모리에서 직접 읽는다.

### CPU2로 이동한 후 대기 노드를 먼저 등록하는 경우

앞 절과 같은 고정 ARM 입력을 쓴다. 첫 명령은 선행 통지 대조군을 포함한다.

```sh
python3 -B tools/testing/e470s/check_stopper_migrate.py "$O/arm.raw" "$O/System.map"
python3 -B tools/testing/e470s/check_stopper_after_move.py "$O/arm.raw" "$O/System.map"
```

1. CPU0에서 `__migrate_task`가 PID 1을 CPU2로 옮긴 뒤 작업자를
   `cpu_stop_signal_done` 입구에 보류한다. 첫 IRQ 처리 후 CPU2가 PID 1을
   선택해 실행한다. `S2 R2`는 이 첫 실행을 가리킨다.
2. `wait_for_completion` 입구와 `schedule_timeout` 입구를 구분한다.
   같은 호출자 스택의 대기 목록 양방향 링크와 잠금 소유자를 본다.
   CPU2가 idle 문맥을 복원하면 `TASK_UNINTERRUPTIBLE`, `on_rq=0`,
   `on_cpu=0`, 완료 잔량 0과 완료·실행 큐·태스크 잠금 해제를 확인한다.
3. CPU0 작업자 문맥을 이어서 한 번 통지한다. 깨울 CPU는 ARM의
   `select_task_rq` 결과에서 읽는다. CPU0이 CPU2에 직접 등록하고 CPU2가
   두 번째 재스케줄 IPI를 처리한다. `A2 H2` 기록 함수에는 두 번 진입하지만
   최초 기록 슬롯은 갱신되지 않는다. 실제 두 번째 선택과 스택 복원은 ARM
   명령과 실행 큐를 관측해 확인한다. `W2`는 대기 반환 이후에 기록된다.
4. `kernel/sched/core.c`의 `complete`는 잠금을 풀고 `S8_WAKE`를 남긴다.
   `kernel/stop_machine.c`의 작업자는 그 뒤 `S8_SIG_OUT`을 남긴다.
   두 기록을 모두 먼저 실행하거나 각각의 기록 직전에 CPU0을 멈추고
   CPU2를 원래 호출자까지 진행한 뒤 CPU0을 재개한다. 반환한 호출자의
   완료 객체는 다시 읽지 않는다.

절전 모드 2종, 진입 거절 위치 3곳, 최초 타이머와 재스케줄 IPI 전달 순서
2종, 작업자 기록 순서 3종을 조합한다. 가상 보드에서 두 CPU를 번갈아
실행한다. 작업자 배치, 인터럽트 도착과 GIC 레지스터, 시계·부하와 초기
실행 큐는 모의 조건이다. 동시 실행 환경의 지연 시간이나 실제 부팅 진행을
이 결과에서 추정하지 않는다.

### 대기 노드가 연결된 뒤 실행 큐에서 빠지기 전의 통지

앞 절과 같은 고정 입력을 쓴다.

```sh
python3 -B tools/testing/e470s/check_stopper_race.py "$O/arm.raw" "$O/System.map"
```

CPU2가 PID 1을 처음 선택하고 `wait_for_completion`에서 대기 노드를
연결한 뒤 완료 잠금을 푼다. 앞의 두 조건은 `schedule_timeout`이 호출한
`schedule` 입구에서 태스크 상태 2, `on_rq=1`, `on_cpu=1`과 노드 양방향
링크를 확인하고 CPU0 작업자를 재개한다. 시험 내부의 `block`은
`schedule_timeout` 진입을 뜻한다. 실제 이탈은 별도로 관측한다.

고정 ARM 빌드에서는 `kernel/sched/core.c`의 `ttwu_remote`가
`try_to_wake_up`에 인라인됐다. 최초 읽기(+0x4c)와 실행 큐 잠금 후
재검사(+0x90)의 기계어와 읽힌 레지스터, 잠금 소유자, 잠금 해제 후
분기값(+0xc8)을 확인한다. 일반 경로에서는 `on_cpu` 읽기(+0xd4)도 확인한다.

- `light`는 CPU0이 그대로 잠금을 잡는다. PID 1의 실행 큐 소속과
  실행 CPU가 유지돼야 한다. 현재 태스크를 다시 고를 때 CFS 트리에
  엔티티를 되넣는 `__enqueue_entity`는 깨움에 따른 `enqueue_task`와 구분한다.
- `recheck`는 CPU0을 잠금 호출(+0x74) 직전에 멈춘다. CPU0이 완료 잠금과
  PID 1의 PI 잠금을 유지하는 동안 CPU2가 실행 큐 이탈과 idle 전환을 끝낸다.
  CPU0을 같은 명령에서 재개하고 잠금 후 재검사와 일반 깨움 경로를 추적한다.
- `asleep`은 CPU2가 idle로 돌아간 뒤 CPU0이 처음 읽는 대조군이다.
  두 이탈 경로 모두 `on_rq` 해제, `on_cpu` 해제, 실행 큐 재등록,
  CPU2 실행 재개의 쓰기 순서를 확인한다.

같은 메모리에서 CPU별 ARM 문맥을 번갈아 실행한다. 초기 부하와 시계,
인터럽트 전달 및 작업자 실행 순서를 모의하고, 경합 중 호스트에서 잠금을
풀거나 큐와 태스크 상태를 쓰지 않는다. 각 순서마다 절전 모드 2종,
진입 거절 위치 3곳과 최초 IPI 전달 순서 2종을 조합한다.

### CPU2 문맥 전환 중 CPU0의 on_cpu 재시도

위의 `check_stopper_race.py` 명령에 `switch` 두 조건을 추가했다. 각각
기존과 같은 모드·거절 위치·IPI 순서 12개 조합을 실행한다. `asleep`이
같은 실행에서 처음부터 0을 읽는 대조군이다.

1. `kernel/sched/sched.h`의 `finish_lock_switch`가 인라인된 ARM
   `finish_task_switch+0x40`에서 CPU2를 멈춘다. idle 스택 복원,
   `on_rq=0`, `on_cpu=1`, CPU2의 실행 큐 잠금 소유를 확인한다.
2. CPU0 작업자를 진행한다. `try_to_wake_up+0xd4`의 로드 직후 r3과
   메모리를 비교한다. 1이면 +0xe0에서 로드로 되돌아간다. 두 번째
   또는 일곱 번째 분기에서 CPU0을 멈춘다. 완료·PI 잠금, 대기 노드와
   미소비 상태를 확인하고 CPU 선택·재등록이 없었는지 검사한다.
3. 같은 CPU2 문맥에서 `dmb ishst`, +0x50의 실제 저장, +0x5c의
   잠금 해제 호출, +0x60의 반환을 확인한다. CPU0은 보존한 분기에서
   계속 실행해 0을 읽고 +0xe4의 `dmb ish`를 거친 뒤 일반 깨움 경로로
   진행한다. 이후 배치, 대기 노드 제거와 원래 호출자 복귀는 앞 절과
   동일하게 검사한다.

호스트는 메모리를 공유하는 ARM 문맥 두 개를 번갈아 실행한다. 큐·잠금·
태스크 상태를 대신 쓰지 않는다. 반복 횟수는 교대 시점을 정한 시험 입력이다.
초기 부하·시계·IRQ 도착은 모의하며 실제 코어 간 캐시 가시성이나 메모리
장벽의 물리적 효과, 대기 시간은 측정하지 않는다.

## 무엇을 실행하는가

| 검사 | 실제 코드와 입력 | 대체한 부분과 판정 한계 |
|---|---|---|
| 패키지 | INT49 `77090e48456`, INT50 `557bcc1e791`, 헤더, 압축 전후 커널, 내장 설정, 명령행, QCDT, 램디스크 및 핵심 파일 해시 | 실제 LK의 부팅 중 인자 추가와 DT 수정은 포함하지 않는다. |
| 초기 ARM | INT50 zImage의 재배치, 압축 해제, 페이지 테이블, MMU 전환, `start_kernel` 분기 도달 | Cortex-A15 명령 모형에 MIDR 입력과 DT 포인터를 준다. Krait 코어나 LK 전체 동작은 구현하지 않았다. |
| SAW2 | 배포 DT로 실제 probe와 명령 쓰기, 모드 선택, 확장 시 복귀 벡터를 검사한다. | SAW2 v2.1 ID, MMIO, 전원 진입 결과와 MPIDR은 모의 입력이다. 벡터는 `cpu_resume` 진입 주소까지만 판정한다. |
| CPU2 | 실제 `resched_task`, SGIR 쓰기, GIC IRQ 처리, 통지·타이머·클러스터 정리, 취소 후 재시도를 격리 실행한다. | IRQ 전달과 시점은 시험 입력이다. `scheduler_ipi`는 호출 경계에서 멈춘다. CPU 간 순서를 제어하며 실제 동시 실행이나 물리 복귀를 입증하지 않는다. |
| MagMa | INT50 /init, ueventd, sepolicy, fstab과 R5 시스템 및 E470 오버레이로 초기화·마운트·Binder 응답을 확인한다. | VExpress-A15 4코어, 512 MiB, GICv2, PL011, 가상 SD 및 기존 INT44 계열 관측 커널을 사용한다. |

커널 적재 위치는 `0x8000`, DT는 `0x1e00000`, 램디스크는 `0x2000000`이다.
DT의 `/memory/reg`는 0, 0이다. 하위 예약 노드와 부트 헤더의 주소를 확인하며
실제 DRAM 뱅크 배치나 가용 RAM을 이 값에서 추정하지 않는다. 칩 ID
`0x7e015201`, `0xb8015201`과 r00/r03 네 선택자를 각각 확인한다.
같은 보드의 두 선택자는 DT 본문이 동일하다. CPU 전력표, 순서와 클러스터
최소 단계가 기존 시험 입력과 일치할 때만 공통 ARM 경로를 실행한다.

## 판독 방법

- CPU 단독 절전 → RPM 통지 절전 → 단독 절전의 SAW 명령 오프셋은
  INT49에서 17 → 17 → 17, INT50에서 17 → 35 → 17이다. 명령을 선택한
  뒤의 전원 단절, RPM·PMIC 응답, 펌웨어와 실제 기상은 확인할 수 없다.
- INT49 첫 시도의 C0, E2, 상태 4는 모의 입력이다. 송신 결정 T2와 SGIR
  쓰기 후 C2는 ARM 코드로 만든다. 전달하지 않은 경우와 기록 창을 닫은 뒤
  IRQ를 처리한 경우의 12칸 96바이트가 같다. 창이 열린 상태의 정상 수신은
  구분된다. 창이 실제로 닫혔다는 증거는 없으며 42는 소프트웨어 상태다.
- 코어 통지 3개 중 하나가 거절하는 대조군에서 `-EPERM`은 실제 ARM 반환이다.
  거절한 콜백과 뒤의 콜백까지 취소되고, 하위 절전 함수와 전체 종료 통지까지
  이어지는 기존 결함을 기록한다. 하위 함수가 진행했을 때 복귀 성공을
  가정한다. 실기기의 어느 수신자가 거절했는지는 관측되지 않았다.
- `/system`은 원본 ZIP에서 기존 설치 순서의 기본 파일과 E470 파일을
  선택해 읽기 전용으로 마운트한다. 설치 스크립트는 실행하지 않는다.
  다른 네 파티션은 합성 데이터다. VM 사본의 init.target.rc에만 by-name
  별칭을 추가한다. 정상은 5개 모두 0, 같은 SD에서 efs 별칭만 누락하면
  마지막만 -2다. 실제 반환값, 장치 번호, 두 mountinfo와 볼륨 표식을 함께 검사한다.
- 서비스별 PID로 Binder 열기와 버전 조회, servicemanager의 관리자 등록을
  확인한다. 실패 대조는 직렬 기록의 응답만 바꿔 판독기가 거부하는지 본다.
  실제 드라이버 오류를 주입하지 않는다. SurfaceFlinger의 버전 응답은 패널,
  GPU 출력이나 Android 부팅 완료를 보장하지 않는다.
