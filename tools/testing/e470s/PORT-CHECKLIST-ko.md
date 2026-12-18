# SHV-E470S · MagMa 3.10 포팅 점검표 41

2026년 12월 14일 KST · `e470s/3.10-magma-jactive` · jactivelteskt · r00/r03 · 칩 ID `0x7e015201`, `0xb8015201`

## INT59 · CPU1 복귀 전후에 CPU2가 S:7을 얻지 못한 상태에서 실행 요청이 온 경우

### 단서와 적용 범위

- INT58 첫 일반 부팅 1~4,604행에서 같은 CPU1 세대의 두 표본은 Z1이었다. CPU2는 E2, T2, SGIR C2, 42, t2 세 번, B2를 남겼다. S:7 일치, 수신 IRQ, PID 1 선택과 복원은 미관측이다. Z1은 CPU1 쪽 cpu_suspend의 0 반환을 나타낸다. B2는 CPU2가 129를 읽었다는 뜻이다. 두 기록으로 선후, 실제 점유 시간, 펌웨어 해제 여부나 전원이 꺼진 이유를 결정할 수 없다.
- [삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/msm-pm.c#L496)의 cpu_count와 동기 절전 조건은 [LG G2 CAF 3.10](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/cpuidle/lpm-levels.c#L1031)의 클러스터 마스크와 다르다. [CAF의 L2 인계](https://github.com/CAFans/android_kernel_lge_msm8974/commit/690aad663774b5cfb8677a371bacf61f2f0e3f80)와 [토큰 지원](https://github.com/CAFans/android_kernel_lge_msm8974/commit/84d5e3568348803480494ebb7b69aef58df87397)에 맞춰 획득 후에는 기존 펌웨어 해제 책임을 유지한다. [대기 IPI 검사](https://github.com/CAFans/android_kernel_lge_msm8974/commit/50711f8b4593f5cac67996fd28db89380c41cd69)는 더 앞에서 절전을 거르는 사례다. 동일한 실기기 증상을 고친 직접 사례는 찾지 못했다.
- 빌드 `cac6e190ebcb9191e61794a4d51d274380592c87`은 E470S의 RPM 통지 대상 idle 경로에서만 취소를 허용한다. 클러스터 공급자가 있고 마지막 동기 코어가 아니며 실제 SFPB S:7·자기 CPU 토큰인 경우에 한한다. 기존 쓰기와 배리어 뒤 판독이 불일치하고 need_resched()가 참이면 로컬 클러스터 잠금을 놓고 -EAGAIN을 반환한다. cpu_suspend_abort와 기존 클럭·타이머·투표 정리를 거친다. 재시도 중 일치가 먼저 확인되면 그대로 인계한다. 추가 MMIO, S:7 강제 해제, 시간 제한, IRQ 강제 전달, 전원·보호 설정 변경은 없다. CPU2만의 예외가 아니며 같은 조건의 E470S 비최종 코어에 적용한다.

### 재현과 판정

```sh
python3 -B tools/testing/e470s/check_int59_late.py "$INT58" "$READER58" "$INT59" "$READER59"
python3 -B tools/testing/e470s/check_int58_peer.py "$INT57" "$READER57" "$INT58" "$READER58"
```

- 두 IMG에서 ARM을 다시 추출해 고정 해시와 대조했다. 각 7개 조건에서 CPU1의 MMU 복구 후 코드, CPU0의 resched_task와 SGIR 쓰기, CPU2의 SFPB 거래·절전 해제 경로를 연결했다. CPU1의 0 반환을 CPU2 첫 판독 전후로 바꿔도 INT58 현장과 같은 32칸이 남았다. 코어 교대, CPU1 복귀 벡터 주입, SFPB 허가, 실행 큐와 완료 시각, 캐시·시계·펌웨어는 모의 조건이다.
- 129가 계속 반환되는 조건에서 INT58은 IRQ가 막힌 채 재스케줄 요청 후에도 총 64회 관찰 한도까지 거래했다. 한도 뒤에는 시험에서 허가했다. INT59는 요청이 첫 판독 전이면 첫 불일치에, 재시도 직전이면 두 번째 불일치에 취소했다. 원격 토큰은 129로 남고 같은 시도의 SCM 호출은 0회였다. IRQ 재허용을 확인한 뒤 IAR 전달만 모의해 ARM handle_IPI와 scheduler_ipi 도달, pending 비트 정리와 실행 요청 보존을 확인했다. 다음 절전 반복을 위해 스케줄러가 요청을 처리한 상황을 모의했다. 물리 IRQ 전달과 PID 1 전환은 미검증이다.
- 두 버전 각각 SFPB 거래 대조 13건, INT59 추가 5건(마지막 코어, 공급자 없음, 기존 콜백, 실행 요청 없음, 불일치와 요청 동시 발생)을 확인했다. 보드 조건이 꺼지면 기존 동작을 유지한다. 보드 초기화 뒤 cpu_suspend 인자 1은 전체 idle에만 허용하고 단독 절전·비idle에는 0을 검사한다. 양쪽 모두 SPM 29회, 모드 요청 146회, 초기화 뒤 68회 대조(취소 34, 복귀 분기 34)를 통과했다. 기존 INT50의 알려진 CPU PM 실패는 고정 대조군에만 남는다.
- `I59_A2042F29`와 S44V9를 함께 확인한다. INT59 전용 R2에서 suspend-result `b2`는 CPU2의 이번 취소가 cpu_suspend 호출자까지 반환됐음을 뜻한다. N2·r2·d2로 후정리를 따로 본다. A2/L2 일치, 수신 IRQ, PID 1 복원 및 사용자 모드는 별도로 판정한다. 결과 칸 공백은 미관측이다. 손상, 취소와 일치의 모순, 같은 세션 ID 재사용, 후속 부팅 혼입과 버전 혼입 대조를 확인했다. 세션 회귀는 48건 판독, 61건 판정 유보였다.
- jactivelteskt_defconfig로 새 ARM 빌드, 17개 모듈과 심벌 버전, r00/r03 × 두 칩 선택, ARM 초기 진입과 기존 램디스크·QCDT·헤더 레이아웃 보존을 확인했다. 모듈은 별도 빌드했다. IMG 10,110,992바이트와 판독기를 다시 다운로드해 원본과 비교하고 같은 회귀를 통과했다. 해시는 `vboard_int59.json`과 `check_int59_late.py`에 있다.
- 다음 확인은 첫 일반 부팅 같은 세션에서 `b2` 후 정리와 PID 1 복원이 이어지는지다. 패닉, 자동 종료의 원인, 실제 부팅 개선은 미확인이다.

### INT59 후속 · 취소 뒤 IRQ를 여는 시점과 스케줄러 진입

- 새 INT59 실기기 수집본은 아직 확인되지 않았다. 기존 INT58 수집본의 TAR 해시와 137,219바이트짜리 last_kmsg를 대조했다. 같은 TAR 사본은 한 건으로 셌다. pstore는 마운트되지 않았다.
- 첫 SBL과 LK 뒤 193행 Booting Linux가 끝나는 오프셋 0x1d3c가 첫 커널의 세션 ID 및 S44ID와 일치했다. 4,604행 S8_SIG_OUT 다음에는 새 SBL이 시작된다. 4,605~4,643행의 0x40080, reset status 2, 키 해제 출력과 Going down for shutdown은 그 다음 로더 구간에 있다. 이 구간에는 Linux 진입이 없다. 4,644행부터 다시 시작한 로더의 4,840행 끝 오프셋은 두 번째 커널 ID 0x1b5be와 일치한다. 6,772행부터 리커버리 시도다.
- 첫 수집본에서 PMIC Power-off reason은 확인되지 않았다. 앞서 저장한 별도 INT57 수집본의 PS_HOLD는 RECOVERY BOOTING과 3.4 커널 배너 뒤에 있다. INT58에 귀속하지 않는다. 삼성 3.4와 현 트리의 drivers/platform/msm/qpnp-power-on.c는 ffs(poff_sts)로 처음 켜진 비트 하나를 고른다. warm_reset이나 PS_HOLD만으로 워치독 또는 패닉을 판정하지 않는다.
- 재현 명령은 `python3 -B tools/testing/e470s/check_int59_exit.py "$INT59" "$READER59"`다. 고정 배포 ARM과 R2에서 CPU1 복귀 후 CPU2가 두 번째로 129를 읽고 -EAGAIN으로 취소하는 경로를 사용했다. b2에서는 타이머가 위임 중이다. d2에서는 타이머와 실행 큐 절전 상태가 복구됐고 로컬 IRQ는 아직 막혀 있다. 그 뒤 ARM의 IRQ 허용 명령을 실행했다.

| IRQ 전달 조건 | scheduler_ipi 횟수 | 대기 비트 마스크 | 수신 칸 | 관찰 종료 |
|---|---:|---:|---|---|
| 기록 중 전달 | 1 | 0 | H2, A2 | schedule 입구 |
| 전달 보류 | 0 | 4 | 공백 | schedule 입구 |
| d2 뒤 기록을 닫고 전달 | 1 | 0 | 공백 | schedule 입구 |

마지막 두 조건의 32칸은 바이트까지 일치했다. 세 경우 모두 재스케줄 요청은 ARM 송신자가 설정했고 호스트가 지우지 않았다. 코어 교대, 시각, SFPB, 펌웨어, 큐와 IRQ 전달 조건은 모의했다. 예외 진입 뒤의 ARM 처리와 idle 복귀, tick_nohz_idle_exit 및 schedule_preempt_disabled는 연결 코드로 실행했다. 기존 INT55 복귀 대조, INT58·59 경합 회귀와 INT49·50 기본 대조도 통과했다. INT50에 알려진 PM 거절 오류는 기존 예상대로 재현됐다. 새 시험의 끝은 태스크 선택 전이다. 다음은 같은 취소 경로에서 전달 보류와 기록 종료 뒤 전달 두 조건의 PID 1 선택과 문맥 복원을 구분하는 것이다.

### INT59 후속 · CPU2 직접 등록과 CFS 선택, 커널 문맥 복원

- `python3 -B tools/testing/e470s/check_int59_pick.py "$INT59" "$READER59"`로 해시를 고정한 IMG에서 ARM 코드를 추출해 6개 경우를 비교했다. 새 실기기 자료는 없었다.
- CPU0의 실행 가능한 PID 1에 대해 ARM `__migrate_task()`가 양쪽 큐를 잠그고 꺼내기, CPU 변경, CPU2 등록을 한 번씩 했다. E2를 쓰는 순간과 schedule 직전에 양쪽 wake_list가 비었고, 같은 PID 1이 CPU2의 CFS 트리에 들어 있으며 아직 실행 중이 아님을 확인했다. 이후 실제 pick_next_task_fair, rq->curr 변경, __switch_to의 레지스터·SP·PC 복원과 finish_task_switch를 확인했다.
- 각 행에서 같은 두 태스크의 nice 값과 실행 가능 수를 유지한 채 가상 실행시간만 서로 바꿨다. PID 27이 선택된 대조에서도 PID 1은 CPU2 큐에 남았다.

| b2·d2 이후 조건 | PID 1만 있음 | 두 태스크 중 PID 1 우선 | 두 태스크 중 PID 27 우선 |
|---|---|---|---|
| IRQ 보류, 기록 열림 | PID 1 복원, S2·R2 | PID 1 복원, S2·R2 | PID 27 복원, 두 칸 공백 |
| 기록 종료 후 IRQ 처리 1회 | PID 1 복원, 두 칸 공백 | PID 1 복원, 두 칸 공백 | PID 27 복원, 두 칸 공백 |

두 번째 행의 32칸은 세 경우 모두 동일했다. IRQ 보류 중에도 송신자가 설정한 NEED_RESCHED를 스케줄러가 소비했다. PID 1의 복원 여부는 기록이 닫힌 뒤 공백만으로 구분할 수 없다. CPU0 호출 환경과 최초 큐, 별도 ARM 전환으로 저장한 합성 호출자 스택, 코어 교대, SFPB, 시계, 펌웨어와 IRQ 전달은 모의했다. 호스트가 선택 결과나 복원 레지스터를 대입하지 않았다. 실제 기기와 사용자 공간 진입은 미확인이다.

기존 INT49·50 기본 대조(알려진 INT50 거절 오류 포함), INT55 선택, INT57·58 표본, INT58·59 경합 및 INT59 IRQ 복귀 시험도 기존 기대와 일치했다. 다음은 합성 커널 호출자 대신 같은 stopper 완료 객체를 기다리는 PID 1의 원래 스택에서 대기 반환을 확인하는 것이다.

### INT59 후속 · PID 1의 원래 호출 스택과 완료 신호 소비

- `python3 -B tools/testing/e470s/check_int59_wait.py "$INT59" "$READER59"`로 고정 INT59 IMG와 배포 LogKit R2를 대조했다. 새 실기기 수집본은 없었다. 직전 선택 시험 6건은 새 건수에 포함하지 않았다.
- IRQ 전달과 보류 두 조건에서 각각 하나의 ARM VM으로 실행했다. CPU1의 모의 MMU 복귀 후 CPU2가 S:7 재시도 중일 때 CPU0에서 배포 ARM의 `sched_exec()`를 시작했다. PID 1이 저장한 스택과 `stop_one_cpu()`의 완료 객체를 유지했다. 실제 이동과 E2, SGIR 쓰기, CPU2 취소 b2와 정리 d2, 선택 S2와 복원 R2를 거쳐 PID 1이 대기 노드를 연결하고 실행 큐에서 빠졌다.

| 같은 실행에서 관찰한 시점 | 본래 완료 값 | 대기 노드 | R2 판독기의 resumed / stop-return |
|---|---:|---|---|
| 통지 전 및 다른 객체만 완료 | 0 | 유지 | R2 / 공백 |
| 본래 객체 통지 후 PID 1 재실행 전 | 1 | 유지 | R2 / 공백 |
| 대기 반환 뒤 sched_exec 복귀 | 0 | 한 번 제거 | R2 / W2 |

- 다른 객체의 값은 끝까지 1이었다. 통지 전과 다른 객체 완료 직후의 로그는 바이트 단위로 같았다. 본래 객체는 ARM에서 0→1→0 한 번만 변했다. 두 호출 직후 명령에서 `wait_for_completion()` 반환과 `stop_one_cpu()` 반환값 0을 따로 확인했다. `S8_WAIT_OUT rc=2`의 2는 CPU 번호다. 호스트가 대기 시간을 만료시키거나 완료 값을 넣지 않았다.
- IRQ 전달에서는 scheduler_ipi가 두 번 실행됐고 보류에서는 0회, pending 마스크 4였다. 두 경우 모두 송신 측의 NEED_RESCHED가 남아 복귀했다. R2 CLI에서 H2는 전달한 경우에만 보였다. CPU1 표본 Z1과 첫 토큰 B2는 작업자의 `S8_SIG_OUT` 뒤 `e470s_s7_report()`에서 게시됐다. 대기 중 이 칸이 비어도 CPU1이 복귀하지 않았다고 판정할 수 없다.
- 시험 초기화용 스택이 보류 중인 CPU1 프레임과 겹치는 현상을 재현해 별도 시험 스택으로 옮겼다. 초기화 전후 CPU1 스택 8 KiB가 동일한지 검사한다. 초기 큐·부하와 토폴로지, 작업자 기동, 보조 태스크 전환 말단, 코어 교대, 시계·펌웨어·SFPB·IRQ 전달, 로그 접두부와 리커버리는 모의 입력이다. 제품 소스와 판독기는 그대로 유지했다.
- 고정 가상보드 INT49·50은 기존 INT50 거절 오류를 포함한 예상 결과와 일치했다. INT55 선택·완료, INT58·59 경합과 형식 분리, INT59 IRQ 복귀 회귀도 통과했다. 실기기 IRQ·부팅과 사용자 공간 진입은 미확인이다. 다음은 이 호출자의 복귀 직후 같은 실행에서 `S6_MM_IN`까지 이어지는지 확인하는 것이다.

### INT59 후속 · 같은 PID 1의 sched_exec 복귀와 메모리 준비 진입

`python3 -B tools/testing/e470s/check_int59_wait.py "$INT59" "$READER59"`로 고정 IMG와 배포 판독기를 사용했다. 새 실기기 로그는 없었다. IRQ 전달과 보류 각 한 번의 ARM 실행에서 다섯 시점의 링 내용을 판독했다. 동일 실행의 중간 기록을 독립 부팅으로 세지 않았다.

| 관찰 시점 | stop-return | S6_SCHED_OUT | S6_MM_IN |
|---|---|---|---|
| 완료 대기 중, 다른 객체만 완료해도 동일 | 공백 | 공백 | 공백 |
| 같은 객체 통지 뒤 PID 1 재실행 전 | 공백 | 공백 | 공백 |
| sched_exec에서 do_execve로 돌아온 직후 | W2 | 공백 | 공백 |
| S6_MM_IN 기록 함수 진입 시점 | W2 | 2 | 공백 |
| mm_alloc 첫 명령 실행 전 | W2 | 2 | 0 |

- `fs/exec.c`의 `open_exec()` 성공 반환값과 호출자 레지스터, 파일·이름 포인터, 그 이전 로그는 합성했다. 기존 큐·전원·코어 교대·IRQ 모델은 유지했다. 그 뒤 배포 ARM의 `do_execve`가 직접 `sched_exec`를 호출했다. 같은 스택의 완료 값 0→1→0, 대기 노드 제거, `wait_for_completion`과 `stop_one_cpu`의 반환을 확인하고 실제 호출 다음 명령에서 레지스터를 유지한 채 계속 실행했다. 호스트에서 대기나 스케줄러 반환을 대신하지 않았다.
- 두 조건에서 PID 1의 CPU 번호 2와 파일·경로 포인터 전달이 일치했다. `S6_MM_IN`의 0은 고정된 진입 인자다. 기록 직전까지는 칸이 비어 있으므로 공백만으로 호출 미도달을 판정할 수 없다. `mm_alloc` 본문과 사용자 코드는 실행하지 않았다. 실기기 절전 복귀·부팅 여부는 미확인이다.
- INT55 완료 순서 4건, INT59 IRQ 복귀, INT49·50 기본 대조는 기존 기대와 일치했다. INT50의 알려진 CPU PM 거절 오류도 그대로 재현됐다. 제품 코드는 변경하지 않았다. 다음은 같은 호출에서 `mm_alloc` 반환과 `S6_ALLOC_RET`의 성공·실패 구분이다.

### INT59 후속 · 같은 PID 1의 mm_alloc 반환과 초기 할당 실패 정리

`python3 -B tools/testing/e470s/check_int59_alloc.py "$INT59" "$READER59"`로 해시 고정 IMG와 LogKit R2를 대조했다. 새 실기기 수집본은 없었다. IRQ 전달과 보류 각각 아래 세 조건을 실행해 6건을 확인했다. 매번 같은 VM에서 PID 1의 완료 대기와 복귀를 거친 뒤 `S6_MM_IN` 직후의 PC와 스택을 유지했다.

| 하위 할당 조건 | ARM mm_alloc 반환과 bprm->mm 저장 | S6_ALLOC_RET | mm_struct 해제 요청 | 다음 관측 |
|---|---|---:|---:|---|
| 둘 다 성공 | 새 mm 포인터 | 0 | 0회 | S6_STACK_IN, 첫 VMA 할당 호출 직전 |
| 구조체 할당 실패 | NULL | −12 | 0회 | E5_MM_RET −12, out_file 진입 |
| 페이지 디렉터리 할당 실패 | NULL | −12 | 1회 | E5_MM_RET −12, out_file 진입 |

- `kernel/fork.c`의 mm_alloc·mm_init과 `arch/arm/mm/pgd.c`의 pgd_alloc, `fs/exec.c` 호출자 분기를 배포 ARM에서 실행했다. 구조체 할당 실패 시 mm_init에는 들어가지 않는다. 반환 레지스터와 호출자의 저장 명령을 따로 확인했다. 각 조건에서 bprm->mm에 결과를 한 번 썼고 PID 1의 기존 mm와 active_mm 포인터는 유지됐다.
- 정상 시 새 구조체의 두 참조 수가 각각 1이었다. 16 KiB 페이지 디렉터리 앞 12,224바이트의 초기화와 뒤 4,160바이트의 모의 커널 항목 복사를 확인했다. 각 IRQ 조건에서 두 실패의 링 기록은 바이트 단위로 같았다. 이 로그만으로는 실패한 하위 할당이나 해제 여부를 구분할 수 없다.
- 기존 합성 호출 환경에 구조체 캐시 할당·해제, 연속 페이지 공급, 상위 벡터 조건과 페이지 디렉터리 원본, 캐시 정리 동작을 모의했다. 실제 물리 메모리와 MMU, 파일 정리 완료, 사용자 실행, 기기 부팅은 미확인이다. 제품 코드는 그대로 유지했다.
- 직전 완료 대기·복귀 판독과 INT49·50 기본 대조는 기존 INT50의 알려진 CPU PM 오류를 포함해 기대와 일치했다. 다음은 같은 호출에서 첫 스택 VMA 할당 실패 시 새 mm의 참조 반환과 PGD 정리 순서를 확인하는 것이다.

### INT59 후속 · 같은 PID 1에서 초기 스택 VMA 준비와 실패 정리

`python3 -B tools/testing/e470s/check_int59_stack.py "$INT59" "$READER59"`로 고정 IMG(`cac6e190ebcb`, `I59_A2042F29`)와 R2를 대조했다. 새 실기기 수집본은 없었다. IRQ 전달·보류 각각에서 아래 세 조건을 확인했다. 매번 배포 ARM의 완료 대기 복귀와 mm_alloc을 거친 같은 PID 1 스택에서 계속 실행했다. 6건 모두 `S6_ALLOC_RET=0`과 `S6_STACK_IN=0`까지 기록이 같았다.

| VMA 할당과 삽입 반환 입력 | S6_STACK_RET / E5_MM_RET | VMA 해제 요청 | pgd_free / free_pages / mm 구조체 해제 요청 | 호출자 관찰 종료점 |
|---|---|---:|---|---|
| 영 초기화한 VMA, 삽입 0 | 0 / 0 | 0회 | 0 / 0 / 0회 | argv 개수 확인 전 |
| 할당 NULL, 삽입 호출 없음 | −12 / −12 | 0회 | 1 / 1 / 1회 | out_file 진입 |
| VMA 할당 후 삽입 −ENOMEM | −12 / −12 | 1회 | 1 / 1 / 1회 | out_file 진입 |

- 성공 조건에서는 ARM 호출자가 4 KiB 구간을 준비하고 stack_vm·total_vm에 각각 1을 썼다. bprm에 새 mm과 VMA를 유지했고 mm_count와 mm_users는 각각 1이었다. 모든 조건에서 기존 current->mm(NULL)와 active_mm 포인터에 쓰기가 없었다.
- 삽입 실패 때만 쓰기 잠금을 풀고 bprm->vma를 비운 뒤 VMA 반환을 요청했다. 두 실패 모두 S6_STACK_RET 기록 시점에는 새 mm 참조가 남아 있었다. 이후 bprm->mm를 비우고 같은 mm의 mm_count를 1→0으로 내렸다. __mmdrop에서 그 mm과 PGD로 pgd_free를 호출하고 같은 PGD에 free_pages(order 2)를 한 번 요청한 뒤 mm 구조체 반환을 요청했다. E5_MM_RET은 이 정리 뒤에 기록됐다.
- 두 실패의 링 기록은 각 IRQ 조건 안에서 바이트까지 같았다. 이 두 표식만으로 실패 위치나 VMA 해제 여부를 구분할 수 없다. 이전 단계의 mm_alloc 실패도 E5_MM_RET은 −12지만 S6_ALLOC_RET부터 −12이며 스택 준비에 진입하지 않는다.
- 격리 환경에 전체 커널 초기화 상태가 없으므로 insert_vm_struct 호출에서 결과를 모의했다. VMA·mm 저장 공간 제공과 실제 하위 메모리 반환도 모의했다. ARM의 초기 필드 설정, 잠금·해제, 참조 감소, 해제 호출 및 분기는 실행했다. VMA 트리 연결, 물리 페이지 반환, 파일 정리 완료, 사용자 모드와 실기기 부팅은 미확인이다.
- 기존 완료 대기·할당 회귀와 INT49·50 가상보드 기본 검사는 고정 INT50의 알려진 CPU PM 실패를 포함해 기대와 일치했다. 제품 코드와 이미지는 유지했다. 다음은 같은 호출에서 argv·envp 개수 확인 결과에 따라 prepare_binprm 진입 여부가 어떻게 갈리는지 확인하는 것이다.

### INT59 후속 · PID 1의 인자와 환경 변수 개수 확인

`python3 -B tools/testing/e470s/check_int59_args.py "$INT59" "$READER59"`로 고정 IMG(`cac6e190ebcb`, `I59_A2042F29`)와 LogKit R2를 대조했다. 새 실기기 자료는 없었다. IRQ 전달·보류 각각 아래 네 조건, 총 8건을 실행했다.

| 입력 | bprm->argc | bprm->envc | 배포 ARM에서 관찰한 종료점 |
|---|---:|---:|---|
| 기본 /init, HOME=/, TERM=linux | 1 | 2 | prepare_binprm 입구 |
| 인자와 환경 변수 각 1개 추가 | 2 | 3 | prepare_binprm 입구 |
| argv 끝 포인터 조회 오류 모의 | −14 | 저장 없음 | out 분기, envp 미조회 |
| envp 끝 포인터 조회 오류 모의 | 1 | −14 | out 분기 |

- `init/main.c`의 run_init_process와 연결된 배열을 대조했다. 매번 VM의 argv_init 첫 칸에 /init을 넣고, 모의 open_exec 반환 시점에 두 배열 포인터를 호출자 스택에 제공했다. 커널 인자 해석이나 실제 부트로더 입력은 재현하지 않았다. 추가 인자와 환경 변수는 unknown_bootoption이 배열에 값을 추가한 경우를 모델링했다.
- 같은 PID 1 스택으로 완료 대기·복귀와 직전 VMA 시험의 성공 조건을 통과했다. 이후 `fs/exec.c`의 두 count 호출, 포인터 조회 순서, argc·envc 저장, 분기를 ARM에서 확인했다. 정상 경로에서는 종료 NULL까지 __get_user_4를 실행했다. prepare_binprm은 호출 직후 PC, 복귀 주소, bprm 인자를 확인하고 본문 전에 멈췄다. 실패는 out 도착에서 멈춰 정리나 최종 exec 반환은 확인하지 않았다.
- 음성 대조는 get_user_arg_ptr 한 번만 합성 오류로 반환했다. 정상 커널 init 배열에 잘못된 포인터를 만들지 않았다. 일반 인자 조회에서 가능한 −EFAULT 분기이며 정상 PID 1에 이 오류가 발생했다는 근거는 없다.
- 각 IRQ 조건에서 네 경로의 R2 입력 링은 바이트까지 같았다. 모두 E5_MM_RET=0 이후 E5_READ_RET이 없었다. 이 기록만으로는 인자 확인 실패와 prepare_binprm 진입을 가를 수 없다. 파일 헤더 읽기 성공, 사용자 실행과 기기 부팅은 미확인이다.
- 직전 VMA 6건과 INT49·50 기본 대조는 고정 INT50의 알려진 CPU PM 실패까지 기대와 일치했다. 제품·이미지 변경은 없다. 다음은 같은 호출에서 prepare_binprm이 헤더 읽기 전에 반환하는 경우와 kernel_read 도달을 구별하는 것이다.

### INT59 첫 일반 부팅 · P9_LOCKED 뒤 응답과 공급자 반환 기록

INT59 `I59_A2042F29` TAR 자체의 SHA-256과 전용 R2를 확인했다. 첫 일반 부팅 1~2,124행에서 마지막 표식은 `P9_LOCKED rc=148`이었다. 148은 요청 ID이며, 이 위치는 [RT 뮤텍스 획득 뒤 완료 대기 직전](../../../drivers/soc/qcom/rpm-smd.c#L1474)이다. 이 세션에서 S:7 판정 프레임이나 PID 1 재개는 관측되지 않았다.

- 보존한 INT54·57의 짧은 첫 부팅 두 건과 비교했다. 세션 ID를 제외한 E470D1 행 번호·이름·값 123쌍 중 빌드 표식만 달랐다. 두 빌드의 별도 수집본 첫 일반 부팅에서는 각각 148의 RX·MATCH가 LOCKED보다 먼저 보였고, WOKE 뒤 2,136행과 2,177행에 P8_A_ACK_RET=0이 남았다. 이 기록은 INT59의 누락 구간을 채우는 자료로 쓰지 않았다.
- `python3 -B tools/testing/e470s/check_int59_rpm_return.py "$INT59" "$READER59"`로 고정 IMG와 판독기를 검증했다. [INT57 시험](check_int57_rpm_trace.py)의 SMD·기록 환경을 재사용하되 이번에는 [rpm_vreg_send_request](../../../drivers/regulator/rpm-smd-regulator.c#L421)부터 실행했다. 각 조건 안에서 처음 등록한 요청과 완료 객체, ARM 호출자 스택을 유지했다.

| 모의 입력 | 실제 ARM에서 관측한 완료 횟수 값과 호출자 | LOCKED 이후 링에 추가된 표식 |
|---|---|---|
| 응답 미제공 | 0 유지, 대기 노드 등록 후 schedule_timeout 입구에서 관측 종료 | 없음 |
| 응답 제공, 기록 경합 없음 | 0→1→0, 공급자 0 반환 | DATA·TASK·RX·MATCH·WOKE, P8_A_ACK_RET=0 |
| 응답 제공, WOKE 기록 시도까지 경합 | 0→1→0, 공급자 0 반환 | P8_A_ACK_RET=0 한 건 |
| 응답 제공, 공급자 반환 표식까지 경합 | 0→1→0, 공급자 0 반환 | 없음 |

- 첫째와 넷째의 링 바이트가 같았다. 셋째에서는 [P8_A_ACK_RET](../../../drivers/regulator/rpm-smd-regulator.c#L452)이 처음으로 대기 복귀 결과를 구분했다. 이 요청의 등록과 일치를 확인한 모의 조건에 한한다. P8·P9는 [X3·R7 기록 실패 계수](../../../drivers/soc/qcom/e470s_bootdiag.c#L451)에 포함되지 않아 R2의 loss_observed는 네 조건 모두 false였다.
- 응답은 대기 함수 첫 명령 직전에 제공했다. 하드웨어·IRQ 전달, 태스크 배치, RT 뮤텍스, 할당과 다른 코어의 기록 경합 시점, TAR 앞뒤는 합성했다. 미제공 대조의 대기 인자는 MAX_SCHEDULE_TIMEOUT이며 경과 시간이나 타임아웃을 측정하지 않았다. 실제 잠든 태스크의 깨움, 현장의 응답 여부·정체 원인은 미확인이다.
- 공유 요청 준비 코드를 분리한 뒤 INT57 기존 3건과 INT49·50 기본 검사는 고정 INT50의 알려진 CPU PM 실패를 포함해 기대와 일치했다. 제품과 이미지는 유지했다. 다음은 대기 노드를 등록하고 잠금을 놓은 뒤 도착하는 같은 요청의 완료 통지와 대기 복귀를 구분하는 것이다.

### INT59 후속 · 요청 148의 대기 태스크가 실행 큐에서 빠진 뒤 도착한 응답

- 새 실기기 수집본은 없었다. `e43b3ce`의 대기 함수 입구 대조와 분리해 `python3 -B tools/testing/e470s/check_int59_rpm_sleep.py "$INT59" "$READER59"`로 고정 배포본 `I59_A2042F29`와 R2를 확인했다.
- 독립 실행 3건 모두 ARM 공급자 호출부터 같은 요청과 대기 객체를 유지했다. CPU0에서 대기 노드가 연결되고 태스크가 TASK_UNINTERRUPTIBLE, on_rq=0, on_cpu=0으로 바뀌어 다른 태스크가 실행 중이며 두 큐의 잠금이 풀린 뒤에만 응답 조건을 바꿨다.

| 모의 입력 | 관측한 대기 상태와 기록 |
|---|---|
| 응답 없음 | 관찰 종료까지 done=0, 노드 유지, 깨움 없음. 마지막 표식은 P9_LOCKED 148 |
| 149를 먼저 제공한 뒤 같은 대기 중 148 제공 | 149 직후 P9_DATA·P9_TASK에 148이 기록됐지만 RX·MATCH와 깨움은 없었다. 이후 148에서만 한 번 복귀했다 |
| 148만 제공 | 한 번 복귀했다. 최종 P8·P9 링 바이트는 149 뒤 148을 넣은 경우와 같았다 |

- [채널 이벤트](../../../drivers/soc/qcom/rpm-smd.c#L829)와 [태스크릿 진입](../../../drivers/soc/qcom/rpm-smd.c#L1056)의 번호는 감시 대상이다. 해당 패킷의 ID 일치는 별도로 확인해야 한다. 149는 다른 대기자가 없는 대조로 사용했다.
- 148을 받은 두 경우 모두 ARM의 try_to_wake_up과 CPU0 실행 큐 재등록이 각 1회였다. 이때 done=1이고 대기 노드는 여전히 연결돼 있었다. 상대 태스크에 스케줄 시점을 제공한 뒤 ARM이 원래 태스크를 선택하고 저장한 레지스터와 스택을 복원했다. 노드를 한 번 제거하고 done의 0→1→0 전이, 원래 wait_for_completion 호출자로 복귀, P9_WOKE와 P8_A_ACK_RET=0, 요청 정리 및 공급자 0 반환을 확인했다.
- 초기 CFS 상태와 상대 태스크 프레임, 시간·RCU 처리, 하위 할당·RT 뮤텍스, SMD와 CPU2 IRQ 전달, 코어 교대와 R2용 세션 외곽은 모의했다. CPU0 대상 SGIR 쓰기와 물리 IRQ 수신은 별개다. 현장 RPM 응답, 교착이나 시간 초과는 판정하지 않았다.
- INT59 직전 응답 시험과 태스크 선택·완료 대기 회귀, INT49·50 기본 가상보드는 고정 INT50의 알려진 CPU PM 실패를 포함한 기대 결과와 일치했다. 제품과 이미지는 유지했다. 다음은 같은 RPM 대기 노드가 연결됐지만 태스크가 실행 큐에서 빠지기 전에 응답하면 중복 등록 없이 완료를 소비하는지 확인하는 것이다.

### INT59 후속 · 대기 노드 등록 후 실행 큐에서 빠지기 전에 온 응답

- 새 실기기 자료는 없었다. `f1e57462e10`의 큐 이탈 후 대조는 회귀로 유지하고, `python3 -B tools/testing/e470s/check_int59_rpm_sleep.py "$INT59" "$READER59"`로 고정 배포본 `I59_A2042F29`와 R2에서 3건을 추가했다.
- [완료 대기](../../../kernel/sched/core.c#L5255)가 CPU0에서 완료 객체의 대기열에 노드를 연결하고 대기 잠금을 푼 뒤, schedule_timeout이 호출한 schedule의 첫 명령에서 CPU0을 보류했다. IRQ 허용, 대기 잠금·태스크 잠금·실행 큐 잠금 해제, TASK_UNINTERRUPTIBLE과 on_rq=on_cpu=1을 확인한 상태에서 CPU2에 응답을 제공했다. 호스트는 잠금이나 태스크 상태를 바꾸지 않았다.

| 응답 순서 | 실제 ARM에서 확인한 큐와 완료 상태 |
|---|---|
| 149만 | 깨움 없음. CPU0을 계속 실행하면 on_rq가 1→0으로 한 번 바뀌고 다른 태스크로 전환했다. 관찰 종료까지 노드가 남고 done=0이었다 |
| 148만 | [ttwu_remote](../../../kernel/sched/core.c#L3145)에서 잠금 전과 잠금 안에서 모두 on_rq=1을 읽었다. 잠금 해제 뒤 결과 1, 중복 등록 없이 대기 복귀 |
| 149 뒤 같은 대기에 148 | 149 직후 노드와 done=0 유지. 148에서만 한 번 깨워 원래 공급자로 복귀 |

- 성공 두 건에서 on_rq 쓰기, CFS 이탈·재등록, 태스크 전환은 모두 0회였다. 대기 노드 제거 1회, done 0→1→0, P9_WOKE와 P8_A_ACK_RET=0 및 공급자 0 반환을 확인했다. 저장된 최종 P8·P9 바이트는 앞서 큐 이탈 후 깨운 성공 대조와 같아 이 기록만으로 두 순서를 가를 수 없다.
- 초기 태스크와 CFS 배치, 시간, CPU 교대, SMD 패킷과 IRQ 전달, 하위 할당·RT 뮤텍스 및 판독용 세션은 모의했다. 실제 RPM 응답과 IRQ 수신, 정체 원인과 경과 시간은 미확인이다. INT59 기존 대기 입구·이탈 후 회귀와 INT49·50 기본 가상보드는 알려진 INT50 거절 오류를 포함해 예상과 일치했다. 커널과 이미지는 유지했다.
- 다음은 같은 응답에서 CPU2가 on_rq=1을 처음 읽은 뒤 CPU0이 먼저 큐에서 빠지는 경우, 실행 큐 잠금 안의 재확인이 한 번의 정상 재등록으로 이어지는지 확인하는 것이다.

### INT59 후속 · 요청 148을 처리하는 도중 대기 태스크가 실행 큐에서 빠진 경우

- 새 실기기 자료는 없었다. `73052f9`의 두 순서를 대조군으로 두고 `python3 -B tools/testing/e470s/check_int59_rpm_sleep.py "$INT59" "$READER59"`로 고정 배포본과 R2에서 경합 한 건을 추가했다.
- [응답 일치](../../../drivers/soc/qcom/rpm-smd.c#L947) 후 [complete](../../../kernel/sched/core.c#L5207)가 done을 0→1로 바꿨다. CPU2는 RPM 목록, 완료 대기열, 태스크 pi_lock을 보유하고 [on_rq를 처음 읽었을 때](../../../kernel/sched/core.c#L3299) 1을 얻었다. 이때 P9_RX까지 남았지만 태스크 상태는 아직 TASK_UNINTERRUPTIBLE이었다.
- 배포 ARM의 try_to_wake_up에서 실행 큐 잠금 호출 **직전**에 CPU2를 보류했다. CPU0은 이미 [대기열 잠금을 놓은 상태](../../../kernel/sched/core.c#L5269)였다. CPU0이 [실행 큐 잠금 아래](../../../kernel/sched/core.c#L4889) on_rq를 1→0으로 바꾸고 다른 태스크로 전환한 뒤 on_cpu=0과 잠금 해제를 확인했다. CPU2가 실행 큐 잠금을 획득한 상태에서는 CPU0이 같은 잠금 안에서 태스크를 내릴 수 없어 그 순서를 강제하지 않았다.
- CPU2가 보류했던 명령부터 실행해 [ttwu_remote](../../../kernel/sched/core.c#L3145)의 잠금 안에서 on_rq=0, 잠금 해제 뒤 결과 0을 읽었다. 일반 경로에서 한 번만 재등록했다. 이 시점에는 done=1, 대기 노드 연결, 상대 태스크 실행 중이었다. 이후 ARM 스케줄러가 원래 스택을 복원하고 대기 노드 제거 1회, done 1→0, 대기 반환과 공급자 0 반환을 확인했다.
- 성공 시 최종 P8·P9 기록은 큐 이탈 전·도중·후 세 순서에서 바이트까지 같았다. CPU 교대 시점, 초기 실행 큐와 상대 스택, SMD·IRQ 전달, 시간·하위 할당·RT 뮤텍스, R2 세션 외곽은 모의했다. 실기기의 물리 RPM 응답, IRQ 도착, 정체 원인은 미확인이다.
- INT49·50 가상보드와 INT55 경로, INT57 기록, INT59 대기·로그 대조는 알려진 INT50 CPU PM 거절 오류를 포함해 기존 기대와 일치했다. 시험과 기록만 변경했다. 다음은 최초 on_rq=0이지만 아직 on_cpu=1인 전환 구간에서 같은 요청의 깨움이 실제 문맥 전환 완료를 기다리는지 확인하는 것이다.

## INT58 · CPU2가 S:7에서 다른 값을 읽었을 때 CPU1의 인계와 반환 구분

기준 `afee50ab43c5` · [빌드 789e5f0e0261](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/789e5f0e02610f421f059b4972d7c03c96afba91) · [고정 입력](vboard_int58.json) · [연결 ARM 대조](check_int58_peer.py)

### 첫 일반 부팅에서 확인한 범위

INT57 재수집 TAR 자체 해시와 빌드가 일치했다. 42~4,645행 한 세션만 사용했다.
2,167~2,177행과 2,239~2,249행에서 RPM 148·149 각각 MATCH, WOKE, ACK 반환 0을 확인했다.
S1 disable과 별도 전압 요청 해제도 각각 2,193·2,255행에서 0을 반환했다.
4,626행은 /init 열기 성공이다. CPU2 큐 등록 E2와 SGIR 쓰기 C2, 소프트웨어 선택 42,
세 시점의 t2, 첫 판독 B2(129), S8_CREDIT 및 4,645행 S8_SIG_OUT까지 확인했다.
130 일치, 수신 IRQ, PID 1 선택·문맥 복원, 대기 복귀와 사용자 실행은 미관측이다.
B2만으로 CPU1의 실제 소유 여부나 보유 시간, 교착, 패닉을 판정할 수 없다.

### 경로 대조와 변경 범위

- [삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/msm-pm.c#L496)는 cpu_count를 증감하며 qcom,allow-synced-levels로 원격 잠금을 조건화한다. 3.4 원복본의 네 DT에서는 해당 속성이 없다.
- [LG G2 CAF](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/cpuidle/lpm-levels.c#L1031)와 이 트리의 lpm_cpu_pre_pc_cb는 클러스터 락 안에서 S:7을 획득하고 로컬 락을 놓는다. 두 소스 모두 원격 해제 책임을 보안 모니터에 둔다. [LG의 호출부](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/power/qcom/msm-pm.c#L224)와 마찬가지로 직접 돌아온 SCM 값은 cpu_suspend의 결과와 다르다. 절전 호출에서 돌아오면 클러스터와 CPU 순으로 정리한다. 펌웨어가 실제로 해제했는지는 이 코드로 알 수 없다.
- 진단 전용이다. CPU1 단일 작성자가 MMU 사용 가능 구간에서 정렬된 32비트 캐시 값에 시도 번호와 단계를 갱신한다. 번호 포화 시 재사용하지 않는다. 이번 경로에서 CPU0 작업자가 CPU2 큐 등록 직후와 완료 통지 후 표본을 비교해 새 S44V9 프레임 끝 두 칸에 기록한다. CPU1 표본 번호와 CPU2 시도 번호는 서로 독립이다. 추가 MMIO 판독, 폴링 루프 기록, 강제 해제, 절전 정책 변경은 없다.
- I1은 준비, U1은 S:7 호출 반환, H1은 인계 콜백 반환 직후로 캐시 정리 전이다. T1/Z1은 H1을 거친 cpu_suspend의 양수/0 반환, G1은 음수 반환이다. N1은 인계 미확인, X1은 시도 변경 또는 추적 만료다. 공백은 미관측이며 값의 관측 시각과 펌웨어 내부 진행은 같다고 가정하지 않는다.

### 모의 및 패키지 확인

```sh
python3 -B tools/testing/e470s/check_int58_peer.py "$IMG57" "$R2_57" "$IMG58" "$R2_58"
```

- 두 IMG에서 직접 복원한 ARM과 각 배포용 CLI로 확인했다. CPU1 인계 후 모니터 직전 보류, 모의 SCM 0/−5 반환, MMU 복원 이후로 연결, 새 시도 시작의 5조건에서 INT57의 30칸은 모두 동일했다. INT58은 H1→H1/T1/T1/Z1/X1로 구분했다. 직접 반환 두 경우는 모두 cpu_suspend_abort를 거쳐 양수 1을 남겼다.
- CPU1 별도 idle 경로에서 다른 코어의 투표 없음/CPU2 투표 유지 각각 취소·복귀·idmap 미준비·조기 복귀를 연속 실행했다. 양쪽 빌드 각 8전이에서 클러스터 투표, 로컬 잠금, 클럭, 타이머 및 PM 통지 정리를 확인했다. INT58의 관측값은 T, Z, G, Z 순서다. 각 빌드에서 SFPB 13조건도 통과했다.
- CPU1·2의 S:7 경합은 코어 교대 실행으로 비교했다. 토큰 유지와 해제 시점, SCM 반환, MMU 복원 지점, 캐시·클럭·시각·IRQ와 작업자 호출 시점은 모의 입력이다. 실제 펌웨어나 동시성, 기기의 패널·부팅 성공을 입증하지 않는다.
- INT58 전용 R2에서 CPU1 공백, 일부 기록 손상, 슬롯 교환, 중복 세션 ID, 다른 부팅과 구버전 혼입을 대조했다. 기본 회귀 107건은 48건 판독과 59건 판정 보류가 기대값과 일치했다. 링 정렬·경계 389건, 분할 칸 128건, CPU PM 거절/재시도와 ARM 진입 회귀를 통과했다.
- 빌드 표식 `I58_AFEE50AB`, 10,108,944바이트. ARM 모듈 17개와 심벌 버전, 기존 부트 레이아웃·설정·램디스크·QCDT 네 조합을 대조했다. 재다운로드 후 동일 바이트와 연결 ARM 결과를 확인했다.
- 다음은 같은 첫 부팅에서 cpu1-at-queue와 cpu1-after-signal을 CPU2의 s7-match, suspend-result, IRQ 및 PID 1 표식과 대조하는 것이다.

## INT57 · 첫 일반 부팅의 S1 응답과 P9 기록 경합

배포 `38081c7e1b9` · [고정 ARM 대조](check_int57_rpm_trace.py) · [INT54 경로 시험](check_rpm_route.py)

INT57 한 수집본과 INT54 두 수집본의 TAR 해시를 각각 확인했다. 각 판독기로 첫 일반 부팅만 골랐다.
INT57과 INT54의 첫 수집본은 1~2,124행에서 세션 ID를 제외하고 비교한 E470D1 이름·값·행 번호
123쌍 중 빌드 표식 한 쌍만 다르다. S1 구간 22개가 모두 일치한다.
끝의 `P9_LOCKED rc=148`은 [RT 뮤텍스 획득 뒤 대기 호출 직전](../../../drivers/soc/qcom/rpm-smd.c#L1468)이다.
148은 요청 번호다. 이 두 세션의 S:7 판정 프레임은 없다.

INT54의 별도 재수집본 첫 4,604행에서 `P9_DATA`(2,120행)와 `P9_TASK`(2,122행)는
[채널 알림과 tasklet](../../../drivers/soc/qcom/rpm-smd.c#L826)을 보여 준다.
두 칸의 숫자는 감시 중인 ID다. 물리 IRQ 수신 코어나 해당 패킷 ID를 뜻하지 않는다.
`P9_RX`(2,124행)는 패킷에서 148을 확인했다는 뜻이다. 대기 목록에서 같은 ID를 찾고
[`complete()`를 호출한 뒤](../../../drivers/soc/qcom/rpm-smd.c#L945) `P9_MATCH`(2,126행)를 기록했다.
그 뒤 `P9_LOOKUP` → `P9_LOCK_IN` → `P9_LOCKED` → `P9_WOKE`(2,134행) → `P8_A_ACK_RET=0` 순이었다.
이는 선행 응답이다. 대기자가 먼저 잠든 다른 순서에도 항상 MATCH가 WOKE보다 일찍 기록된다고 가정하지 않는다.

```sh
python3 -B tools/testing/e470s/check_int57_rpm_trace.py "$INT57" "$R2_57"
```

기존 경로 시험과 달리 이번에는 배포 ARM의 [로그 쓰기](../../../drivers/soc/qcom/e470s_bootdiag.c#L402),
`complete()`와 이미 도착한 완료 신호를 소비하는 대기 경로까지 실행했다.
CPU0이 대기 함수 첫 명령 직전에 멈춘 동안 CPU2의 SMD 처리기와 tasklet을 실행했다.
CPU1이 기록용 잠금을 잡는 구간을 합성했다. 세 경우 모두 같은 완료 객체에서 0→1→0을 확인했고
`msm_rpm_wait_for_ack`가 0을 반환했다.

| 기록용 잠금 경합 구간 | LOCKED 뒤 저장된 P9 표식 |
| --- | --- |
| 없음 | DATA, TASK, RX, MATCH, WOKE |
| 수신부터 MATCH까지 | WOKE |
| 수신부터 WOKE까지 | 없음. 응답 전달 전과 같은 P9 바이트가 남음 |

[P9는 X3·R7 유실 계수 대상에서 제외된다.](../../../drivers/soc/qcom/e470s_bootdiag.c#L432)
판독기에서 세 경우 모두 `loss_observed=false`였다. 이 값으로 P9 보존을 보증하지 않는다.
부트 앞뒤와 TAR 포장, IRQ 전달과 CPU 배치, 채널 스캔과 패킷, RT 뮤텍스, 할당은 모의했다.
실제 잠든 태스크의 깨움, 경합 지속 시간, 이후 전원 요청 정리와 실제 부팅은 검증하지 않았다.
이 대조는 P9 구간의 관측 한계만 보여 주며 실기기 경합이나 로그 전체가 끝난 이유를 확정하지 않는다.
제품 코드는 유지했다.

다음 확인은 별도 수집본의 첫 일반 부팅에서 `P9_MATCH`와 `P9_WOKE`가 비어도
같은 S1 요청의 `P8_A_ACK_RET` 또는 `P7_S1_DIS_RET`이 남는지다.

## INT57 · CPU2 S:7 획득 조건과 첫 판독 분리

기준 `284af0e50df` · 빌드 `38081c7e1b9` · `I57_284AF0E5` · [고정 입력](vboard_int57.json) · [연결 ARM 시험](check_int57_s7.py)

INT56 실기기의 첫 판독 `B2`와 통지 뒤 `t2`만으로는 획득 여부를 구별할 수 없었다.
INT57은 기존 [S:7 읽기](../../../drivers/hwspinlock/msm_remote_spinlock.c#L262)에서
CPU2 요청값 130과 읽은 값이 같아 루프를 빠져나오는 경로에 한해 캐시된 절전 세대를 기록한다.
새 MMIO 접근, 재시도 중 출력, 강제 해제, 대기 한도 변경은 없다.
[기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)의 `S44V8`은 29개 항목 뒤에 CRC가 있는 8바이트 한 칸을 추가한다.

| 같은 절전 시도의 표식 | 판정 |
| --- | --- |
| `s7-first=F2` | 첫 판독이 130이었다. |
| `s7-first=B2`, `s7-match=A2` | 129를 먼저 읽고 재시도에서 130이 일치했다. 완료 통지 뒤 작업자가 이를 기록했다. |
| `s7-match=L2` | `cpu_suspend` 반환 후 CPU2가 같은 세대의 일치를 기록했다. 어느 쪽이 먼저 기록했는지와 실제 획득 시각은 다르다. |
| `s7-match` 공백 | 새 관측이 없다. 첫 판독, `u2` 등 독립 표식을 함께 본다. 작업자가 너무 일찍 읽거나 기록이 먼저 닫혀도 비어 있을 수 있다. |

`A2`와 `L2`는 이 칸에서만 위 의미를 갖는다. 첫 기록이 유지된다.
다른 CPU의 실제 소유권, 보유 시간, 펌웨어 실행, IRQ 수신, PID 1 재개, 사용자 공간 진입은 별도 근거가 필요하다.

```sh
cd tools/testing/e470s
python3 -B check_int56_s7_peer.py "$INT56" "$R2_56"
python3 -B check_int57_s7.py "$INT57" "$R2_57"
```

- 링크된 INT57 ARM에서 주소·토큰·세대 및 첫 성공과 재시도 13조건을 확인했다.
  각 거래의 쓰기, 메모리 장벽, 읽기 순서와 횟수는 유지됐다.
  CPU1의 인계 준비 및 CPU2의 16회 불일치 대조와 두 번째 판독 일치를 비교했다.
  `u2` 게시 전 첫 29칸은 같고 새 칸은 공백과 `A2`로 갈렸다.
  모의 해제 후에는 `L2`가 남았다. 16회는 시험 관찰 범위다.
- 절전 취소와 복귀 각각 네 시점, IRQ 전달과 보류 및 작업자 기록과 PID 1의 기록 종료 순서 네 조합에서 확인했다.
  복귀 시 `Z2` 다음 `L2`가 추가되므로 이 빌드에 한해 두 기록의 순서를 명시적으로 검사했다.
  같은 완료 객체의 0→1→0 소비와 복귀를 확인했다.
  하드웨어 중재, CPU 교대, 캐시, 펌웨어 해제, IRQ 전달 시점은 모의했다.
- 배포 판독기에서 손상·다른 세대·모순 등 6건을 거부했고 후속 부팅의 일치 표식을 제외했다.
  별도 LogKit 재생에서 48건 판독, 57건 판정 보류, 링 배치 373건을 확인했다.
  합성 세대·닫힘 대조는 실제 기기 기록이 아니다.
- ARM 빌드와 17개 모듈, 부트 이미지 재추출, 네 QCDT 선택자, ARM 초기 진입, SAW2와 CPU PM 거절·후정리 회귀를 확인했다.
  설정·램디스크·DT는 INT56과 동일하다. 내려받은 두 파일을 원본과 대조한 뒤 위 INT57 시험을 재실행했다.
  부팅 장애를 설명할 기능 결함은 재현되지 않았다. 동작 변경 없이 진단만 보강했다.

다음 확인은 INT57의 첫 일반 부팅에서 `s7-first`와 `s7-match`를 같은 시도의 `suspend-result`와 대조하는 것이다.

## INT56 · CPU2 첫 판독 B2와 통지 뒤 t2의 판정 한계

기준 `436e179ccab` · 배포 `a2c6befe371` · [연결 ARM 대조](check_int56_s7_peer.py)

TAR의 SHA-256과 INT56 R2의 첫 일반 부팅 판정을 확인했다. 복구 구간을 제외한 1~4,604행에서
세 번의 CPU2 단계 표본은 모두 `t2`였다. 같은 세대의 `B2`는 CPU2가 S:7에 130을 쓰고
첫 판독에서 CPU1 토큰과 같은 129를 읽었다는 뜻이다. [SFPB 루프](../../../drivers/hwspinlock/msm_remote_spinlock.c#L262)는
첫 불일치에 재시도한다. `B2`로 현재 보유자, 실제 반복 횟수나 대기 시간을 알 수 없다.
`S8_SIG_OUT` 이후 작업자가 읽은 단계도 `t2`였지만 IRQ 수신, PID 1 문맥 복원 및 대기 반환은 미관측이다.

[클러스터 콜백](../../../drivers/cpuidle/lpm-levels.c#L1120)은 클러스터 잠금을 잡은 상태에서
S:7을 얻고 클러스터 잠금만 푼다. [CPU별 전원 전환 함수](../../../drivers/power/qcom/msm-pm.c#L219)는
콜백이 반환하면 캐시 처리 분기를 거쳐 SCM 호출로 진행한다. 이 경로에서 S:7 해제는 보안 모니터의
역할로 명시돼 있다. 실기기 CPU1이 이 순서를 거쳤는지, 실제로 해제했는지는 해당 기록으로 확인할 수 없다.

모의 CPU1에서 배포 ARM의 `msm_pm_collapse`부터 첫 SCM 호출 입구까지 실행했다.
클러스터 잠금을 푼 뒤에도 모델의 S:7 값은 129였다. CPU2의 첫 판독 뒤 해제 시점과
표본 시점을 달리해 아래 세 경우를 대조했다.

| 작업자가 다시 관측한 시점 | 첫 판독 | 통지 뒤 단계 | 첫 실기기와 일치한 판독 칸 |
|---|---|---|---|
| 두 번째 판독 130, 잠금 함수 반환 후 단계 기록 전 | B2 | t2 | 29/29 |
| 16회 연속 129, 다음 재시도 전 | B2 | t2 | 29/29 |
| 두 번째 판독 130, 단계 기록 후 클러스터 잠금 해제 전 | B2 | u2 | 28/29 |

첫 두 합성 프레임은 232바이트가 같았다. 실기기와는 세션별 CRC를 제외한 판독값을 비교했다.
코어 교대, 큐·송신 사건, MMIO 중재, 캐시 처리, 펌웨어 해제와 TAR 외피는 모의했다.
16회는 시험 범위이며 실제 대기 시간과 대응하지 않는다. 모든 경우 표본 이후 모의 취소 경로를 완료했다.
실기기 교착이나 펌웨어 결함은 입증되지 않았다. 커널과 판독기는 그대로 유지했다.

```sh
python3 -B tools/testing/e470s/check_int56_s7_peer.py "$INT56_IMG" "$INT56_R2"
```

INT56 ARM에서 잠금 함수 반환 PC는 `0xc074866c`, CPU2의 단계 갱신은 `0xc074868c`,
클러스터 잠금 해제 호출은 `0xc0748694`다. 반환과 갱신 사이 별도의 LogKit 기록은 없다.
다음은 하드웨어 입출력이나 재시도 루프를 추가하지 않고 성공 판독 여부만 구분할 수 있는지 검토하는 것이다.

## INT56 · 같은 H2 표본에서 절전 함수 반환만 다른 경우

기준 `8a5bd8de54f` · [ARM 및 R2 대조](check_int56_result.py) · [호출자](../../../drivers/power/qcom/msm-pm.c#L296)

새 INT55·56 실기기 기록은 확인되지 않았다. 기존 시험은 반환 전 표본을 R2로 읽고,
이후의 반환값은 ARM 기록 바이트로만 확인했다. 이번에는 같은 `F2`와 `phase-after-signal=H2`를
유지한 채 24번 칸이 기록된 직후의 프레임을 배포 INT56 R2로 판독했다.

* `cpu_suspend()` 직후 ARM r0를 읽었다. 다음 25번 칸을 쓰기 전 관측한 두 프레임은
  24번 칸의 표식과 CRC만 달랐다. 모의 SCM에서 되돌아온 취소 경로는 1과 `T2`,
  MMU 복구 이후부터 재개한 경로는 0과 `Z2`였다. 두 경우 모두 판독기가 `H2`와
  `suspend-result`를 구별했고, IRQ 수신·PID 1 복원·완료 대기 반환·사용자 실행은 미관측으로 남았다.
* 인계 시점, 펌웨어 동작, 코어 교대, TAR와 첫 부팅 외피는 합성했다. H2를 물리 복귀로,
  공백을 정지로 해석할 수 없다. 이 대조에서 제품이나 판독기 결함은 재현되지 않았다.
  INT49·50 기본 검사는 기존 INT50 CPU PM 거절 오류를 포함한 기준선을 별도로 재현했다.

```sh
python3 -B tools/testing/e470s/check_int56_result.py "$INT56_IMG" "$INT56_R2"
```

다음은 동일한 H2에서 PID 1 문맥 복원 기록 `S8_SWITCH`와 `stop-return`을 독립적으로 구분하는지 확인한다.

## INT56 · 완료 통지 뒤 같은 절전 시도의 CPU2 단계 확인

기준 `f7a198a26e0` · 빌드 `a2c6befe371` · `I56_F7A198A2` · [고정 입력](vboard_int56.json) · [연결 ARM 비교](check_int56_phase.py)

신규 INT55 실기기 기록이 없어 모의 실행으로 관측 범위를 확인했다. 새 기능 결함은 재현하지 못했다.
기존 작업자가 완료를 알리고 `S8_SIG_OUT` 기록을 시도한 뒤 기존 CPU2 단계 변수를 한 번 더 읽는다.
같은 시도의 단계만 `S44V7`의 마지막 8바이트 칸에 기록한다. S:7 획득이나 전원 전환 중에는
새 출력을 추가하지 않았다. 펌웨어·클럭·IRQ·스케줄러·잠금 정책은 그대로다.

* 같은 `t2 t2`와 첫 판독을 고정해도 작업자의 새 표본 `phase-after-signal`은 달라질 수 있다.
  `t2`는 S:7 요청 직전 단계가 마지막으로 보였다는 뜻이다. `u2`는 잠금 함수 반환 후 클러스터 잠금 해제 전,
  `H2`는 인계 준비 콜백 반환 후 최종 캐시 처리 전을 가리킨다. `H2`만으로 펌웨어 실행을 입증할 수 없다.
  `X2`는 세대 불일치다. 공백은 미관측이며 PID 1이 먼저 기록을 닫아도 생긴다.
* INT55와 INT56 각각 12개 관측 조건과 48회 전이를 대조했다. 첫 판독 일치·불일치 각각에
  작업자 관측 시점 3개와 이후 취소·복귀 2개를 조합했다. 기존 2종이 6종으로 구분됐다.
  표본 이후의 취소와 복귀는 그 표본만으로 구분할 수 없어 `suspend-result`를 따로 본다.
  CPU 교대, 다른 코어의 토큰, 펌웨어와 IRQ 전달은 모의 입력이다.
* 실제 ARM 완료 경로 4개에서 IRQ 전달·보류와 기록·종료 순서를 교차했다. 모두 완료값이
  0→1→0으로 바뀌었고 `W2`, `S8_WAIT_OUT`, `S6_STOP_RET=0`이 남았다. 작업자가 먼저 기록하면
  `F2 D2`, PID 1이 먼저 닫으면 두 칸 모두 공백이었다. 물리 IRQ 수신과 사용자 모드 실행은 별개다.
* r00/r03과 두 칩의 네 선택 조합에서 부트 헤더·DT·설정·램디스크 대조 및 ARM 초기 진입을 확인했다.
  ARM 모듈 17개와 심벌 버전, SAW2와 CPU PM 거절·재시도도 확인했다. 링 경계 365건 중
  두 쓰기가 경계를 가르는 경우 116건을 포함했다. LogKit 첫 부팅 판독 103건은 정상 판독 48건,
  모호하거나 잘못된 입력 거부 55건이었다. 별도로 다른 세대·불완전 칸과 후속 부팅 혼입을 대조했다.
  IMG와 R2를 다시 내려받아 원본 바이트와 대조하고 연결 ARM 비교를 재실행했다.

재실행은 아래 네 파일을 순서대로 전달한다. Python 3과 Unicorn 2.1.4를 사용했다.

```sh
python3 -B tools/testing/e470s/check_int56_phase.py "$INT55_IMG" "$INT55_R2" "$INT56_IMG" "$INT56_R2"
python3 -B "$INT56_R2" E470S-logs.tar
```

다음은 첫 일반 부팅에서 같은 세대의 `s7-first`와 `phase-after-signal`을
`resumed`, `S8_SWITCH`, `stop-return` 및 `U5_TID`와 각각 대조하는 것이다. 실기기 부팅은 미확인이다.

## INT55 · 신호 페이지 등록 결과와 다음 관측 지점

기준 `be897ae2aff` · [시험](check_int55_sigpage.py) · [신호 페이지](../../../arch/arm/kernel/process.c) · [ELF 호출자](../../../fs/binfmt_elf.c)

새 INT55 실기기 로그는 확인되지 않았다. 배포 ARM `53fcda67a39d`의 BSS 정상 경로에서 이어서
`arch_setup_additional_pages()` 본체와 0xc0243f00의 반환 분기를 실행했다. 신규 14건이 통과했다.

* ARM 6건에서 새 페이지와 기존 페이지를 사용한 정상 2건만 `mm->context.sigpage`를 한 번 기록했다.
  페이지 확보 실패는 잠금 호출 전에 반환했다. 주소 탐색 실패는 등록을 호출하지 않았다.
  등록 실패 2건을 포함해 잠금 요청이 있었던 모든 경로에서 해제 요청이 한 번씩 있었다.
  페이지·주소·등록·세마포어와 신호 전달은 모의했다. 실제 매핑과 잠금 경합을 검증하지 않았다.
* 성공 분기 0xc0243f2c에서 멈췄다. 이때 보존 기록은 함수 진입 전과 같았다.
  네 실패 모두 `E5_ELF_RET=-12`까지 BSS 할당 실패와 같은 바이트가 남았다.
  오류 기록 직전에 잘리면 성공과 구분할 수 없다. `E5_LOADS_OUT`만으로 신호 페이지 등록을 판정할 수 없다.
* R2 CLI 8건은 잘림·한 줄 누락 2건, 별도 합성 `E5_TABLES_RET` 2건, 후속 부팅 혼입 4건이다.
  다음 표식은 0xc024437c의 테이블 생성 반환 기록이다. 같은 실행에서 이 지점에 도달하려면
  신호 페이지 등록 오류 분기를 통과해야 한다. 테이블 생성이나 권한 처리, 사용자 실행은 시험하지 않았다.

기존 216건은 직전 출력과 바이트 단위로 일치했다. 별도 INT49/50 기본 가상보드에서 각 4개 DT 조합과
INT50의 기존 CPU PM 거절 오류를 확인했다. 커널과 판독기는 그대로 유지했다.

```sh
python3 -B tools/testing/e470s/check_int55_sigpage.py "$INT55" "$R2"
```

다음은 CPU2 S:7 이후 인계 경계와 PID 1 재개를 같은 첫 부팅에서 구분할 수 있는지 확인한다.

## INT55 · 헤더 순회 후 BSS 준비와 오류 위치 판정

기준 `96493cf7b0f` · [고정 입력](vboard_int55.json) · [ARM 및 R2 시험](check_int55_bss.py) · [ELF 처리](../../../fs/binfmt_elf.c) · [메모리 요청](../../../mm/mmap.c) · [ARM 추가 페이지](../../../arch/arm/kernel/process.c).

새 INT55 실기기 로그는 확인되지 않았다. 배포 ARM `53fcda67a39d`에서 원본 `/init`의 두 번째
세그먼트가 끝난 뒤 `E5_LOADS_OUT=0`부터 `arch_setup_additional_pages()` 입구까지 새 표식은 없다.
이 표식만 남으면 BSS 준비 전과 완료 후, 오류 보고 직전의 꼬리 잘림을 구분할 수 없다.

| 격리 시험 | 실제 ARM에서 관찰한 경로와 기록 |
| --- | --- |
| 정상 | `set_brk(0xcb684, 0xcf834)`가 `vm_brk(0xcc000, 0x4000)`를 요청했다. 두 brk 필드가 0xd0000으로 바뀌고 함수가 0을 반환했다. 이후 `padzero`가 호출됐고 원본에서 복사한 모의 페이지의 앞 1,668바이트는 보존됐다. 끝 2,428바이트는 각각 한 번씩 0으로 채워졌다. |
| 할당 실패 | `do_brk`에 −12를 돌려주면 두 필드를 유지한 채 `set_brk`가 −12를 반환했다. `padzero`에 들어가지 않고 오류 처리 후 `E5_ELF_RET=-12`가 남았다. |
| 끝부분 초기화 실패 | `__clear_user_std`에 미처리 길이 1 또는 2,428을 돌려주면 `padzero`가 −14를 반환했다. 두 로그는 `E5_ELF_RET=-14`까지 동일했다. 남은 길이는 복원할 수 없다. |
| BSS 이후 실패 | `padzero` 성공 후 `arch_setup_additional_pages`에서 −12를 돌려줘도 앞선 할당 실패와 로그가 바이트 단위로 같았다. `E5_ELF_RET=-12`만으로 실패 지점을 특정할 수 없다. |

신규 **13건**은 위 5개 ARM 조건과 CLI 잘림·누락 4건, 후속 부팅 혼입 4건이다.
두 번째 `E5_MAP_OK`와 `E5_LOADS_OUT`이 모두 빠지면 BSS 할당 실패 기록이 두 번째 매핑 실패 기록과도 같았다.
고정 R2 CLI는 첫 부팅 기록만 반환했다. 커널과 판독기는 변경하지 않았다.

[기존 합성 태스크와 매핑 반환](check_int55_loads.py)을 이어받았다. 연결된 ARM의 `set_brk`,
`vm_brk`, `padzero`, 정상 [페이지 끝 초기화](../../../arch/arm/lib/clear_user.S), 호출자 분기 및 기록 코드를 실행했다.
세마포어 동작, `do_brk`의 메모리 할당 결과, 초기화 실패 시 미처리 길이, 신호 전달과 추가 페이지 오류는 모의했다.
실제 MMU·파일 매핑, 사용자 코드 실행과 기기 부팅은 미검증이다.

기존 **203건**의 출력은 직전과 바이트 단위로 일치했다. 별도 INT49/50 가상보드 기본 검사는
각각 4개 DT 조합을 확인했고 INT50의 기존 CPU PM 거절 오류를 재현했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 check_resume_wait.py 기존 출력
python3 -B tools/testing/e470s/check_int55_bss.py "$INT55" "$R2"
for part in loads stack_map flush phnum format copy
do
    python3 -B "tools/testing/e470s/check_int55_${part}.py" "$INT55" "$R2"
done
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

다음은 `arch_setup_additional_pages()` 내부의 신호 페이지 준비·등록 결과와 호출자 복귀 경계다.

## INT55 · 두 번째 PT_LOAD 반환과 프로그램 헤더 순회 완료

기준 `a8fdfacf642` · [고정 입력](vboard_int55.json) · [ARM 및 R2 시험](check_int55_loads.py) · [ELF 호출 순서](../../../fs/binfmt_elf.c).

새 INT55 실기기 로그는 확인되지 않았다. 배포 ARM `53fcda67a39d`와 원본 램디스크 `/init`에서
프로그램 헤더 6개 중 인덱스 0과 1이 `PT_LOAD`다. 같은 부팅의 R2 출력에서 매핑은
`elf_maps`, 순회 완료는 `sync.E5_LOADS_OUT`으로 확인한다.

| 관측 | 이 입력에서 확인한 범위 |
| --- | --- |
| `E5_MAP_IN rc=1` | 0xc024394c에서 두 번째 헤더의 인덱스를 기록한다. 정상 주소와 −12, −5 모두 여기까지 같은 바이트가 남았다. |
| `E5_MAP_OK rc=1` | 두 번째 반환 주소가 오류 검사를 통과했다. 0xc02439bc에서 기록한 뒤에 이 헤더의 크기 검사와 주소 계산이 이어진다. 나머지 헤더 4개 순회 중에는 로그가 그대로였다. |
| `E5_LOADS_OUT rc=0` | 인덱스가 6에 도달한 뒤 0xc0243af8에서 기록했다. 두 번째 매핑의 두 줄이 모두 사라져도 이 표식이 같은 실행에 남으면 순회 완료를 확인할 수 있다. 이후 `set_brk()` 입구까지 기록은 동일했다. |

신규 **16건**이 통과했다. ARM 호출자 3건에서 첫 매핑 정상 반환을 공통으로 두고 두 번째
`elf_map()`의 반환만 모의했다. 정상 주소는 0xc0000이었고 두 오류는 각각 `E5_ELF_RET`에
그대로 전달됐다. 오류 경로에서는 두 번째 `E5_MAP_OK`와 `E5_LOADS_OUT`이 모두 없었다.
CLI 대조 13건은 꼬리 잘림 3건, 한두 줄 누락 6건, 후속 부팅 혼입 4건이다.
R2는 남은 인덱스를 보존하고 다음 부팅을 제외했다. 완료 표식이 없다는 사실만으로 순회 중단을 단정할 수 없다.

기존 [첫 매핑 시험](check_int55_stack_map.py)의 합성 태스크와 파일 입력을 이어받았다.
ARM 명령으로 두 번째 요청 인자, 반환 분기, 오류 정리, 인덱스 순회와 기록을 확인했다.
신호 전달과 매핑 반환은 모의했다. 정상 경로는 `set_brk(0xcb684, 0xcf834)` 입구에서 멈췄다.
실제 MMU·파일 매핑, BSS 준비, 사용자 실행과 실기기 부팅은 미검증이다. 커널과 판독기는 유지했다.

기존 **187건**(105·27·15·13·12·15)의 출력이 직전과 바이트 단위로 일치했다.
별도 INT49/50 기본 가상보드는 각각 4개 DT 조합을 확인했고 INT50의 기존 CPU PM 거절 오류를 재현했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 check_resume_wait.py 기존 출력
python3 -B tools/testing/e470s/check_int55_loads.py "$INT55" "$R2"
for part in stack_map flush phnum format copy
do
    python3 -B "tools/testing/e470s/check_int55_${part}.py" "$INT55" "$R2"
done
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

다음은 `E5_LOADS_OUT` 이후 BSS 준비에서 `set_brk()` 반환과 `padzero()` 진입을 구분할 수 있는지 확인한다.

## INT55 · 인자 스택 반환과 첫 PT_LOAD 요청 구분

기준 `6dc0cc08901e` · [배포 입력](vboard_int55.json) · [ARM 및 R2 시험](check_int55_stack_map.py) · [호출 순서](../../../fs/binfmt_elf.c) · [인자 스택](../../../fs/exec.c).

새 INT55 실기기 자료는 확인되지 않았다. 배포 ARM `53fcda67a39d`에서 원본 램디스크 `/init`의
첫 프로그램 헤더는 `PT_LOAD`이고 인덱스는 0이다. 고정 R2 CLI는 같은 부팅의 `sync`와
`elf_maps`를 따로 반환한다. `last_pid1_path`만 보면 첫 매핑 기록을 놓칠 수 있다.

| INT55 ARM 호출 순서 | 같은 실행에서 확인할 수 있는 범위 |
| --- | --- |
| 0xc0243780 → 0xc024379c | `setup_arg_pages()` 반환값이 `E5_STACK_RET`에 남는다. 앞선 초기 스택의 `S6_STACK_RET`과 구분한다. |
| 0xc02437a0 → 0xc02437b0 | 음수면 오류 처리로 간다. −12와 −14 모두 첫 매핑 요청 없이 같은 오류가 `E5_ELF_RET`까지 전달됐다. |
| 0xc024394c → 0xc0243974 | `E5_MAP_IN rc=0`은 이 스택 오류 분기를 통과했다는 근거다. 0은 헤더 인덱스다. 기록 직후부터 `elf_map()` 입구까지 보존된 바이트가 같아 호출 완료 여부는 알 수 없다. |
| 0xc0243978 → 0xc02439bc | 반환 주소가 `BAD_ADDR` 검사를 통과해야 `E5_MAP_OK rc=0`이 남는다. 이 한 세그먼트의 결과만 가리킨다. |

신규 **15건**을 통과했다. ARM 호출자 4건은 첫 매핑 정상 주소와 −12, 스택 −12와 −14를 대조했다.
CLI의 꼬리 잘림 4건과 줄 누락 4건에서 정상 주소와 매핑 −12의 기록이 `E5_MAP_IN`까지 같았다.
`E5_STACK_RET`과 `E5_MAP_IN`을 모두 잃으면 스택과 매핑에서 각각 발생한 −12의 남은 기록이
동일했다. `E5_ELF_RET=-12`만으로 원인 위치를 특정할 수 없다. 다음 부팅 혼입 3건에서 첫 시도만 판독했다.

실제 배포 ARM의 ELF 호출 분기, 인자 구성, 기록 함수와 오류 정리 순서를 실행했다.
기존 합성 태스크와 파일 입력에 ARMv7 CPU 유형, 고정 난수, `setup_new_exec`을 모의했다.
`setup_arg_pages`의 반환과 스택 위치, `elf_map` 반환, 신호 전달은 모의했다. 실제 MMU·페이지 이동,
파일 매핑, 사용자 코드 실행과 기기 부팅은 미검증이다. 커널과 판독기는 변경하지 않았다.
기존 172건(105·27·15·13·12)의 출력은 직전과 바이트 단위로 일치했다.
별도 INT49/50 기본 가상보드는 각 4개 DT 조합을 확인했고 INT50의 기존 CPU PM 거절 오류를 재현했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 check_resume_wait.py 기존 출력
python3 -B tools/testing/e470s/check_int55_stack_map.py "$INT55" "$R2"
for part in flush phnum format copy
do
    python3 -B "tools/testing/e470s/check_int55_${part}.py" "$INT55" "$R2"
done
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

다음은 첫 `E5_MAP_OK` 이후 두 번째 `PT_LOAD` 결과와 `E5_LOADS_OUT` 사이의 판정 범위다.

## INT55 · flush_old_exec 진입 전 기록과 실제 반환 분리

기준 `ce92234d5f2` · [고정 입력](vboard_int55.json) · [ARM 및 R2 시험](check_int55_flush.py) · [ELF 호출자](../../../fs/binfmt_elf.c) · [실행 환경 전환](../../../fs/exec.c).
새 INT55 실기기 자료는 확인되지 않았다. 배포 ARM `53fcda67a39d`와 고정 LogKit R2의 신규 12건이
통과했다. 기존 105·27·15·13건의 출력은 직전 결과와 각각 바이트 단위로 일치했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_flush.py "$INT55" "$R2"
for part in phnum format copy
do
    python3 -B "tools/testing/e470s/check_int55_${part}.py" "$INT55" "$R2"
done
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

변경하지 않은 램디스크 `/init`의 프로그램 헤더 6개를 순회했다. `PT_INTERP`가 없는 이 입력에서
0xc0243660의 `E5_FLUSH_IN=0` 기록이 0xc024369c의 함수 호출보다 먼저다. 실제 ARM 함수 입구
0xc020779c와 반환 직후 0xc02436a0까지 보존 로그 바이트는 같았다. 0xc02436b8에서
`E5_FLUSH_RET`을 기록한 뒤 0xc02436c0에서 분기한다. 진입 표식만 남은 로그로 함수 실행이나 정지를 확정할 수 없다.

| 시험 | 건수 | 확인 결과 |
| --- | ---: | --- |
| 공유·단독 신호 처리표 | 2 | 공유 시 새 표를 얻고 단독 시 기존 표를 유지했다. 둘 다 모의 태스크가 새 mm을 인계받고 반환값 0으로 성공 분기 입구에 도달했다. |
| 공유 처리표 할당 실패 | 1 | 기존 표와 mm 상태를 보존한 채 정리 분기로 갔다. `E5_FLUSH_RET`, `E5_ELF_RET`, `E5_HANDLER_RET`, `INIT_EXEC`가 모두 −12였다. |
| 꼬리 잘림과 한 줄 누락 | 5 | 성공·실패 모두 진입 표식까지 동일했다. 반환 한 줄만 빠지면 뒤의 ELF 오류로 실패 위치를 정할 수 없다. |
| 다음 부팅과 순서 역전 | 4 | 후속 부팅 세 건의 표식을 첫 부팅에서 제외했고, 역순 입력은 `UNKNOWN`으로 거부했다. |

[PID 1 생성](../../../init/main.c)의 `CLONE_SIGHAND`를 참고했다. 단일 스레드, 신호 처리표 참조 수 2 또는 1,
기존 사용자 mm이 없는 태스크와 빌린 active_mm은 합성 조건이다. 실제 배포 ARM의 헤더 순회,
함수 본체와 반환 분기를 실행했다. VFS·할당·해제, 타이머 정리, 잠금과 CPU 번호, 실행 파일 등록,
mm_release, 하드웨어 문맥 전환, 주소 배치와 flush_thread 등 외부 호출은 모의했다.
실제 MMU 전환·잠금 경합·세그먼트 매핑·사용자 모드 진입·기기 부팅은 미검증이다.
고정 가상보드에서 기존 INT50 CPU PM 거절 오류가 예상대로 재현됐다.

다음은 전환 성공 이후 `setup_arg_pages` 반환과 첫 `E5_MAP_IN` 사이의 관측 범위다.

## INT55 · 프로그램 헤더 읽기와 E5_PHNUM의 의미

기준 `ade6ddf2950` · [배포 입력](vboard_int55.json) · [ARM 및 R2 시험](check_int55_phnum.py) · [실제 ELF 경로](../../../fs/binfmt_elf.c).
새 INT55 실기기 로그는 확인되지 않았다. 배포 ARM `53fcda67a39d`와 해시 고정 R2 CLI에서 신규 13건이
통과했다. 기존 105건, 27건, 15건의 출력은 각각 직전과 바이트 단위로 일치했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_phnum.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_format.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_copy.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

정상 램디스크의 `/init`에서 `E5_READ_RET=128`은 처음 읽은 바이트 수다. 이후 별도로
오프셋 52에서 32바이트짜리 프로그램 헤더 6개를 요청한다. 배포 ARM은 0xc0243490에서
읽기 반환과 요청 길이를 비교한다. 두 값이 같으면 PID 1 진단 경로에서 0xc02434bc의
기록 호출에 `e_phnum`을 전달한다. 따라서 같은 실행의 `E5_PHNUM=6`은 192바이트를 모두
읽었다는 근거이며, 값 6은 프로그램 헤더의 총개수다. 세그먼트 매핑과 사용자 모드 진입은 그 뒤다.

| 시험 | 건수 | 결과 |
| --- | ---: | --- |
| 192바이트 반환 | 1 | `E5_PHNUM=6`을 기록하고 프로그램 헤더 순회 전에 시험을 멈췄다. |
| 191, 32, 0바이트 반환 | 3 | `-EIO`로 변환됐다. `E5_ELF_RET`, `E5_HANDLER_RET`, `INIT_EXEC` 모두 −5였다. |
| −5, −4 오류 반환 | 2 | 원래 오류를 유지했다. −5를 직접 반환한 전체 로그는 세 짧은 읽기와 같았다. |
| 꼬리 잘림, 진입 한 줄 누락 | 3 | `E5_ELF_IN`까지만 남기면 모든 접두부가 같았다. 오류 반환까지만 남은 경우와 진입 줄 없이 개수만 남은 경우도 분리했다. |
| 후속 부팅 혼입, 순서 역전 | 4 | 후속 시도 세 건을 첫 기록에서 제외했다. 진입보다 먼저 나온 개수는 `UNKNOWN`으로 거부했다. |

정상 파일을 메모리에서만 읽었다. 형식 선택과 자원 제공은 기존 격리 환경으로 모의했고
실제 ARM 헤더 검사와 `kernel_read`를 실행했다. `vfs_read`의 요청과 반환, 오류 때의 두 해제
호출 순서를 검증했다. 반환 길이만큼 원본을 제공했고 파일 내용은 바꾸지 않았다.
로그 잘림과 혼입은 합성했다. 물리 저장장치, 실제 적재와 부팅은 검증하지 않았다.
기본 가상보드에서 기존 INT50 CPU PM 거절 오류도 예상대로 재현됐다.

다음은 정상 헤더 순회 후 `E5_FLUSH_IN`과 `flush_old_exec` 반환을 구분하는 시험이다.

## INT55 · 형식 탐색과 ELF 처리기 입구의 오류 분리

기준 `ac549a458a0` · [배포 입력](vboard_int55.json) · [형식 시험](check_int55_format.py) · [형식 탐색](../../../fs/exec.c) · [ELF 처리](../../../fs/binfmt_elf.c).
새 INT55 실기기 수집본은 확인되지 않았다. `53fcda67a39d` 배포 ARM과 해시 고정 LogKit R2 CLI로
신규 15건을 검증했다. 기존 105건과 27건의 출력은 각각 직전 결과와 바이트 단위로 일치했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_format.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_copy.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

| 시험 | 건수 | 첫 일반 부팅에서 구분한 내용 |
| --- | ---: | --- |
| 탐색 단계에서 −12 반환 또는 ELF 첫 할당 실패 | 2 | 두 경우 모두 `E5_HANDLER_RET=-12`, `INIT_EXEC=-12`로 끝났다. ELF 경유 시에만 `E5_ELF_IN=0`, `E5_ELF_RET=-12`가 추가됐다. |
| 꼬리 잘림 및 개별 표식 누락 | 6 | 탐색 직전, ELF 진입, ELF 반환, 탐색 반환의 네 종료점과 ELF 두 줄 중 한 줄씩 빠진 경우를 구별했다. |
| 다음 부팅에만 ELF 또는 오류 반환 | 2 | 후속 부팅 표식을 제외했다. |
| CLI 전용 합성 대조 | 5 | 단일 구간 매핑, 레지스터 준비, 커널 반환, 사용자 표식을 분리했다. 사용자 표식이 커널 반환보다 빠르면 `UNKNOWN`으로 거부했다. |

같은 모의 입력에서 두 ELF 표식을 모두 빼면 ELF 호출 전 오류와 전체 바이트가 같았다.
`E5_HANDLER_IN`은 `search_binary_handler` 호출 직전까지, `E5_ELF_IN`은 첫 메모리 할당과 헤더 검사 전까지의 증거다.
−12만으로 오류 위치를 특정할 수 없다. `E5_MAP_OK` 한 건은 한 구간의 매핑 성공,
`E5_REGS`는 시작 레지스터 준비를 뜻한다. `INIT_EXEC=0` 뒤에도
[PID 1 기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)가 [set_tid_address](../../../kernel/fork.c)에서 남기는
`U5_TID` 같은 사용자 모드 근거가 따로 필요하다.

배포 램디스크의 원래 `/init` 첫 128바이트를 메모리에서만 사용했다. 기존 모의 MM·VFS·복사 환경에서
실제 ARM 호출자를 형식 탐색 입구까지 실행했다. 형식 선택과 오류 전달은 모의했고 정책 검사는 시험하지 않았다.
ELF 쪽은 연결된 `load_elf_binary`를 별도 호출해 첫 104바이트 할당에 NULL을 돌려줬다.
그 뒤 −12 반환과 기록, 호출자의 오류 분기와 `run_init_process` 반환 기록은 ARM에서 실행했다.
실제 ELF 매핑, 사용자 코드 실행 및 기기 부팅은 검증하지 않았다. 고정 INT49/50 기본 검사에서는
기존 INT50 CPU PM 거절 오류가 예상대로 재현됐다.

다음은 정상 램디스크 헤더로 첫 할당 성공 후 `E5_PHNUM`이 기록되는 시점과 프로그램 헤더 읽기 반환을 구분하는 것이다.

## INT55 · 헤더 읽기 뒤 문자열 복사와 바이너리 형식 탐색

기준 `49fc8c8521b` · [고정 입력](vboard_int55.json) · [신규 시험](check_int55_copy.py) · [호출자](../../../fs/exec.c) · [PID 1](../../../init/main.c) · [ELF](../../../fs/binfmt_elf.c).
새 INT55 실기기 로그는 확인되지 않았다. 배포 빌드 `53fcda67a39d`의 ARM 명령과 해시 고정
LogKit R2 CLI로 신규 27건과 기존 105건을 따로 검증했다. 커널 및 판독기는 그대로다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_copy.py "$INT55" "$R2"
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

`E5_MM_RET` 쓰기만 실패한 첫 부팅에서 읽기 반환을 128, 4, 0으로 각각 모의했다.
실제 ARM 호출자는 파일명, 환경변수, 인자 순으로 복사한다. 각 복사 호출 뒤의 반환을
0xc02084ac, 0xc02084cc, 0xc02084e4에서 관찰했다.

| 조건 | 건수 | 최초 부팅에서 남은 증거 |
| --- | ---: | --- |
| 세 복사 성공 | 3 | 스택 문자열과 순서를 확인했다. `E5_HANDLER_IN rc=0`은 일반 탐색 호출 직전의 고정값이다. |
| 위치별 인자 페이지 미확보 | 9 | 첫 실패에서 복사가 끝나고 `INIT_EXEC=-7`이 남았다. |
| 위치별 복사 미완료 | 9 | 복사 함수가 남은 바이트 수를 받으면 `INIT_EXEC=-14`가 남았다. |
| 읽기 직후 잘림 | 3 | 같은 읽기 결과에서 성공과 여섯 실패의 기록 접두부가 바이트 단위로 같았다. |
| 다음 부팅에만 탐색 또는 오류 | 2 | 첫 부팅은 `E5_READ_RET`까지만 판정했다. |
| 탐색과 읽기 표식 역순 | 1 | CLI가 `UNKNOWN`으로 거부했다. |

각 오류값에서 세 실패 위치의 전체 로그가 동일했다. 오류값만으로 위치를 고를 수 없고,
잘린 기록으로 복사 실패를 확정할 수도 없다. 성공 경로는 0xc02084fc의 기록 호출 뒤
0xc0208500에서 멈춘 다음 `search_binary_handler` 입구까지 진행해 기록이 같음을 확인했다.
형식별 함수 호출은 그 뒤다. `E5_ELF_IN`도 ELF 처리기 입구까지만 증명한다.
ELF 적재와 사용자 모드 실행은 별도 근거가 필요하다.

초기 레지스터·호출 프레임과 기본 인자, MM 및 VFS 결과, 페이지 제공·매핑·캐시·정리,
스케줄링 보조 호출과 실패 시 미복사 바이트 수는 모의했다. 인자 개수 계산과 복사 루프,
오류 분기, 실패 후 `run_init_process`로의 반환과 기록은 배포 ARM으로 실행했다.
TAR와 꼬리 잘림은 합성했다. 실제 하드웨어와 파일시스템 동작은 검증하지 않았다.
고정 INT49/50 기본 검사에서 기존 INT50 CPU PM 거절 오류도 예상대로 재현됐다.

다음은 형식 탐색이 ELF 호출 전에 반환하는 경우와 `E5_ELF_IN` 직후 반환하는 경우의 기록 비교다.

## INT55 · MM 반환 로그가 없을 때 헤더 읽기 결과로 확인할 수 있는 범위

기준 `92116aac2dc` · [배포 입력](vboard_int55.json) · [ARM 및 CLI 시험](check_int55_reader.py) · [호출부](../../../fs/exec.c).
새 INT55 실기기 수집본은 확인되지 않았다. 배포 빌드 `53fcda67a39d`의 ARM 코드와
해시 고정 LogKit R2 CLI에서 신규 12건과 기존 93건이 통과했다. 커널과 판독기는 그대로다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

같은 PID 1 실행에서 `E5_READ_RET`이 남았다면 `bprm_mm_init`은 0을 반환했고
두 인자 개수 검사도 통과했다. 빠진 `E5_MM_RET`의 값을 로그에서 직접 읽은 것은 아니다.
기록값은 `prepare_binprm`의 반환이다. 이 함수는 읽기 전에 오류를 반환할 수도 있다.

| 합성 조건 | ARM과 R2에서 확인한 결과 |
| --- | --- |
| 읽기 반환 128, 4, 0 | 오프셋 0에 128바이트를 요청했다. 각 반환값이 유지되며 모두 `copy_strings_kernel` 입구에 도달했다. 0은 읽은 바이트가 없다. |
| 읽기 반환 −5, −13 또는 읽기 전 `f_op` 없음 | 세 경우 모두 오류 정리로 분기했다. 읽기 전 −13과 읽기 후 −13의 전체 기록이 동일했다. |
| MM −12 또는 준비 함수 입구에서 관측 종료 | 앞쪽은 `out_file`로 분기했다. 양쪽 다 읽기 표식이 없다. 입구까지의 바이트는 읽기 이후 기록을 자른 접두부와 같다. |
| 후속 부팅에만 128 또는 −5 | 첫 부팅에 두 값 모두 섞이지 않았다. |
| CLI 입력에서 스택 결과도 생략 또는 순서 역전 | 전자는 128을 유지했다. 후자는 스택 결과보다 앞선 읽기를 `UNKNOWN`으로 거부했다. |

모의 CPU3이 기록 잠금을 보유한 동안 `do_execve`의 0xc020842c부터 MM 결과 기록을 실행했다.
잠금을 풀어 `S6_LOG_LOST=1`을 남긴 뒤 같은 호출자로 돌아가 MM 결과와 빈 인자 목록을 검사했다.
읽기 전 오류는 실제 준비 함수 입구에서 실행했다. 읽기 시험은 별도 준비 완료 프레임에서
0xc02076dc부터 `kernel_read`와 `vfs_read` 입구까지 실행하고 모의 반환을 넣었다.
이어서 실제 호출자의 0xc0208490 기록 호출과 반환 분기를 확인했다.
MM 할당, 자격 설정, 파일시스템 I/O, ELF 적재와 사용자 모드 실행은 시험하지 않았다.
첫 부팅 구획과 TAR는 합성했다. R2의 `sync`와 `last_pid1_path`가 읽기 결과를 보존한다.
비음수일 때 `next`는 여전히 MM 반환 확인을 권하며 실행 단계 판정에 사용하지 않았다.

고정 INT49/50 기본 검사에서는 기존 INT50 CPU PM 거절 오류가 그대로 재현됐다.
다음은 비음수 읽기 뒤 문자열 복사에서 실패한 경우와 `E5_HANDLER_IN`에 도달한 경우를 구분하는 것이다.

## INT55 · MM 결과 쓰기만 실패하고 유실 보고가 남을 때

기준 `84f19cacefd` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py).
새 `I55_8F72A13F` 실기기 자료는 확인되지 않았다. 배포 INT55 `53fcda67a39d`의
ARM 기록 함수와 해시 고정 LogKit R2 CLI에서 신규 10건과 기존 회귀 83건이 통과했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

[실행 경로](../../../fs/exec.c)는 `bprm_mm_init`의 반환값을 검사하기 전에
[기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)의 `e470s_exec_mm_done`을 호출한다.
모의 CPU3이 링 잠금을 잡은 동안 `E5_MM_RET` 쓰기를 시도했다. ARM이 `e470s_diag_step`에
도달했을 때 링 위치가 그대로이고 내부 누계와 인자가 `S6_LOG_LOST=1`에 해당함을 확인했다.
이 지점에서 문맥을 저장하고 CPU3의 원래 스택에서 잠금을 해제한 뒤 같은 명령부터 재개했다.
보고 문자열과 누계는 배포 ARM 코드가 작성했다.

| 대조 | 신규 건수 | 첫 일반 부팅의 판독 |
|---|---:|---|
| 정상, 스택 준비 실패, 할당 실패를 손실 없이 기록 | 3 | `E5_MM_RET`이 각각 0, −12, −12이며 앞선 단계와 일치 |
| 같은 입력에서 `E5_MM_RET` 쓰기만 실패 | 3 | 모두 `S6_LOG_LOST=1`. 앞선 `S6_STACK_RET`이 0 또는 −12로 구분되고, 할당 실패는 `S6_ALLOC_RET=-12`까지 기록 |
| 정상과 스택 실패에서 판독 대조용으로 스택 결과 줄만 추가 제외 | 2 | 남은 바이트와 CLI 판정이 모두 동일. 마지막 동기 표식은 `S6_STACK_IN` |
| 다음 부팅에만 MM 성공 또는 실패 결과 포함 | 2 | 두 경우 모두 후속 부팅을 제외하고 첫 시도의 MM 반환값을 비워 둠 |

스택 결과 줄 제외는 판독기 입력에만 적용했다. 두 번째 쓰기 실패가 발생한 것으로 집계하지 않았다.
`S6_LOG_LOST`는 해당 보고 경로까지 진행했음을 보여 준다. 이 값만으로는 유실된 사건이나
MM 반환값을 알 수 없다. CPU 교대, 단계 호출과 반환값, 부팅 전반부 및 TAR는 합성했다.
MM 할당과 스택 준비 자체, 실기기 IRQ 수신, `/init` 실행은 검증하지 않았다.
커널과 판독기를 유지했다. 고정 INT49/50 기본 검사도 기존 INT50 CPU PM 거절 오류를 포함해 기준과 일치했다.

**다음 확인** MM 결과가 없을 때 같은 시도의 `E5_READ_RET`이 MM 준비 이후 도달을
뒷받침하는 범위와 `/init` 실행을 구분한다.

## INT55 · S8_GAP과 S6_LOG_LOST가 구분하는 일반 로그 유실

기준 `ed9a992b792` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py).
새 `I55_8F72A13F` 실기기 첫 부팅 기록은 확인되지 않았다. 배포 INT55 `53fcda67a39d`의
ARM 기록 함수와 해시를 고정한 LogKit R2 CLI에서 새 15건과 기존 68건이 통과했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 이전 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

[기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)의 `exec_lost`는 일반 실행 표식 쓰기 실패 때
증가한다. [대기 반환](../../../kernel/stop_machine.c) 표식 `S8_WAIT_OUT`을 기록한 뒤
`S8_GAP`으로 중간값을 보고한다. [MM 준비](../../../fs/exec.c) 결과 `E5_MM_RET`을 쓰려고
시도한 뒤 `S6_LOG_LOST`가 그 시점의 누계를 다시 보고한다. 두 값을 더하지 않는다.

| 조건 | 건수 | 첫 부팅 결과 |
|---|---:|---|
| 유실 없이 대기 반환 또는 MM 결과까지 진행 | 2 | 두 유실 표식 모두 없음 |
| `S8_SWITCH` 쓰기 실패 후 대기 반환까지만 관측 | 1 | `S8_GAP=1`, 마지막 동기 표식 `S8_WAIT_OUT` |
| 같은 실패 후 MM 결과 또는 중간에 `S6_STACK_IN`도 실패 | 2 | 두 누계가 각각 1→1, 1→2 |
| `S8_WAIT_OUT` 또는 `S6_ALLOC_RET` 쓰기 실패 | 2 | `S6_LOG_LOST=1`만 관측, 누락된 표식은 복원하지 않음 |
| `S8_WAKE` 또는 `S8_CREDIT` 쓰기 실패 | 2 | 양쪽 1→1, 남은 바이트가 같아 어느 분기인지 판별 불가 |
| MM 결과와 유실 보고 동시 실패, 결과 함수 미호출, 마지막 결과 줄 잘림 | 3 | 세 경우 모두 `S6_STACK_RET`까지 동일, 유실 표식 없음 |
| `S8_GAP` 줄만 잘림 | 1 | `S8_WAIT_OUT`은 유지, 유실 미관측 |
| 다음 일반 부팅에만 유실 보고, 다른 세션 보고를 첫 부팅에 삽입 | 2 | 후속 부팅 제외, 혼입 자료는 `UNKNOWN` |

별도 모의 CPU3 스택에서 ARM 잠금 획득·해제를 실행해 한 호출 동안 링을 점유했다.
`e470s_exec_switched`, `e470s_exec_step`, `e470s_exec_mm_done`에서 나온 실제 기록과
내부 누계를 점검했다. 태스크·호출 순서·반환값·시각·TAR와 잘림은 시험 입력이다.
실제 대기, 깨움, MM 할당은 수행하지 않았다. `loss_observed=false`는 유실 보고가 없다는
뜻이며 완전성을 보장하지 않는다. 실기기 IRQ 수신과 PID 1 복귀, `/init` 실행은 미확인이다.
커널과 판독기는 변경하지 않았다. 고정 INT49/50 기본 검사에서도 INT50의 기존 CPU PM 거절 오류가 재현됐다.

**다음 확인** `E5_MM_RET` 쓰기 직후 경합이 풀려 `S6_LOG_LOST`만 남은 경우,
MM 결과 보고 경로 도달과 MM 준비 성공을 구분할 수 있는지 대조한다.

## INT55 · 복원 칸이 비었을 때 일반 로그 S8_SWITCH의 판독

기준 `fc34869212c` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py).
새 `I55_8F72A13F` 실기기 자료는 확인되지 않았다. 배포 INT55 `53fcda67a39d`의 ARM 코드와
해시를 고정한 LogKit R2 CLI로 새 12건과 기존 56건을 확인했다. 고정 INT49/50 기본 검사도
기준과 일치했다. INT50의 기존 CPU PM 거절 오류는 계속 재현됐다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 이전 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

[스케줄러](../../../kernel/sched/core.c)의 `sched_exec`는 첫 실행의 `S6_STOP_IN` 뒤
프레임을 열고 `stop_one_cpu` 호출 전후로 `exec_switch_pending`을 설정하고 해제한다.
`e470s_exec_switched`에서 PID 1만 이 기회를 사용한다. R 칸이 비어도 일반 로그를 남길 수 있다.
`S8_SWITCH`의 rc는 관측 CPU다. 이 줄 자체에는 별도의 이동 시도 번호가 없다.

- 시험에서는 부팅 전반부와 태스크, CPU, 시각, 기록 시작 상태 및 TAR를 합성했다.
  `S6_STOP_IN` 뒤 [ARM 기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)의
  `e470s_slot_arm`이 프레임을 썼다. `picked=S2`를 고정하고 실제 `e470s_exec_switched`부터
  문자열 작성과 링 기록까지 실행했다. 문자 출력이 가능한 조건에서만 그 바이트를 CLI에 넘겼다.
- 같은 세션 ID와 단일 프레임 뒤의 표식만 근거로 삼았다. R 칸이 비면 `selection`은
  `selected_only`로 유지됐다. 별개인 `worker_wait.S8_SWITCH`와 `continuation`에서
  복원 근거를 확인했고, 해당 줄이 있으면 다음 확인점은 `S8_WAIT_OUT`이었다.

| 조건 | 건수 | 결과 |
|---|---:|---|
| PID 1이 CPU0·1·3에서 기록 함수 호출 | 3 | R 공백, 일반 로그에서 각 CPU 확인 |
| 호출 없음 또는 PID 27만 호출 | 2 | 같은 바이트, 복원 근거 없음 |
| PID 27 뒤 PID 1이 CPU1·3 순서로 호출 | 1 | 첫 PID 1의 CPU1만 기록 |
| 링 잠금 사용 중 또는 완성된 일반 로그 꼬리 제거 | 2 | 미호출과 같은 바이트. 잠금 경합 때 내부 `exec_lost=1`, 후속 보고가 없어 CLI는 유실 미관측 |
| 다음 일반 부팅에만 표식 존재 | 1 | 후속 부팅 제외, 첫 부팅에서 복원 근거 없음 |
| 다른 세션의 줄 혼입, 중복 표식, 같은 ID로 이동 시도 앞에 배치 | 3 | 각 사유로 `UNKNOWN` |

실제 태스크 배치나 문맥 전환은 실행하지 않았다. 공백만으로 정지를 판정할 수 없고,
복원 표식으로 IRQ 수신, 대기 완료, `/init` 실행을 확인할 수 없다. 커널과 판독기는 유지했다.

**다음 확인** 일반 로그 쓰기 실패 뒤 `S8_WAIT_OUT`의 `S8_GAP` 또는 MM 준비 뒤
`S6_LOG_LOST`가 남을 때 유실 여부와 누락된 표식의 종류를 구분할 수 있는지 확인한다.

## INT55 · PID 1 선택과 복원 CPU가 다를 때의 기록과 판독

기준 `9976632963c` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py).
새 `I55_8F72A13F` 실기기 첫 부팅 자료는 확인되지 않았다. 배포 INT55 `53fcda67a39d`의
ARM 기록 함수와 해시를 고정한 LogKit R2 CLI에서 새 32건과 기존 24건이 모두 통과했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 이전 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

기존 큐 목적지는 CPU2로 유지했다. CPU0~3의 선택 표식, PID 1의 스택과 현재 CPU,
호출 순서, 일반 로그와 TAR는 합성했다. 일반 로그는 `S6_STOP_IN`에서 끊고
`exec_switch_pending=0`인 상태에서 [복원 기록 함수](../../../kernel/sched/core.c)
`e470s_exec_switched`가 [슬롯 기록기](../../../drivers/soc/qcom/e470s_bootdiag.c)에
전달한 인자와 기록 전후 상태를 관측했다. 실제 스케줄링과 문맥 전환은 실행하지 않았다.

| 입력 | 새 CLI 건수 | 결과 |
|---|---:|---|
| 같은 CPU에서 선택 및 복원 기록 | 4 | CPU별 S와 R이 짝지어져 `restored` |
| 선택만 기록하고 복원 함수를 호출하지 않음 | 4 | R 공백, `selected_only` |
| 선택 CPU와 다른 CPU에서 복원 함수 호출 | 12 | R 기록 시도는 관측됐으나 공백 유지. 미호출 대조군과 바이트 단위로 같아 `selected_only` |
| 동일 헤더와 인덱스에서 CRC가 유효한 다른 CPU의 R 칸만 합성 | 12 | `UNKNOWN`과 `restore without matching selection`, 종료 코드 2 |

불일치 시 `slot_pick != cpu + 1`에서 반환해 R 칸의 기록 권한이 소진되지 않았고
`e470s_sampling=1`, `slot_writers=0`이 유지됐다. 이어서 원래 CPU에서 복원 함수를 호출한
12개 ARM 대조 결과가 처음부터 일치한 경우와 같았다. 이 대조는 CLI 건수에 더하지 않았다.
마지막 행은 판독기만 검증한 합성 조합이다. 각 칸의 CRC와 외부 TAR 해시를 확인했다.

일반 로그가 없으면 R 공백만으로 정지나 다른 CPU에서의 실행을 판정할 수 없다.
실기기의 IRQ 수신, PID 1 복원과 `/init` 실행도 미확인이다. 커널과 판독기는 유지했다.
고정 INT49/50 기본 검사도 기준과 일치했고 INT50의 기존 CPU PM 거절 오류는 그대로 재현됐다.

**다음 확인** R 칸이 비었을 때 같은 시도의 일반 로그 `S8_SWITCH`가 남거나 누락된 두 경우를
비교해 독립적인 문맥 복원 근거가 판독 결과에 보존되는지 확인한다.

## INT55 · 절전 반환과 PID 1 문맥 복원 칸에 같은 R2가 남을 때

기준 `aafcd791e09` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py).
새 `I55_8F72A13F` 실기기 첫 부팅 로그는 확인되지 않았다. 해시를 확인한 배포 INT55
`53fcda67a39d`에서 기록 함수를 추출해 ARM으로 실행했다. 배포 `INT55-LogKit-R2.pyz`의
SHA-256도 고정하고 실제 CLI로 각 TAR와 SHA-256 쌍을 읽었다. 새 8건과 기존 16건이 모두 통과했다.

```sh
# INT55는 배포 IMG, R2는 판독기, ORDER_LOG는 이전 check_resume_wait.py의 전체 표준 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

- [절전 경로](../../../drivers/cpuidle/lpm-levels.c)에서 `msm_cpu_pm_enter_sleep`이 참을 반환하면
  `e470s_idle_step(E52_OK)`가 20번째 칸(인덱스 19)에 `sleep-return=R2`를 기록한다.
- [스케줄러](../../../kernel/sched/core.c)의 `e470s_exec_switched`는 문맥 전환 뒤
  CPU2에서 PID 1이 재개되면 7번째 칸(인덱스 6)에 `resumed=R2`를 기록한다.
  새 시험은 `picked=S2`를 고정했다. 일반 로그는 `S6_STOP_IN`에서 끝나고 별도 `S8_SWITCH` 기록은 없다.

| 두 칸에 남긴 기록 | 건수 | 첫 일반 부팅의 CLI 판독 |
|---|---:|---|
| 절전 반환만 또는 둘 다 공백 | 2 | `selected_only`. 절전 반환은 해당 칸이 찬 경우에만 표시 |
| PID 1 복원만 또는 둘 다 기록 | 2 | `restored`. 다음 확인 지점은 `S8_WAIT_OUT` |
| 한쪽만 기록한 뒤 다음 부팅에서 반대쪽만 기록 | 2 | 두 순서 모두 다음 부팅 1건 제외, 첫 판정 유지 |
| 같은 프레임의 두 칸 사이에 8바이트 복사 후 TAR 해시 갱신 | 2 | 양방향 모두 칸 CRC 불일치로 `UNKNOWN` |

절전 결과 입력, CPU2 스택과 태스크, 사건 순서 및 로그 외형을 합성했다. 실제 절전 함수나
문맥 전환 자체를 실행하지 않았다. 유효한 6건 모두 재스케줄 요청의 전달은 미관측이며
`INIT_EXEC`나 사용자 모드 기록도 없었다. 두 칸만으로 물리적 절전 진입, IRQ 수신 또는
`/init` 실행을 판정할 수 없다. 커널과 판독기는 유지했다. 고정 INT49/50 기본 검사도
기준과 일치했고 INT50의 기존 CPU PM 거절 오류는 그대로 재현됐다.

**다음 확인** 선택 CPU와 복원 CPU가 다를 때 ARM 기록기의 복원 표식 생략과
CLI가 실제로 불일치하는 두 칸을 받았을 때의 판정을 구분한다.

## INT55 · LogKit R2의 두 W2 기록 구분

기준 `571e8598274` · [고정 입력](vboard_int55.json) · [CLI 시험](check_int55_reader.py) · `I55_8F72A13F`.
새 INT55 실기기 첫 부팅 자료는 확인되지 않았다. INT55 이미지에서 추출한 ARM 코드로
`e470s_idle_report`, `e470s_idle_step`, `e470s_slot_stamp`와 종료 시 `e470s_slot_end`를 실행했다.
시도별 사건과 시각, 부트로더, 일반 로그 및 TAR는 합성했다. 일반 로그를 `S6_STOP_IN`에서 끊고
해시를 고정한 배포 R2 CLI에 TAR와 SHA-256을 제공했다. 이전 9건과 아래 새 7건 모두 통과했다.

```sh
# INT55는 배포 IMG, R2는 INT55-LogKit-R2.pyz, ORDER_LOG는 기존 check_resume_wait.py 출력
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

| 첫 시도와 대조 조건 | 건수 | R2가 판독한 첫 시도 |
|---|---:|---|
| 벡터만, 완료 복귀만, 둘 다, 둘 다 없음 | 4 | `vector-call-return`과 `stop-return` 및 판독 근거가 각각 일치 |
| 첫 시도는 벡터만, 다음 시도는 완료 복귀만 | 1 | 벡터만 관측, 다음 일반 부팅 1건 제외 |
| 두 칸 중 하나를 다른 칸의 8바이트로 덮고 TAR 해시 갱신 | 2 | 양방향 모두 칸 CRC 불일치로 `UNKNOWN` |

[절전 코드](../../../drivers/power/qcom/msm-pm.c)의 23번째 칸(인덱스 22)은
`msm_pm_boot_config_before_pc` 반환만 뜻한다. 물리 복귀, IRQ 수신, PID 1 재개는 각각 별도 근거가 필요하다.
[스케줄러](../../../kernel/sched/core.c)의 8번째 칸(인덱스 7)은 CPU2에서 `stop_one_cpu`가 돌아왔다는 뜻이다.
반환 코드와 `/init` 실행 여부는 이 칸만으로 판정할 수 없다. 유효한 5건에서 IRQ 수신과 별도 문맥 복원
표식은 미관측으로 유지됐다. 제품 코드와 판독기는 변경하지 않았다.
고정 INT49/50 가상보드 기본 검사도 기준 결과와 일치했다. INT50의 기존 CPU PM 거절 오류는 계속 재현됐다.

**다음 확인** 같은 `R2`를 기록하는 절전 함수 반환(`sleep-return`)과 PID 1 문맥 복원(`resumed`)도
한쪽만 보일 때 독립적으로 판독되는지 확인한다.

## INT55 · LogKit R2에서 완료 복귀와 S:7 첫 판독 구분

기준 `83b9aabf07a` · [고정 입력](vboard_int55.json) · [CLI 회귀](check_int55_reader.py).
새 INT55 실기기 로그는 확인하지 못했다. 기존 `check_resume_wait.py`의 표준 출력에서
IRQ·작업자 순서별 4개 결과를 재사용했다. 원본 28칸 덤프는 보관되지 않아 INT55에서 추출한
ARM 기록 함수로 시험용 칸을 다시 작성했다. 부트로더·일반 로그·시각·TAR는 합성했다.
스케줄러 시험을 반복하거나 실기기 복구 데이터를 사용하지 않았다.

```sh
# ORDER_LOG는 기존 check_resume_wait.py의 전체 표준 출력이다.
python3 -B tools/testing/e470s/check_int55_reader.py "$INT55" "$R2" "$ORDER_LOG"
```

`R2`는 배포된 `INT55-LogKit-R2.pyz`다. SHA-256은
`1f4a1ce868d6939c2312941c78f979001abc0b9672c17a019e0e39ed8877f7c2`로 고정했다.
각 쌍의 `E470S-logs.tar`와 `.sha256`을 실제 판독 CLI에 전달해 아래 9건을 확인했다.

| 조건 | 건수 | 첫 일반 부팅 판독 |
|---|---:|---|
| 작업자 선행, IRQ 전달·보류 | 2 | `stop-return=W2`, `s7_first_read=match` |
| PID 1 선행, IRQ 전달·보류 | 2 | `stop-return=W2`, `s7_first_read=unobserved` |
| 첫 시도는 대기 중이고 다음 시도만 W2·F2 | 1 | 양쪽 칸이 비고 마지막 동기 표식은 `S8_WAIT_IN`. 다음 시도 1건 제외 |
| 절전 세대만 다른 CPU2 토큰 | 1 | ARM 기록기가 첫 판독 기록을 생략. W2 유지, 첫 판독 미관측 |
| 일반 로그 후반 유실 | 1 | W2·F2 유지. 일반 기록의 `S8_WAIT_OUT`·`S6_STOP_RET`을 만들어 내지 않음 |
| 다른 시각의 프레임에서 W2 또는 F2 칸을 그대로 옮김 | 2 | 외부 TAR 해시는 유효하지만 칸 CRC가 맞지 않아 각각 `UNKNOWN` |

같은 시도의 W2는 `stop_one_cpu` 반환 관측이다. IRQ를 보류한 경우에도 W2가 남았으며
판독기는 수신 미관측을 유지했다. 사용자 모드나 `INIT_EXEC` 관측은 없었다.
PID 1의 선행 종료와 다른 절전 세대 토큰은 같은 28칸을 남길 수 있어 공백의 원인은 구분할 수 없다.
제품·판독기 변경은 없다.

**다음 확인** 복귀 벡터 호출의 W2만 있고 `stop-return`이 비어 있는 경우에도
판독기가 두 칸의 의미를 분리하는지 대조한다.

## INT55 · PID 1이 먼저 기록을 닫으면 S:7 첫 판독 칸이 비는가

기준 `72b27f035da` · [고정 입력](vboard_int55.json) · `I55_8F72A13F` · [연계 시험](check_resume_wait.py).
새 실기기 로그는 확인하지 못했다. 기존 작업자 선행 2건을 대조군으로 두고 PID 1 선행 2건을 추가했다.

```sh
python3 -B tools/testing/e470s/check_resume_wait.py "$INT55"
```

| ARM 실행에서 관측한 순서 | IRQ 전달 2회 | IRQ 전달 보류 2회 |
|---|---|---|
| 작업자 `S8_SIG_OUT` → 판독 보고 → PID 1 `W2` 및 기록 종료 | W2 · F2 | W2 · F2 |
| PID 1 `W2` 및 기록 종료 → `S6_STOP_RET` → 작업자 `S8_SIG_OUT` 및 판독 보고 | W2 · 공백 | W2 · 공백 |

- CPU0 작업자가 통지와 잠금 해제를 끝내고 `S8_WAKE`를 기록한 직후, `S8_SIG_OUT`을 기록하기 전에
  실행을 잠시 보류했다. 이 교대 순서, MMU 복귀 진입, CPU 상태와 IRQ 전달은 모의 입력이다.
  ARM이 동일한 완료 객체를 한 번 소비하고(0→1→0) 대기 노드를 한 번 제거했다.
  두 순서에서 모두 `S8_WAIT_OUT=2`, `S6_STOP_RET=0`과 원래 호출자 복귀를 확인했다.
- 두 순서의 S:7 첫 판독값과 세대는 같았다. PID 1이 먼저 닫으면 `e470s_slot_end`가
  `watched_gen`과 `slot_live`를 0으로 만든 뒤 `e470s_s7_report`가 실행된다.
  저장된 CPU2 토큰은 그대로지만 닫힌 28칸에는 뒤늦게 쓰지 않는다.
  최종 28칸 중 순서만 바꾸면 28번째(인덱스 27)만, IRQ 전달만 바꾸면 수신 인덱스 3·9만 달랐다.
- `W2`가 있으면서 첫 판독 칸이 비어도 S:7 획득 실패를 단정할 수 없다. 이 모의 순서로
  `W2`까지 없는 실기기 기록을 설명할 수는 없다. 제품 동작과 배포 이미지는 유지했다.

**다음 확인** 기존 판독기가 이 두 종류의 정상 완료 기록에서 `W2`와 첫 판독 미관측을 독립적으로 표시하는지 확인한다.

## INT55 · CPU2 복귀부터 PID 1의 같은 완료 객체 소비까지

기준 `5144fa68af0` · [INT55 고정 해시](vboard_int55.json) · `I55_8F72A13F` · [연계 시험](check_resume_wait.py).
이번에 연결한 두 실행만 기록한다. 새 실기기 로그는 확인하지 못했다.

```sh
python3 -B tools/testing/e470s/check_resume_wait.py "$INT55"
```

CPU2가 `cpu_resume_after_mmu`에 도달한 시점에 CPU0을 교대로 실행했다.
PID 1이 `sched_exec`에서 `stop_one_cpu`를 호출해 자기 스택에 완료 객체를 만들었다.
ARM 이동 콜백이 PID 1을 CPU0에서 CPU2로 옮긴 뒤, 작업자를 `cpu_stop_signal_done` 진입에서 보류했다.
CPU2는 `Z2`와 정리 완료 `D2`를 남기고 PID 1을 선택해 호출자 프레임을 복원했다.

| 같은 VM 안의 관측 시점 | 이동·깨움 IRQ 모두 전달 | 두 IRQ 모두 보류 |
|---|---|---|
| 통지 전 | S2·R2, 완료 값 0, 대기 노드 1개 | 동일 |
| 작업자 통지 후 | 완료 값 1, PID 1 재등록 1회, S:7 첫 판독 F2 게시 | 동일 |
| 호출자 복귀 | 노드 제거 1회, 값 0, W2, S8_WAIT_OUT=2, S6_STOP_RET=0 | 동일 |
| 전체 scheduler_ipi 횟수 / 최종 대기 비트 값 | 2 / 0 | 0 / 4 |

- 통지 전에는 별도 스택에서 `completion_done`이 0을 반환했다. 작업자 스택이 보존되고 PID 1은 실행 큐에서 내려간 채였다.
  관찰 중 작업자 실행을 보류했으며 커널 타임아웃은 없었다. 이후 같은 객체의 쓰기는 `0→1→0` 한 번이었다.
- 28칸 중 두 전달 조건 사이의 차이는 통지 전과 호출자 복귀 후 모두 수신 칸 3·9뿐이었다.
  각 실행에서 두 시점 사이에는 7·27만 달라졌다. `F2`는 첫 토큰을 작업자가 통지 뒤 게시한 값이다.
  공백만으로 획득 실패를 판정할 수 없다. `S2·R2`만으로도 완료 신호 소비를 판정할 수 없다.
- CPU0 작업자 배치와 보조 스택, CPU 부하·토폴로지, CPU 교대, MMU 복귀 진입, 장치와 IRQ 전달은 모의 입력이다.
  CPU0의 교대 실행이 CPU2의 모의 절전 시간을 늘리지 않도록 그 구간의 시각을 고정했다.
  태스크 선택·이동, 원래 PID 1 스택 복원, 대기와 깨움, 함수 반환은 배포 ARM 코드에서 관측했다.
  실제 물리적 깨움·IRQ·사용자 공간 진입은 미확인이다. 제품 코드 변경은 없다.

**다음 확인** 같은 실행에서 작업자를 통지 직후 `S8_SIG_OUT` 전에 멈추고 PID 1이 먼저 기록을 닫을 때
`W2`와 S:7 첫 판독 칸이 어떻게 달라지는지 대조한다.

## INT55 · CPU2 복귀 후 태스크 선택과 문맥 복원

기준 `ce9ab9af22a` · [배포 해시](vboard_int55.json) · `I55_8F72A13F` · [연계 시험](check_resume_pick.py).
이전의 `schedule` 입구 5건은 합산하지 않았다. 동일한 ARM 실행을 이어 `__schedule`에서 CFS가 선택한 태스크,
`rq->curr` 변경, `__switch_to`의 r4–r11·SP·PC 복원, `finish_task_switch`의 잠금 해제와 합성 호출자 복귀를 확인했다.

```sh
python3 -B tools/testing/e470s/check_resume_pick.py "$INT55"
```

| CPU2에 준비한 일반 태스크 | IRQ 전달·보류 쌍 | 선택 및 복원 | 선택·복원 표식 |
|---|---:|---|---|
| PID 1만 | 1 | PID 1 | S2 · R2 |
| PID 27만 | 1 | PID 27 | 둘 다 없음 |
| PID 1의 vruntime이 작음, 삽입 순서 양쪽 | 2 | PID 1 | S2 · R2 |
| PID 27의 vruntime이 작음, 삽입 순서 양쪽 | 2 | PID 27 | 둘 다 없음 |
| PID 1만, 선택 직후 기록 종료 | 1 | PID 1 | S2만 |

7쌍 모두 두 실행의 선택과 문맥 복원 순서가 일치했다. 즉시 전달 시 `scheduler_ipi` 1회와 대기 비트 값 0,
보류 시 0회와 값 4를 복원 뒤에도 확인했다. CPU2가 이미 MMU 복귀 지점에 도달하고 CPU0의
`resched_task`가 `NEED_RESCHED`를 설정한 조건에서 성립한다. 기록을 선택 직후 닫은 두 실행은
`R2` 없이도 PID 1 스택이 복원됐다. 반대로 PID 27을 선택한 경우를 PID 1로 오판하지 않는 것도 확인했다.

MMU 복귀 진입, 장치·시각·IRQ 전달, CPU0 작업자와 C0·E2, 실행 큐에 넣을 태스크와 저장할 호출자,
기록 종료 시점은 모의 입력이다. 저장 프레임은 별도 ARM 전환에서 얻었으며 선택 결과와 복원 레지스터를
호스트가 정하지 않았다. 실제 이동·물리적 깨움·사용자 공간 진입은 미확인이다.
기존 거절 경로의 대기열 대조를 INT55에서 별도로 실행하면 변경 전후 모두 첫 전환 전에 모의 한도
3만 명령에 도달했다. 이 구간의 시험 한도만 12만으로 넓히면 양쪽 모두 대기 노드를 제거하고 복귀했다.
다음은 이 MMU 복귀 경로에서 PID 1의 합성 호출자를 실제 `stop_one_cpu` 대기로 연결해
같은 완료 객체를 한 번 소비하고 `sched_exec`까지 돌아오는지 확인한다.

## INT55 · CPU2 복귀 후 정리와 재스케줄 IRQ

기준 `1b78f5f560b` · [배포 해시](vboard_int55.json) · [연계 시험](check_resume_irq.py).
이전 IRQ 시험은 CPU PM 진입 거절을, S:7 시험은 절전 반환과 정리를 확인했다.
이번에는 같은 ARM 실행에서 MMU 복원 뒤부터 실제 IRQ 재개 명령과 유휴 루프의 다음 분기까지 연결했다.

```sh
python3 -B tools/testing/e470s/check_resume_irq.py "$INT55"
```

- `cpu_suspend`의 실제 호출자에서 반환값 0을 읽었다. 이때는 아직 `suspend-result`가 비어 있었다.
  `Z2` 기록 직후에는 IRQ가 막혀 있고 CPU2의 유휴 상태는 4, 로컬 타이머는 정지, 방송 타이머 위임은 유지됐다.
- `cleanup=D2`가 남은 뒤 유휴 상태 0, 로컬 타이머 복원과 CPU2 위임 해제를 확인했다.
  이 시점에도 IRQ는 막혀 있었다. 이후 `lpm_cpuidle_enter`의 `cpsie i`를 실행해 마스크 해제를 확인했다.
- 아래 5건의 IRQ 처리는 `scheduler_ipi` 진입 횟수다. 수신 표식은 `iar-source`와 `rx-observed` 칸만 가리킨다.
  `H2`는 다른 칸에서 인계 준비를 뜻하기도 한다.

| 모의 조건 | 마지막 절전 근거 | 수신 표식 | IRQ 처리 | CPU2 대기 비트 값 | 다음 진입 |
|---|---|---|---:|---:|---|
| 기록 유지, IRQ 전달 | D2 | A2 · H2 | 1 | 0 | schedule |
| 기록 유지, 전달 보류 | D2 | 없음 | 0 | 4 | schedule |
| Z2 직후 기록 종료, IRQ 전달 | Z2 | 없음 | 1 | 0 | schedule |
| D2 직후 기록 종료, IRQ 전달 | D2 | 없음 | 1 | 0 | schedule |
| 요청 없는 대조 | 기록 미개시 | 없음 | 0 | 0 | 다음 cpuidle_idle_call |

정상 경로의 Z2 직후 28개 칸과 Z2에서 기록을 닫고 IRQ까지 처리한 최종 28칸이 일치했다.
전달 보류와 D2 직후 기록 종료도 최종 28칸이 같았다. 이미 복귀 지점에 도달한 CPU2는
CPU0의 실제 `resched_task`가 설정한 `NEED_RESCHED`를 유휴 루프에서 확인할 수 있다.
따라서 수신 표식이 없어도 이 조건에서는 `schedule` 입구까지 갈 수 있다.

**시험 한계** CPU0 관측·큐 등록 전제와 락, 펌웨어와 MMU 복원 지점, 시각과 장치, GIC 전달 및
기록 종료는 시험 입력이다. 커널의 기록 창 종료는 손실 대조로만 사용했다. 두 하네스의 가상 타이머와
기록 영역을 별도 페이지에 두고 타이머 콜백 보존을 확인했다. 실기기에서 무엇이 CPU2를 깨웠는지,
실제 기록 종료나 PID 1 전환 여부는 알 수 없다. 제품 코드 변경은 없다.

**다음 확인** 같은 INT55 복귀 경로에서 전달 보류 중에도 실제 실행 큐의 PID 1이 선택되는지 대조한다.
`schedule` 진입과 PID 1 재개를 구분한다.

## INT55 · S:7 획득 뒤 일반 반환과 복귀 경로

[INT55 고정 입력](vboard_int55.json)에서 추출한 ARM 명령으로 검사했다. 새 INT55 실기기 로그는 없었다.
기존 첫 판독값 조합은 반복하지 않았다. 이번 관측은 CPU2가 클러스터 잠금을 놓고
`scm_call_atomic1`에 도달한 시점부터다. 이때 CPU0 표본을 채취하는 순서를 모의했다.

```sh
python3 -B tools/testing/e470s/check_s7_return.py "$INT55"
```

| 모의 입력 | 실제 ARM 호출자에서 확인한 결과 | 같은 시도의 표식 |
|---|---|---|
| SCM 일반 반환 0 | 콜백 반환 0 → ARM 취소 경로 → `cpu_suspend` 반환 1 | `F2`, `H2 · H2`, `T2`, 후정리 `d2` |
| SCM 일반 반환 −5 | 호출 직후 −5 확인 → 콜백 반환 0 → `cpu_suspend` 반환 1 | 위와 동일 |
| MMU 복원 뒤 재개 지점부터 실행 | SCM 일반 반환 경로를 거치지 않고 `cpu_suspend` 반환 0 | `F2`, `H2 · H2`, `Z2`, 후정리 `D2` |

- 위 3가지에 잠금 해제와 토큰 유지 가정을 각각 조합했다. 6건에서 취소, 재개, 매핑 거절, 조기 복귀까지 24회 전이를 확인했다.
  같은 경로의 28칸 기록은 두 가정에서 바이트 단위로 일치했다. 유지 가정에서 다음 CPU2 요청은
  새로 소유권을 얻지 않고도 기존 토큰 130을 읽었다. 이는 모의 중재 규칙에서 얻은 반례다.
- [삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/msm-pm.c#L490)는 조건부로 인계 잠금을 얻는다.
  [LG G2 CAF](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/power/qcom/msm-pm.c#L218)와
  [INT55](../../../drivers/power/qcom/msm-pm.c#L219)도 SCM 일반 반환 시 콜백이 0을 반환한다.
  [ARM 취소 코드](../../../arch/arm/kernel/sleep.S#L89)가 이를 1로 바꾼다. `T2`로 SCM 오류 번호를 구분할 수 없다.
- 펌웨어 명령 자체, 물리적인 잠금 해제, 전원 상태, IRQ 전달과 PID 1 재개는 미검증이다.
  호스트에서 SCM 반환값과 MMU 복원 지점, SFPB 중재, 코어 교대와 시간을 모의했다. 제품 동작 변경은 없다.

**다음 확인** INT55 첫 일반 부팅에서 같은 세대의 `suspend-result`가 `T2`, `Z2`, 미관측 중 어느 것인지 확인한다.
`H2` 단독으로는 SCM 호출이나 잠금 해제를 단정할 수 없다.

## INT55 · CPU2 S:7 첫 판독과 같은 시도 구분

[계측 코드](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/53fcda67a39d44fb5582d02ebd7e97494dd4d2a8) · 기준 `8f72a13fce1` · 빌드 `I55_8F72A13F` · `S44V6` · [고정 입력](vboard_int55.json)

INT54 두 번째 수집의 첫 일반 부팅은 두 표본이 모두 `t2`였다. 모의 실행에서 같은 두 표본이
첫 판독 전, 세 번의 불일치 뒤, 첫 판독으로 잠금을 얻고 호출자가 `u2`를 쓰기 직전에 모두 나왔다.
각 조건에서 이후 절전 취소와 정상 복귀가 모두 가능했다. 실기기 교착이나 정상 동작 결함을
특정할 근거가 없어 이번 변경은 관측에 한정했다.

CPU2의 S:7 요청에서 기존 쓰기, 메모리 장벽, 읽기 중 첫 판독 결과를 절전 세대 번호와
한 워드로 보관한다. 255 초과 값은 255로 포화시켜 하위 바이트가 130인 다른 값과 구별한다.
기존 재시도 루프에 추가 입출력, 대기, 잠금을 넣지 않았다. 작업자가 완료 신호를 보내고
`S8_SIG_OUT`을 기록하는 호출 뒤에 같은 세대의 값을 관측한 경우에만 마지막 28번째 칸을 채운다.
이전 27개 칸과 판정은 유지한다. 연산이 추가돼 실행 시점에는 영향을 줄 수 있다.

| `s7-first` | 판독 범위 |
|---|---|
| `F2` | 첫 판독이 CPU2 요청값 130과 일치. 잠금 함수의 이후 반환이나 실제 절전 진입은 별도 |
| `A2`, `B2`, `D2` | 각각 128, 129, 131로 CPU0, 1, 3 토큰과 일치. 재시도 조건 충족 |
| `P2`, `Z2`, `U2` | 각각 APPS 공통값 1, 0, 기타 값. 재시도 조건 충족 |
| 비어 있음 | 작업자가 먼저 읽었거나 세대 변경, 프레임 종료, 미실행 또는 기록 유실 가능 |

토큰만으로 현재 보유자, 점유 시간, 재시도 횟수를 판정할 수 없다. S:7 측정값은 두 `t2`
표본보다 늦게 생길 수도 있다. 수신 IRQ와 PID 1 복귀는 각 표식을 따로 확인한다.

**재현 명령**

```sh
python3 -B tools/testing/e470s/check_s7_readback.py "$INT54" "$INT55"
python3 -B tools/testing/e470s/check_suspend_frame.py "$INT55" --version 55
python3 -B tools/testing/e470s/check_rpm_route.py "$INT55" --version 55
```

- 고정 IMG에서 추출한 ARM 코드로 버전별 13개 요청과 필터 대조, 8개 관측 시점과 결과 조합에서 각각 4회 전이를 확인했다.
  모든 요청의 쓰기 → 장벽 → 판독 순서와 횟수가 같았다. 다른 토큰, 다른 슬롯, 오래된 세대도 검사했다.
  CPU 교대, SFPB 응답, 인터럽트 시각과 펌웨어는 모의 조건이다.
- 기존 절전 12개 지점과 대조 14건, SGI 33건, RPM 수신·클러스터 판단, CPU PM 거절과 재시도,
  PID 1 전환 회귀를 확인했다. ARM 커널과 모듈 17개를 빌드하고 r00/r03 × 두 칩, 부트 헤더,
  내장 설정, 램디스크와 QCDT를 INT54와 대조했다.
- 별도 LogKit 시험에서 정렬·순환 357건, 첫 판독 8종과 불완전하거나 오래된 값 24건,
  서로 다른 빌드 및 복구 재진입을 구분했다. 설정 오류 중 `-ENXIO` 즉시 취소와
  경고 후 진행할 수 있는 다른 오류를 판독기에서 구분한다. 원본 로그와 배포 파일은 Git에서 제외한다.

**다음 확인** INT55 첫 일반 부팅에서 `s7-first`와 같은 시도의 `u2`, `H2` 또는
`suspend-result`를 대조한다. 실기기 절전 복귀 및 Android 부팅 결과는 미확인이다.

## INT54 첫 일반 부팅 비교 · RPM 응답과 CPU2 절전 인계

배포 [7cb97e7acd8](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/7cb97e7acd80ce5b046fe43518bdfb3a27960a02)의
두 수집본에서 무결성과 빌드를 확인하고 각각 첫 일반 부팅만 판독했다. 복구 진입 중 발생한 후속 시도는 제외했다.

- 첫 수집은 S1 활성 요청의 대기 목록 조회와 RT 뮤텍스 획득까지 확인됐다.
  `P9_LOCKED`는 대기 호출 직전이다. 이후 기록이 없어 ACK 유실, 대기 시간, 중단 이유는 미확정이다.
- 두 번째 수집은 해당 요청의 응답 처리와 일치 확인이 대기 목록 조회보다 빨랐다.
  ACK 반환값 0, S1 해제와 전압 요청 반환, 초기화 호출 846개 반환, `/init` 열기까지 확인됐다.
  CPU2에 PID 1을 등록하고 SGIR을 썼으며 작업자가 완료 통지를 마쳤다. 수신, 실행 재개와 사용자 진입은 미관측이다.
- 두 CPU2 표본은 모두 소문자 `t2`다. 클러스터 락을 획득하고 S:7 호출 직전의 상태를 게시했다.
  `u2`와 `H2`는 이 두 시점에 보이지 않았다. 이후 모든 전이를 영속 기록하는 구조가 아니다.
  기존 ARM 인계 시험을 배포 IMG에서 다시 돌렸다. 즉시 통과할 호출 입구와 세 번 재시도한 시점에
  같은 표본이 나왔고 이후 취소와 정상 복귀 모두 가능했다. 두 관측 사이의 시간이나 교착을 추정하지 않는다.

### RPM 수신에 CPU2가 필요한가

[삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/lpm_levels.c#L566)의
기본 전력 선택기는 ACK 대기 중 CPU0의 두 PC 후보를 제외한다.
[LG G2 CAF 3.10](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/cpuidle/lpm-levels.c#L420)과
INT54는 클러스터의 RPM 통지 레벨을 선택할 때 대기 목록을 확인한다.
네 DT에서 RPM 통지 레벨에는 마지막 온라인 코어 조건도 있다. 코어 단독 절전 선택과 별개다.
`smd_mask_receive_interrupt`는 마스킹할 때 대상 CPU를 변경할 수 있고 해제할 때 이전 대상을 재설정하지 않는다.
따라서 최초 기본 대상이 실제 수신 CPU를 보증하지 않는다.

```sh
python3 -B tools/testing/e470s/check_rpm_route.py "$INT54"
```

- INT54 해시와 네 DT에서 SMD edge 15, SPI 168, GIC ID 200을 확인한다.
  연결 ARM의 `setup_affinity`와 `gic_set_affinity`로 대상 바이트를 생성한다.
  기본 후보 전체에서 CPU0을 골랐고 별도 CPU2 지정 대조군에서는 CPU2를 골랐다.
- 두 대상에서 각각 선행 응답과 대기 후 응답을 확인했다. CPU0 경로는 CPU2가 절전 백엔드에 머문 채로
  완료됐다. CPU2 지정 대조에서는 CPU2가 돌아온 후에만 전달했다. 채널 이벤트 없는 IRQ와 전달 전은
  같은 대기 표식을 남겼다. 다른 ID는 원 요청을 완료하지 않았고 정상 ID로 한 번만 완료됐다.
- 온라인 마스크 1, 5, 15에 실제 대기 목록의 유무를 조합한 6건에서 CPU0 단독이며 목록이 비었을 때만
  RPM 절전 진입과 해제 호출이 한 쌍이었다. 모든 모드를 허용하고 예측 유휴 시간을 5 ms로 둔 조건에서는
  목록이 있어도 CPU0 자체 PC를 선택할 수 있었다. 현장 CPU0의 실제 선택은 관측되지 않았다.
- SMD IRQ 처리 함수와 코어별 tasklet 등록·실행, ACK 판독과 목록 처리는 ARM 코드다.
  IRQ 전달·시각, GIC 레지스터와 CPU 매핑, 채널 스캔, 데이터, 할당, RT 뮤텍스, 완료 대기와
  하위 절전 결과는 모의다. 일반 기능 오류를 입증하지 못해 제품 변경은 없다.

**다음 확인** 기존 S:7 루프에서 읽은 값만으로 첫 시도와 재시도를 구별할 수 있는지,
추가 MMIO 접근 없이 가상보드에서 먼저 확인한다.

## 2026-12-16 KST · INT54 CPU2 클러스터와 S:7 인계 관측

| 구분 | 결과 |
|---|---|
| 비교 기준 | INT53 `eac9c6791fa` · 통합 기준 `3ac7ea91610` |
| 계측 빌드 | [7cb97e7acd8](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/7cb97e7acd80ce5b046fe43518bdfb3a27960a02) · `I54_3AC7EA91` · `S44V5` |
| 고정 입력 | [INT53](vboard_int53.json) · [INT54](vboard_int54.json) · 기존 INT50 공통 매니페스트 |
| 실기기 | INT53 첫 일반 부팅에서 CPU2에 PID 1 등록 후 SGIR 쓰기 확인. 두 시점 모두 `M2`. 수신, 절전 반환, PID 1 재개는 미관측. 앞선 3.4 복구 세션은 제외 |
| 판단 | 정상 진행과 서로 다른 두 잠금 경합에서 모두 같은 표식이 나왔다. 교착이나 하드웨어 장애는 미확정. INT54는 진단만 변경했고 실기기 결과는 아직 없다 |

[삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/msm-pm.c#L1270)는
`cpu_cnt_lock`과 DT의 동기화 허용 여부를 사용한다. 부팅 확인된 3.4의 네 DT에서 PM이 참조한
레벨 노드에는 `qcom,allow-synced-levels`가 없다.
[LG G2 CAF 3.10](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/cpuidle/lpm-levels.c#L1031)과
현행 3.10은 클러스터 락을 잡은 채 L2 플래그를 계산하고 S:7을 얻은 뒤 클러스터 락을 놓는다.
세 이미지의 r00/r03 × 두 칩에서 SFPB 공급자와 8개 슬롯을 확인했다.
같은 증상을 해결했다는 직접 근거가 없어 인계 순서와 정책을 유지했다.

**표식 판독**

기존 두 시점의 CPU2 상태만 읽는다. `M2`는 콜백 직전, `m2`는 클러스터 없음,
`Q2/q2`는 클러스터 락 호출 직전과 획득 후, `t2/u2`는 S:7 호출 직전과 획득 후다.
`H2`는 클러스터 락 해제와 콜백 반환 뒤이며 캐시 정리와 펌웨어 호출보다 앞이다.
`Q2`와 `t2`는 정상 통과 중에도 관측된다. 두 표본으로 대기 시간이나 전원 차단을 판정할 수 없다.
기존 상태 워드와 27개 슬롯을 재사용한다. 대기 루프, MMU 비활성 구간, 초기 복귀 경로에
출력, 잠금, 대기를 추가하지 않았다.

**재현 명령**

```sh
python3 -B tools/testing/e470s/check_handoff_lock.py "$INT53" "$INT54" "$ROLLBACK"
python3 -B tools/testing/e470s/check_suspend_frame.py --version 54 "$INT54"
```

- 최종 IMG에서 재추출한 ARM 코드로 빌드별 8개 지점 × 취소·정상 복귀 16건과 독립 콜백 대조 8건을 확인했다.
  INT53의 2가지 표본이 INT54에서 6가지로 나뉜다. CPU1이 같은 락을 획득·해제하는 ARM 코드,
  CPU2의 재시도와 SFPB 루프를 실행했다. 다른 소유자 값을 세 번 읽고 해제된 뒤 CPU2의 값 130을 읽었다.
  취소 후 정상 재시도와 조기 반환을 대조했다. 코어 교대, 시각, IRQ 전달, MMIO 중재와 펌웨어의 해제는 모의다.
- CPU PM 진입 거절 24건에서 하위 절전 진입 0건, 재시도 12건 성공. SGI 33건과 PID 1 깨움 순서 72건 통과.
  ARM 커널과 17개 모듈을 빌드하고 INT53과 부트 레이아웃, 설정, 램디스크와 네 DT의 일치를 확인했다.
- LogKit 수집 절차를 유지한다. 새 판독기는 INT53을 거부하며 기존 판독기는 같은 INT53 기록을 읽었다.
  합성 세션 99건에서 48건을 식별하고 51건을 미확인으로 분리했다. 링 경계 357건과 꼬리 유실도 시험했다.
  배포 파일 두 개를 다시 내려받아 바이트를 대조하고 잠금과 판독 시험을 재실행했다.

**다음 확인** 첫 INT54 일반 부팅에서 두 표본을 같은 시도의 절전 반환, 수신 IRQ, PID 1 복원 표식과 대조한다.

## 2026-12-16 KST · INT53 CPU2 절전 준비 오류 처리와 복귀 경계

| 항목 | 확인 결과 |
|---|---|
| 기준 | INT52 첫 일반 부팅 분석 `f8a5fddfe50` |
| 동작 수정 | [9fb4e5f77bc](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/9fb4e5f77bc493ab45bb35b3c31b92b15e88ff31) |
| 계측 및 빌드 | [eac9c6791fa](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/eac9c6791faea5405d184de68faccd6910a8fd86) · `I53_F8A5FDDF` · `S44V4` |
| 고정 입력 | [vboard_int53.json](vboard_int53.json) · 이전 [INT52](vboard_int52.json)와 별도 관리 |

**수정 근거**
[삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/msm-pm.c#L557)와
[LG G2 CAF 3.10](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/power/qcom/msm-pm.c#L261)은
SPM 설정, 복귀 벡터 준비, JTAG 저장, ARM `cpu_suspend` 순서다. 삼성은 코어 수와
잠금으로 인계를 관리하고 3.10은 클러스터 준비 콜백을 거친다. 3.10의
`pm-boot.c`, `arch/arm/kernel/suspend.c`, `sleep.S`는 이 CAF 기준과 같다.
비교 소스에서 같은 실기기 증상의 해결 사례는 확인하지 못했다.

[CPU SAW 공급자](../../../drivers/soc/qcom/spm_devices.c#L197)는 초기화 전 레지스터를
쓰기 전에 `-ENXIO`를 반환한다. INT52의 정상 경고 반환을 모의하면 이후에도 벡터
설정과 절전 호출을 시도한다. [수정 경로](../../../drivers/power/qcom/msm-pm.c#L254)는
`samsung,jactivelteskt`의 전체 idle PC 요청에서 이 오류를 만날 때 기존 경고를
유지하고 false를 반환한다. 외부의 클럭·AVS 복구와 타이머·CPU PM 정리는 그대로
거친다. 별도 코어 절전, 비 idle, 다른 보드 및 정상 SAW 선택은 유지했다.
실기기 INT52 첫 시도에서 공급자가 미준비였다는 증거는 없다.

**기록 해석**
이전 21칸 뒤에 8바이트씩 여섯 칸만 추가했다. 12·13번은 CPU0이 본 CPU2의 상태,
14번 이후는 관측 대상 세대가 일치하는 동안의 첫 기록이다. 관측이 늦으면 앞 칸이
빌 수 있다. X는 세대 전환이다. 8번 SGIR 쓰기, 9번 수신 관측과 PID 1 선택·복원은
동일 PID 1 기록 창에서 따로 본다. 수신 인터럽트에는 요청 고유 번호가 없고 11번
반환은 다른 절전 시도일 수 있다. `INIT_EXEC`, `U5_TID`, 마운트 결과도 별개로 본다.

| 칸 또는 표본 | 의미 |
|---|---|
| 21 | S 설정 성공, s 미준비, e 기타 오류 |
| 22, 23 | W 벡터 함수 반환, I 절전 호출 직전 |
| 12·13에서만 보이는 M, H | MMU가 켜진 콜백에서 인계 준비 전·후. 최종 캐시 처리 전 기존 상태 워드만 갱신 |
| 24 | Z 정상 0 반환, T 양수로 취소, G 음수 오류 |
| 25, 26 | J 복귀 후처리 함수 반환, O/o 게이팅 설정 성공/오류 |

실제 ARM 명령에서 M/H 갱신은 최종 캐시 처리 앞에 있고 이 구간에 출력이나
새 잠금이 없다. MMU가 꺼지는 경로와 초기 복귀 어셈블리는 변경하지 않았다.
W는 물리 벡터 사용을 증명하지 않는다. H는 펌웨어 호출 직전과 초기 복귀 또는
취소 중에도 동일하게 보일 수 있다. 실제 전원 차단, 펌웨어 실행, IRQ 전달 여부,
검은 화면과 재부팅 원인은 미확인이다.

**검증 결과**

- 두 칩과 r00/r03 각각 CPU0~3의 미준비 16건에서 이전 절전 호출 16회, 수정 후
  0회였다. 기대값을 서로 바꾼 두 검사도 의도대로 실패했다. 다른 보드 대조,
  정상 probe 뒤 재시도, PC/SPC 시작 오프셋 35/17과 복귀 분기 목적지를 확인했다.
  MMIO와 캐시 정리 서비스는 모의다. CPU2 상위 경로에서는 미준비 오류를 두 번
  주입한 뒤 성공하도록 했다. 동료 코어 투표 유무 양쪽에서 타이머와 통계가 맞았다.
- [이전 12가지](check_idle_frame.py)의 C·C가 [새 ARM 시험](check_suspend_frame.py)에서
  C·S·I·H·Z·T·G 일곱 그룹으로 나뉘었다. 추가 14개 대조, SGI 33건, PID 1 깨움 72건,
  CPU PM 거절 24건과 후속 성공 12건, 일반 절전 16건, 삼성 3.4 대조 6건을 확인했다.
  시점과 IRQ 전달, 장치 및 펌웨어 동작을 합성했다. 하나의 실제 부팅을 재현한 결과로
  해석할 수 없다.
- 새 이미지의 초기 ARM 진입을 네 DT 조합에서 확인했다. 커널 재추출본과 빌드
  Image, ELF 변환본이 일치한다. INT52 대비 설정, 모듈 17개 목록과 심벌 버전,
  부트 인자, 램디스크, QCDT가 같다. 배포 파일 두 개를 재수신해 바이트를 대조했다.
- 기존 LogKit의 복구 복사 경로를 모의했다. 정렬·링 경계 357건, 첫 부팅 판독
  48건과 거부 49건, INT52 접두부를 이용한 합성 13건 및 손상·혼입·모순 21건을
  확인했다. INT52 원본은 해당 버전의 판독기로만 읽는다. 단말 원본은 게시하지 않는다.

재현 시 ARM GCC 4.8 결과와 해당 이미지 쌍, Python 및 Unicorn 2.1.4를 사용한다.

```sh
d=tools/testing/e470s
python3 -B "$d/check_idle_frame.py" "$INT52"
python3 -B "$d/check_suspend_frame.py" "$INT53"
python3 -B "$d/check_spm_pair.py" "$O52/arch/arm/boot/Image" "$O52/System.map" "$INT52" "$ROLLBACK" --unready original
python3 -B "$d/check_spm_pair.py" "$O53/arch/arm/boot/Image" "$O53/System.map" "$INT53" "$ROLLBACK" --unready fixed
python3 -B "$d/check_pc_balance.py" "$O53/arch/arm/boot/Image" "$O53/System.map" --profile fixed
python3 -B "$d/check_cpu_pm_veto.py" "$O53/arch/arm/boot/Image" "$O53/System.map" --profile fixed
```

**다음 한 가지** · 첫 `I53_F8A5FDDF` 일반 부팅에서 같은 절전 세대의 마지막
표본과 24번 반환을 먼저 확인한 뒤 수신과 PID 1 복원 증거를 대조한다.

## 2026-12-16 KST · INT52 첫 실기기 기록과 CPU2의 C 단계

체크섬과 첫 실행 식별자, 세션 커서, 21칸의 기록 형식을 판독기와 별도 계산으로
확인했다. 첫 일반 부팅과 뒤의 복구 부팅을 분리했다. INT51과 공통인 12칸은
같고 새 12·13번 칸은 모두 C2였다. 8번의 C2는 SGIR 단일 대상 인터페이스 2로의
쓰기 경로다. 12·13번의 C2는 CPU2 절전 단계다. 세 칸의 뜻을 구분한다.

[INT52 전원 관리 코드](../../../drivers/power/qcom/msm-pm.c#L388)와 배포 ARM에서
CPU2는 준비 거절 분기를 지나 `msm_pm_spm_power_collapse`를 호출하기 직전에
C를 게시한다. 이 표본만으로 해당 함수가 어떤 명령까지 실행됐는지는 알 수 없다.
첫 표본보다 앞서 진행한 준비와 호출 칸이 비어 있을 수 있다. 같은 시도의 Y/N,
클럭 복구와 후정리, 수신 IRQ, PID 1 선택·복원과 사용자 호출은 미관측이다.
작업자 통지 완료만으로 PID 1의 완료 카운트 소비를 보장하지 않는다.

[ARM 시험](check_idle_frame.py)에 배포 이미지의 절전 함수와 취소·복귀 경로
관측 지점을 추가했다. CPU2를 각 지점에서 잠시 멈추고 CPU0에서 두 표본을
읽은 뒤 CPU2를 계속 실행했다. SPM 설정 전, 펌웨어 호출 경계, 모의 복귀와
취소 뒤를 포함한 12개 조건에서 재개 전의 새 9칸은 같은 C2·C2와 빈 7칸이었다.
후속 실행은 정상·취소를 구별했고 클럭 복구 함수 호출 시점의 표본은 각각 Y2·N2였다.
거절을 포함한 전체 21개 조건, SGI 33건과 PID 1 깨움 72건을 통과했다.

모의 시점에서 같은 기록이 가능하다는 결과다. 실제 하드웨어 절전, 패닉, IRQ 유실,
영구 정지를 입증하지 않는다. 제품 코드와 이미지는 유지한다. 다음 한 가지는
`cpu_suspend` 호출 직전과 그 반환 직후를 구별해 SPM 설정 및 복귀 후 정리와
분리하는 것이다.

## 2026-12-16 KST · INT52 첫 PID 1 이동 시점의 CPU2 절전 진단

[빌드 소스 696c2c31a7ef](https://github.com/gugu0das/android_kernel_samsung_msm8974/commit/696c2c31a7ef010d9bb5c8e79a075dac7aef34f8)
· 기준 `8b02aaff755` · 부팅 표식 `I52_8B02AAFF` · [고정 해시](vboard_int52.json)

INT51 실기기 첫 기록에서 CPU2 큐 등록과 SGIR 쓰기까지 확인했다. 준비 거절과
관측 시작 전 복귀가 모두 빈 반환 칸을 만들 수 있었다. 새 제품 동작 오류는
확인하지 못했다. INT52는 진단 전용이다. 기존 CPU PM 거절 시 통지 수 복원과
조기 종료, SAW2 v2.1 명령 선택, 절전 정책과 보호 설정을 유지한다.

### 판독 방법

LogKit의 기존 Boot Logs 수집 절차와 sec_log 예약 영역을 유지한다.
첫 실행의 `S44ID`와 `S44V3`에 같은 부팅 위치, 실행 시각, 커서가 들어간다.
이전 12칸에 8바이트 칸 9개를 더한다. 한 칸에는 사건 문자, 대상 CPU, 세션과
칸 번호가 반영된 CRC 하위 24비트를 담는다. 각 칸은 한 번만 기록한다.
PID 1이 CPU2 실행 큐에 등록된 뒤 그 시점의 CPU2 절전 시도만 추적한다.
CPU2가 기록하는 32비트 값은 24비트 시도 번호와 단계 문자로 구성한다.
번호 소진 시 추적을 끝낸다. 별도 IRQ 레지스터 읽기, printk, 대기, 잠금은 추가하지 않았다.

| 칸 (0부터) | 의미 |
| --- | --- |
| 0–11 | 기존 이동·재스케줄·수신·선택·복원·반환. `42`는 소프트웨어 상태 4의 표본이다. 11번 Y/N은 송신 결정 이후 처음 본 반환이므로 후속 시도일 수 있다. |
| 12–13 | CPU2의 큐 등록 직후와 재스케줄 판단 후에 읽은 단계. U는 표본 없음, X는 시도 번호 변경. 끝난 시도의 마지막 단계도 보일 수 있다. |
| 14 | 준비 승인 A 또는 거절 F. F는 타이머 위임을 되돌리기 전이다. |
| 15–17 | B는 하위 절전 호출 직전, C는 PC 경로의 SPM 함수 호출 직전, Y/N은 그 함수의 true/false 반환이다. |
| 18 | K/E는 클럭 복구 함수의 0/오류 반환, L은 해당 호출 조건 미충족. L2나 전압·주파수 실측은 포함하지 않는다. |
| 19–20 | R/r은 하위 절전 함수의 true/false 반환이다. D/d는 각각의 후정리·cstate 초기화 완료, V는 거절 후 타이머 처리와 cstate 초기화 완료다. |

칸 순서는 발생 시각을 표시하지 않는다. 관측 전 발생, 경합, 창 종료나 링 덮어쓰기로
공백이 생길 수 있다. 이전에 끝난 시도의 표본과 새 전이를 같은 것으로 합치지 않는다.
SGIR 쓰기, 수신측 기존 GIC 처리와 IPI 핸들러를 분리한다. SGI에는 요청 고유 번호가 없다.
PID 1의 S(선택), R(문맥 복원), W(대기 호출 복귀), `INIT_EXEC` 반환값,
`U5_TID` 사용자 호출, 개별 마운트 결과도 각각 독립적으로 확인한다.

### 검증과 한계

```sh
python3 -B tools/testing/e470s/check_idle_frame.py "$INT52"
python3 -B tools/testing/e470s/check_cpu_pm_veto.py "$IMAGE" "$SYSTEM_MAP" --profile fixed
python3 -B tools/testing/e470s/check_spm_pair.py "$IMAGE" "$SYSTEM_MAP" "$INT52" "$LEEG34"
```

- 첫 명령은 배포용 Boot 이미지에서 직접 커널을 꺼내고 내장 심벌을 읽는다.
  나머지 명령에는 같은 빌드의 비압축 Image와 System.map을 준다.
- ARMv7 격리 실행에서 준비 거절·정상·취소·늦은 표본 등 9개 조합, SGI 33개,
  PID 1 대기·깨움 순서 72개, 초기 레지스터 인계 4개를 확인했다.
  거절 후 재시도가 기존 11번 칸에 Y를 남겨도 새 F와 V는 보존됐다.
  기존 IRQ 창 종료 뒤 수신한 경우와 전달하지 않은 경우는 앞 12칸이 동일했다.
- 거절 24건에서 잘못된 통지 복구와 하위 호출은 각각 0건이었다. 정상 재시도
  12건, 추가 타이머 조건의 거절 12건과 재시도 6건을 확인했다. SAW2 명령
  144건, 절전 함수 48건(취소 16, 복귀 32)을 확인했다.
- ARM 커널과 모듈 17개를 빌드했다. 두 보드와 두 칩의 QCDT 4조합에서
  이미지 재추출과 ARM 초기 진입을 확인했다. INT51과 설정, 램디스크, QCDT,
  모듈 목록·심벌 버전, 헤더의 고정 필드는 동일하다.
- 비공개 시험에서 INT51 실기기 자료는 기존 판독기로 검증하고 새 판독기에서는 제외했다.
  INT51 위치를 이용한 합성 V3 기록과 기존 복구 커널의 복사 경로 및 수집 스크립트를
  대조했다. 309개 위치(두 워드가 링 경계를 가르는 84개 포함), 첫 세션 판독 48건과
  거부 대조 47건을 확인했다. 그래픽·마운트 결과를 포함한 합성 기록은 실측값이 아니다.
- 코어 교대, 펌웨어, 하드웨어 응답, 타이머 및 IRQ 전달은 모의했다.
  실제 전력 상태, 리셋을 거친 기록 보존, 화면과 Android 부팅은 미검증이다.

**다음 한 가지**는 INT52 첫 세션에서 12–20번 칸과 CPU2 수신·PID 1 복원을 함께 읽어
어느 소프트웨어 경계까지 근거가 남았는지 확인하는 것이다.

## 2026-12-16 KST · INT51 첫 부팅과 CPU2 절전 반환 표식의 관측 조건

기준 `f8efaa5c4a4`, 배포 `0ef3b1dd45f2`. 첨부본의 체크섬과 첫 세션의
빌드·기록 위치·프레임 검사를 통과했다. 복구 로더 구간은 제외했다.
INT49와 비교하면 빌드 표식을 제외한 진단 이름·반환값별 수가 같았다.
RPM 167의 송신 함수 반환과 수신 처리 순서가 달랐으나 두 세션 모두 일치하는
응답과 이후의 클럭 정리 완료가 관측됐다.

두 빌드에서 `/init` 열기, PID 1의 CPU2 큐 등록, 재스케줄 SGIR 쓰기와
작업자의 완료 통지 반환까지 확인했다. 완료 시점에 대기 노드가 없었으므로
크레딧을 남기는 경로다. 소비 여부는 미확인이다. 목적지의 인터럽트 처리,
PID 1 선택·복원, 대기 반환이나 사용자 모드 진입을 확인할 후속 기록은 없다.

[반환 시점 시험](check_idle_return_window.py)은 CPU2의 실제 ARM 상태 게시와
해제, PM 통지 체인, 반환 표식 검사·쓰기를 실행한다. 타이머·통지 응답,
절전 함수 결과, 상대 코어의 상태 읽기와 관측 시작 시점은 모의한다.

```sh
python3 -B tools/testing/e470s/check_idle_return_window.py "$INT51"
```

| CPU2 상태 4를 읽은 조건 | 절전 함수 | 반환 칸 |
|---|---|---|
| 첫 통지에서 거절 | 호출 전 종료, 원래 오류 전달 | 비어 있음 |
| 반환 검사 전 관측 시작 | 성공 / 취소 반환 | Y2 / N2 |
| 반환 검사 후 정리 중 관측 시작 | 성공 / 취소 반환 | 두 경우 모두 비어 있음 |

5건 모두 마지막 상태는 0이었다. 이 시험은 전원 상태의 실측이나 전체
현장 로그 재현을 포함하지 않는다. 빈 반환 칸만으로 절전 정지나 거절을
판정할 수 없어 제품 코드는 유지했다.

**다음 한 가지** — 동일 CPU2 절전 시도의 준비 결과, 하위 호출 진입·반환,
정리 종료 중 어느 시점에 송신이 겹쳤는지 구분할 수 있는 계측을 검토한다.

## 2026-12-16 18:47 KST · INT51 · /init 레지스터 준비와 사용자 PC 인계

통합 기준 `3681231638f`. 새 INT51 첫 실기기 로그는 없었다. Library에서
재확인한 배포본 `0ef3b1dd45f2`와 부팅 확인 3.4 `5cc10ab0`의 해시를 확인했다.
[기존 C5 시험](INT20-C5-ko.md)은 ELF 적재를 `set_brk` 입구까지 실행했고,
사용자 코드 시험에서는 호스트가 사용자 모드와 SP를 설정했다. 이번에는
[ARM 시험](check_init_handoff.py)으로 두 커널의 `start_thread`가 만든
72바이트 레지스터 프레임을 각 커널의 복귀 코드가 그대로 소비하는지 확인했다.

```sh
python3 -B tools/testing/e470s/check_init_handoff.py "$LEEG34_BOOT" "$INT51"
```

- 두 설정 모두 ARM EABI, ELF, MMU를 사용한다. 3.4는 `kernel_execve`의
  임시 프레임을 `memmove`로 옮긴다. INT51은 `current_pt_regs()`에 준비하고
  `ret_from_fork`의 커널 함수 복귀 지점부터 진행한다. 두 경로 모두
  `ret_to_user`에서 사용자 레지스터를 복원한다.
- 모의 스택 위치 2곳 × 커널 2종에서 대기 작업이 없는 4건 모두 CPSR
  `0x10`, PC `0x8cdc`, 기대한 SP로 진입했다. MagMa의 실제 첫 명령 3개
  실행 후 PC `0x8ce8`, SP 변화 −24바이트를 확인했다.
- `TIF_NEED_RESCHED`를 둔 4건은 3.4의 `work_resched` 또는 INT51의
  `do_work_pending`을 거쳐 사용자 복귀 전에 `schedule` 입구에 도달했다.
  거기서 관찰을 끝냈다. 바뀐 입력 순서와 잘린 이미지 4건은 모두 거부했다.
- 태스크·초기 스택·메모리 배치와 두 ARM 구간 사이의 exec 성공 반환은
  모의 조건이다. 사용자 PC·SP·CPSR 전환은 커널 명령이 수행했다. 연속
  부팅, 실제 페이지 준비, 물리 IRQ·절전 복귀와 기기에서의 PID 1 실행은
  미확인이다. 재현된 동작 차단이 없어 제품 코드를 유지했다.

**다음 한 가지** — 첫 정상 `I51_F733D19D` 세션에서 `INIT_EXEC=0` 뒤
PID 1의 `set_tid_address` 표식 `U5_TID`가 남았는지 확인한다. `E5_REGS`는
레지스터 준비까지만 뜻하며 후속 표식 부재만으로 정지를 판정하지 않는다.

## 2026-12-16 KST · INT51 · on_cpu 해제와 실행 큐 잠금 해제 사이의 깨움

기준 `f733d19d6b2`, 로컬 빌드 `0ef3b1dd45f2`, 시험 `827d9690b07`.
[입력 해시](vboard_int51.json)와 [재현 명령](VBOARD-ko.md)을 분리해 기록했다.
새 INT50 실기기 로그는 없었다. 기존 INT49·50 검사는 원래 해시와 알려진
INT50 실패를 유지했다. INT51은 이 검사와 별도로 제품 수정의 효과를 확인했다.

- INT50 대비 `2658e96a264`로 통지 횟수를 0에서 시작하고, `9f7c45ccc73`로
  거절된 절전 준비를 중단한다. 방송 타이머 위임을 되돌리고 절전 상태와
  체류 기록을 초기화한다. `fd934436a53`은 검증 기록이다. SAW2 수정
  `c9551cec2f9`를 유지했다. 기준에서 빌드 전용 변경은 `I51_F733D19D` 한 줄이다.
- 거절 24건에서 잘못된 통지 복원 0건, 하위 절전 진입 0건, 정상 재시도
  12건을 확인했다. 별도 타이머 조건의 거절 12건과 재시도 6건도 통과했다.
- 잠금이 남은 12건 모두 첫 획득 실패 후 CPU2가 잠금을 풀자 CPU0이 다시
  획득했다. PID 1의 CPU2 재등록, 완료 소비, 대기 노드 제거가 각 1회였다.
  기존 대조군을 포함한 완료·이동 시험 246건을 통과했다. 프로그램 동작을
  추가로 바꾸지 않았다. 두 순서에서 같은 S6·S8 기록이 나올 수 있다.
- 새 ARM 커널과 모듈 17개를 빌드했다. 설정·모듈 목록·심벌 버전과
  MagMa 램디스크, 부트 인자, QCDT는 유지됐다. r00/r03 × 칩 2종의
  `start_kernel` 진입, SAW 명령 144건, 취소·복귀 48건, SGI 33건을 확인했다.
  다른 이미지·잘린 파일·다른 심벌표를 모두 거부했다. 배포 파일을 다시 받아
  원본과 바이트를 비교하고 ARM 검사 결과가 같은지 확인했다.
- LogKit 판독 대조는 판독 48건, 보류 45건이었다. 합성 로그와 기존 로그를
  사용했다. 물리적 IRQ·전원 복귀, Android 부팅과 실제 화면은 미확인이다.

**다음 한 가지** — INT51 첫 정상 시도에서 절전 반환과 PID 1의 문맥 복원
기록이 같은 세션에 나타나는지 확인한다. 표식 누락만으로 정지를 확정하지 않는다.

## 2026-12-16 17:47 KST · PID 1이 큐에서 빠진 뒤 문맥 전환 중 들어온 깨움

통합 기준 `3e3e097e16a`, [ARM 시험](check_stopper_race.py) `477a3eb1123`,
[재현 명령과 교대 조건](VBOARD-ko.md). 새 INT50 첫 부팅 로그는 없었다.
INT49·50 기본 검사에서 고정 입력과 네 DT 조합이 일치했다. 배포 INT50의
기존 CPU PM 거절 오류 6건도 재현됐다. 아래 시험은 통합 기준과 제품 코드가
같은 후속 수정본 `9f7c45ccc73`의 연결 ARM 코드를 사용했다.

| CPU0이 처음 `on_rq=0`을 읽은 시점 | 건수 | 실제 `on_cpu` 로드 결과 | 건당 깨움 재등록 |
|---|---:|---|---:|
| 전환 완료 후 대조군 | 12 | 처음부터 0 | 1 |
| 전환 중, 두 번째 재시도 분기에서 교대 | 12 | 1 두 번 후 0 | 1 |
| 전환 중, 일곱 번째 재시도 분기에서 교대 | 12 | 1 일곱 번 후 0 | 1 |

CPU0은 1을 읽는 동안 새 CPU를 선택하거나 실행 큐에 등록하지 않았다.
CPU2의 ARM 코드가 `on_cpu`를 지우고 실행 큐 잠금을 푼 뒤 CPU0을 재개했다.
CPU0은 0을 읽고 CPU2를 선택했다. 같은 완료 객체의 `done`은 0→1→0으로
바뀌었고 대기 노드를 한 번 제거한 뒤 원래 `sched_exec` 호출자로 복귀했다.

신규 24건과 위 대조군을 포함한 기존 210건을 통과했다. 커널·심벌표가
다른 입력은 각각 거부했다. 재시도 유무에 따라 `S6`·`S8` 기록이 달라지지
않았다. 제품 코드 변경은 없고 실기기 메모리 순서·IRQ 전달·부팅은 미확인이다.

**다음 한 가지** — CPU2가 `on_cpu`를 지운 직후 실행 큐 잠금을 풀기 전에
CPU0이 0을 읽는 순서에서 CPU0이 잠금 해제를 기다린 뒤 한 번만 재등록하는지 확인한다.

## 2026-12-16 16:47 KST · 완료 통지와 CPU2 실행 큐 이탈 순서

통합 기준 `0b9975e9e6a`, [시험](check_stopper_race.py) `c334dbaeb02`,
[명령과 합성 조건](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
고정 INT49·50의 부트 구성과 네 DT 조합은 일치했다. 배포 INT50의
CPU PM 거절 오류 6건도 그대로 재현됐다. 아래는 통합 기준과 제품 코드가
같은 후속 수정본 `9f7c45ccc73`에서 실행한 ARM 시험이다.

| CPU0 통지 시점과 순서 | 건수 | 최초 / 잠금 후 `on_rq` | `ttwu_remote` 결과 | 건당 수면 이탈 / 깨움 재등록 |
|---|---:|---|---|---|
| CPU0이 먼저 실행 큐 잠금 획득 | 12 | 1 / 1 | 1 | 0 / 0 |
| 최초 읽기 후 CPU2가 먼저 이탈 | 12 | 1 / 0 | 0 | 1 / 1 |
| 최초 읽기 전에 CPU2가 이미 이탈한 대조군 | 12 | 0 / 미실행 | 미호출 | 1 / 1 |

- 최초 이동은 위 횟수에서 제외했다. 첫 행에서 PID 1은 CPU2에서
  `TASK_RUNNING`으로 복귀하고 재선택됐다. 나머지 두 행에서는 일반 깨움
  경로가 CPU2에 한 번 등록했다. 36건 모두 같은 완료 객체의 `done`이
  0→1→0으로 바뀌고 대기 노드를 한 번 제거한 뒤 원래 `sched_exec`
  호출자로 돌아왔다.
- 세 순서의 `S6`·`S8` 표식과 인자는 모두 같았다. 이 기록만으로는
  PID 1이 실제로 실행 큐에서 빠졌는지 구분할 수 없다. 기존 회귀 174건이
  통과했고 커널·심벌 불일치 입력은 각각 거부했다. 제품 코드 변경은 없다.
  실제 동시 실행, IRQ 전달과 실기기 부팅은 미확인이다.

**다음 한 가지** — CPU0이 처음 읽을 때 이미 `on_rq=0`이지만 아직
`on_cpu=1`인 구간에서, CPU2의 문맥 전환이 끝나기 전까지 CPU0이
재등록을 기다리고 이후 한 번만 등록하는지 확인한다.

## 2026-12-16 15:47 KST · CPU2로 이동한 PID 1이 먼저 잠드는 순서

통합 기준 `123d9ec3ab7`, [시험](check_stopper_after_move.py) `7e0887fbe67`,
[재현 방법](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다. 배포 INT49·50
기본 검사에서 고정 입력과 네 DT 조합은 일치했다. 배포 INT50의 CPU PM
거절 오류 6건도 재현됐다. 아래 시험은 제품 코드가 통합 기준과 같은
후속 수정본 `9f7c45ccc73`의 연결 ARM 코드에서 실행했다.

| CPU0 작업자의 마지막 기록 시점 | 건수 | CPU2 대기 반환 이후에 나타난 표식 |
|---|---:|---|
| CPU2 재개 전까지 기록 완료 | 12 | 없음 |
| 잠금 해제 직후부터 기록 지연 | 12 | `S8_WAKE=1`, `S8_SIG_OUT=0` |
| 깨움 기록 후 나머지 기록 지연 | 12 | `S8_SIG_OUT=0` |

- `S8_WAIT_IN=2` 직후에는 대기 목록이 비어 있었다. 이후 같은 완료 객체에
  배타 대기 노드 하나가 연결됐다. PID 1이 CPU2 실행 큐에서 빠지고
  idle 태스크로 전환된 뒤 잠금이 풀린 상태에서 CPU0이 한 번 통지했다.
- 36건 모두 CPU0에서 실행한 깨움 경로가 CPU2를 선택해 한 번 등록했다.
  CPU2가 PID 1의 대기 스택을 복원했고 노드를 제거했다. `done`은 0→1→0,
  `S8_WAIT_OUT=2`, `W2`, `S6_STOP_RET=0`과 원래 호출자 복귀를 확인했다.
  `S8_WAKE`와 `S8_SIG_OUT`이 뒤늦게 보여도 깨움 실패로 판정할 수 없다.
- 이전 선행 통지·이동 거절 24건과 완료·깨움·CPU0 복귀 114건이 통과했다.
  커널과 심벌표 불일치는 각각 거부했다. 제품 코드 변경은 없다.
  실제 IRQ 전달, PID 1 재개와 Android 부팅은 실기기에서 미확인이다.

**다음 한 가지** — CPU2가 대기 노드 등록 후 잠금을 풀었지만 실행 큐에서
빠지기 직전에 CPU0이 통지하는 경우를 검증한다. `ttwu_remote`가 중복 등록
없이 PID 1의 상태를 되돌리는지 확인한다.

## 2026-12-16 14:47 KST · PID 1이 실행 큐에 남아 있을 때의 이동과 선행 완료

통합 기준 `a1fd9f20424`, [시험](check_stopper_migrate.py) `1858e3390d1`,
[재현 명령과 모의 조건](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
기본 검사에서 배포 INT49·50의 고정 입력과 네 DT 조합은 일치했다.
배포 INT50의 CPU PM 진입 거절 오류 6건은 여전히 재현된다.
아래 결과는 통합 기준과 제품 코드가 같은 수정본 `9f7c45ccc73`의 ARM 시험이다.

| 최초 CPU2 선택 후 조건 | 건수 | `__migrate_task` 반환 | 건당 CPU0 제거 / CPU2 삽입 | 큐 표식 | 선택·재개·대기 반환 |
|---|---:|---:|---:|---|---|
| 이동 가능 | 12 | 1 | 1 / 1 | `E2` | `S2 R2 W2` |
| CPU2 온라인, 비활성 | 6 | 0 | 0 / 0 | `I0` | `S0 R0 W0` |
| PID 1의 허용 목록에서 CPU2 제외 | 6 | 0 | 0 / 0 | `F0` | `S0 R0 W0` |

- 24건 모두 `migration_cpu_stop`은 0을 반환했다. 이동 성공 12건도
  `M2`가 비어 있었다. 이 순서에서는 `set_task_cpu`가 먼저 실행되고
  이후 `E44_QUEUE` 기록 시 이동 감시가 시작된다. `M2`만으로 이동을 배제할 수 없다.
- 같은 완료 객체에서 `S8_CREDIT=0` 기록 당시 `done=1`이었다.
  PID 1의 저장된 문맥과 스택을 복원한 후 대기 노드 없이 한 번 소비했고
  `stop_one_cpu` 반환값 0과 원래 `sched_exec` 호출자로의 복귀를 확인했다.
- 기존 완료·깨움·CPU0 복귀 114건, 태스크 선택 96건, IRQ 복귀 시험
  (idle에서 스케줄 진입 102건, 재대기 6건, SVC 대조 2건)도 통과했다.
  불일치 커널과 심벌표는 각각 거부했다. 제품 동작은 변경하지 않았다.
  실제 CPU 선택, IRQ 전달, PID 1 복귀 및 Android 부팅은 미확인이다.

**다음 한 가지** — 이동 후 CPU2가 작업자의 완료 통지보다 먼저 PID 1을
실행하는 순서에서 CPU2 대기 등록과 통지 후 재개를 확인한다.

## 2026-12-16 13:47 KST · CPU0에서 다시 선택된 PID 1의 완료 대기와 복귀

통합 기준 `8e72dbe3155`, [시험](check_stopper_local.py) `a6af034cd6f`,
[재현 명령과 합성 조건](VBOARD-ko.md). 새 INT50 첫 부팅 로그는 없었다.
기존 INT49·50의 고정 입력과 네 DT 조합이 일치했고 배포 INT50의
CPU PM 거절 오류 6건은 그대로 재현됐다. 아래 결과는 통합 기준과
제품 소스가 같은 후속 수정본 `9f7c45ccc73`의 연결 ARM 코드에서 얻었다.

| 합성 시계 간격 | 시험 수 | PID 1 선택 전 기존 태스크로 복귀한 횟수 | PID 1 복귀 |
|---|---:|---:|---:|
| 10 ms | 6 | 건당 4회 | 6 |
| 6 ms | 6 | 건당 7회 | 6 |

두 조건 모두 경과 시간 0에서 처음 스케줄했다. 각 조건은 절전 모드
2종과 거절 지점 3곳을 조합했다. 간격과 횟수는 이 시험의 입력과 결과로만 쓴다.

1. MC 플래그 `0x22f`, `sched_wake_to_idle=0`에서 최초 `S6_STOP_IN=2`는
   CPU2를 가리켰다. 이미 잠든 PID 1은 `O0`으로 기록됐고 깨울 때
   CFS가 CPU0을 선택했다. CPU2의 실행 큐는 비어 있었다.
2. `S8_WAKE=1` 후 기존 태스크가 계속 선택된 동안 같은 대기 노드와
   `done=1`이 유지됐다. 이 구간에서는 PID 1 선택·재개 표식이 없었다.
3. 12건 모두 CPU0에서 `S0` 이후 PID 1의 저장 레지스터와 스택이
   복원됐고 `R0`, `S8_SWITCH=0`이 이어졌다. 대기 노드를 제거한 뒤
   같은 완료 객체를 한 번 소비했다. `S8_WAIT_OUT=0`은 복귀 CPU 번호다.
   `stop_one_cpu` 반환값 0, `W0`, `S6_STOP_RET=0`과 원래 `sched_exec`
   호출자의 복귀 주소를 확인했다.

기존 깨움 54건, 완료 대기 48건도 통과했다. 다른 커널 또는 다른 심벌표는
각각 거부했다. 새 제품 결함이 재현되지 않아 시험과 문서만 변경했다.
실기기의 CPU 선택·깨움·부팅 진척은 미확인이다.

**다음 한 가지** — 완료 통지가 대기 등록보다 앞선 경우 기존에 모의 처리한
`__migrate_task`를 연결해 실행 큐에 남아 있는 PID 1의 실제 이동 여부를 확인한다.

## 2026-12-16 12:47 KST · 완료 통지에서 PID 1을 깨울 CPU와 실행 큐 등록 시점

통합 기준 `d3dba170004`, [시험](check_stopper_wake.py) `183253a54f0`,
[고정 입력과 재현 명령](VBOARD-ko.md). 새 INT50 실기기 로그는 없었다.
INT49·50 기본 검사에서 고정 입력과 네 DT 조합이 일치했다. 배포 INT50의
CPU PM 거절 오류 6건은 계속 재현됐다. 아래는 통합 기준과 제품 소스가
같은 후속 수정본 `9f7c45ccc73`의 ARM 실행 결과다.

| 합성 도메인 조건 | CPU0·2의 sd_llc_id | TTWU_QUEUE | 건수 | 깨움 대상과 등록 시점 |
|---|---|---|---:|---|
| MC 초기 플래그 유지 | 0·0 | 켬 | 6 | CPU0 로컬 등록까지 |
| 부하 기준 선택 | 0·0 | 켬 | 12 | CPU2에 IRQ 전 직접 등록 |
| 부하 기준 선택 | 0·2 | 켬 | 12 | CPU2의 scheduler_ipi 처리 중 등록 |
| 부하 기준 선택 | 0·2 | 끔 | 12 | CPU2에 IRQ 전 직접 등록 |
| 부하 기준 선택 | 0·0 | 끔 | 12 | CPU2에 IRQ 전 직접 등록 |

54건 모두 `sched_exec`은 CPU2를 선택했다. 이동 콜백은 이미 대기 중인
PID 1을 CPU0에서 발견해 `O0`을 기록했다. 깨울 때 CFS가 CPU를 다시
골랐다. MC 초기값에서는 CPU0에 남았고 이 6건은 선택·복귀를 검사하지
않았다. CPU2로 간 48건에서는 `M2`가 직접 등록과 지연 등록 모두에서
먼저 나왔다. 따라서 `M2`만으로 CPU2 실행 큐 삽입이나 실행을 확정할 수 없다.

지연 등록 12건은 IRQ 전에 `TASK_WAKING`, `on_rq=0`으로 `wake_list`에서
기다렸다. `sched_ttwu_pending`이 목록을 비우고 한 번 등록했다. 직접
등록 36건에서는 IRQ 전에 이미 `TASK_RUNNING`이었다. CPU2의 48건 모두
실제 ARM 선택·스택 복원 후 `S8_WAIT_OUT=2`, `S6_STOP_RET=0`까지 확인했다.
다른 완료 객체와 상태 불일치로 인한 깨움, 중복 요청에 따른 이중 등록은
없었다. 기존 완료 대기 48건과 태스크 선택 96건도 통과했다. 커널 또는
심벌표가 다른 입력은 각각 거부했다. 새 기능 결함은 재현되지 않아 제품
코드는 유지했다. 실기기 토폴로지와 인터럽트 도달, Android 진입은 미확인이다.

**다음 한 가지** — MC 초기 플래그에서 CPU0에 등록된 PID 1이 작업자
실행 종료 후 같은 CPU에서 선택되고 원래 완료 대기를 빠져나오는지 확인한다.

## 2026-12-16 11:47 KST · PID 1 완료 통지부터 sched_exec 반환까지

통합 기준 `137f180106f`, [시험](check_stopper_wait.py) `d6eee0cef74`,
[고정 입력과 재현 명령](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
고정 INT49·50 기본 검사에서 네 DT 조합과 입력을 확인했고 배포 INT50의
기존 CPU PM 거절 오류 6건을 재현했다. 아래는 통합 기준과 제품 소스가
같은 별도 수정본 `9f7c45ccc73`의 연결 ARM 코드 결과다.

| 순서 | 시험 수 | 원래 객체의 상태 | 올바른 통지 후 노드 제거 | 정상 반환 |
|---|---:|---|---:|---:|
| 대기 전 통지 | 12 | 대기 시 이미 완료 | 0회, 등록 없음 | 12 |
| 등록 후 통지 | 12 | 등록된 PID 1 대기 | 12회 | 12 |
| 다른 객체만 먼저 통지 | 12 | 36회 관찰 모두 대기 유지 | 12회 | 12 |
| 통지 보류 | 12 | 36회 관찰 모두 대기 유지 | 12회 | 12 |

마지막 두 행은 관찰 후 원래 작업을 실행한 결과까지 포함한다. 관찰 중
조기 반환은 없었고 제품 대기에 시간 제한을 추가하지 않았다. 48건 모두
동일한 스택상의 완료 객체에서 `done`이 0→1→0으로 한 번만 변했다.
`S8_CREDIT=0`과 `S8_WAKE=1`은 깨움 처리의 `!left` 값이다.
두 조건 모두 표식 시점의 완료 잔량은 1이었다.

CPU2에서 복원한 호출자의 `S8_WAIT_OUT=2`, `stop_one_cpu` 반환값 0,
`S6_STOP_RET=0`과 `sched_exec` 반환을 확인했다. 기존 태스크 선택 96건,
IRQ 복귀 156회와 스케줄러 진입 102건도 통과했다. 다른 커널과 심벌표는
각각 거부했다. 새 기능 오류가 재현되지 않아 제품 코드는 유지했다.
실제 기기의 깨움과 PID 1 재개, Android 진입은 미확인이다.

**다음 한 가지** — 대기 노드가 있는 경우 모의 처리한 `try_to_wake_up`을
실제 ARM 코드로 연결해, PID 1의 상태 검사부터 실행 큐 등록 요청까지 확인한다.

## 2026-12-16 10:47 KST · CPU2의 태스크 선택과 전환 뒤 복귀

통합 기준 `ff96bd1f956`, [시험](check_irq_pick.py) `3d9eec39e7d`,
[고정 입력과 재현 명령](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
INT49·50 기본 검사에서 네 DT 조합과 입력이 일치했고, 배포 INT50의
기존 CPU PM 거절 오류 6건을 재현했다. 아래는 제품 소스가 통합 기준과
같은 별도 수정본 `9f7c45ccc73`의 연결 ARM 코드에서 얻은 모의 결과다.

| CPU2의 CFS 후보와 기록 창 조건 | 횟수 | 선택 PID | 스택 복원 | S2 | R2 |
|---|---:|---:|---:|---:|---:|
| PID 1만 대기 | 12 | 1 | 12 | 12 | 12 |
| PID 1 없음, PID 27만 대기 | 12 | 27 | 12 | 0 | 0 |
| 두 후보 중 PID 27의 가상 실행시간이 짧음 | 24 | 27 | 24 | 0 | 0 |
| 두 후보 중 PID 1의 가상 실행시간이 짧음 | 24 | 1 | 24 | 24 | 24 |
| PID 1만 대기, 처음부터 기록 종료 | 12 | 1 | 12 | 0 | 0 |
| PID 1만 대기, 선택 직후 기록 종료 | 12 | 1 | 12 | 12 | 0 |

두 후보는 같은 우선순위다. 삽입 순서를 바꿔도 가상 실행시간이 짧은 쪽이
선택됐다. 96건 모두 커널이 선택 결과로 `rq->curr`를 갱신하고 저장된
레지스터와 스택을 복원했다. `E44_PICK`은 교체 전, `E44_RUN`은 교체와
실행 큐 잠금 해제 후다. 기록 창만 닫아도 복원은 성공하면서 `S2`만 남을
수 있었다. 실기기에서 기록 창이 닫혔는지는 확인되지 않았다.

잘못된 PID 1 기대값과 `S2`만 있을 때의 잘못된 `R2` 기대값을 검출했다.
다른 ARM 커널과 심벌표도 각각 거부했다. 이전 IRQ 복귀 156회, 스케줄러
진입 102건, 유휴 반복 6건과 SVC 대조 2건도 통과했다. 새 기능 결함은
재현되지 않아 커널은 변경하지 않았다. 합성 프레임의 복원은 실기기 부팅
진척을 입증하지 않는다.

**다음 한 가지** — 합성 호출자 대신 실제 완료 대기 경로에서 저장한
스택으로 CPU2 전환 뒤 PID 1이 완료 카운트를 소비하고 대기에서 반환하는지 확인한다.

## 2026-12-16 09:47 KST · CPU2의 IRQ 복귀부터 스케줄러 입구까지

통합 기준 `10e951c3971`, [시험](check_irq_schedule.py) `2f323b4a3c2`,
[고정 입력과 재현 명령](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
INT49·50 기본 검사에서 배포 INT50의 기존 절전 거절 오류 6건을 재현했다.
엄격 검사 종료값은 2다. 아래 결과는 별도 수정본 `9f7c45ccc73`의 ARM 코드로
확인했다. 통합 기준까지 제품 소스 차이는 없다.

| CPU2 유휴 중 받은 요청 | 시험 수 | 예외 복귀 | schedule 진입 | 다음 유휴 반복 |
|---|---:|---:|---:|---:|
| 타이머와 재스케줄 | 96 | 144 | 96 | 0 |
| 재스케줄만 | 6 | 6 | 6 | 0 |
| 타이머만 | 6 | 6 | 0 | 6 |

두 절전 모드와 세 거절 위치에서 선점 카운트 1인 CPU2는 IRQ 복귀 중
`preempt_schedule_irq`에 들어가지 않았다. 요청이 있던 102건 모두
`NEED_RESCHED`를 보존한 채 유휴 루프에서 `tick_nohz_idle_exit`와
`schedule_preempt_disabled`를 거쳐 `schedule`에 진입했다. 별도 카운트 0
대조에서는 재스케줄 요청이 있을 때만 IRQ 복귀 중 `__schedule`에 진입했다.

서로 다른 빌드의 커널과 심벌표를 각각 거부했다. 기존 두 IPI 순서와
단독 대조 240건, 타이머 120건, 절전 거절 24건과 추가 12건, 전원 차단
복귀 16건, 얕은 절전 16건도 통과했다. 이 조건에서 새 기능 오류는
재현되지 않았다. 제품 코드는 그대로다. 실제 기기의 IRQ 수신과 PID 1
실행 재개는 미확인이다.

**다음 한 가지** — `schedule`에서 `__schedule`로 이어지는 CPU2의 다음
태스크 선택을 PID 1이 실행 큐에 있는 경우와 없는 경우로 나눠 확인한다.

## 2026-12-16 08:47 KST · CPU2 타이머와 재스케줄 IPI 동시 대기

통합 기준 `4e48022a2c7`, [시험](check_timer_resched.py) `b641911ca40`,
[고정 입력과 재현 명령](VBOARD-ko.md). 새 INT50 첫 부팅 기록은 없었다.
INT49·50 기본 검사는 배포 INT50의 기존 오류 6건을 재현했다. 엄격 검사의
종료값은 2다. 아래는 별도 수정본 `9f7c45ccc73`의 연결된 ARM 코드를 실행한 결과다.

| CPU2 처리 순서 | 거절 횟수 | 대기 비트 값 | 타이머 콜백 | scheduler_ipi | 정상 재시도 |
|---|---:|---|---:|---:|---:|
| 타이머 → 재스케줄 | 96 | 6 → 4 → 0 | 96 | 96 | 48 |
| 재스케줄 → 타이머 | 96 | 6 → 2 → 0 | 96 | 96 | 48 |
| 타이머만 | 24 | 2 → 0 | 24 | 0 | 12 |
| 재스케줄만 | 24 | 4 → 0 | 0 | 24 | 12 |

거절 240건 모두 하위 절전에 진입하지 않았다. 다른 종류의 비트 조기 해제나
중복 콜백은 없었다. CPU1의 위임과 CPU3의 독립 대기를 유지했다. 별도 대조에서
관측 사본의 두 번째 대기 비트를 누락시키자 두 순서 모두 검사가 실패했다.
커널과 심벌표를 각각 다른 입력으로 바꾼 경우도 거부했다. 기존 타이머
120건, 코어 거절 24건과 추가 12건, 절전 복귀 16건, 얕은 절전 16건,
클러스터 24개 시퀀스와 CPU0 대조, SGI 33건이 통과했다.

시각과 IRQ 전달 순서를 통제한 모의시험이다. 실제 동시 실행, 물리적 기상,
PID 1 실행 재개는 미확인이다. 제품 코드는 변경하지 않았다.

**다음 한 가지** — 거절 뒤 두 IPI를 처리한 CPU2에서 실제 ARM 예외 복귀와
유휴 루프를 이어 실행해 `NEED_RESCHED`가 `schedule()` 진입으로 연결되는지 확인한다.

## 2026-12-16 07:47 KST · CPU2 절전 거절 직후 타이머 복원

통합 기준 `fd934436a53`, 시험 `6b8f2ae42f1`. [실행 및 입력](VBOARD-ko.md).
새 INT50 첫 부팅 기록은 확인되지 않았다. 고정 INT49·50 기본 검사에서
배포 INT50의 거절 후 진입 6건을 재현했고 엄격 검사는 2로 종료했다.
아래 수치는 별도의 수정본 ARM 실행 결과다.

| CPU2 거절 시점 | 거절 횟수 | 방송 IPI | 로컬 재예약 | 최종 콜백 | 정상 재시도 |
|---|---:|---:|---:|---:|---:|
| CPU0이 이미 방송을 요청함 | 24 | 24 | 0 | 24 | 12 |
| 방송 전, 기한 1 ns 경과 | 24 | 24 | 0 | 24 | 12 |
| 방송 전, 기한이 현재 시각과 같음 | 24 | 24 | 0 | 24 | 12 |
| 미래 기한 | 24 | 0 | 24 | 24 | 12 |
| 기한 없음 | 24 | 0 | 0 | 0 | 12 |

CPU2 단독 절전과 전원 차단 두 모드, CPU1 투표 유무, 세 수신자의 연속 거절을
조합했다. 매회 만료 이벤트는 한 번만 도착했다. 거절 120건에서 클러스터
준비와 하위 절전 진입, 정상 종료 통지, 중복 로컬 예약은 모두 없었다.
CPU1의 기한과 위임을 보존했고 정상 재시도 60건이 통과했다. 전달 누락과
중복 대조를 모두 검출했다. 기존 거절 검사와 절전 복귀 16건도 통과했다.

CPU0과 CPU2의 실행 순서와 시각을 통제한 ARM 모의시험이다. 실제 기기의
동시 실행, 인터럽트 전달과 부팅 정체 원인은 미확인이다. 커널 동작 변경은 없다.

**다음 한 가지** — CPU2가 방송 타이머 IPI와 재스케줄 IPI를 함께 기다릴 때
두 수신 순서에서 각각의 대기 비트와 콜백이 독립적으로 처리되는지 확인한다.

## 2026-12-16 06:47 KST · 코어 절전 거절 처리와 ARM 대조

기준 `19c9b971404`, 통지 횟수 초기화 `2658e96a264`, LPM 조기 반환
`9f7c45ccc73`, [재현 시험](VBOARD-ko.md) `42f6dc1d2ee`.
새 INT50 실기기 첫 부팅 로그는 없었다. 배포본과 수정 후보의 입력을 분리했다.

| ARM 커널 | 거절 시 취소 대상 오류 | 거절 뒤 하위 절전 진입 | 연속 거절 뒤 정상 재시도 |
|---|---:|---:|---:|
| 배포 INT50 및 통합 기준 각각 | 24/24 | 24/24 | 12/12 |
| 횟수 초기화만 | 0/24 | 24/24 | 12/12 |
| 조기 반환만 | 24/24 | 0/24 | 12/12 |
| 두 변경 적용 | 0/24 | 0/24 | 12/12 |

- 기본 검사 4.49초, ARM 확장 18.49초. 고정 INT49·50 입력에서 기존
  `KNOWN FAILURE`를 확인했고 엄격 검사는 완료 문구와 함께 2를 반환했다.
  수정본 검사는 통합 기준과 두 부분 수정 대조군을 모두 거부했다.
- CPU2에서 단독 절전과 전원 차단, CPU1 투표 유무를 조합했다. 각 조합의
  정상 진입 1회 뒤 수신자별로 2회 연속 거절과 정상 재시도 1회를 실행했다.
  거절은 모의 수신자가 반환한 `NOTIFY_BAD`다. 실제 ARM 통지 체인은
  `-EPERM`을 반환했다. 수정본은 순서대로 0·1·2개만 취소하고 클러스터
  준비와 정상 종료 통지를 생략했다. 타이머와 CPU 상태를 정리하고
  governor에 오류를 전달했다. 절전 횟수와 체류 시간은 늘지 않았다.
- 방송 타이머 명시 및 미사용 합성 조건에서 `-EAGAIN` 12회와 재시도
  6회를 확인했다. 시스템 suspend의 PC·SPC 호출 순서는 유지됐다. 허용
  단계가 없을 때는 기존과 같이 오류를 출력하고 0을 반환했다. 이 경우
  하위 호출은 없었다. suspend 대조에서는 클러스터와 전원 함수를 대체했다.
- 네 빌드의 설정, 모듈 17개의 목록과 심벌 버전, r00/r03 DTB가 일치했다.
  INT50의 칩 두 종류와 보드 두 종류를 조합한 네 DT를 대조했다. 최종
  압축 전 ARM 커널 SHA-256은
  `f30b245c62715552b958a0e50b68ce5ebf7d9ea8696a56a4a38760d0a6cd477e`다.
  휴대폰용 이미지는 만들지 않았다.
- 수정본에서 절전 취소·복귀 16건, 클러스터 24개 시퀀스와 CPU0 대조,
  RPM 24건, SGI 33건, 얕은 절전 복귀 16건, 진입 취소 계상 32건을
  확인했다. 네 DT의 CPU0~3에서 SAW2 명령 오프셋은 17 → 35 → 17이었다.
  공통 CPU PM과 Qualcomm LPM의 오류 경로가 바뀐다. 다른 플랫폼의
  하드웨어는 시험하지 않았다. 물리적 복귀, 실제 통지 거절 및 CPU2 정체와의
  인과관계는 확인되지 않았다.

**다음 한 가지** — 거절 직후 방송 타이머에서 로컬 타이머로 돌아오는 동안
이미 만료된 타이머 요청이 한 번만 처리되는지 대조한다.

## INT50 · E470S 가상 보드 1차 · 2026-12-16 KST

통합 `e35f528292f`, 직전 검토 `bc37c94c137`, 배포 INT50 `557bcc1e791`.
[실행 방법과 한계](VBOARD-ko.md) 및 [고정 입력](vboard_int50.json)을 먼저 확인한다.
새 INT50 실기기 첫 부팅 기록은 확인되지 않았다. 이전 INT49 복구 재시도는 제외했다.

- r00/r03 × `0x7e015201`·`0xb8015201`에서 실제 INT50 압축 해제와 MMU 전환,
  `start_kernel` 진입점까지 확인했다. 네 CPU의 SAW2 v2.1 명령 오프셋은
  RPM 요청에서 INT49 17, INT50 35였다. 나머지 단독 절전 요청은 모두 17이었다.
- 두 배포 커널에서 CPU2에 IRQ를 주지 않은 경우와 기록 창을 닫은 뒤 처리한
  경우의 96바이트가 같았다. 창이 열린 대조군은 수신 기록을 남겼다.
  SGI 33건, PM 취소·복귀 16건, 클러스터 24시퀀스와 단일 CPU 대조,
  RPM 실패·재시도 24건에서 기존 기대값을 확인했다.
- **기존 결함 재현**. 앞선 호출 순서 모형을 INT50 ARM 코드로 대조했다.
  두 절전 모드와 CPU1 투표 유무를 조합해 수신자 3개 중 하나가 거절하도록 했다.
  24회 모두 실제 `cpu_pm_enter()`가 -EPERM을 반환해도 하위 절전 함수에
  진입했고 3개 모두에 취소와 종료 통지가 전달됐다. 기대 취소 수는 0·1·2개다.
  하위 전원 복귀를 성공으로 모의하면 바로 다음 정상 재시도 12회가 완료됐다.
  실제 부팅 중 거절 여부는 미확인이며 제품 코드는 유지했다.
- 하네스 `1d08bcbc417`. QEMU 정상·efs 별칭 누락을 개발 중 두 쌍과
  최종 한 쌍으로 확인했다. 세 쌍 모두 정상은 5개 성공, 실패 대조는
  /efs만 -2였다. 한 쌍 안에서는 SD 전체 해시가 같았다. 다시 생성한 쌍끼리는
  SD 전체 해시가 달랐으며, 시스템 파일 내용 해시와 관측 결과는 같았다.
  최종 한 쌍에서 마운트 반환 10건과 mountinfo 20회, Binder 버전 및
  관리자 등록을 확인했다. 응답 실패 4건은 로그 사본을 바꾼 판독기 대조다.
- 기본 2.12초, ARM 확장 12.40초, 최종 VM 포함 160.70초. 엄격 모드는
  알려진 결함을 보고하고 2로 종료했다. 기준 이미지 혼동, 설정·램디스크·
  DT 조합·명령행·메모리 기준 불일치 6개 대조군을 각각 거부했다.

**다음 한 가지** — 별도 시험 빌드에서 코어 통지 횟수 초기화와 거절 시
조기 반환을 분리해 같은 ARM 대조군으로 취소 대상과 성공 계상을 비교한다.
일치하는 새 실기기 로그가 있으면 첫 시도 분석이 우선이다.

## INT50 후속 · 2026-12-16 04:47 KST · 코어별 절전 진입 거절

통합 기준 `e35f528292f`. INT50 첫 부팅과 일치하는 새 로그는 확인되지
않았다. 아래는 **소스 대조와 호출 순서 모형**의 결과다. 이번 항목은
ARM 실행과 기기 검증이 남아 있어 커널 동작을 변경하지 않았다.

### 소스에서 확인한 두 경계

1. `kernel/notifier.c:96`은 호출할 때마다 기존 `*nr_calls`를 증가시킨다.
   `kernel/cpu_pm.c:99–114`의 `cpu_pm_enter()`는 이 값을 초기화하지 않고
   거절 시 `nr_calls - 1`개에 `CPU_PM_ENTER_FAILED`를 보낸다. 앞서
   초기화한 160행의 카운터는 클러스터용이다. 코어별 취소 대상 수는
   보장되지 않는다. 거절한 수신자와 뒤의 수신자는 취소 대상에서 제외해야 한다.
2. `drivers/cpuidle/lpm-levels.c:644–741`에서 타이머 전환 후
   `cpu_prepare()`가 `cpu_pm_enter()`의 오류를 버린다. 호출자는
   클러스터 준비와 절전 함수를 거쳐 복귀 시 `cpu_pm_exit()`까지 호출한다.
   이때 정상 종료 통지가 전체 목록으로 간다. 방송 타이머 진입과 이탈이
   각각 한 번이어도 전원 통지 순서는 틀릴 수 있다. 등록한 상태의
   `st->flags = 0`으로 공통 cpuidle의 `CPUIDLE_FLAG_TIMER_STOP` 분기는
   실행되지 않는다. `from_idle=false`인 시스템 suspend는 별도 경로다.

LG G2 CAFans `251c5495f838`의 같은 파일도 657행에서 클러스터 준비 전에
반환값을 버리고 673행에서 종료를 통지한다. 삼성 3.4 `5cc10ab0`은 `arch/arm/mach-msm/lpm_levels.c`
741–758행에서 시스템 준비 후 전원 함수를 호출한다. 그 안의 `msm-pm.c`
555·605행에서 진입 통지와 종료 통지를 처리하며 역시 거절을 검사하지 않는다.
두 비교본의 코어별 카운터도 초기화되지 않았다. 3.4의 정리 순서를 그대로
적용할 근거는 없다.

### 소스 기반 모의 대조

수신자 3개, `NOTIFY_BAD`를 `-EPERM`으로 변환하는 규칙, 하위 전원
함수는 호출되면 성공하는 조건을 사용했다. 두 모드(`standalone_pc`, `pc`)마다
카운터 시작값을 0과 1로 가정했다. 각 조합에서 정상 1회 뒤 1·2·3번째
수신자별로 2회 연속 거절과 정상 재시도 1회를 차례대로 적용했다.
초기화되지 않은 C 변수의 실제 값이나 발생 확률을 측정한 것이 아니다.

| 통합 흐름 모형 | 거절 뒤 하위 진입 및 전체 종료 통지 | 취소 대상 초과 | 정상 재시도 |
|---|---:|---:|---:|
| 기존 | 24/24 | 12/24 | 12/12 |
| 코어별 카운터만 0으로 초기화 | 24/24 | 0/24 | 12/12 |
| 카운터 초기화 없이 거절 시 조기 반환 | 0/24 | 12/24 | 12/12 |
| 두 조건 함께 적용 | 0/24 | 0/24 | 12/12 |

모형은 타이머 전환 요청과 복귀 요청의 수만 확인했다. 실제 타이머 상태는
확인하지 않았다. 통합 소스의 GIC, ARM 아키텍처 타이머, VFP, PMU와
워치독의 해당 콜백은 `NOTIFY_OK`를 반환한다. 실기기에서 거절이 발생했다거나
CPU2 정체의 원인이었다는 근거는 없다.

**다음 한 가지** — `check_pc_balance.py`의 빈 통지 목록을 격리 ARM 시험에서만
세 수신자로 구성해 동일한 거절과 재시도를 실행한다. 거절 순서별 취소 대상
0·1·2개, 정상 종료 통지와 하위 진입 0회, 타이머와 다른 코어 투표 보존,
음수 상태 반환과 성공 시간 미계상, 바로 다음 정상 진입을 함께 확인한다.

## INT49 후속 · CPU 절전 명령 선택과 웜부트 벡터

배포 소스는 `77090e48456`, 기존 검증 기준은 `26be405a4f0`, 수정은
`c9551cec2f9`다. 배포본을 교체하지 않았다. 기존 로그에 수정 결과를
소급해 적용하지 않는다.

### 실기기에서 확인한 범위

INT49의 검사값과 `I49_60CD29E5`가 맞는 첫 일반 부팅만 판독했다.
이후 리커버리 진입 과정은 제외했다. `init/main.c`의 초기화 번호와
INT49 `System.map`을 대조하면 웜부트 주소 등록 `msm_pm_boot_init`
(06c), SPM 드라이버 등록 (080), PM 드라이버 (357), 절전 레벨 등록
(35a)의 반환값은 각각 0이다. 개별 CPU가 절전 프로그램을 실행했거나
복귀 벡터를 거쳤는지는 이 값으로 알 수 없다.

1. `/init` 열기 성공 후 CPU0의 이동 작업에서 CPU2 큐에 PID 1을 넣었다.
   `kernel/sched/core.c`에서 큐 등록 직후 `cstate`를 읽고 E2를 쓴다.
   `idx + 1 = 4`는 네 DT 모두 `pc`다. `drivers/cpuidle/lpm-levels.c`는
   코어·클러스터 준비 전에 이 값을 설정하고 복귀 정리 뒤에 지운다.
2. 선점 검사 중 T2가 기록되면 관찰이 시작된다. `gic_raise_softirq`는
   SGIR 쓰기와 장벽을 지난 뒤 C2를 쓴다. C는 단일 대상 마스크 `0x04`,
   2는 논리 CPU2다. 선점 검사에서 돌아와 앞서 읽은 값을 42로 쓴다.
   즉 4를 읽은 시점은 C2보다 앞이고, 42를 기록한 시점은 C2보다 뒤다.
3. `msm_pm_spm_power_collapse`는 SPM 설정 후 온라인 코어의 복귀 주소를
   지정하고 `cpu_suspend`를 호출한다. 이번 실행의 실제 명령, 전원 차단,
   취소, 웜부트 진입은 미관측이다. 절전 함수가 T2 직전에 돌아와 정리
   중이어도 4가 남을 수 있다. 복귀 슬롯 공백만으로 정지를 확정할 수 없다.
4. 기존 GIC 처리의 EOI 후 기록과 IPI 처리, PID 1 선택·실행 재개·대기 반환
   기록은 비었다. `S8_CREDIT`과 `S8_SIG_OUT`은 작업자 쪽 완료 통지까지다.
   패닉과 사용자 공간 실행도 미확인이다.

### 수정 근거와 비교

- 부팅 확인 삼성 `5cc10ab0`의 [명령 등록과 선택](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/arch/arm/mach-msm/spm_devices.c#L393-L394)은 요청의 RPM 통지 여부를 구분한다. 링크의 M_2.8과 비교한
  `spm_devices.c`, `msm-pm.c`, `pm-boot.c`, `idle-v7.S` 네 파일은 동일하다.
  양쪽 배포 DT에서 CPU별 SPC와 PC의 바이트열은 각각 일치한다.
- [LG G2 KR v2](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/boot/dts/lge/msm8974-g2-kr/msm8974-v2-g2-kr.dts)는 `msm8974-v2-lge.dtsi`와 `msm8974-v2.dtsi`를 통해 같은
  [전원 DT](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/boot/dts/qcom/msm8974-v2-pm.dtsi#L77-L80)를 포함한다.
  두 프로그램을 같은 모드로 등록한 [선택 코드](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/soc/qcom/spm_devices.c#L188-L222)와 하위 SPM, PM, 웜부트 코드가 INT49와 같다.
  [fe6c032d63f](https://github.com/CAFans/android_kernel_lge_msm8974/commit/fe6c032d63f998fb41e3fbaa1fec567653c7c4be)는 SAW2 v3.0의 단일 프로그램과 비트 17을 지원하면서 기존
  `notify_rpm` 비교를 제거했다. 동일 증상의 실기기 해결 사례는 확인되지 않았다.
- [Qualcomm 공통 DT](https://android.googlesource.com/kernel/msm/+/f4648b6df3276458c69b1cde0260ea99bc39e136/arch/arm/boot/dts/msm8974_pm.dtsi#60)도 두 명령을 구분하지만 세부 시퀀스와 레벨 체계가 다르다.
  [Nexus 5 설정](https://android.googlesource.com/device/lge/hammerhead/+/ca41e3918ef5709fdce6da1c5416c3b940ef060e/init.hammerhead.rc#252)은 충전 모드와 부팅 완료 시점의 정책이다. 부팅 완료 시 full PC idle은 CPU0,
  standalone idle은 CPU0~3에 쓴다. 첫 exec 이전의 E470S에 복사하지 않았다.

INT49의 단일 모드 검색은 RPM 통지를 요청해도 앞의 SPC를 골랐다.
`samsung,jactivelteskt` CPU, SAW2 v2.1, 전용 handshake 속성 없음,
두 명령이 함께 존재하는 경우에만 통지 요청 시 뒤의 PC를 선택한다.
DT 값이나 전원 정책, GIC 복원, 워치독 설정은 바꾸지 않았다.

### ARM 회귀와 한계

같은 GCC 4.8 및 `jactivelteskt_defconfig`의 압축 해제 커널과 해당 심벌표,
배포 INT49와 삼성 3.4의 두 원본 이미지를 쓴다. Unicorn 2.1.4에서 실행한다.

```sh
cd tools/testing/e470s
python3 -B check_spm_pair.py "$OLD/Image" "$OLD/System.map" "$INT49" "$SAMSUNG34" --before
python3 -B check_spm_pair.py "$NEW/Image" "$NEW/System.map" "$INT49" "$SAMSUNG34"
for suite in check_sgi_window check_pc_balance check_rpm_reject
do
    python3 -B "$suite.py" "$NEW/Image" "$NEW/System.map"
done
```

- 수정 전후 각각 probe 28회와 모드 요청 144회. r00/r03 × 두 칩 × CPU0~3의
  SPC/PC 오프셋이 17/17에서 17/35로 분리됐다. 수정 전 바이너리에 수정 후
  기대값을 적용하면 `SPM_CTL` 0x111 대 0x231에서 실패한다. WFI·retention,
  단일 명령, L2, 다른 보드, v3, handshake 유무 대조를 포함한다.
- 별도로 각 빌드에서 PC 함수 48회(취소 16, 복귀 32)를 실행했다. 삼성은 CPU
  번호, 3.10은 클러스터 × 4 + 코어 번호를 쓴다. DT의 단일 클러스터에서
  CPU2는 둘 다 슬롯 2다. 3.10에서 복귀 주소 기록과 캐시 정리 요청 범위를
  검사하고, 32회 모두 MMU가 꺼진 주소에서 `cpu_resume` 분기 목적지까지
  확인했다. 실제 버전 값, MMIO, CPU ID, 캐시 가시성, 펌웨어 및 suspend 결과는
  모의 입력이다. Krait 레지스터·MMU 복구와 인터럽트 전달은 실측하지 않았다.
- ARM vmlinux, 모듈 17개와 두 DTB 빌드 통과. 네 QCDT 항목의 DTB와 설정,
  모듈 목록·심벌 표는 INT49와 동일하다. SGI 33건, 절전 정리 16전이,
  RPM 거절·재시도 6묶음도 통과했다.

다음 한 가지는 같은 CPU2 실행 시도에서 **선택된 SAW 명령과 복귀 결과**를
연결해 취소 반환과 웜부트 벡터 진입을 구분하는 것이다. 이 변경만으로
실기기 부팅 정지 원인을 확정할 수 없다.

## INT49 · PID 1 이동 시점의 SGI와 절전 복귀 관측

기준은 통합 `60cd29e5943`과 배포 INT48이다. INT48의 첫 일반 부팅에서
`/init` 열기와 CPU2 큐 등록, `T2` 및 작업자의 완료 통지를 확인했다.
나중 두 시도는 제외했다. `T2`는 송신 함수 호출 직전이다. 수신과
PID 1 재개 기록이 비어 있어 중단 지점과 리셋 원인은 미확정이다.

빌드 `77090e484569f7e5ff6409f6be8f625431869d73`은 진단 전용이다.
`I49_60CD29E5`의 뒤 8자리는 기준 커밋에서 땄다. CPU 배정과 절전
선택, IPI 처리 및 pending 해제 순서, 보호 설정을 유지했다. 표식 기록
비용으로 인한 시간 차이는 남을 수 있다.

### 첫 부팅 판독

기존 LogKit에서 첫 일반 부팅과 같은 세션의 `S44ID` 및 `S44V2`를
확인한다. 기존 8칸 뒤에 같은 검사 형식으로 4칸이 추가됐다. 각 칸의
둘째 문자는 논리 대상 CPU다. 위치 순서는 사건 발생 순서를 뜻하지 않는다.

| 슬롯 번호 | 기록 지점 | 해석 |
|---|---|---|
| 8 | GIC SGIR 쓰기 및 기존 장벽 통과 | A~H는 대상 인터페이스 0~7, Z는 빈 마스크, X는 복수 비트 |
| 9 | 기존 IRQ 처리에서 재스케줄 SGI의 EOI 뒤 | A~H는 이미 읽은 IAR의 송신 인터페이스 0~7. 고유 요청 번호 없음 |
| 10 | 큐 등록 직후 읽고 선점 검사 후 기록 | 0은 활성 표시, 1~4는 선택한 절전 단계, U는 범위 밖. 물리 상태 미확인 |
| 11 | 관찰 중 대상 CPU에서 확인한 첫 절전 함수 반환 | Y와 N은 백엔드의 참과 거짓. SGI로 깨어났다고 단정할 수 없음 |

8·9·11은 송신 결정 T가 기록된 창에서만 수집한다. 수신이 송신 측 기록보다
앞설 수도 있다. 별도 INTACK 읽기는 없다. 점 8개는 미관측이며 불완전한
기록, 세션이나 위치 불일치, 잘못된 검사값은 판정에서 제외한다. PID 1
선택 S, 복원 뒤 실행 R, 대기 이후 W, `S6_MM_IN`과 사용자 공간은 구별한다.

### 회귀와 범위

GCC 4.8, jactivelteskt_defconfig, Unicorn 2.1.4 및 해당 빌드의
비압축 Image와 System.map을 사용한다.

```sh
f=tools/testing/e470s/check_sgi_window.py
python3 -B "$f" int48/Image int48/System.map --before
python3 -B "$f" int49/Image int49/System.map
```

- 각 빌드에서 송신 및 모의 IRQ 25건과 4개 절전 단계의 반환·재시도 8건이
  통과했다. 실제 ARM 명령을 실행하고 GIC 입력, 수신 시점, 절전 결과는
  모의로 제공했다. 수신 시 IAR 읽기는 기존의 유효 IRQ와 루프 종료 확인
  각 한 번이었다. 기록 불가 조건에서도 송신과 콜백이 수행됐다.
- 별도 ARM 시험에서 큐 등록 시 상태 0~4를 확인했다. 첫 부팅의 기록
  배치를 사용한 합성 7건에서 후속 두 번은 제외했다. LogKit 모의 판독은
  42건을 읽고 40건을 거부했다. 229개 배치와 3,048개 부분 쓰기를 검사했다.
- 커널과 모듈 17개를 빌드했다. 최종 이미지의 r00/r03 및 칩 두 종류
  모두 ARM 진입까지 확인했다. 램디스크·장치 트리·설정은 INT48과 일치했다.
  그래픽 시험 두 건은 고정 링크 주소를 현재 심볼에 맞춘 뒤 기존 결과와
  일치했다. 그래픽 오브젝트의 코드와 재배치 정보를 대조했다.
- 별도 VExpress 가상 보드에서 램디스크의 합성 볼륨 3개, 빈 cache 대조,
  5개 연결을 확인했다. 3개 및 빈 cache 시험의 coldboot 시간 초과가 남았다.
  이 시험은 MSM8974 부팅이나 Android 서비스 동작을 확인하지 않는다.

다음은 INT49의 첫 부팅에서 8·9번과 H, S, R이 어느 지점까지 함께
남는지 확인하는 것이다. 실기기 IRQ 전달, 부팅과 화면 복구는 미검증이다.

## INT47 후속 · 2026-12-16 02:47 KST · RPM이 클러스터 절전 요청을 거절할 때

새 INT47 실기기 로그는 없었다. 통합 기준 `9af3f77adb7`에서 절전 요청이
거절된 뒤 **L2는 복구되지만 클러스터 종료 통지와 실패 기록이 빠지는 문제**를
ARM에서 재현했다. 배포 INT47과 삼성 3.4의 r00/r03 × 두 칩 DT를 확인했다.
INT47의 `qcom,notify-rpm`은 `last-core-only`인 L2 PC에만 있어 이 시험은
CPU0만 온라인으로 뒀다. 앞 회차 CPU2 합류 시험 84건은 반복하지 않았다.

### 어느 단계에서 달라졌나

- 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/rpm-smd.c`는 먼저 요청을
  비우고 수신 인터럽트 마스킹 결과를 반환한다. 마스킹을 거절하면
  `lpm_levels.c`는 진입 인덱스를 기록하지 않고 L2 기본값을 복원한다.
  이 경로에는 3.10의 클러스터 PM 통지나 실패 통계가 없다.
- 3.10 `drivers/soc/qcom/rpm-smd.c`는 마스킹 후 요청을 비운다.
  마스킹 실패(`-ENODEV`) 때는 해제 0회, 요청 처리 실패(`-EAGAIN`) 때는
  RPM 함수 내부에서 해제 1회였다. 두 경우 모두 MPM 진입과
  `msm_rpm_exit_sleep()` 호출은 0회였다. RPM 코드는 그대로 뒀다.
- 수정 전 `cluster_configure()`는 실패하면 L2를 복원해도 `last_level`을
  기본값으로 남긴다. `cluster_unprepare()`는 투표를 회수한 뒤 종료 통지와
  통계를 건너뛴다. `fb89f72fdcd`는 실패 시 통계를 닫고 기본 모드를 복구한
  다음 준비를 마친 항목에만 종료를 통지한다. PM 수신자가 거절하면 RPM에
  요청하지 않는다. 로컬 CPU가 기본 L2로 진행하는 기존 경로는 유지했다.
- 클러스터 PM 수신자 3개 중 두 번째가 거절해도 세 곳 모두에 취소가 갔다.
  `kernel/notifier.c`는 전달된 호출 수를 증가시킨다. `kernel/cpu_pm.c`의
  `cpu_cluster_pm_enter()`에서 이 값을 0으로 초기화해, 거절 이전에
  준비한 수신자만 취소하도록 했다. 클러스터 공통 코드에 적용되는 변경이다.

### ARM 격리 회귀

한 묶음은 같은 상태에서 정상 진입 → 같은 오류 두 번 → 정상 재시도다.
3.10은 `lpm_cpuidle_enter()`부터, 3.4는 선택 후 `lpm_enter_low_power()`부터
실행했다. 3.10은 SMD 마스킹·요청 처리 실패, L2 설정 실패, PM 통지 거절을
비교했다. 아래 수는 각 빌드에서 실행한 진입 횟수다.

| ARM 대상 | 횟수 | 결과 |
|---|---:|---|
| 삼성 3.4 | 4 | 마스킹 거절 후 L2 복귀와 재시도 정상 |
| INT47 `5385c15febf`, 통합 수정 전 `0c4acb3b586`, CAF `6478e734f27` | 각 16 | RPM 거절 두 번을 포함한 4회 중 종료 집계 2회, 실패 0회. PM 거절 후에도 RPM 진입 |
| 드라이버만 수정한 `fb89f72fdcd` | 16 | 종료 4회, 성공 2회, 실패 2회. PM 취소 대상 초과는 남음 |
| 두 수정 적용 `3804328a1bb` | 24 | 모든 묶음에서 성공 2회, 실패 2회. 수신자 1·2·3번 각각 거절 시 취소 대상 0·1·2개 |

통합 수정 전 커널은 `9af3f77adb7`과 시험·문서만 다르다. CAF 비교 빌드의
LPM, RPM, CPU PM, notifier 및 클러스터 통계 소스는 CAFans `251c5495f838`과
일치했다. 실제 ARM 코드에서 PM 통지, RPM 진입·복귀, 클러스터 통계,
타이머 요청과 투표·잠금 정리를 확인했다. SMD 마스킹, 요청 처리 오류,
SPM·MPM, 수신자, 시간과 CPU 전원 함수의 성공 반환은 모의 입력이다.
실제 RPM 응답과 IRQ 전달, CPU2 재개, 전원 종료 원인은 확인하지 못했다.

두 수정이 포함된 ARM 커널과 모듈 17개를 빌드했다. 최종 설정과 모듈 목록,
심볼 버전은 INT47과 일치했다. r00/r03 DTB는 배포 INT47의 QCDT 네 항목과
패딩을 제외하고 각각 일치했다. 휴대폰용 부트 이미지는 만들지 않았다.

GCC 4.8의 비압축 ARM Image, 해당 System.map과 Unicorn 2.1.4로 재현한다.
이전 빌드 프로필은 당시 관측값을 확인한다. 수정 전 통합본은 기본 검사를
마스킹 실패에서, 드라이버 단독 수정본은 취소 대상 검사에서 통과하지 못했다.

```sh
f=tools/testing/e470s/check_rpm_reject.py
python3 -B "$f" samsung34/Image samsung34/System.map --profile samsung34
python3 -B "$f" int47/Image int47/System.map --profile int47
python3 -B "$f" before/Image before/System.map --profile before
python3 -B "$f" caf/Image caf/System.map --profile caf
python3 -B "$f" driver/Image driver/System.map --profile driver-only
python3 -B "$f" fixed/Image fixed/System.map
```

다음은 개별 코어의 `cpu_pm_enter()`가 거절될 때 `cpu_prepare()` 이후
타이머와 통지 정리가 짝을 이루는지 확인한다.

## INT47 후속 · 2026-12-16 01:47 KST · CPU2가 마지막으로 합류할 때

새 INT47 실기기 로그는 없었다. 통합 기준 `0c4acb3b586`에서 CPU2의
클러스터 투표와 취소 이후 재합류를 확인했다. 이번 조건에서 투표가 남거나
전원 요청을 중복 해제하는 오류는 재현되지 않아 커널 동작은 유지했다.

### 어떤 경로가 열리는가

- 배포 INT47과 삼성 3.4의 r00/r03 × 칩 두 종류에서 각각 네 DT를 확인했다.
  INT47의 L2 기본값은 retention이다. GDHS와 L2 PC에는
  `qcom,last-core-only`가 있고 L2 PC에만 `qcom,notify-rpm`이 있다.
  `drivers/cpuidle/lpm-levels-of.c`는 기본 레벨의 최소 인덱스를 0으로 두고
  나머지 두 레벨의 2와 3에서 클러스터 합류 기준 2를 정한다.
- `drivers/cpuidle/lpm-levels.c`의 `cluster_select()`는 온라인 CPU가
  둘 이상이면 GDHS와 L2 PC를 건너뛴다. `board-8974.c`가 지정한
  `msm8974_smp_ops`는 `cpu_disable`을 지정하지 않아 ARM 기본 경로가
  CPU0 오프라인 요청을 거절한다. 따라서 이 구성에서 CPU2가 마지막으로
  합류해도 다른 코어가 온라인이다. CPU2 자체의 PC와 클러스터의 RPM
  절전 요청은 구분해야 한다.
- 삼성 3.4 `5cc10ab0`은 `qcom,allow-synced-levels`가 없고
  `arch/arm/mach-msm/lpm_levels.c`에서 여러 코어가 켜져 있으면 L2를
  기본 모드까지 허용한다. CPU2 기본값은 WFI라서 두 PC 모드는 선택 이후
  진입점에 시험 입력으로 제공했다. PM 함수가 void여서 취소 결과는 비교하지 않았다.
- [CAF 원본](https://github.com/CAFans/android_kernel_lge_msm8974/commit/251c5495f8380c0d8d6c21282a83cb394fcbc41f)과
  ARM 비교 빌드 `6478e734f27`의 `lpm-levels.c`, `lpm-levels.h`와
  `lpm-levels-of.c`는 동일하다. CAF에는 E470S의 종류별 IPI 비트가 없다.

### 검증 결과

`check_cluster_votes.py`는 ARMv7에서 코어별 레지스터와 스택을 분리하고,
공유 메모리에 실제 합류·선택·설정·해제 코드를 실행한다. 3.10은
`lpm_cpuidle_enter()`, 3.4는 `lpm_enter_low_power()`부터 시작한다.
기존 70건은 반복하지 않았다. CPU 전원 함수의 반환, SPM·RPM·MPM,
알림 수신자, 시간과 QoS는 모의 입력이다. 실시간 병렬 동작을 재현하지 않았다.

| ARM 대상 | CPU2 시나리오 | 결과 |
|---|---:|---|
| 통합 `0c4acb3b586` | 24 | 취소 반환 -EINTR, 투표와 다음 진입 정상 |
| 배포 INT47 `5385c15febf` | 24 | 이전 성공 번호 반환 확인, 투표 정리 정상 |
| CAF msm8974-perf | 24 | 이전 성공 번호 반환 확인, 투표 정리 정상 |
| 삼성 3.4 | 12 | 동기화 수·투표 수와 기본 L2 복귀 정상 |

온라인 4개와 CPU0·2만 온라인인 경우, 단독 PC와 전체 PC를 조합했다.
정상 복귀, CPU2 우선 복귀, 다른 코어 우선 복귀를 비교하고 3.10에서는
IPI 대기, 지연 제약, 선택 도중 동기화 잠금이 풀렸을 때 다른 코어가 먼저
빠지는 경우를 추가했다. 각 시나리오에서 재합류 후 모든 코어를 복귀시켰다.

- 네 코어가 전체 PC에 투표해도 CPU2가 빠질 때 3.10 동기화 마스크는
  `0xf → 0xb`였다. 나머지 코어의 투표가 보존되고 전부 복귀하면
  오프라인 초기 비트만 남았다. CPU2의 클러스터 RPM·MPM 요청은 0회였다.
- 별도 양성 대조로 각 빌드에서 CPU0만 온라인인 조건을 두 번 실행했다.
  RPM 진입이 수락된 뒤 CPU PM이 취소되거나 정상 복귀해도 3.10의 RPM·MPM
  종료와 클러스터 종료 통지는 각각 한 번이었다. 3.4도 두 번 모두 RPM·MPM
  해제와 기본 L2 복귀가 확인됐다. 전원 공급자의 실제 응답은 검증하지 않았다.

ARM GCC 4.8의 비압축 Image와 대응 System.map, Unicorn 2.1.4로 재현한다.

```sh
f=tools/testing/e470s/check_cluster_votes.py
python3 -B "$f" current/Image current/System.map
python3 -B "$f" int47/Image int47/System.map --profile int47
python3 -B "$f" caf/Image caf/System.map --profile caf
python3 -B "$f" samsung34/Image samsung34/System.map --profile samsung34
```

실기기에서 어떤 모드가 선택됐는지, CPU2가 실제 깨어났는지와 부팅 정체
원인은 미확인이다. 다음은 CPU0 단독 대조군에서 RPM 진입 요청 자체가
거절될 때 클러스터 PM 진입 통지와 실패 정리가 짝을 이루는지 확인한다.

## INT47 후속 · 2026-12-16 00:47 KST · CPU2 Power Collapse 취소와 복귀

새 INT47 실기기 로그는 없었다. [앞선 취소 검사](INT47-IDLE-ko.md)는
전원 관리 함수를 호출하기 전의 재스케줄 요청을 다뤘다. 이번에는 호출한 뒤
전원 관리 함수가 실패를 반환한 경우를 확인했다. 직전 76건은 반복하지 않았다.

### 재현과 수정

- `drivers/power/qcom/msm-pm.c`의 `msm_pm_collapse()`에서 펌웨어 호출이
  그대로 돌아오면 0을 반환한다. `arch/arm/kernel/sleep.S`의
  `cpu_suspend_abort`가 0을 1로 바꾸므로 `!cpu_suspend(...)`는 거짓이다.
  정상 복귀는 `cpu_resume_after_mmu`를 거쳐 0을 반환한다.
- 기존 `lpm_cpuidle_enter()`는 실패도 선택한 상태 번호로 반환했다.
  `lpm_stats_cpu_exit()`는 실패를 기록하지만 `cpuidle_enter_state()`는
  성공 횟수·시간을 더하고 `menu_reflect()`는 갱신을 요청했다.
  동일한 결과가 배포 INT47, 통합 기준 `e141f2a2335`, CAF 대조군에서 나왔다.
- 복원을 모두 마친 뒤 PM 실패에만 `-EINTR`를 반환하도록 바꿨다.
  공통 통계의 마지막 체류 시간은 0이 되고 성공 횟수·누적 시간과 menu 이력은
  늘지 않는다. 바깥 `cpuidle_idle_call()`은 계속 0을 반환한다.
  정상 복귀와 이전 재스케줄 취소 처리는 유지했다. 공통 Qualcomm 드라이버의
  변경으로 이 경로를 사용하는 다른 보드에도 적용된다. 절전 선택 기준과
  하드웨어 제어 순서는 유지했다.

### ARM 시험과 범위

`check_pc_balance.py`는 3.10의 `cpuidle_idle_call()`에서 시작한다.
온라인 CPU 4개, CPU2가 마지막 코어가 아닌 조건에서 다른 코어의 투표가
없거나 CPU1의 투표가 남은 경우를 각각 구성했다. 모의 QoS 2000 µs와
예상 유휴 900/5000 µs로 실제 LPM 선택기가 `standalone_pc`와 `pc`를
선택했다. r00/r03 × 두 칩의 CPU 모드 순서와 클러스터 최소 인덱스
2·2·3이 동일했다. `lpm-levels-of.c`는 자식 순서와 모드 이름으로 파싱한다.

각 조건에서 펌웨어 호출 복귀로 취소 → 정상 재시도 → 매핑 준비가 없는
합성 오류(`idmap_pgd` 없음) → 타이머 이벤트가 대기 중인 조기 정상 복귀를
한 VM에서 실행했다. 같은 조건당 PM은 성공 2회·실패 2회를 기록했다.
공통 통계는 수정 전 4회·663 µs에서 수정 후 2회·603 µs가 됐다.
시간은 시험 시계 입력이다. 수정 전 커널을 수정 후 기준으로 검사하면
첫 취소에서 실패하는 것도 확인했다.

| 대조군 | 전환 수 | 확인 결과 |
|---|---:|---|
| 배포 INT47 `5385c15febf` | 16 | 실패 8건을 공통 통계에서 성공으로 집계 |
| 통합 수정 전 `e141f2a2335` | 16 | 동일한 8건 재현 |
| CAF `6478e734f27` msm8974-perf | 16 | 동일한 8건 재현 |
| 수정 후 jactivelteskt | 16 | 실패 8건 제외, 정상·조기 복귀 8건 유지 |
| 삼성 3.4 `5cc10ab0` | 6 | 두 모드에 취소·정상·조기 복귀를 입력해 정리 순서 비교 |

[CAF 원본](https://github.com/CAFans/android_kernel_lge_msm8974/commit/251c5495f8380c0d8d6c21282a83cb394fcbc41f)과
CAF 비교 빌드의 cpuidle 코어·menu·LPM 드라이버와 파서, msm-pm·lpm-stats,
ARM sleep.S·suspend.c, CPU PM·GIC, clockevents·tick-broadcast 소스는 동일했다.
CAF 설정에서는 JTAG 저장·복원 호출이 빠진다. 삼성 3.4는
`arch/arm/mach-msm/pm-data.c`의 CPU2 기본 설정에서 두 모드가 꺼져 있어
`cpuidle_enter_state()`에 단일 선택지를 공급했다. 이 비교로 3.4의 실제
부팅 중 선택 모드를 추정하지 않았다.

- 전체 PC에서 CPU→L2 클럭 해제, L2→CPU 복구를 확인했다. 단독 PC는 두
  클럭을 건드리지 않았다. SPM 설정·복구, 부트 벡터와 CPU PM 통지가 짝을
  이뤘고, 3.10에서 CPU2의 클러스터 투표만 지워졌다. 삼성 3.4는 클럭
  해제 안쪽에서 CPU PM을 호출하며 복귀 뒤 `cpu_count`가 원래 값으로 돌아왔다.
- 3.10에서 방송 타이머 마스크와 로컬 타이머의 shutdown→oneshot,
  조기 복귀 시 pending 해제, 다른 코어 비트 보존을 검사했다. 3.4는
  방송 타이머 진입·종료 통지까지 비교했다. 두 커널 모두 정리 중 IRQ가
  마스킹됐고 반환 시 허용됐다.
- 두 배포본의 DT 모두 `qcom,msm-qgic2`다. 삼성 3.4의 `arch/arm/common/gic.c`는
  기본 GIC의 CPU PM 알림을 등록한다. 3.10과 CAF의 `drivers/irqchip/irq-gic.c`는
  이 compatible에서 `skip_cluster_collapse_activites`를 설정해 해당 등록을 생략한다.
  시험은 빈 CPU PM 알림 체인에서 수행했다. 펌웨어·잠금 인계, MMU 복원,
  클럭·SPM·타이머 장치 콜백을 모의했다. 실물 GIC의 상태 보존과 IRQ 수신,
  전원 차단 여부, PID 1 진행 및 리셋 원인은 미확인이다.

### 재현

ARM GCC 4.8 비압축 Image와 동일 빌드의 System.map, Unicorn 2.1.4를 사용한다.

```sh
f=tools/testing/e470s/check_pc_balance.py
python3 -B "$f" before/Image before/System.map --profile before
python3 -B "$f" caf/Image caf/System.map --profile caf
python3 -B "$f" samsung34/Image samsung34/System.map --profile samsung34
python3 -B "$f" fixed/Image fixed/System.map
```

수정 후 ARM vmlinux와 모듈 17개가 빌드됐다. 설정·모듈 목록·Module.symvers는
수정 전과 동일하고 두 DTB는 배포 INT47의 QCDT 네 항목과 일치했다.
비압축 커널 SHA-256은 `c20d5f28833923c1e9aef2081f1a2da90ef75bd46bf6f174a041258e7dec7711`이다.
새 휴대폰 이미지는 만들지 않았다.

다음 확인 한 가지는 CPU2가 마지막 동기화 코어일 때 PC 취소 후
클러스터 전원 투표가 한 번만 해제되는지 확인하는 것이다.

## INT47 후속 · 2026-12-15 23:47 KST · CPU2의 마지막 절전 검사 이후

새 INT47 실기기 로그는 없었다. [앞선 통계 점검](INT47-IDLE-ko.md)의 32건과
별개로, CPU2가 마지막 재스케줄 플래그를 읽은 뒤 CPU0이 요청한 경우를 검사했다.
정상 입력에서 IRQ 복귀 결함을 재현하지 못해 커널 동작은 유지했다.

### 무엇을 실행했나

- `check_idle_return.py`는 CPU2의 idle 루프에서 시작한다. 마지막 플래그 읽기를
  실행 경로에서 찾고 그 명령 직후, WFI 경계, 별도 깨움 직후에 CPU0의
  `resched_task()`를 각각 실행했다. 3.10의 검사 위치는 `lpm_cpuidle_enter`,
  삼성 3.4는 `cpuidle_idle_call`이다. Cortex-A15 모형에 ARMv7 코드를 사용했다.
- CPU0이 먼저 `TIF_NEED_RESCHED`를 설정했다. CPU2가 그 전에 읽어 둔 값으로
  검사를 통과한 경우, SGIR 쓰기 뒤에도 PM 호출에 도달했다. 가상 깨움 이후
  CPU2가 IRQ를 허용한 시점부터 모의 INTACK와 예외 프레임을 공급했다.
  `__irq_svc → gic_handle_irq → EOI → handle_IPI → scheduler_ipi` 경로에서
  일반 레지스터, SP, LR, CPSR과 복귀 PC를 검증했다. 빈 wake_list와 별도
  스케줄러 작업이 없는 조건이다. 복귀 직후에도 재스케줄 플래그가 남아
  `schedule_preempt_disabled()`에서 선점 카운트가 1에서 0으로 바뀌고
  `schedule()`에 진입했다. PID 1이 선택되거나 실행됐는지는 검사하지 않았다.
- 삼성 3.4의 retention 복귀는 클럭 허용 후 SPM 클럭 게이팅 요청,
  3.10은 두 요청이 역순이었다. 양쪽 모두 IRQ를 허용하기 전에 두 호출을
  마쳤다. 삼성 3.4의 retention은 비교를 위해 선택기에 넣은 입력이다.
  당시 실기기의 선택 모드나 실제 전원·클럭 복구는 확인되지 않았다.

### 판정과 한계

| 모의 조건 | 확인한 결과 |
|---|---|
| 마지막 읽기 직후, WFI 경계, 깨움 직후 송신 및 지연 전달 | 각각 한 번 처리하고 원래 명령으로 복귀한 뒤 스케줄러 진입 |
| 송신 없이 별도 깨움 | 스케줄러 호출 없이 다음 idle 순환 진입 |
| 송신 후 별도 깨움, IRQ 처리는 보류 | H2 없이도 플래그를 읽고 스케줄러 진입. 소프트웨어 IPI 대기 상태 유지 |
| IRQ 처리 전에 기록 창 종료 | 실제 종료 함수를 모의 호출한 경우 H2 없이도 IRQ 처리·복귀 완료 |
| 깨움 입력 보류 | WFI 경계에서 관측 종료. 물리적 정체를 입증하지 않음 |

기록 창 종료는 진단 대조군이다. 정상 경로에는 `stop_one_cpu` 반환 후 W 표식 시도와
`e470s_slot_end`가 있다. INT46AB의 첫 부팅에서 이 순서대로 종료됐다는 증거는 없다.
T2만 있고 H2가 없을 때 수신 여부나 정지 위치를 확정할 수 없다.
실제 WFI 대기, 전원 차단, GIC 라우팅과 전달 시각, RAM 보존은 재현하지 않았다.
장치 등록과 시간·클럭·SPM·클러스터·RCU·tick 콜백은 시험 입력 또는 모의 호출이다.
두 코어의 명령을 순서대로 교차 실행했다. 이전 50건·12건·32건은 합산하지 않았다.

### 대조군과 재현

[CAF 원본 251c5495f838](https://github.com/CAFans/android_kernel_lge_msm8974/commit/251c5495f8380c0d8d6c21282a83cb394fcbc41f)의
Python 2 컴파일러 래퍼와 누락된 `fs/sreadahead_prof.h`로 전체 빌드가 중단됐다.
ARM 비교에는 기존 `6478e734f27`의 `msm8974-perf_defconfig`를 사용했다.
원본과 아래 10개 파일이 바이트 단위로 같았다. CAF에는 E470S용 진단이 없고
IPI 대기 표시는 종류별 비트 대신 CPU별 불리언 하나다. 실물 LG 보드에 대한 시험은 수행하지 않았다.

- `arch/arm/kernel/{entry-armv.S,process.c,smp.c}`, `arch/arm/configs/msm8974-perf_defconfig`
- `drivers/cpuidle/{cpuidle.c,lpm-levels.c}`, `drivers/irqchip/irq-gic.c`, `drivers/power/qcom/msm-pm.c`
- `kernel/cpu/idle.c`, `kernel/sched/core.c`

ARM EABI GCC 4.8로 빌드한 각 커널의 비압축 Image와 같은 빌드의 System.map을 사용한다.
시험은 Unicorn 2.1.4에서 실행하며, CPU2에 WFI와 retention 두 모드를 각각 입력한다.

```sh
testfile=tools/testing/e470s/check_idle_return.py
python3 -B "$testfile" integrated/Image integrated/System.map
python3 -B "$testfile" int47/Image int47/System.map
python3 -B "$testfile" int46ab/Image int46ab/System.map --profile int46ab
python3 -B "$testfile" samsung34/Image samsung34/System.map --profile samsung34
python3 -B "$testfile" caf/Image caf/System.map --profile caf
```

| ARM 입력 | 전체 통과 | IRQ 처리 후 원래 PC 복귀 | schedule 진입 |
|---|---:|---:|---:|
| 통합 `fa5e5719bed` | 16 | 10 | 12 |
| 배포 INT47 `5385c15febf` | 16 | 10 | 12 |
| 배포 INT46AB `11fa75a7a9a` | 16 | 10 | 12 |
| 삼성 3.4 `5cc10ab0` | 14 | 8 | 10 |
| CAF 비교 `6478e734f27` | 14 | 8 | 10 |

76건 모두 기대한 분기로 진행했다. IRQ를 공급한 46건은 모두 원래 PC로 복귀했다.
처리를 보류하고 별도 깨움을 준 10건도 스케줄러에 도달했다. 요청을 보내지 않은
10건과 깨움을 공급하지 않은 10건은 각각 재진입과 WFI 관측 종료 대조군이다.
표의 건수는 기기에서 측정한 성공률이 아니다.

**다음 한 가지**는 CPU2가 깊은 절전 모드를 선택한 경우에 한해,
최종 검사 이후 대기 중인 재스케줄 요청이 있을 때 개별 CPU의 power collapse
진입 취소와 복귀 경로를 확인하는 것이다.

## INT44 후속 · 2026-12-15 KST · 회전 레이어 제거와 미완료 반환 펜스

- 직전 `c36d5f19698` 다음 검증. 신규 INT44 실기기 로그 없음. 배포 INT44 `4f4fc837671`와 부팅 확인 삼성 3.4 `5cc10ab0f1b`의 압축 해제 Image, vmlinux 코드, r00/r03 × 두 칩 DT를 대조했다.
- R5 단일 화면에서 사용자 공간 할당 실패로 PLAY를 보내지 않은 뒤 회전 레이어를 빼고 화면 대상만 남겼다. ARM 격리에서 실제 HWC prepare, RotMgr::configDone, MdssRot::close를 거쳐 세션별 UNSET `0x40046d88`이 한 번씩 성공했다. 종료를 한 번 더 요청하는지 RotMgr에서 확인했고 추가 호출은 없었다. 소비자가 보관한 회전 FD로 R5 ZIP의 libsync·libc, 두 커널의 sync_fence_ioctl 및 poll을 실행했다.
- 96건 240프레임 중 60개 세션에서 미완료 72개를 확인했다. INT44 기본과 BWC 해제 대조 각 24개는 sync_timeline_destroy에서 오류로 종료됐다. poll은 POLLERR, 커널 반환은 -ENOENT, sync_wait(fd, 0)은 -1과 errno 2였다. 삼성 3.4는 타임라인을 보존해 24개 모두 관측 종료까지 대기 상태였다. poll은 0, 커널은 -ETIME, 사용자 errno는 62였다. 먼저 완료된 168개는 양쪽 모두 성공을 유지했다. 미제출 회전을 성공 처리할 근거가 없어 기능은 유지했다.
- FD 관리·시스템 호출 전달·할당과 물리 장치, 잠금·작업 순서 및 화면 대기는 모의했다. 동기화 자료 구조와 종료 시 상태 전환은 실제 ARM 코드로 확인했다. 화면 참조를 먼저 반납한 순서다. 실기기 실행 지연·화면·PID 1은 미확인이다.
- 작업방 `e470s-rot-unset.HuYUBeCz/E470S-INT44-R5-rotation-unset.zip` SHA-256은 `2a195655f83bb6179703e80b4ab34e653ee5a15b1106f4073920a12361e6833b`다. 압축 해제 후 `bash replay.sh`로 CSV와 JSON이 바이트 단위로 일치했다. 원본 이미지 없이 `python3 -B verify_result.py`로 기록을 대조할 수 있다.
- 다음은 화면 쪽에서 회전 펜스를 아직 기다리는 동안 UNSET이 먼저 가능한지 호출 순서와 잠금을 확인하고, 가능한 경우 대기 결과를 대조한다.

## INT44 후속 · 2026-12-15 19:47 KST · 회전 PLAY 전 할당 실패와 반환 펜스

- 기준 `a9045e60a34`에서 R5 기본 화면의 set → hwc_sync → draw → displayCommit → closeAcquireFds를 실행했다. INT44 `4f4fc837671`와 삼성 3.4 `5cc10ab0f1b`의 커널 Image, vmlinux 코드 구간, r00/r03 × 두 칩 DTB를 확인했다. 새 INT44 실기기 로그는 없었다.
- 삼성 3.4와 INT44 기본·BWC 해제 대조에서 ARM 격리 96개 시나리오, 336프레임. 할당 실패 84회에서 회전 펜스 발급 후 화면 쪽이 복제 FD를 참조했다. PLAY 없이 DISPLAY_COMMIT을 호출하고 복제 FD를 닫았다. 단일 화면 set은 -1, 레이어의 원본 FD는 미완료였다. 같은 세션의 재시도 72회에서 다음 정상 회전 작업자 실행 후 앞선 84개 점도 완료 조건을 만족했다. 41차 대조 12회는 PLAY 진입 뒤 입력 버퍼 확보에 실패해 -5 반환 전에 완료됐다.
- 화면 요청이 접수되고 두 번 모두 대기 만료를 모의하면 INT44 56건에서 FRAME_READY의 NOTIFY_BAD 뒤 믹서 설정 시 MDSS_SCREEN_FORCE_BLANK를 요청하고 기본값으로 복귀해 다음 프레임 재설정을 표시했다. 삼성 3.4 28건은 같은 조건에서 NOTIFY_OK를 반환했다. 실제 경과 시간·작업자 동시성·화면 출력·부팅 원인은 확인하지 않았다. 커널에서 PLAY 지연과 미제출을 구별할 취소 근거가 없어 보호 분기와 기능은 유지했다.
- 작업방 `e470s-rot-fence.eYYsF1ut/E470S-INT44-R5-release-fence.zip`의 SHA-256은 `73be965cbb39e3de2df86e0435cd5b6867487c9a66df86d27d645549487579d5`다. 새 폴더에서 `bash replay.sh`를 실행해 CSV와 JSON의 바이트 일치를 확인했다.
- 다음은 실패 직후 재시도 없이 회전 레이어가 제거될 때 UNSET과 세션 종료가 미완료 반환 펜스를 어떻게 처리하는지 확인한다.

## INT44 후속 · 2026-12-15 KST · 같은 회전 세션에서 해상도 전환과 복구

- 직전 점검 `cc02b971500` 이후 배포 INT44 `4f4fc837671`와 부팅 확인 삼성 3.4 `5cc10ab0f1b`를 대조했다. 양쪽 ARM Image와 각각 네 DT 해시를 확인했다. MagMa R5 단일 영상의 90도 회전에서 같은 객체와 세션을 유지하고 HWC draw, 두 커널의 mdss_mdp_rotator_setup과 평면 배치 계산을 격리 실행했다.
- 삼성 3.4, INT44 기본 BWC와 해제 대조에서 64개씩 총 192개 시나리오, 1,056프레임 통과. 1920×1080 ↔ 1280×720 전환에서 할당 실패 120회, 해제 실패 72회 모두 이전 출력 번호·오프셋이 객체에 남았지만 조회·PLAY·화면 전달은 없었다. 연속 실패를 포함한 144개 시나리오에서 오류 뒤 첫 정상 요청이 성공했다. 성공한 864프레임의 버퍼와 오프셋·쓰기 및 읽기 위치가 일치했다. 1920×1080 ↔ 1920×1088은 72번 전환에서 같은 용량을 재사용했다.
- 세션 최초 발급, 사전 검사의 승인 결과, 잠금·이전 작업 완료, ION 할당·해제, PLAY 응답과 실제 파이프는 모의했다. 해제 실패 시 기존 할당 유지 조건이다. 물리 DMA, 화면 표시, PID 1 재개는 미확인이다. 재현된 기능 오류가 없어 커널과 ROM을 유지했다.
- 작업방 `e470s-rot-resize.mh8435SS/E470S-INT44-R5-rotation-resize.zip`을 별도 폴더에 풀어 `bash replay.sh`로 CSV·JSON이 바이트 단위로 일치했다. ZIP SHA-256은 `52c8a2aa464d29fb461d2d57adc39c8316eb6135955ee26485f079ad4f2bbacf`다.
- 다음은 R5가 반환 펜스를 받은 뒤 사용자 공간 할당 실패로 PLAY를 보내지 않는 경우의 펜스와 다음 프레임 처리다. 41차는 PLAY로 커널에 들어간 뒤의 실패를 다뤘다.

## INT44 후속 · 2026-12-15 KST · BWC 회전 버퍼 크기와 평면 배치

- 속성 대조 `54e82b979c6` 이후 작업. 배포 INT44 `4f4fc837671`과 부팅 확인 삼성 3.4 `5cc10ab0f1b`의 zImage를 풀어 보관 ARM Image와 바이트 단위로 대조했다. 각 이미지의 네 QCDT 조합과 기존 속성 자료도 해시가 일치했다.
- 실제 R5 E470 HWC·libqdutils·liboverlay·libmemalloc과 두 커널의 ARM 함수를 격리 실행했다. 9개 영상 크기 × 삼성 3.4, INT44 기본 및 BWC 해제 대조 × 정상 / 첫 할당 실패 후 재시도 등 54건을 통과했다. 첫 할당 실패 27건에서 실패 프레임을 제출하지 않았고 뒤이은 요청은 복구됐다.
- 1920×1080 YUV 90도 회전에서 INT44 BWC의 프레임당 예약량 6,320,640바이트, 커널 요구량 3,152,640바이트(데이터 3,136,320 + 메타데이터 16,320). 둘째 프레임의 메타데이터 시작 오프셋은 9,456,960이었다. 삼성 3.4와 BWC 해제 대조는 각각 3,137,536바이트 요청, 3,110,400바이트 필요. 두 버퍼씩 108건에서 쓰기·읽기 배치가 같았고 프레임 범위를 지켰다. 커널 최소 크기는 허용하고 1바이트 부족한 대조는 -ENOMEM이었다.
- ION 할당과 ioctl 응답·세션, 파이프 연결은 모의했다. 3.4는 세션 설정 직후부터 대조했다. 새 실기기 로그, 실제 할당량·DMA·패널 결과는 미확인이다. BWC 용량 부족을 재현하지 못해 기능은 변경하지 않았다.
- 작업방 `e470s-bwc-rot.xBgo0aoN/E470S-INT44-R5-BWC-check.zip`의 `bash replay.sh` 재실행으로 CSV·JSON이 일치했다. ZIP SHA-256은 `e2625e5d7637b6c5dd85468242efc580fdbd4a00f2ebde5245b8989a9bad40e9`다.
- 다음은 같은 세션에서 해상도가 바뀌어 버퍼를 교체할 때 할당 실패 후 이전 오프셋 정리와 다음 프레임 복구를 확인한다.

## INT44 후속 · 2026-12-15 18:47 KST · MagMa R5의 MDSS 속성 해석

- 통합 기준 `f6d77d75ce7`, INT44 `4f4fc837671`, 삼성 부팅 확인본 `5cc10ab0f1b`. 양쪽 배포 이미지의 r00·r03 × 두 칩 ID를 대조했다. 통합 기준과 INT44의 MDSS, ARM DTS·설정 및 msm_mdp.h에 차이가 없다. 새 INT44 실기기 로그가 없어 PID 1 재개와 첫 화면은 미확인이다.
- 기본 패널 DT와 8974용 MDP 리비전 예시 3개를 각 커밋의 C show 함수에 넣어 24세트를 만들었다. 같은 버전·리비전의 네 DT 출력은 동일했다. E470 선택 HWC와 공통 libqdutils·liboverlay를 원본 ZIP 및 VM에 사용한 SHA-256과 대조했다. R5는 fb0의 `msm_fb_type → msm_fb_panel_info → mdp/caps → msm_fb_split` 순서로 읽었다. 비디오 모드, RGB/VIG/DMA 3/3/2, 축소·확대 4/20, decimation과 분할 0/0이 일치했다.
- ARM 격리 42건 통과. caps 열기 실패와 열린 뒤 읽기 실패는 반환 레지스터가 0과 1로 다르지만 두 경우 모두 파이프·기능이 비어 있다. 정상 대조에서 92바이트 MDPVersion 객체의 차이는 BWC 한 비트였다. 기본 속성, 화면 0, 1920×1080 90도 회전에서 `configureNonSplit → setBwc → configRotator → MdssRot::setFlags` 뒤 플래그가 삼성 0x100000, INT44 0x100400이었다. features의 bwc만 바꾸면 결과가 역전됐다. 폭 2050 또는 모의 debug.disable.bwc=1에서는 추가 비트가 없었다.
- 실제 하드웨어 리비전과 sysfs 값, 회전 제출 및 화면 출력은 미검증이다. 표준 라이브러리·속성 조회·회전 객체 공급을 모의했다. 기능 오작동이 입증되지 않아 커널·DT와 모호한 OVERLAY_PREPARE 처리는 그대로 유지했다. 작업방 `e470s-mdss-contract.Uw2ab1gf/E470S-INT44-R5-MDSS-evidence.zip`의 `bash replay.sh`로 두 결과 JSON을 재현했다. ZIP SHA-256은 `6060d48495d21137ecdf2043bff6aa011608392e2da643fb62ebd11e3ae17e92`다.
- 다음은 BWC를 요청한 회전 버퍼에서 R5가 계산하는 출력 크기와 INT44가 요구하는 메모리 배치의 일치 여부다.

## 41 · R5 회전 버퍼 준비 실패 시 펜스 완료

- 수정 `ea267d709c5` · 직전 통합 기준 `91a4a7a4096`. R5 hwc_sync의 회전 반복문은 별도 fb0 fd로 24바이트 BUFFER_SYNC(0x40186da2)를 보낸다. SET에서 발급된 세션 ID가 +8 위치에 있고 acquire 펜스 수와 flags는 0이었다.
- 3.10에서 회전 입력·출력 버퍼 획득이나 매핑이 실패하면 PLAY가 -5를 반환한 뒤 이미 발급한 펜스가 미완료로 남고 다음 요청이 같은 번호를 받았다. 삼성 3.4의 두 획득 실패는 펜스를 완료했다. 39차 E470S 구형 SET으로 만든 세션의 release 전용 요청만 기록하고, 아직 큐에 들어가지 못한 경우 한 번 완료한다. 반환 오류를 보존했다.
- 기존 ARM 산출물과 수정본 528개 시나리오를 대조했다. 수정본 96건 중 48건의 동작이 바뀌고 48건은 유지됐다. 실패한 PLAY 56회에서 반환 시 완료를 확인했고, 큐에 들어간 120회는 작업자 실행 후에만 완료됐다. C8·39차·41차의 네이티브 SET 대조군 결과가 일치했다. 37차 140건, 39차 192건, 40차 직접 PLAY 64건도 유지됐다.
- ARM Kbuild의 zImage SHA-256은 `c0ac7c14814167dc1fb81eb997bafb1e01e95dca364d5e670c3e429b766364de`다. 39차와 설정·17개 모듈·r00/r03 DTB가 일치했다. 실제 스케줄링과 DMA, 화면 출력은 검증하지 않았다. 기존 배포 C8에 이번 수정은 없다.
- `SHV-E470S-3.10-MagMa-FIX41-source-tests.zip`의 SHA-256은 `e3d1338b3fd2f2cfb2f88605debf2dd8e843e01163ca873fdf7ee19d80b037cf`다. 재현은 원본 파일과 기존 빌드를 갖춘 환경에서 `bash replay.sh "$TOOLS" "$ROM" "$BUILD34" "$BOOT34" "$BUILD_C8" "$BOOT_C8" "$BUILD39" "$BUILD41" "$BOOT10"`으로 한다. 원복은 기능 커밋 하나를 되돌린다.
- 다음 그래픽 점검은 앞 프레임의 작업자가 끝나기 전에 다음 BUFFER_SYNC가 들어오는 순서다. 새 C8 첫 부팅 로그가 오면 S8_WAIT_OUT과 S6_MM_IN을 먼저 확인한다.

## 40 · R5 직접 회전 세션 전달

- 삼성 3.4와 39차에서 SET → PLAY → UNSET의 세션 ID가 유지됐다. HWC 두 경로와 네 DT 선택자에서 R5 128건과 네이티브 대조 192건을 확인했다. 비활성 PLAY는 0을 반환하더라도 큐에 들어가지 않았다. 이 회차에서는 동기화 요청을 선행하지 않았다.
- 40차 자료 SHA-256은 `859b04ac4fada805ede27c93e8a3b5354661f0e0faf2e23e5d8d472340eb2e2b`다. PREPARE는 구형·신형을 명시적으로 구별할 근거가 없어 계속 보류한다.

## 39 · R5 기본 화면의 회전 전용 SET

[형식 판정과 회귀 절차](INT20-C8-FIX39-ko.md) · 기능 7647d6c19c7 · ARM 회귀 10cdf1baf53

- 구형 0xc2cc6d87 회전 요청을 R5 최초 호출부터 대조했다. 배포 C8과 37차에서는 -38이었다. 39차에서는 E470S S6D6FA0 기본 단일 비디오 화면에 한해 네이티브 회전 검사·세션 등록·해제로 이어졌다.
- 4개 선택자 × 48건 통과. 비교한 724바이트 SET 동작과 37차 화면 갱신 140건 유지. ARM 커널 빌드 후 17개 모듈·두 DTB와 최종 설정이 기존과 같았다. 믹서·DMA는 모의했고 화면 출력은 실기기 미확인이다.
- 그래픽 후속 한 가지는 반환한 세션 ID와 OVERLAY_PLAY에 들어가는 ID의 일치 여부다. C8의 새 로그가 오면 같은 첫 부팅에서 S8_WAIT_OUT과 S6_MM_IN을 먼저 확인한다.

## 38 · MagMa 레이어 준비

- 0xc0106da9의 16바이트 목록은 동일하고 내부 레이어는 716·724바이트다. 형식을 미리 지정한 48건은 통과했다. 39차에서 실제 R5와 CAF의 호출 순서를 대조했으며 이전 요청이나 목록에서 필수 형식 표식을 확인할 수 없어 PREPARE 수정을 보류했다.
- 38차 감사 자료 ZIP SHA-256은 6f272f1acf87820e35e024629a1526e2a6dfea8ca103081aff1a3b3cfdae2618이다.

## 37 · E470S 기본 화면 갱신 호환

[수정·재현 절차](INT20-C8-FIX37-ko.md) · 기능 49ff9f130fb · ARM 회귀 2f4cc9187fe

- E470S S6D6FA0의 단일 비디오 화면만 184바이트 구형 명령을 처리한다. 단일 영역을 왼쪽에 보존하고 오른쪽을 비운다. 3.4와 같은 조건에서 전체·부분·빈 요청 모두 최종 1080×1920 갱신으로 계산됐다.
- 수정 후 네 선택자 각각 35건 통과. 기존 200바이트 요청 13건과 범위 밖 7건의 결과는 각 선택자에서 동일했다. 17개 모듈과 두 DTB는 수정 전과 같다. 실기기 표시 및 PID 1 진입 이후 진행은 미확인이다.
- 다음 확인은 C8 첫 부팅에서 S8_WAIT_OUT과 S6_MM_IN이 순서대로 관측되는지다. 새 부트 이미지와 ROM 변경은 없다.

## 36 · MagMa-NX PCE의 R5 그래픽 요청

- 실제 E470용 hwcomposer.msm8974.so → liboverlay.so → libc.so에서 0x40b86da4를 확인했다. 3.4에서는 184바이트 복사 후 갱신 함수에 도달했다. 배포 C8은 0x40c86da4만 받아 구형 요청에 -38을 반환했다. 동일 호출의 재전송은 없었다.
- 36차 ARM 증거 ZIP SHA-256은 e9e0d10d5faf1de99887aa57b3e260f7dd6dee4b918d120cf9d2e12afd7cbdb6이다. 실제 HWC 실행 여부는 확인되지 않았다.

## 35 · 카메라 초기화 요청의 결과 전달

[재현 방법과 보드별 근거](INT20-C8-FIX35-ko.md) · 수정 ac7d2538645 · 회귀 4e1593a175a

- V4L2 호출에서 3.4 형식 미지원과 3.10의 빈 슬롯·할당 실패가 모두 성공으로 가려졌다. 수정 후 각각 -25, -22, -12로 전달된다. 수정 전후 ARM 시험 각 16건과 삼성 요청 대조 2건을 확인했다.
- 3.4 슬롯 0과 2의 전원 참조 28개, 이름별 ARM 인덱스 56건을 확인했다. 3.10에 대응 공급자는 있지만 공용 카메라 슬롯이 없다. 전원·결선과 요청 형식은 유지했다. MagMa의 실제 요청 및 카메라 동작은 미확인이다.
- 새 C8 로그가 없으므로 PID 1 판정은 보류한다. 우선 확인은 같은 첫 부팅의 S8_WAIT_OUT과 S6_MM_IN이다.

### 후속 읽기 전용 검토 순서

1. 새 C8 로그가 있으면 빌드와 부팅 세션을 확인한 뒤 PID 1과 초기 부팅부터 검토한다.
2. 그 외에는 확보된 MagMa R5 배포본의 HWC·gralloc·관련 Adreno 라이브러리부터 삼성 3.4와 배포 C8에 대조한다. 의존성, 장치 노드와 ioctl 번호, ARM32 자료 배치 및 커널 지원을 본다. 문자열만으로 호출을 단정하지 않고 정적 일치·정적 불일치·자료 부족·실기기 확인 필요를 구분한다.
3. 다음 순위는 카메라, 오디오, RIL이다. ROM·HAL·커널 교체 및 이미지 생성은 검토에 포함하지 않는다.

## 34 · 카메라 전원 이름 목록과 OF 경고

[ARM 판정표와 재현 절차](INT20-C8-FIX34-ko.md) · 수정 4f9cd8c897d · 시험 ea165d287c9

- 정상 문자열 목록을 불리언으로 검사해 발생한 경고를 수정했다. 모의 ARM 10건에서 해당 경고가 8회에서 0회로 줄었다. 반환·인덱스 접근 순서·공급자 조회 이름은 유지됐다.
- 목록이 있으면 타입보다 먼저 모든 위치를 읽는다. 한 칸 부족하면 -ENODATA로 중단한다. CAF 예시에서 별칭 순서만 바꾸면 두 위치가 모두 cam_vana를 가리킨다. 실물 결선은 미확인이다.
- 설정, ARM 모듈 17개와 두 DTB가 33차와 같다. E470S 네 선택자에 해당 속성이 없다. 새 C8 로그가 없어 다음 확인점은 기존 S8_WAIT_OUT과 S6_MM_IN으로 유지한다.

## 33 · 카메라 전원 요청과 실패 후 복구

[근거와 재현 절차](INT20-C8-FIX33-ko.md) · ARM 빌드 `0d9ef0aa2ea` · 시험 `e7d2e9feb3f`

- `daac2363902`와 `0d9ef0aa2ea`에서 E470S의 GPIO 부분 요청 실패를 복구한다. 다른 보드의 기존 MCLK 공유 대응은 유지한다.
- `5c2900d5ffa`와 `a86654d240f`에서 pinctrl 조회·활성화와 전원 공급자 오류 처리를 수정했다. SPI 전원 준비 실패 후 ID 조회 1회와 보정 전송 8회가 각각 0회로 줄었다. 정상 재등록과 ARM 회귀 9종 통과.
- 삼성 3.4의 REG_VS와 3.10의 VREG_TYPE_CUSTOM이 모두 숫자 1이다. 전원 속성을 그대로 복사할 수 없다. 3.10 카메라·EEPROM 노드 추가, 실물 결선 확인 또는 부팅 증상 해결은 이번 결과에 포함되지 않는다.

## 31·32 · 배포본 C8 초기 루트 및 ELF 별도 검증 기록

- 31차에서 배포본 ARM 초기 루트 구성은 모의 파일시스템에 /init 797,540바이트를 전달했다. 함수의 0 반환만으로 생성 성공을 판정할 수 없다.
- 32차에서 두 커널의 ELF 파일 오프셋과 BSS 초기화가 일치했다. 새 C8 로그가 없어 PID 1의 대기 복귀와 초기 메모리 준비 진입은 미확인이다. 이번 회차에 이전 시험을 반복하지 않았다.

## 30 · C8 eMMC 경로와 SPI EEPROM 보드 정보

[근거와 재현 절차](INT20-C8-FIX30-ko.md) · 기준 `6fcca947598` · ARM 빌드 `193608d945e` · 시험 `cacdfe97b08`

| 항목 | 확인 결과 |
|---|---|
| C8과 원복본 | 배포한 C8 `a16e7d375b4`와 3.4 `5cc10ab0` 각각 네 선택자에서 qcom,sdhci-msm의 첫 주소 0xf9824900과 커널 등록표 msm_sdcc.1이 일치한다. fstab은 /system → system, /data → userdata, /cache → cache다. C8은 ext4만 지원한다. |
| 실기기 구분 | 이전 TAR `4f7491a822d7`의 p23~25 ext4 마운트는 3.4 복구 세션이다. 새 C8 로그가 없어 C8의 블록 장치·by-name 링크·마운트는 미확인이다. mount_all 반환만으로 각 마운트의 성공을 판정하지 않는다. |
| EEPROM | 전용 GPIO가 없는 삼성 DT에서 3.4의 개수 0과 3.10의 -ENOENT 차이를 ARM으로 확인했다. `9698a53ad2a`에서 누락과 오류를 구분하고, `193608d945e`에서 보드 정보 정리를 수정했다. |
| 격리 시험 | 수정본에서 보드·GPIO 할당 실패 10건, 개수·조회 오류 4건, 전원·ID·전송 오류 12건을 각각 복구하고 재등록했다. 모델의 잔여 할당 0개. 실제 전원·핀은 구동하지 않았다. |

## 29 · SPI EEPROM 칩 식별과 등록 오류

[검증 결과와 재현 절차](INT20-C8-FIX29-ko.md) · 기준 `43a5a799e93` · ARM 빌드 `9cf1350ef28` · 시험 `477cfb01d10`

| 항목 | 결과 | 남은 확인 |
|---|---|---|
| 칩 식별 | `077f4d38dc6`에서 E470S의 번호 속성 두 개를 지원한다. 모의 응답 f8 14, ef 14 모두 정상. 불일치와 교차 조합은 -19. 기존 단일 ID 우선 | 보드별 실물 ID와 전기적 동작 |
| 초기 설정 | `33fc8a4598e`는 SPI 설정 오류를 즉시 전달한다. `1a1eaa78e20`은 cell-index 누락 시 두 할당을 회수하고 보드 정보 할당 실패에 -12를 반환한다. | 설정 성공 이후 실제 컨트롤러 상태 |
| 맵과 복구 | `9cf1350ef28`은 맵을 생략한 경우의 동작을 유지하고 메모리 부족을 전달한다. 실패 후 재등록과 제거, 읽기·CRC 회귀 통과 | 모의한 보드 자원 조회 내부의 소유권 |
| 빌드와 보존 | ARM 커널·모듈 17개, r00/r03 DTB와 두 칩 선택자 검증. DT와 설정 동일. C8·BOOT10·RD1·3.4 보존 | 실제 카메라 노드 없음. 새 C8 로그 없음 |

## 28 · SPI 카메라 보정 맵과 CRC 대조

[판정표와 재현 절차](INT20-C8-AUDIT28-ko.md) · 기준 `2754e6e8d57` · 호스트 검증 `a119d2fd589`

| 항목 | 결과 | 남은 확인 |
|---|---|---|
| 원복본 네 선택자 | 삼성 3.4의 camera@34가 같은 SPI Fidelix를 참조한다. 보정 데이터 4,288바이트와 CRC 16바이트다. | 3.10 DT에 카메라와 해당 EEPROM 노드가 없다. |
| 두 ARM 커널 | 삼성 속성을 그대로 넣으면 3.10 맵 파서가 -22를 반환했다. 메모리에서 형식을 변환해 읽기 주소·길이 8개와 CRC 4개가 모두 일치했다. | 실제 SPI 명령 파서와 칩 ID 선택 |
| 오류와 복구 | 두 커널 합계 전송 실패·재시도 16쌍, 데이터·CRC 불일치 16건을 구분했다. 기존 CCI 정상 80건과 복구 96쌍도 통과했다. | SPI 장치와 전원 동작은 실기기 미확인 |
| 보존 | 17개 빌드의 중간 파일 50,969개 압축 후 재검증. 2.88GiB 확보. C8·BOOT10·RD1·3.4 원복본 해시 유지 | 새 C8 실측 없음. 커널·DT 변경 없음 |

## 27 · CCI 연속 읽기 실패와 재시도

[재현 절차와 결과](INT20-C8-FIX27-ko.md) · 기준 `7d7159d855c` · 수정 `59b7d9eff86`

| 항목 | 결과 | 남은 확인 |
|---|---|---|
| 분할 읽기 | 26차에서 전송이 실패해도 부분 데이터와 0이 호출자의 값을 덮었다. 27차는 전체 성공 시에만 복사한다. | 하드웨어의 실제 응답 시간 |
| ARM 모의 | r00·r03 두 마스터에서 정상 80건, 실패와 정상 재시도 96쌍 통과. 할당 실패·지연 ACK·반환값 분리 검사도 통과했다. | EEPROM의 CCI 호출은 모의 연결이다. |
| 보드 대조 | 3.4 원복본의 네 선택자 모두 camera@34가 SPI Fidelix를 참조한다. 3.10에는 해당 EEPROM 노드가 없고 파서가 요구하는 속성도 다르다. | 보정 맵 8개와 SPI 읽기 경로 |
| 보존 | 커널·모듈 17개·DTB 2개 빌드와 이전 회귀 통과. 클럭·전압·보호 설정 및 배포본 유지 | 새 C8 실측 없음 |

## 26 · CCI 전송 복구와 PID 1 판독

[근거와 재현 절차](INT20-C8-FIX26-ko.md) · 기준 `bec5472eef7` · CCI `8a941c48765` · 호스트 판독 `c826a8e4bb5`

| 항목 | 판정 | 남은 확인 |
|---|---|---|
| CCI 전송·복구 | r00·r03, 양쪽 마스터, 읽기·쓰기에서 25차의 지연 신호 오인과 이중 리셋을 재현했다. 26차는 새 응답 없는 전송에 -110, 미복구 마스터에 -11, 오류와 정상 신호가 겹치면 -22를 반환했다. | 실제 센서·FIFO와 IRQ 타이밍 |
| 두 마스터와 추가 INIT | 같은 리셋 응답의 중복 소비를 막고 순서 반전과 닫기·재등록, 시간 만료 직후 완료 도착을 ARM에서 확인했다. | 동시 실행과 전기적 특성 |
| ARM 빌드 | 커널·모듈 17개·r00/r03 DTB, 기존 CCI·카메라 및 부팅 경로 7종 회귀 통과. 25차와 설정·DTB·장치 및 참조 목록 동일 | 삼성 카메라 센서와 플래시 연결 미완료 |
| C7 실측 | 첫 4,589행의 마지막은 S6_WORK_OUT=2다. 콜백 반환과 PID 1 재개는 미관측이다. | 같은 부팅의 S8_WAIT_OUT 또는 S6_MM_IN 이후 기록 |
| C8 모의 | 완료 알림 32건·초기 메모리 64건의 기존 시험을 유지했다. 기존 신호 전후를 활용해 로그 절단 40개 경계, 1건 유실의 두 누적 보고와 마지막 14개 누락을 구분했다. | 재개 대기와 정상 진행 후 기록 잘림이 동일하게 보일 수 있다. |

`python3 -B tools/testing/e470s/read_int20c1.py --first --c7 --pid1 "$C7TAR"`로 기존 수집본을 판독한다. `python3 -B tools/testing/e470s/check_stop_resume.py "$C8OUT" "$C8" --capture "$C7TAR"`로 C8 ARM 관측 경계를 재검증한다.

작업 디스크는 26차 빌드 직후 221 MiB에서 정리 직후 2.27 GiB로 늘었다. 21~25차, INT20 및 C2~C7의 재생성 가능한 중간 산출물은 각 출력의 상위 폴더에 `kbuild-intermediates-26.tar.gz`와 해시 목록으로 보존했다. 25차 기준 오류 재현과 26차 회귀를 정리 뒤 다시 확인했다.

## 25 · CCI 초기화 응답과 공유 참조

[근거와 재현 절차](INT20-C8-FIX25-ko.md) · 기준 `58c5283ce6a` · 클라이언트 `479be57645c` · CCI `9b411293f40`

| 범위 | 결과 | 남은 확인 |
|---|---|---|
| 최초·추가 사용자 | 정상과 실패를 분리했다. 24차에서 시간 만료, 늦은 ACK 후 새 응답 없이 참조 1→2→3이 됐다. 25차에서 두 경우 모두 1을 유지했다. | 실제 인터럽트 지연 |
| 초기화 도중 닫기 | ARM 두 실행 흐름을 교차한 시험에서 응답 성공 후 1, 만료 후 0을 확인했다. | 실제 SMP 경합과 복구 리셋 중첩 |
| 초점 구동기·손떨림 보정 | 오류 뒤 닫기와 정상 중복 INIT에서 다른 사용자의 참조를 보존한다. POWERDOWN·SHUTDOWN, 직접 종료, 일반 I²C 경로 확인 | 실제 부품 연결과 카메라 사용은 미확인 |
| 빌드·보드 | r00·r03과 두 칩 선택자, ARM 커널·모듈 17개, 기존 CCI 등록·DSI·RPM·PID 1 회귀 통과. 활성 노드와 참조 TSV는 24차와 같다. | C7에서 /init 열기까지 확인했다. C8 이후의 새 실기기 근거는 확인하지 못했다. |

25차 검증 직후 남은 공간은 약 277 MiB였고 커널 출력은 약 371 MiB였다. 다음 빌드 전에 여유 공간과 실행 중인 작업을 확인하고 기존 검증 근거를 보존한 상태에서 출력 재사용 가능 여부를 검토한다.

## 24 · 후면 센서 등록 대조와 CCI 실패 처리

[근거와 재현 절차](INT20-C8-FIX24-ko.md) · 기준 `4f140d50f67` · 수정 `25b15fff9bf`

| 범위 | 결과 | 남은 확인 |
|---|---|---|
| 삼성 3.4 후면 센서 | 두 노드가 클럭·전원·GPIO를 공유한다. 전용 IMX135 probe는 제외되고 공용 드라이버가 연결됐다. | 실제 HAL 전원 시퀀스와 3.10 센서·플래시 연결 |
| CCI 등록 | 23차 ARM에서 조합당 13건이 성공으로 가려졌다. 수정 후 16개 오류 × 네 조합에서 반환·정리·재등록을 확인했다. | 실제 IRQ, 하위 장치 열거 중 실패, 동시 제거 |
| 카메라 종료 목록 | 등록 실패 시 기존 두 항목을 그대로 유지하고 재시도에서 한 번만 추가했다. | CCI 외 별도 장치 노드의 수명주기 |
| 빌드와 대조 | ARM 커널·모듈 17개·두 DTB 및 기존 회귀 통과. 활성 노드 443개·444개, 참조 219개·224개와 설정·DTB는 23차와 같다. | 새 C8 부팅 근거 없음. 화면·부팅과의 인과 미확인 |

## 23 · QPNP 오류 전달과 소등·제거, 카메라 연결 정정

[근거와 재현 절차](INT20-C8-FIX23-ko.md) · 기준 `c3bfae3d08e` · 마지막 동작 변경 `bae2c7dbd1a`

| 범위 | 결과 | 남은 확인 |
|---|---|---|
| RGB·WLED 초기화 `34484292f15` | 조합당 가려진 통신 오류 23개가 모두 전달됐다. 39곳 × 4조합에서 재등록 통과 | 실제 SPMI 타이밍 |
| WLED 소등 `95d7591c9f9` | 임시 설정과 복원 순서를 수정했다. 정상 순서 유지, 조합당 34곳 단일 오류와 재시도 통과 | 지속 오류 시 복원 불확실 |
| WLED 제거 `bae2c7dbd1a` | ARM LED 코어에서 재예약된 소등 작업을 마친 뒤 정리한다. 세 상태와 초기화 실패 두 경우 통과 | 실제 동시 실행과 점등 |
| 카메라 `8ae72df9423` | 3.4는 MAX77803과 센서 GPIO를 사용한다. 3.10 CCI에 삼성 센서 자식과 플래시 공급자가 없다. | 센서 등록·전원·GPIO 소유권 대조 전 연결 보류 |
| 활성 노드 | r00 443개, r03 444개. 검사한 공급자 참조 219개와 224개 모두 활성 대상. 설정·DTB는 22차와 동일 | 실제 바인딩과 모듈 로드 미확인 |

ARM 커널, 모듈 17개, r00/r03 DTB, DSI·NGD·RPM·PID 1 관련 회귀 통과. C8 실기기 새 기록은 없었다. 이번 수정은 검은 화면 원인으로 입증되지 않았다.

## 22 · DSI와 NGD 제거, RGB와 WLED 등록

[수정 근거·재현 명령·해시](INT20-C8-FIX22-ko.md) · 기준 `8273bcc0528` · 동작 변경 마지막 커밋 `c8c3b6dfce0`

| 커밋 | 결과 | 남은 확인 |
|---|---|---|
| `f8e03e91e53` | DSI 유휴 제거 때 참조 5개 역순 반납. 활성 조건 여섯 가지에서 추가 획득·반납 0회 | 활성 중 분리 시 기존 요청이 남는다. 실제 전원 전환은 미검증이다. |
| `61fb9c96a82` | NGD 최종 제거, 부분 정리, 같은 장치 재등록 전 재시도. 4조합 × 12건 통과 | 영구 실패 시 DMA 소유자 보존. 실제 BAM 응답과 소리 출력 미확인 |
| `16feb84deb3` | QPNP RGB 실패 정리와 재설정 시 기존 PWM 소유권 유지. 4조합 × 12건의 실패와 후속 재등록 통과 | SPMI·PWM과 동시 sysfs 조작은 현장 미검증 |
| `c8c3b6dfce0` | 3.4의 RGB와 WLED 기본 꺼짐 설정을 복원하고 미사용 LED 부모를 비활성화 | 카메라 플래시 전원 연동 보류. 23차 정정 참조. DCS 밝기 경로 유지 |

ARM 커널, 모듈 17개, 두 DTB와 29개 검사 통과. 실제 첫 화면과 PID 1 실행 상태는 미확인이다. 새 기기용 이미지, 원격 게시와 기기 조작은 없었다.

## 21 · C8 부팅 경로와 장치 트리, NGD 최종 제거

[21차 근거와 재현 방법](INT20-C8-AUDIT-ko.md) · C8 코드 `a16e7d375b4` · 검사 기준 `cc188b7c265`. C8의 새 실기기 증거는 없다. 기존 28개 검사와 신규 5개 검사를 구분했다.

| 범위 | 결과 |
|---|---|
| C4~C7 첫 세션 | 성공한 DSI 등록 뒤 -19가 함께 나타난다. C8 ARM에서 기본 패널이 없는 1번으로 같은 순서를 재현했다. 실제 컨트롤러 번호·첫 프레임·PID 1 재개는 미확인이다. |
| r00 460개, r03 461개 활성 compatible 노드 | QPNP LED 하위 항목과 카메라 플래시 장치 누락을 확인했다. 화면 밝기 제어는 DCS다. 전원 연결을 추정 변경하지 않았다. |
| DSI 제거 | 정상 유휴 제거에서 참조 5개 추가 획득을 재현했다. 인자 하나를 고친 독립 ARM 비교본에서 5개 역순 반납을 확인했다. 활성 화면 상태의 순서가 미검증이라 통합을 보류했다. |
| NGD 제거 | 4조합 × 5조건. 미연결은 정상이다. 연결·절전·해제 대기 RX/TX에서는 마지막 큐와 BAM 반납 호출이 빠졌다. 20차 절전·ADSP 재연결 회귀는 그대로 통과했다. |

## 20 · SPS 이벤트 등록 오류 뒤 연결 해제 재시도

**20차 결과** — 통합 트리 `cce61aacd43`에서 시작했다. 새 INT19 실기기 로그는 없었다. INT19의 링크된 ARM 코드에 이벤트 등록 또는 RX 버퍼 등록 오류를 주고 이어서 BAM 연결 해제가 실패하도록 모의했다. 이때 첫 연결 경로는 해제가 끝나기 전에 데이터와 서술자 버퍼를 반납했고, 절전 복귀 경로는 다음 복귀에서 같은 연결을 다시 요청했다. 현장 발생 여부 및 검은 화면과의 관련성은 미확인이다.

**호출 순서와 참고 소스**

- E470S의 두 보드 모두 `CONFIG_SLIMBUS_MSM_NGD=y`이며 `/soc/slim@fe12f000`을 사용한다. 최초 연결은 `ngd_slim_rx()`에서 마스터 준비 통지를 받은 다음 `ngd_slim_setup_msg_path()` → `msm_slim_sps_init()` → RX·TX 초기화 → `msm_slim_connect_endp()` 순서다. 절전 복귀에서는 이미 확보한 두 큐를 직접 연결한다.
- 삼성 3.4 `5cc10ab0f1b`의 [연결과 초기화](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/drivers/slimbus/slim-msm.c#L650-L847)는 링크한 M_2.8의 해당 파일과 같다. [LG/CAF 3.10](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/slimbus/slim-msm.c#L660-L862)과 [Nexus 5 Hammerhead](https://github.com/LineageOS/android_kernel_lge_hammerhead/blob/c5a14cf7a454abdf91515526b6b5c24e066f932b/drivers/slimbus/slim-msm.c#L406-L584)도 등록 실패 후 `sps_disconnect()` 결과를 확인하지 않는다. Hammerhead는 DESC_DONE, 이 트리는 EOT를 요청한다. 각 기기의 통지 방식은 바꾸지 않았다.
- [SPS 상태 전환](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/platform/msm/sps/sps_rm.c#L770-L825)은 해제 실패 시 연결 관계를 유지한다. `sps_client_de_init()`은 이 상태에서 객체 반납을 거부한다. [이벤트 등록](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/platform/msm/sps/sps_bam.c#L1265-L1304)은 마스크로 선택한 항목만 갱신한다. 빈 마스크로 기존 통지가 지워진다는 19차 모의 가정을 바로잡고 실제 ARM 함수에서도 확인했다.

**수정** — `1a2eb1f0803`은 복귀 시 해제를 재시도하는 NGD에만 적용한다. 해제가 실패한 큐를 대기 상태로 두고 해당 핸들과 버퍼 두 개를 보관한다. 반대편 큐와 공유 BAM은 유지한다. 실패한 방향은 레지스터로 송수신한다. 다음 전원 복귀에서 해제에 성공해야 다시 연결한다. 반복 종료 통지가 들어와도 해제 대기 중인 버퍼를 반납하지 않는다. 별도 타이머나 반복 작업은 추가하지 않았다.

**검증** — `e0f0970c311`은 INT19 ELF와 수정 ELF에 같은 조건을 적용한다. 해당 큐는 링크된 ARM의 NGD·SLIMbus와 SPS 연결 해제, 상태 전환, 반납 거절 및 성공 시 마지막 매핑 참조 반납까지 실행했다. 최초 연결, 이벤트 및 버퍼 등록 오류, 하드웨어 연결 해제 결과, DMA·IRQ·원격 응답과 스케줄링은 모의했다. 동시 오류가 실제 보드에서 발생하는 빈도는 측정하지 않았다.

| DT 조합 | INT19 최초 반납 오류 / 재연결 오류 | 수정 후 단일 오류 대조 | 복합 오류 후 절전 복귀 | 복합 오류 후 ADSP 재시작 |
|---|---|---|---|---|
| 0x7e015201 r00 | 4 / 4 | 8 통과 | 8 통과 | 8 통과 |
| 0x7e015201 r03 | 4 / 4 | 8 통과 | 8 통과 | 8 통과 |
| 0xb8015201 r00 | 4 / 4 | 8 통과 | 8 통과 | 8 통과 |
| 0xb8015201 r03 | 4 / 4 | 8 통과 | 8 통과 | 8 통과 |

각 조합의 24건에는 최초 연결과 절전 복귀 시 RX 완료 알림, RX 오류 알림, 16번째 수신 버퍼 등록, TX 오류 알림 실패를 포함했다. 수정 후에는 해제 두 번 실패 후 세 번째 성공, 중복 종료 통지, 레지스터 송수신과 완료, 다음 정상 재시작을 확인했다. 실제 DMA 완료 시점, 회복되지 않는 장치 및 최종 드라이버 제거는 별도 검토 대상이다.

**빌드와 보존** — ARM GCC 4.8로 `jactivelteskt_defconfig`의 `vmlinux`, 모듈 17개와 r00·r03 DTB를 별도 디렉터리에서 빌드했다. INT19와 최종 설정·두 DTB 및 모듈 심벌 버전이 같다. 기존 호스트 도구와 ARM 언와인드 경고가 남았다. 변경한 드라이버의 checkpatch 오류·경고는 0건이다. 20차 96건과 11~19차 1,097건을 통과했다. SHA-256은 아래와 같다.

| 검증 대상 | SHA-256 |
|---|---|
| 20차 ARM vmlinux | `7a1d7756e4ae2e5c98f437491ef2407a727f8da4b634367a08f966801fbd8d8b` |
| INT19와 같은 설정 | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| r00 | `298a417d542b7e8974d9c47f9b07afbe39aecf832f38169f9ae2a1cc9e080799` |
| r03 | `c2b3a248542f76bc56a665f31e1fee9befb5ca9265255614aa75ba7ff10fbb23` |

기존 INT19, BOOT10, MagMa RD1, 3.4 원복본을 재해시해 기준값과 일치함을 확인했다. 20차는 로컬 소스 및 ARM 검증 전용이며 배포한 INT19에는 포함되지 않는다. 새 부트 이미지, 실기기 접근, 원격 푸시, 전원·클럭·열 보호·워치독 변경은 없었다.

**재현** — 11차의 Kbuild 환경으로 20차를 별도 빌드한다. `BUILD19`는 INT19 ELF를 포함한 빌드 디렉터리다. `BOOT10`은 기존 QCDT와 배포 해시 대조에만 사용한다.

```sh
python3 -B tools/testing/e470s/check_ngd_cleanup.py "$BUILD20" "$BOOT10" --before "$BUILD19"
python3 -B tools/testing/e470s/check_ngd_sps.py "$BUILD20" "$BOOT10" --before "$BUILD18"
```

## 19 · NGD 절전 복귀와 ADSP 재시작, 통합 시험본 INT19

**19차 결과** — 18차 `e9e27e52324`에서 SPS 연결 객체와 버퍼가 남는 동작을 재현했다. 두 건을 고치고 `7414e828e0b9dd3e13fdf8612c84e6ea47d6dfd5`를 별도의 깨끗한 작업 트리에 고정해 빌드했다. 시험 코드 `e57d1209e23`은 빌드 뒤 추가했다. BOOT10 이후의 현장 로그가 없어 검은 화면의 원인과 실기기 부팅 결과는 미확인이다.

**근거와 범위** — 삼성 3.4 `5cc10ab0`의 절전 복귀 경로와 Qualcomm `1e095a5bdb6`의 DSP 종료 전 통지, `cdf1f5721e8`의 명령 큐 실패 시 공용 BAM 유지 동작을 대조했다. 두 보드에서 `qcom,slim-ngd`가 활성이고 앱 채널 마스크는 `0x60000000`이다. 초기 연결 실패 시 레지스터로 직접 수신할 수 있어야 한다.

| 커밋 | 18차 ARM 대조본 | INT19 ARM 확인 |
|---|---|---|
| `2b6cb05c7e7` | 정상 ADSP 재시작 뒤 연결 객체 4개가 남았다. 절전 복귀 실패 후 재시작하면 미반납 버퍼 2개를 덮었다. 중복 준비 통지는 기존 버퍼를 교체했고 종료 통지를 반복하면 반납 요청도 반복됐다. | 활성 큐를 유지하고, 이전 객체 반납에 성공한 뒤 남은 버퍼를 정리했다. 연결 해제 실패 시 해당 큐의 재연결을 미뤘다. 재시작 후 송·수신 객체 각 1개, 수신 완료 통지 1개와 버퍼 4개를 확인했다. |
| `7414e828e0b` | 포트 배열 할당 실패 시 성공을 반환했고 포트 수 2와 해제한 BAM 핸들이 남았다. | `-ENOMEM`과 포트 수 0을 확인했다. BAM 해제 성공 시 핸들을 지웠다. 직접 수신과 다음 ADSP 재시작 시 재할당을 확인했다. |

**회귀 시험** — 링크된 ARM의 probe, 절전과 복귀, DSP 재시작, NGD 인터럽트와 큐 읽기를 실행했다. SPS 장치와 DMA, 원격 응답, 스케줄링은 모의했다. 21가지 조건을 네 DT 조합에 적용한 84건과 11~18차 1,013건이 통과했다. 두 보드의 DTB는 18차와 바이트 단위로 같다. BOOT10과 비교하면 선택적 WLAN 노드와 HOST_WAKE 핀 구성이 추가됐다. 이전 호스트 도구와 ARM 언와인드 관련 빌드 경고가 남았다.

**이미지 확인** — `jactivelteskt_defconfig`의 최종 설정이 BOOT10 및 18차와 같다. 전압·클럭·열 보호·워치독·보안 설정과 ROM을 변경하지 않았다. NGD·SPS, QMI·SSR, WCD9320과 헤드셋 경로는 내장이다. ICE4와 SDIO 카드 감지는 내장이며 BCMDHD는 꺼져 있다. 별도 빌드한 모듈 17개는 RD1에 넣지 않았다. BOOT10 대비 `wcd9xxx_mbhc_{init,deinit,start,stop}`의 버전 CRC가 다르다. 두 빌드 각각 827개 모듈 참조를 INT19와 대조했다. 네 함수의 모듈 참조가 없고 나머지 참조의 CRC가 일치한다. 외부 ROM 모듈은 미확인이다.

- `SHV-E470S-MagMa-NX-3.10-INT19-7414e828e0b-BOOT.img` · 10,096,656바이트 · TWRP Install Image의 Boot 대상. 3.4 원복본은 별도 보관했다.
- 새로 추출한 커널이 빌드 ELF에서 생성한 Image와 같고 내장 설정이 일치했다. 헤더, 명령줄, RD1, SHA-1 ID, 2,048바이트 정렬, 끝 표식과 네 QCDT 항목을 재검증했다. r00/r03과 두 칩 ID 각각 ARM 재배치·압축 해제 및 `start_kernel` 진입, 프레임버퍼 예약, 기존 S1·RPM 및 TWRP 로그 복사 경로의 모의 시험을 통과했다.
- `/proc/version`의 `e470s@magma19-7414e828e0b` 및 `#19`로 구분한다. 기존 `3.10.84-e470s-dsi-boot6`과 `P10_BUILD`만으로 실행본을 판정할 수 없다.

| 항목 | SHA-256 |
|---|---|
| INT19 Boot | `c13e39962069dfef810c35b7283079dd77c74223775193fb56273642bdf3ac9c` |
| INT19 zImage | `1014c4b62a5c19dba31df526586fe328bfc17d5cef1d75d60ddd5d46ba841568` |
| INT19 QCDT | `566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd` |
| MagMa PCE RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| 3.4 원복 `5cc10ab0` | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |

**재현** — 11차의 Kbuild 환경에 `KBUILD_BUILD_USER=e470s`, `KBUILD_BUILD_HOST=magma19-7414e828e0b`, `KBUILD_BUILD_VERSION=19`를 설정하고 `zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb`를 빌드한다. 빌드 시간에 따라 새 파일의 해시는 달라진다. 아래 입력은 해당 회차 빌드 디렉터리, BOOT10 및 원복 이미지와 기존 BOOT10 키트다.

```sh
python3 -B tools/testing/e470s/check_ngd_sps.py "$BUILD19" "$BOOT10" --before "$BUILD18"
python3 -B tools/testing/e470s/pack_magma.py "$BOOT10" "$BUILD19" "$INT19"
python3 -B tools/testing/e470s/check_integrated19.py "$BUILD19" "$INT19" "$ROLLBACK34" "$KIT10" --enter
```

**18차 결과** — 17차 `8ca9d57a3e9`의 NGD 하드웨어 수신 스레드는 데이터가 없는 상태에서 종료 요청을 받고 다시 잠들었다. 정상 장치 제거 및 알림 스레드 생성 실패 경로에서 재현했다. 함께 확인한 초기화 실패 정리 오류와 잘못된 수신 알림도 별도 수정했다. 새 BOOT10 현장 기록이 없어 이 오류들이 실제 부팅 중 발생했는지, 검은 화면과 관련이 있는지는 미확인이다.

## 18 · NGD 수신 대기와 실패 후 정리

**실행 경로** — `CONFIG_SLIMBUS_MSM_NGD=y`에서 `ngd_slim_probe()`가 먼저 `ngd_slim_rx_msgq_thread()`를 만들고 이어서 17차 알림 스레드를 만든다. 삼성 3.4 `5cc10ab0f1b`와 17차는 모두 수신 대기에 `wait_for_completion()`을 사용한다. `kernel/kthread.c`의 `kthread_stop()`은 종료 비트를 세우고 태스크를 깨운 다음 종료 완료를 기다린다. `kernel/sched/core.c`의 기존 수신 대기는 완료 횟수가 0이면 다시 잠든다. 17차 시험에서 모의한 이 수신 스레드를 이번에는 링크된 ARM 명령으로 실행했다. 15차의 QMI 클라이언트 수신 작업과는 별개다.

| 수정 | 수정 전 관찰 | 수정 후 확인 |
|---|---|---|
| `793f799fc27` 수신 종료 | 정리 호출자와 수신자가 각각 무기한 대기로 돌아감. 정상 제거에서는 컨트롤러를 먼저 삭제 | 종료와 데이터 도착을 같은 대기열에서 확인. 데이터가 없어도 종료하며 진행 중인 읽기 완료 후 컨트롤러 삭제 |
| `73c26622226` 생성 실패와 제거 | RX 생성 실패 후 ADSP 구독과 PM 참조 1개 잔존. ADSP 종료 뒤 제거 시에도 참조 1개 잔존 | 실제 생성한 스레드만 종료. 구독과 예약 작업 정리, 드라이버가 보유한 참조만 반납. 같은 플랫폼에서 재등록과 수신 확인 |
| `7494a2c27ec` 수신 성공 조건 | 7칸이 찬 큐에서 여덟 번째 입력이 거절됐는데 처리 신호는 8개 발생. 마지막 메시지가 두 번 전달됨. 빈 큐 및 첫 SPS 읽기 실패도 처리 함수 진입 | 성공한 삽입에만 완료 전달. 수신 성공한 메시지 7개만 순서대로 처리. 빈 큐·읽기 오류 후 정상 수신과 중간 워드 재시도 확인 |
| `56c66db92bd` 메모리 할당 | 컨트롤러 할당 실패가 성공으로 반환됨. 쓰기 완료 배열 할당 실패 시 컨트롤러 반납 누락 | 두 경우 모두 `-ENOMEM` 반환. 두 번째 실패에서 확보한 컨트롤러 한 번 반납 |

**비교 근거** — Qualcomm `e2915560301`에서 수신 대역폭 개선을 위해 한 메시지를 여러 워드로 모으는 루프가 들어갔다. 첫 워드 읽기 오류로 루프를 빠져나왔을 때도 길이가 0이면 완료로 취급했다. 이번에는 읽기 성공도 확인한다. 기존 워드 조립 순서와 수신 타임아웃은 유지했다. 비활성 `CONFIG_SLIMBUS_MSM_CTRL` 경로는 변경하지 않았다.

**시험** — `456f35e9682`에서 네 조합마다 수정 전 13개, 수정 후 23개 조건을 실행했다. 수정 후 92개가 모두 통과했다. 종료 비트 설정, 대기열 등록 전후의 깨움, IRQ 직접 수신과 큐 포화, 실패한 SPS 읽기, 이미 대기 중인 데이터와 종료의 경합, 스레드 생성 실패 후 재시도, 다른 소비자 참조 보존을 확인했다.

- 네 최종 DT 모두 `cell-index=1`이고 `qcom,rxreg-access`와 `qcom,slim-mdm` 속성이 없다. 큐 포화는 NGD의 두 레지스터 배치를 각각 모의했으며 칩 ID로 실제 배치를 추정하지 않았다. 서비스 부재와 구독 재시도 대기 두 조건에서는 알림 스레드와 RX 스레드 모두를 실제 ARM 대기 함수에 진입시켜 두 번의 종료 요청과 반환을 확인했다.
- 실제 ARM의 probe와 remove, RX 스레드, `kthread_stop()`, `kthread_should_stop()`, 완료 및 대기열 함수, IRQ 처리와 소프트웨어 큐를 실행했다. 태스크 레코드와 실행 순서, 스케줄러, 태스크 최종 종료 신호, 잠금, IRQ 자원, MMIO와 SPS 입력은 모의했다. 메시지 처리 함수는 진입 횟수와 첫 워드만 기록했다. PM 비교에서는 17차의 서비스 등록·종료 시험을 별도로 사용했다.
- 11~17차 기존 921개 조건과 부가 대조를 재검증했다. ARM 커널과 모듈 17개, r00·r03 DTB를 빌드했다. 설정은 17차 및 BOOT10과 같고 DTB는 17차와 바이트 단위로 일치했다. BOOT10·RD1·3.4 원복본의 SHA-256을 확인했다. 새 부팅 이미지는 생성하지 않았다. 기존 호스트 도구 및 ARM 언와인드 경고는 남아 있다.
- 실제 칩에서의 동시 실행, BAM 전송, 오디오와 물리 장치 제거는 검증하지 않았다. 에뮬레이션에서 확인한 것은 대기 상태와 코드 실행 순서이며, 실기기 경과 시간을 측정하지 않았다.

**재현** — 11차 Kbuild 절차로 만든 17·18차 ARM 출력과 기존 BOOT10 이미지를 사용한다. 18차 `vmlinux` SHA-256은 `9ce0afe0e5f542d915eba50f4aee5aaa93bccdde75cae087cc572e3d8da8a3bc`다.

```sh
python3 -B tools/testing/e470s/check_ngd_stop.py "$BUILD18" "$IMG10" --before "$BUILD17"
```

**17차 결과** — 16차 `2a6f70cc1bc`에서 오디오 버스의 서비스 알림을 처음 등록할 때 실패하면, 이후 ADSP가 다시 시작해도 알림 스레드가 복구되지 않았다. `536f512bd7d`에서 같은 스레드가 재시도하도록 수정했다. 새 BOOT10 실기기 로그가 없어 해당 실패가 실제 기기에서 발생했는지, 검은 화면과 관련이 있는지는 확인할 수 없다.

## 17 · SLIMbus NGD의 최초 서비스 알림 등록과 복구

**원인** — `ngd_slim_probe()`의 `kthread_run()`은 스레드를 만들고 깨운다. 이후 `ngd_notify_slaves()`가 QMI 등록 오류를 반환해도 이미 성공한 probe에는 전달되지 않는다. 삼성 3.4 `5cc10ab0f1b`에서도 이때 스레드가 종료된다. 12차 `93457f2a4a3`은 실패한 호출자의 알림을 등록 목록에 남기지 않으며, 16차 시험에서는 해당 함수에 명시적으로 재진입했다. 이번에는 probe가 생성한 스레드 한 개로 복구 여부를 판정했다.

- Qualcomm `59f078c6798`은 동기 등록으로 다른 장치의 probe가 유발돼 부팅이 멈출 수 있음을 기록했다. 따라서 등록을 스레드에 유지했다. `drivers/soc/qcom/subsystem_restart.c`는 최초 전원 인가와 재시작이 끝날 때 모두 `SUBSYS_AFTER_POWERUP`을 알린다.
- 첫 실패 후 한 번만 기존 `DEF_RETRY_MS` 10ms를 사용한다. 빌드 설정 `HZ=100`에서 1틱이며 실측 최적 지연값은 아니다. 이때 ADSP 시작 신호가 먼저 도착하면 바로 재시도한다. 다시 실패하면 다음 시작 신호나 종료 요청까지 대기한다. 조회 전에 대기 표시를 세우고 성공하면 지운다. ADSP 자체 알림 등록까지 실패하거나 이후 시작 신호가 오지 않으면 추가 복구가 보장되지 않는다.
- 장치 탐색에는 별도의 준비 횟수를 사용한다. 제거 시 외부 재시작 알림을 해제하고, 알림 스레드를 종료한 다음 등록에 성공한 구독만 해제한다. 이어서 기존 재시작 작업을 취소하거나 완료를 기다린 후 QMI 클라이언트를 닫는다.

| ARM 격리 조건 | 검증 결과 |
|---|---|
| 작업 큐·포트·서비스·배열·첫 주소·둘째 주소 할당 실패 | 수정 전 여섯 경우 모두 probe는 성공하고 스레드는 종료. 수정 후 일시 오류는 한 번 재시도로 복귀 |
| 연속 실패 후 무관한 깨움과 ADSP 재시작 | 불필요한 재등록 없이 다음 시작 신호에서 구독 하나 확보. 이후 정상 종료와 재연결 확인 |
| 조회 도중 시작 신호, 대기 중 서비스 도착·소멸, 서버 부재 | 시작 신호 유실 및 중복 구독 없음. 사라진 서비스는 다시 도착할 때까지 연결하지 않음 |
| 시간 초과, 절전 복귀, DOWN 상태의 정상 준비 신호 두 건 | 수정 전후 모두 실제 `ngd_slim_rx()`에서 DOWN 성공 두 건만 장치 알림에 반영. 최초 탐색 한 번과 후속 framer 알림 한 번 |
| 등록 진행·지연·시작 신호 대기·장치 준비 대기·연결 중 제거 | 성공한 구독만 한 번 해제. 예약된 재시작 작업과 QMI 수신 작업이 남지 않음 |

**시험** — `f33e2bddbf2`에서 네 조합마다 수정 전 7개(실패 6개 및 정상 대조 1개), 수정 후 22개 조건을 검사했다. 수정 후 88개가 모두 통과했다. ARM `vmlinux` 안의 probe, 스레드 본문, 등록과 서비스 알림, ADSP 콜백, QMI 클라이언트와 수신, 준비 메시지 처리 및 remove를 실행했다. 스케줄러·타이머·잠금·외부 IPC·PM·BAM·레지스터·장치 열거와 별도 하드웨어 RX 스레드의 종료는 모의했다. 물리 기기의 시간, 동시 실행, 오디오 출력 및 실제 remove 완료는 미확인이다.

11~16차 기존 회귀 833개 조건 및 부가 대조를 재검증했다. ARM 모듈 17개와 r00·r03 DTB를 빌드했다. 두 DTB는 16차와 같고 빌드 설정은 16차 및 BOOT10과 같다. BOOT10·RD1·3.4 원복본의 SHA-256을 대조했다. 이번에도 호스트 도구의 문자열 복사와 ARM 언와인드 관련 기존 빌드 경고가 남았다. 변경한 드라이버의 checkpatch 결과는 오류와 경고 모두 0건이다. 새 부팅 이미지는 생성하지 않았다.

**재현** — 11차 Kbuild 절차로 만든 16·17차 ARM 출력 및 기존 BOOT10 이미지를 사용한다. 17차 `vmlinux` SHA-256은 `0c81ccdff780122e76b818c82625c9879dd7b72351092213d2d8c3f8e6cb1985`다.

```sh
python3 -B tools/testing/e470s/check_ngd_watch.py "$BUILD17" "$IMG10" --before "$BUILD16"
```

**16차 결과** — 15차 `888b6956ebf`에서 기존 SLIMbus 클라이언트가 연결되어 있거나 종료 중인데도 초기화 함수에 다시 진입했다. 등록 실패 후 다음 재시작이 성공해도 런타임 PM 참조가 하나 남았다. `87b8920f949`는 컨트롤러별로 종료와 재등록을 한 작업에서 처리한다. 새 BOOT10 현장 로그는 없었다. 아래 결과로 실제 재부팅이나 검은 화면 원인을 판정할 수 없다.

## 16 · ADSP 종료와 SLIMbus 재등록

**점검 범위** — 삼성 3.4 `5cc10ab0f1b`와 기존 3.10 모두 `drivers/slimbus/slim-msm-ngd.c`에서 서로 다른 작업에 종료와 재등록을 맡겼다. 09·10차는 사운드 카드 및 GPIO, 11~14차는 SSR·PIL 및 QMI 공통 코드와 sysmon, 15차는 하위 수신 스레드를 다뤘다. 이번에는 그 위에서 QMI 클라이언트를 만들고 닫는 NGD 컨트롤러만 수정했다.

- 기존 `8fc83c694f0`은 재시작 시 컨트롤러를 다시 초기화한다. `1e095a5bdb6`은 DSP 전원이 사라지기 전에 전송과 BAM 정리를 마치도록 한다. 기존 `SUBSYS_BEFORE_SHUTDOWN`에서 전송 잠금과 BAM 종료를 유지했다.
- `drivers/soc/qcom/qmi_interface.c`는 같은 노드·포트의 중복 알림을 걸러낸다. 서로 다른 서비스 주소 두 개를 등록하면 두 번째 도착 알림도 클라이언트에 전달된다. 이 조건은 모의 입력이며 실기기에서 두 주소를 관측한 기록은 없다.
- `kernel/workqueue.c`의 `__queue_work()`는 같은 큐의 동일 작업이 중첩 실행되지 않도록 한다. 이제 한 작업에 두 이벤트를 기록하고, 오래된 연결을 먼저 정리한 후 새 연결이 필요할 때만 등록한다. 종료 전에 들어온 미처리 도착 알림은 폐기한다.

| 격리 시험 | 수정 전 | 수정 후 |
|---|---|---|
| 연결 후 추가 서비스 주소 도착 | 기존 핸들을 둔 채 다시 초기화에 진입 | 핸들과 수신 스레드 한 쌍 유지 |
| 수신 작업 종료 대기 중 도착 | 다른 작업에서 초기화 진입 | 기존 수신 완료와 반납 후 한 번만 재등록 |
| 핸들·주소 할당, 서비스 탐색, 리셋, 인스턴스 선택 오류 후 재시작 | 성공 후에도 드라이버가 추가한 PM 참조 1개 남음 | 기존 참조를 재사용하고 정상 활성화 후 잔여 0개 |
| 응답 전에 종료 통지 | 첫 수정안에서 응답을 기다리는 잠금에 걸림 | 선택 응답과 독립적으로 종료 통지 처리. 늦은 성공을 폐기하고 다음 연결만 활성화 |

**경계 조건** — 첫 수정안은 `msm_slim_qmi_init()` 호출까지 잠금으로 감쌌다. 선택 응답을 보류하면 네 조합 모두 종료 통지가 기다렸다. 코드상의 대기 한도는 5초이며 실제 경과 시간은 측정하지 않았다. 최종 수정은 선택 대기를 잠금 밖에 두고 결과를 반영하기 직전에 종료 여부를 재확인한다. 전원 관리 참조는 등록이 성공한 뒤에만 반납한다. 측정한 수치는 소프트웨어 참조 수다. 전압·전력 소비량·발열은 측정하지 않았다.

**시험** — `f33b04fcc79`의 ARM 시험에서 수정 전 네 조합 각 10개, 수정 후 각 16개를 실행했다. 수정 전 중복 초기화는 두 번째 진입 지점에서 중단했다. 수정 후 64개 조건에서 연속 세 차례 재시작, 이벤트 합치기와 순서 역전, 수신 대기 중 재등록, 실패 후 재시도, 늦은 성공·시간 초과와 새 서비스 도착을 확인했다.

- 실제 커널의 서비스 등록, 서비스 알림 작업, ADSP 종료 콜백, NGD 작업, QMI 생성·연결·수신·종료와 작업 큐 비우기를 실행했다. ARM 명령으로 전원 관리 참조를 획득하며 PM 코어의 반납 동작은 모의했다. 실행 순서, 잠금 대기, 외부 IPC·BAM, 런타임 복귀와 실제 DSP 응답은 모의 범위다.
- 서비스 알림 등록 자체가 실패한 사례는 `ngd_notify_slaves()`를 명시적으로 다시 호출했다. 반면 알림 등록 성공 후 선택 요청이 실패한 사례는 같은 알림 등록을 유지하고 서비스 종료와 새 도착을 전달해 복귀를 검증했다. 최초 등록이 실패한 스레드의 자동 복구와 플랫폼 제거는 미검증이다.
- 통합 작업의 위치에 맞춰 12차 등록 시험을 조정했다. 15차 수신 시험은 새 커널에서 `msm_slim_qmi_exit()`를 직접 호출하며, 16차에서 상위 작업을 경유한다. 11~15차 769개 조건과 기존 부가 회귀를 재검증했다. 09차 사운드 카드 ADSP 알림 시험도 BOOT10 빌드 설정을 사용한 별도 ARM 시험에서 네 조합을 통과했다. ARM 모듈 17개, r00·r03 DTB를 빌드했다. 두 DTB는 15차와, 설정은 15차 및 BOOT10과 일치했다. BOOT10·RD1·3.4 원복본 해시는 그대로다.

**재현** — 11차의 Kbuild 절차로 만든 15·16차 ARM 출력과 기존 BOOT10 이미지를 사용한다. 16차 `vmlinux` SHA-256은 `741ab0441e8a1fcd3293b204ffaa7a0d2f7acda8b023a5c3d1862325295b4983`다.

```sh
python3 -B tools/testing/e470s/check_ngd_restart.py "$BUILD16" "$IMG10" --before "$BUILD15"
```

**15차 결과** — 14차 `5e75451eb0d`에서 SLIMbus 수신 작업이 끝나기 전에 QMI 핸들 해제 지점에 도달했다. `54de59fb697`는 새 수신 작업의 예약을 막고 이미 예약되거나 실행 중인 작업을 마친 뒤 핸들을 닫는다. 14차의 연결 실패 시 주소 반납과 별개로, 이번에는 클라이언트가 수신에 사용하는 핸들의 수명을 검증했다. 새 BOOT10 실기기 기록이 없어 검은 화면과의 관련성은 미확인이다.

## 15 · SLIMbus 수신 작업과 QMI 종료 순서

**근거** — `drivers/slimbus/slim-msm.c`의 `msm_slim_qmi_notify()`는 별도 kthread에 수신 작업을 예약한다. `drivers/soc/qcom/qmi_interface.c`의 `qmi_handle_destroy()`가 비우는 핸들 내부 작업 큐에는 이 작업이 없다. 삼성 3.4 `5cc10ab0f1b`도 핸들을 먼저 닫았다. 3.10의 기존 `eb2f3ead206`은 비어 있는 핸들 또는 스레드를 검사하지만, 예약된 수신의 완료를 보장하지 않는다.

| 조건 | 수정 전 ARM 관찰 | 15차에서 확인한 동작 |
|---|---|---|
| ADSP 종료, 수신 대기 중 | 핸들 해제 직전까지 작업과 연결 포인터가 남음 | 수신을 처리한 다음 핸들 해제 |
| 인스턴스 선택 실패, 수신 대기 중 | 연결 포인터가 먼저 비워짐 | 기존 핸들로 처리 후 원래 오류 `-ETIMEDOUT` 반환 |
| 수신 함수 진입 후 잠금 획득 전 | 두 경로 모두 수신 함수가 기존 핸들을 가진 채 해제 지점에 도달 | 실행 중인 작업과 추가 예약 작업이 끝날 때까지 핸들 유지 |
| 콜백과 종료가 겹침 | 수정 후에 추가 검증 | 예약 중인 콜백이 잠금을 놓을 때까지 종료가 기다림. 이후의 알림은 새 작업을 만들지 않음 |
| 핸들 생성 실패, 서비스 없음 | 등록 전 모의 알림도 작업을 예약할 수 있었음 | 각각 `-ENOMEM`, `-ENODEV` 유지. 정리 후 같은 컨트롤러로 재등록 성공 |

**변경** — QMI가 데이터 알림에 사용하는 `handle->notify_lock`으로 수신 허용 상태를 보호한다. 연결이 성립하면 인스턴스 선택 요청 전에 수신을 연다. 정상 종료와 초기화 실패에서 같은 정리 함수를 사용한다. 잠금을 놓은 뒤 `flush_kthread_worker()`를 기다리므로 수신 작업은 해당 핸들로 완료될 수 있다. QMI 공통 코드와 전원·클럭·보호 설정은 유지했다.

**시험** — `946179d1d0d`에서 네 조합마다 수정 전 10개, 수정 후 11개로 각각 40개, 44개 조건을 실행했다. 유휴·대기·실행·실행 중 재예약과 중복 알림, 연결 전 실패, 재등록과 반복 종료를 포함했다. 수정 전 미완료 작업이 있으면 핸들 반납 직전 시험을 중지했다.

- 실제 ARM `ngd_adsp_down()`, SLIMbus 초기화·종료, `qmi_notify_event_worker()`, `queue_kthread_work()`, `qmi_recv_msg()`, `flush_kthread_worker()`와 완료 작업, 핸들 파괴 코드를 실행했다.
- IPC 포트와 입력 알림, 인스턴스 선택 응답, 잠금 대기, 스레드 스케줄링과 완료 신호를 모의했다. 읽기 결과는 빈 포트로 고정했다. 실기기 통신, 전체 SSR 및 런타임 전원 관리와의 동시 실행은 미검증이다.
- 기존 14차 연결 65건, 13차 sysmon 종료 176건, 12차 등록 88건과 SLIMbus 재시도, 11차 SSR·PIL 396건을 재검증했다. ARM 모듈 17개, r00·r03 DTB를 빌드했다. 설정은 BOOT10 및 14차와, 두 DTB는 14차와 일치했다. BOOT10·RD1·3.4 원복본의 SHA-256을 확인했다.

**재현** — 11차 빌드 절차로 준비한 14·15차 ARM 출력과 기존 BOOT10 이미지를 사용한다. 15차 `vmlinux` SHA-256은 `34d70384c6643596a6c76d606102527ebfa885fe38ece184f154a723ab1e7fdd`다.

```sh
python3 -B tools/testing/e470s/check_slim_qmi_rx.py "$BUILD15" "$IMG10" --before "$BUILD14"
```

**14차 결과** — QMI가 서비스를 찾지 못하거나 연결 직전에 핸들 리셋을 확인하면 임시 주소 객체 한 개가 남았다. 수정 전 `a30bbf84879`에서는 핸들을 닫고 재연결까지 마쳐도 실패 한 번당 요청 크기 12바이트가 남았다. 수정 `0fe7cd4aa05` 후에는 두 경로 모두 잔여 객체가 0개였다. 새 BOOT10 현장 로그가 없어 검은 화면과의 관련성은 미확인이다.

## 14 · QMI 연결 실패와 재연결

**소유권** — 12차는 서비스 등록, 13차는 sysmon의 작업 및 핸들 종료를 다뤘다. 이번에는 그 안의 `drivers/soc/qcom/qmi_interface.c`를 검사했다. `qmi_connect_to_service()`가 조회 전에 주소를 할당하고 두 검사를 통과한 뒤 `handle->dest_info`에 넘긴다. `qmi_handle_destroy()`는 이 필드만 해제하므로 전달 전 오류에서는 할당한 함수가 반납해야 한다. 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/msm_qmi_interface.c`에도 같은 누락이 있다. 3.4 소스는 그대로 유지했다.

| 조건 | 반환값 | 14차에서 확인한 동작 |
|---|---|---|
| 핸들 없음 / 주소 할당 실패 | `-EINVAL` / `-ENOMEM` | 새 주소를 얻지 않았으므로 해제하지 않음 |
| 조회 결과 0개 | `-ENODEV` | 임시 주소만 반납. 사용 가능한 핸들로 재시도 성공 |
| 조회 후 잠금 획득 시 리셋 | `-ENETRESET` | 잠금을 풀고 임시 주소만 반납. 핸들을 닫은 뒤 새 핸들로 연결 성공 |
| 단일 또는 복수 결과 | 0 | 첫 주소를 핸들에 전달하고 정상 종료 시 한 번 해제 |
| SLIMbus 연결 후 인스턴스 선택 실패 | 모의 `-ETIMEDOUT` | 기존 종료 경로에서 주소·포트·작업 큐·스레드 정리 후 재시도 성공 |

**시험** — `59023dea3d1`에서 수정 전후 각각 공통 9개와 네 DT 조합별 14개씩 총 65개 조건을 실행했다. 기존 목적지가 있는 상태에서 새 연결 시도가 실패해도 기존 목적지와 서비스 번호를 유지하는지 검사했다. 정상 연결된 핸들에 성공한 연결을 덮어쓰는 동작은 이번 변경 범위에서 제외했다.

- 실제 ARM 핸들 생성·연결·알림 콜백 등록·파괴 함수와 sysmon의 PIL 등록 및 서비스 작업, SLIMbus 초기화·종료 함수를 실행했다. 조합마다 ADSP·모뎀·WCNSS 각 3개, SSCTL이 없는 Venus 1개, SLIMbus 4개를 검사했다.
- 포트와 서비스 조회 결과, 메모리 할당, 잠금·작업 실행 시점, 인스턴스 선택 응답은 모의했다. 12바이트는 ARM 구조체 요청 크기다. 실제 할당기 점유량, 펌웨어 통신, 실기기 스케줄링과 부팅은 측정하지 않았다.
- 13차 sysmon 종료 176건, 12차 등록 88건과 SLIMbus 재시도, 11차 SSR·PIL 396건을 재검증했다. 기존 BOOT10, RD1, 3.4 원복 이미지의 SHA-256을 대조했다. 부트 이미지 생성과 푸시는 하지 않았다.

**재현** — 11차의 빌드 방법으로 준비한 13·14차 ARM 출력과 원본 BOOT10 이미지를 사용한다.

```sh
python3 -B tools/testing/e470s/check_qmi_connect.py "$BUILD14" "$IMG10" --before "$BUILD13"
```

14차 `vmlinux` SHA-256은 `9b5cf53f37323c964eb3485be7d1bdb84274ff1bbbf8287f390f6bb489449484`다. ARM 모듈 17개를 빌드했다. 최종 설정은 BOOT10 및 13차와 일치하고, r00·r03 DTB는 13차와 바이트 단위로 일치했다.

**13차 결과** — 12차 `cec70817588`의 ARM 코드에서 등록 해제 시점에 남는 sysmon 작업과 열린 QMI 핸들을 확인했다. 서비스 알림과 수신 작업의 종료 순서를 바꾸고 동기 요청이 끝날 때까지 해당 연결을 유지했다. 새 BOOT10 현장 로그가 없어 일반 부팅 중 이 경로가 실행되었는지, 검은 화면과 관련 있는지는 미확인이다.

## 13 · sysmon 작업과 QMI 클라이언트 종료

**대조** — 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/sysmon.c`에는 3.10 `40bc3dfa936`이 추가한 SSCTL v2 작업이 없다. 3.10의 `qmi_handle_destroy()`는 핸들 내부 큐를 비우지만 `sysmon-qmi.c`가 `schedule_work()`로 예약한 연결·종료·수신 작업은 시스템 큐에서 실행된다. `kernel/workqueue.c`에 정의된 `cancel_work_sync()`의 대기 규칙을 적용했다.

| 조건 | 12차의 해제 시점 | 13차 `aedc766bfdd` |
|---|---|---|
| 등록 직후 취소 | 연결 작업이 남았다. 모뎀에서 SSR 등록 성공 후 덤프 장치 생성 실패로도 같은 순서가 나왔다. | 서비스 알림 구독부터 해제하고 연결·종료 작업이 끝날 때까지 두 작업이 쓰는 잠금을 잡지 않는다. |
| 연결 상태에서 종료, 수신 또는 종료 작업 대기 | 핸들과 미처리 작업이 남았다. | 활성 핸들을 분리해 새 수신 예약을 차단하고 수신 작업을 동기 취소한 뒤 그 핸들을 닫는다. |
| 두 번째 주소의 서비스 도착 | 기존 핸들이 새 핸들로 덮여 종료 후에도 첫 핸들이 남았다. | 기존 핸들을 정리하고 새 연결을 준비한다. |
| 종료 응답을 기다리는 중 등록 해제 | 응답 대기자가 남아 있는데 해제가 끝났다. | 같은 잠금으로 목록 조회부터 요청 완료까지 보호한다. 수신 작업은 송신 잠금을 기다리지 않고 해당 클라이언트의 완료 신호를 전달한다. |

**ARM 검증 `6fa83874bc1`** — 수정 전 조합당 29개, 수정 후 조합당 44개 시나리오를 실행했다. 수정 후 ADSP 14개·모뎀 15개·WCNSS 14개·Venus 1개로 네 조합 총 176개다. 기존 12차 등록 실패 88건과 SLIMbus 재시도, 11차 SSR·PIL 396건도 다시 통과했다. 서로 겹치는 조건을 실기기 재현 횟수로 합산하지 않았다.

- 실제 ARM `pil_tz_driver_probe()`·`pil_mss_driver_probe()`와 제거 함수, QMI 서비스 이벤트 처리, sysmon의 작업 함수·수신 콜백·송신 함수를 실행했다. 모뎀 덤프 장치 실패 후 같은 커널 상태로 재등록을 확인했다. Venus는 QMI 작업이 없는 기존 경로를 검사했다.
- ARM 실행 문맥과 스택을 분리하고 메모리를 공유했다. 연결·종료 함수 진입과 수신 호출 도중에 작업을 멈추고 제거 경로가 기다리는지 검사했다. 연결 해제 중 마지막 수신 알림, 동기 종료 요청 중 수신과 해제, 연결·할당 실패 후 복귀도 확인했다. 수정 전 객체 해제 시점에 대기자가 있으면 해당 문맥을 더 실행하지 않았다.
- IPC 전송과 핸들 생성·파괴, 작업 큐·잠금·완료 대기 및 보드 입출력은 모의했다. 실제 스케줄러의 모든 순서, 펌웨어 응답, 전기적 동작은 미검증이다. 보안 인증·전압·클럭·열 보호·워치독·응답 제한 시간은 변경하지 않았다.

**재현** — 11차 명령으로 각 소스를 별도 빌드한 뒤 13차 소스 루트에서 실행한다. `IMG10`과 `IMG34`는 기존 BOOT10과 부팅 확인된 3.4 원복 이미지다.

```sh
python3 -B tools/testing/e470s/check_sysmon_lifetime.py "$BUILD13" "$IMG10" --before "$BUILD12"
python3 -B tools/testing/e470s/check_sysmon_qmi.py "$BUILD13" "$IMG10" --before "$BUILD11"
python3 -B tools/testing/e470s/check_ssr_probe.py "$BUILD13" "$IMG10" \
    --before "$BUILD10_AUDIT" --booted34 "$IMG34"
```

13차 ARM ELF SHA-256은 `20fe7520ef8d58935896ac2d750189c09374257a8197a195dd1cd8841f34c9d5`이다. 모듈 17개와 r00·r03 DTB를 빌드했다. .config는 BOOT10과 같고 두 DTB는 12차와 바이트 단위로 일치했다. 기존 호스트 도구와 ARM 언와인드 경고가 남았다. 원본 BOOT10·RD1·3.4 원복본 해시를 확인했으며 새 휴대폰 이미지는 만들지 않았다.

**12차 결과** — 11차 `9e6b649d344`의 ARM 코드에서 QMI 등록 실패 뒤 남은 잠금과 알림 연결, sysmon 목록을 확인했다. 실패 시 호출자가 받은 오류 코드, 실패 직후 재등록, 정상 등록·해제를 수정 전후로 비교했다. 새 BOOT10 실기기 로그가 없어 검은 화면과의 인과관계는 미확인이다.

## 12 · QMI 서비스 알림 등록과 sysmon 목록

**경로** — 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/msm_qmi_interface.c`는 서비스 가용 여부를 확인한다. 3.10의 `643c7d84159`는 제어 포트로 서비스 이벤트를 받고, `50c99fb68ab`는 재접속 때 알림이 누락되는 문제를 막기 위해 주소별 목록을 도입했다. `40bc3dfa936`에서 sysmon에 SSCTL v2 클라이언트가 추가됐다. 이 3.10 구조를 유지했다. BOOT10과 11·12차 DT에서 ADSP 20, 모뎀 18, WCNSS 19는 SSCTL v2 등록을 사용한다. Venus에는 인스턴스가 없어서 sysmon 목록에만 등록한다.

| 주입한 조건 | 11차 ARM 관측 | 12차 변경 |
|---|---|---|
| 제어 작업 큐 또는 포트 생성 실패 | 큐가 없어도 성공을 반환했다. 포트 실패 때 파괴한 큐의 참조가 남았다. | `93457f2a4a3`에서 초기화 실패를 `-ENOMEM`으로 전달하고 포트 생성 실패 시 큐 참조를 비운다. |
| QMI 서비스 객체 할당 실패 | `-EFAULT`를 전달했지만 sysmon 목록에 항목이 남았다. | `f549836d5f4`에서 실패한 객체만 해제하고 원래 오류를 반환한다. |
| 서버 배열 할당 실패 | `-ENOMEM` 뒤 주소 목록 잠금, 알림 연결과 sysmon 항목이 남았다. SLIMbus에서도 같은 잠금과 연결이 남았다. | `93457f2a4a3`에서 주소 검색을 끝낸 뒤 알림을 연결한다. 실패 시 잠금을 풀고 기존 사용자의 등록은 유지한다. |
| 첫째 또는 둘째 주소 할당 실패 | 두 주소 중 하나만 저장하고 도착을 알렸다. | 이번 검색에서 추가한 주소를 되돌리고 `-ENOMEM`을 반환한다. |
| 두 조회 사이 서버 2개가 모두 사라짐 | 주소가 없는데 도착 작업을 요청했다. | 실제로 주소가 있을 때만 알린다. 검색 도중 서버가 늘면 `ipc_router_core.c`의 반환값과 실제 기록 개수가 달라질 수 있어 할당한 범위만 읽는다. 나머지 도착 이벤트는 기존 작업 함수에서 처리한다. |

**ARM 회귀** — 시험 `f62377249c7`에서 11차의 sysmon 모의 함수를 실제 Kbuild ARM 코드로 대체했다. `pil_tz_driver_probe()`·`pil_mss_driver_probe()`에서 출발해 SSR, sysmon, QMI, 실제 알림 체인과 콜백까지 실행했다. 이와 별도로 `ngd_notify_slaves()`의 등록과 `ngd_qmi_available()`의 작업 요청을 확인했다. SLIMbus 스레드는 등록 후 첫 루프에서 멈췄다.

- 네 조합에서 각 22건씩 총 88건의 등록 실패 조건과 실패 직후 재시도·제거를 확인했다. 조합당 ADSP·모뎀·WCNSS 각 7건, Venus 1건이다. SLIMbus의 배열 할당 실패와 재시도는 네 조합에서 별도로 통과했다. 같은 조건의 반복을 실기기 재현률로 쓰지 않는다.
- 기존 사용자가 먼저 대기 중일 때 둘째 주소 할당 실패와 복구, 이미 주소가 있을 때 신규 사용자에게만 통지, 두 조회 사이의 서버 수 변화, 같은 주소의 중복 도착·종료를 확인했다. 등록 실패 뒤 목록·잠금·해제된 큐 참조가 남지 않는지 검사했다. 공유 서비스별 객체와 유효 주소는 기존 설계에 따라 유지한다.
- 11차 SSR·PIL 396건과 공유 번호 회귀를 다시 통과했다. 12차 ARM ELF SHA-256은 `e55ab3aabc59ab7d25d0d45dbd1968dd3e4633232aead0a7761a2a8c7ef48168`이다. ARM 모듈 17개와 r00·r03 DTB 빌드에 성공했다. .config는 BOOT10과 같고 두 DTB는 11차와 바이트 단위로 일치했다. 기존 호스트 도구와 ARM 언와인드 경고가 남았다.

**재현** — 11차 명령으로 각 버전을 별도 출력 경로에 빌드한다. 12차 소스 루트에서 아래 명령을 실행한다.

```sh
python3 -B tools/testing/e470s/check_sysmon_qmi.py "$BUILD12" "$IMG10" --before "$BUILD11"
python3 -B tools/testing/e470s/check_ssr_probe.py "$BUILD12" "$IMG10" \
    --before "$BUILD10_AUDIT" --booted34 "$IMG34"
```

**범위** — 메모리 할당과 잠금, IPC 라우터, 작업 스케줄러와 보드 입출력은 모의했다. 서비스 이벤트 처리 함수는 ARM으로 실행하고 sysmon 클라이언트 작업은 제출 요청까지만 기록했다. 실제 동시 실행, 기기 신호, 펌웨어, CoreSight 네 호출자의 동적 동작은 확인하지 않았다. 인증과 보호 경로를 바꾸지 않았다. BOOT10·RD1·3.4 원복본 해시를 확인했고 새 부팅 이미지를 만들지 않았다.

**11차 결과** — 10차 `b45c42943ca`에서 서브시스템 등록 실패가 성공으로 반환되거나, 일부 자원이 중복 해제 또는 미반납되는 경로를 재현했다. 수정 후 네 조합에서 일반 오류 주입 396건과 각 실패 직후 재등록·종료를 통과했다. BOOT10 실기기 로그는 새로 들어오지 않았다. 이 결함을 검은 화면이나 S1 인계 문제의 원인으로 판정할 근거는 없다.

## 11 · SSR 등록과 PIL 자원 정리

**대조한 경로** — 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/subsystem_restart.c`와 3.10 LG 변경 전 `5805372297ac`의 `drivers/soc/qcom/subsystem_restart.c`에서 알림 생성 결과 검사 누락과 장치 등록 실패 뒤 중복 정리 경로를 확인했다. 3.4는 misc 장치를 쓰고, 3.10은 네 번호를 함께 할당한다. 두 버전의 `peripheral-loader.c`에서 직접 요청한 proxy IRQ의 반납이 빠졌고, `pil-q6v5-mss.c`는 후속 등록 함수를 바로 반환한다. 3.4는 Q6·MBA를 별도 초기화한다. 3.10은 Q6와 LG 변경 `6f62998f88c`에서 추가한 모뎀 작업 큐를 사용한다.

부팅 확인된 3.4 원복 이미지와 BOOT10의 QCDT 네 선택에서 공통 SMP2P GPIO 공급자 경로와 인덱스·플래그가 일치했다. 3.10의 ADSP·WCNSS·Venus는 공용 `qcom,pil-tz-generic`, 모뎀은 `qcom,pil-q6v5-mss`다. 3.4 대비 ADSP와 WCNSS에 추가된 stop-ack 입력 3번과 모뎀 DT 이름 차이(`mba` → `modem`)는 유지했다. 3.4에서도 SSR 장치명은 `modem`이다. r00·r03의 해당 네 노드 속성 전체는 BOOT10과 같았다. 두 보드에 restart-group과 is-not-loadable 속성은 없다.

| 경계 | 수정 전 ARM 관측 | 수정 후 |
|---|---|---|
| SSR 알림과 장치 수명 · `e66cbea864b` | 알림 생성 오류가 성공으로 반환됐다. 장치 추가 실패에서는 중복 해제 요청을 관측했다. | 오류를 호출자에게 전달한다. 초기화 뒤 마지막 `put_device()`에서만 객체를 정리한다. 장치 추가에 성공한 경우에만 `device_del()`을 호출한다. `drivers/base/core.c`의 수명 규칙을 따른다. |
| 문자 장치와 IRQ · `e66cbea864b` | `device_create()` 오류 포인터를 놓쳤다. 예약한 네 번호 중 하나만 반환하려 하거나, 실패한 등록의 장치와 IRQ가 남았다. | 확보한 IRQ만 역순으로 반납한다. 마지막 참조가 사라질 때까지 해당 번호를 유지한다. 네 번호가 모두 사용 중이면 다섯 번째는 `-ENOSPC`다. 마지막 번호 반납 시 전체 영역을 해제한다. |
| PIL · `5be6863e7c9` | proxy IRQ 요청 실패 뒤 ID가 남았고 초기화 중단 뒤 `priv`가 해제된 메모리를 가리켰다. | ID를 반납하고 포인터를 지운다. 정상 초기화된 경우 종료 시 직접 얻은 proxy IRQ를 반납하고 작업과 잠금을 정리한다. |
| 모뎀 · `36f77d7e9f7` | 큐 할당 실패 뒤 성공을 반환했다. SSR·덤프 장치 등록 실패 뒤 큐와 Q6 자원이 남았다. | 큐 할당 실패 시 `-ENOMEM`을 전달한다. 후속 실패 시 큐와 초기화된 Q6만 정리하고 원래 오류를 보존한다. |

**검증** — `705e973aa3b`의 Unicorn 시험이 Kbuild ARM ELF에서 `pil_tz_driver_probe()`와 `pil_mss_driver_probe()`를 호출한다. SSR 등록, PIL 초기화·해제, 장치 release와 정상 제거 경로는 컴파일된 ARM 명령을 실행한다. 조합당 ADSP 28건, 모뎀 29건, WCNSS 28건, Venus 14건이다. 같은 조건의 수정 전 반환값과 자원 목록을 확인한 뒤 수정본에서는 각 실패 후 커널 전역 상태를 유지한 채 재등록하고 제거했다. 별도로 정상 등록·제거 16건과 공유 번호의 형제 장치 실패, 지연된 마지막 참조, 용량 초과, 재사용을 확인했다. 각 조합에서 같은 조건을 시험했으므로 실기기 재현률은 계산하지 않았다.

공유 알림 객체는 실제 ARM 조회·목록 추가 경로를 사용하고, 할당 실패와 별도 합성 NULL을 구분했다. 이미 등록된 객체의 재사용도 검사했다. 기기 코어와 메모리 할당, SRCU 초기화, 공급자 조회, GPIO·IRQ, 작업 큐, 잠금과 sysmon API는 모의 처리했다. IRQ 미반납은 드라이버가 반환하는 시점의 기록이며 이후 devres 정리까지 누수로 계산하지 않았다. sysmon은 목록 등록 전 할당 실패까지 검사했다. 펌웨어 실행·인증, 실제 인터럽트, 열린 파일을 사용 중인 강제 제거 및 동시 실행은 미검증이다. 보호 설정과 전원 투표는 바꾸지 않았다.

**재현** — ARM EABI GCC 4.8과 Python Unicorn 2를 사용한다. 각 소스 루트에서 10차와 11차를 서로 다른 출력 경로에 빌드하고 11차 소스 루트에서 비교한다. `IMG10`과 `IMG34`는 기존 BOOT10과 3.4 원복 이미지다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make -j4 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 jactivelteskt_defconfig
make -j4 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    vmlinux modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B tools/testing/e470s/check_ssr_probe.py "$BUILD11" "$IMG10" \
    --before "$BUILD10_AUDIT" --booted34 "$IMG34"
```

보완 과정에서 참조가 남은 채 장치를 내리면 기존 번호가 먼저 풀리는 첫 수정안의 문제도 재현했다. 최종 구현은 마지막 참조를 내려놓기 전 새 장치가 해당 번호를 얻지 못한다. 이 시험은 장치 참조 유지와 반환만 모의한다.

ARM ELF와 모듈 17개를 빌드했다. 11차 ELF SHA-256은 `b361500692abd21dbc836433d586e69395e90513b2b642dd70209d9752528238`이다. 빌드 시각 등에 따라 달라질 수 있다. 두 DTB는 10차와 바이트 단위로 일치하고 .config는 10차와 BOOT10에 일치한다. 기존 ARM 언와인드 경고가 남았다. BOOT10·RD1·원복본 해시를 다시 확인했다. 새 부팅 이미지를 만들거나 원격에 반영하지 않았다.

**09·10차 결과** — ADSP 알림 등록·해제와 오디오 GPIO 오류 복구를 수정했다. 10차에는 조합당 ADSP 10개와 GPIO 15개 시나리오를 확인했다. 네 조합 100개와 보정표·SLIMbus·코덱 재시작 회귀 348개가 통과했다. 같은 경로를 여러 빌드에서 반복한 결과는 한 번만 셌다. 신규 BOOT10 실기기 로그는 없었다. 이 오류가 검은 화면이나 S1 인계 중단을 일으켰다는 근거는 확보되지 않았다.

## 10 · 오디오 GPIO 소유권과 AUXPCM 재시도

**수정 전** — 09차 `6f05150d0ab`의 ARM 코드를 대조했다. 두 보드 모두 MCLK는 GPIO15, 주 AUXPCM은 65~68, 보조 AUXPCM은 79~82다. US/EURO 전환용 핀은 DT에 없다. 삼성 3.4 `5cc10ab0`과 LG 계열 3.10 `e67186c69ef`의 `sound/soc/msm/msm8974.c`에도 AUXPCM 요청 실패 시 같은 핀을 반복 해제하는 루프가 있다.

- `msm8974_asoc_machine_probe()`에서 GPIO15 요청이 `-EBUSY`로 끝나도 해제 함수가 호출됐다. 공급자 준비 지연은 `-ENODEV`로 바뀌었다. 제거 때는 존재하지 않는 US/EURO 핀 번호가 전달됐다. `drivers/gpio/gpiolib.c`의 `gpiod_free()`는 요청 비트만 확인하므로 요청에 실패한 쪽에서 해제를 호출하면 다른 사용자의 핀까지 풀릴 수 있다. 모의시험에서는 해제 함수에 전달한 번호까지만 관측했다.
- `msm_aux_pcm_get_gpios()`는 실패한 핀을 반복 해제하고 앞서 확보한 핀을 남겼다. 네 번째 핀 실패 시 같은 핀에 해제 요청 4회, 앞의 3개에는 0회였다. 두 포트 모두 실패한 시작 요청이 사용자 수에 남았다. `sound/soc/soc-pcm.c`의 `machine_err` 경로는 시작에 실패한 보드의 종료 함수를 호출하지 않는다. 바로 재시도하면 GPIO 요청 없이 성공을 반환했다.
- 수정 `46b6e9913b4`는 MCLK를 얻지 못했을 때 GPIO 해제를 건너뛰며 `-EPROBE_DEFER`를 유지한다. 제거 때 없는 핀을 해제하지 않는다. `9d86536644d`는 각 AUXPCM 포트에서 첫 요청과 마지막 종료를 같은 뮤텍스로 직렬화한다. 성공한 사용자만 세고, 실패한 경우 앞서 얻은 핀만 역순으로 반납하며 공급자의 오류를 전달한다. 핀 배치·주파수·MUX 설정값과 기존 설정 순서는 유지했다.
- 시험 `1be4ac8548d`는 실제 ARM 보드 probe, `msm8974_dtparse_auxpcm()`, 두 포트의 startup/shutdown을 실행한다. 조합마다 MCLK 충돌·지연·카드 오류·선택 핀 부재 4개, 각 핀 실패와 재시도 8개, MUX 누락 후 복구 2개, 두 포트 독립 사용 1개를 확인했다. 첫 사용자와 마지막 종료에서만 GPIO 요청과 해제가 발생했다. 잠금 범위는 호출 시점에 확인했다. 동시 실행 스케줄링과 물리 MUX 전환은 모의하지 않았다.

## 09 · ADSP 알림 등록, 종료와 재연결

**수정 전** — 08차 `2257958fcad`에서 `subsys_notif_add_subsys()` 할당 실패가 반환한 오류 포인터가 수신 목록으로 전달되는 것을 SRCU 진입 직전에 차단해 확인했다. 잘못된 수신 목록을 읽거나 쓰기 전에 시험을 멈췄다. 삼성 3.4 `5cc10ab0`의 `arch/arm/mach-msm/subsystem_notif.c`와 3.10 `drivers/soc/qcom/subsystem_notif.c`는 모두 이 반환값에서 NULL만 확인했다. 오디오 보드도 오류 포인터를 성공으로 처리했다. `kernel/notifier.c`의 일반 등록 함수는 중복을 검사하지 않는다. 정상 종료 뒤에도 콜백이 호출됐고, 재등록 뒤 같은 블록이 자신을 가리켰다. 순환이 생긴 목록은 순회하지 않았다.

- `0a4d22595d2`는 공유 Qualcomm 알림 등록 경로에서 새 서브시스템 생성 오류를 그대로 돌려준다. 기존 할당 실패 코드 `-EINVAL`은 유지했다. `81eca5d0c23`은 오디오 보드의 오류 전달을 고치고 카드 제거·다른 DAI 실패·등록 후 probe 실패 시 등록했던 리스너와 카드·클럭 참조를 정리한다. 다른 DAI에서 실패해 ASoC가 직접 정리한 카드는 중복 해제하지 않는다.
- 시험 `6f05150d0ab`은 조합별 등록 실패 4종, 정상 등록부터 중복 호출·재시작·종료·재등록까지 1개, 후속 실패 5종을 확인한다. 할당 실패는 08차에서 공급자 경계까지, 수정본에서 보드 호출과 재시도까지 실행했다. `-EPROBE_DEFER`, NULL 및 SRCU의 `-ENOMEM`은 주입한 값이다. 실제 SRCU 등록 함수에서 자연적으로 이 오류들이 발생했다고 해석하지 않는다.
- 후속 실패는 다른 DAI, 주·보조 AUXPCM 파싱, 선택 앰프 요청, MUX 속성 읽기다. 앰프는 두 보드에 없는 선택 핀을 가정한 분기다. 보드 및 알림 코드와 SRCU 목록 삽입·삭제·호출은 ARM으로 실행했다. 물리 IRQ·GPIO·클럭·ADC·메모리 할당기·ASoC 등록 경계·SRCU 대기 시간은 모의했다. 새 빌드의 실기기 부팅과 오디오 동작은 미확인이다.

### 09·10차 재현과 빌드

08차·09차·10차 소스는 각각 `2257958fcad`, `6f05150d0ab`, `1be4ac8548d`를 사용한다. 각 버전의 소스 루트는 $ROOTS/08, $ROOTS/09, $ROOTS/10으로 두고 10차 빌드 스크립트를 사용한다. BOOT10 빌드와 이미지 해시는 아래 표에 있다. 명령은 10차 `tools/testing/e470s`에서 실행한다. Python의 Unicorn 모듈과 ARM EABI GCC 4.8 도구가 필요하다.

```sh
for version in 08 09 10; do
    python3 -B - "$ROOTS/$version" "$BUILD10" "$TMPDIR/adsp-$version.elf" <<'PY'
from pathlib import Path
import sys
import build_r00_mbhc as helper
helper.ROOT, build, out = (Path(p).resolve() for p in sys.argv[1:])
helper.build_overlay(build, out, taiko=True, adsp=True)
PY
done
python3 -B check_taiko_adsp.py "$BUILD10" "$IMG10" "$TMPDIR/adsp-09.elf" --before "$TMPDIR/adsp-08.elf"
python3 -B check_taiko_adsp.py "$BUILD10" "$IMG10" "$TMPDIR/adsp-10.elf" --before "$TMPDIR/adsp-08.elf"
python3 -B check_taiko_pins.py "$BUILD10" "$IMG10" "$TMPDIR/adsp-10.elf" --before "$TMPDIR/adsp-09.elf"
python3 -B build_r00_mbhc.py "$BUILD10" "$TMPDIR/taiko-10.elf" --taiko
for test in calibration channels reset; do
    python3 -B "check_taiko_$test.py" "$BUILD10" "$IMG10" "$TMPDIR/taiko-10.elf"
done
```

`jactivelteskt_defconfig`로 생성한 .config는 BOOT10의 .config와 일치하고 `CONFIG_MSM_SUBSYSTEM_RESTART`, `CONFIG_SND_SOC_MSM8974`, `CONFIG_GPIOLIB`, `CONFIG_GPIO_MSM_V3`가 켜져 있다. 두 단계에서 ARM 커널과 모듈 17개, r00·r03 DTB를 빌드했다. 최종 두 DTB는 08차와 바이트 단위로 동일하고 네 칩·보드 선택에서 BOOT10의 오디오 속성을 유지했다. BOOT10·RD1·3.4 원복본을 유지했다. 새 부팅 이미지는 만들지 않았다.

검증에 사용한 최초 ELF는 아래 해시로 식별한다. 08·09·10차 소스를 Git에서 각각 별도 경로로 꺼내 위 명령을 다시 실행했다. ADSP ELF에는 소스 절대 경로가 포함되어 해시가 달라졌다. 경로를 통일한 9자 이상 문자열 목록과 ARM 코드 심볼 위치·크기, 회귀 결과를 대조해 모두 일치함을 확인했다. 커널의 기존 `return_address.c` 언와인드 경고는 유지됐다.

| 파일 | SHA-256 |
|---|---|
| 08 ADSP 비교 ELF | `3dc39304737e7509c381185fc095829c6a1d79c02fabd61e6cebd106e788dfd7` |
| 09 ADSP 비교 ELF | `b5a1f2fc2f4dc585f9c3b1488eaa3440bbf8383e9118e15a5525688e5c480d63` |
| 10 ADSP 비교 ELF | `939daf7c527df5ace63bd517ca14ce03c75a302ae062d0c5b455d445233a1ea8` |
| 10 Taiko 비교 ELF | `93982af9b3773a33b93aeb13e421c2731f747c5510faebf12d9f22af345d34b0` |
| 09 ARM vmlinux | `e1cce046aa74b2a33a9b3a1c4b94d7e745285e8a1f6e3928d1748b6607f4da07` |
| 10 ARM vmlinux | `f20cda91f4cfdbd1cb7015fe84f3198bdd37bc3b194f9abc85387ec18ee275c4` |

## 08 · Taiko 기본 보정표의 소유권

- 삼성 3.4 `5cc10ab0`과 3.10의 07차 `1f2c62a3d56` 모두 `sound/soc/msm/msm8974.c`의 `def_taiko_mbhc_cal()`에서 기본 보정표를 동적 할당했다. 3.10의 `mbhc_cfg.read_fw_bin`은 false다. 코덱은 보드 설정을 빌려 쓰고 재시작 후에도 같은 설정을 참조한다. 펌웨어 해제 경로에서는 보드의 기본 보정표를 해제하지 않는다.
- r00에서 `msm_audrx_init()`이 보정표를 만든 뒤 클럭 준비와 활성화를 번갈아 32회 실패시키고 한 번 성공시켰다. 기존 코드는 158바이트씩 33회 할당했고 종료까지 해제 호출은 0회였다. 마지막 주소만 남아 이전 32개 요청분 5,056바이트를 잃었다. 실제 기기의 실패 횟수는 알 수 없다.
- 수정 `2a118cabcd4`는 단일 보드 설정과 수명이 같은 8바이트 정렬 정적 배열 한 개를 사용한다. 테이블은 최초 필요 시에만 초기화한다. ARM 오브젝트에서 크기는 `0x9e`다. 공통 드라이버의 정적 공간은 r03에도 들어가지만 외부 이어잭 감지를 쓰는 r03에서는 표를 초기화하지 않는다. 보드의 ADC 임계값, 키 배치, 클럭 주파수 및 전원 정책은 유지했다.
- 회귀 `9cbc01d77d1`은 이전 할당마다 별도 주소와 앞뒤 보호 바이트를 두고, 수정본에서는 보정표 쓰기를 추적한다. 158바이트 기본값의 SHA-256은 양쪽 모두 `a79b2e110038eb872c4d7fee669cbc39d43040377230f1aa9082c9b3ced5ebbb`다. 중복 초기화, 실패 뒤 재시도·제거, 코덱 재시작과 정상 종료까지 확인했다. 클럭 공급자, IRQ, ADC 및 ALSA 등록 해제 효과는 모의 처리했다.

| ARM 시험 | 칩당 r00 | 칩당 r03 | 두 칩 합계 | 결과 |
|---|---:|---:|---:|---|
| 07차 기준 대조 | 13 | 5 | 36 | r00 최대 33개 할당, r03 0개 |
| 08차 보정표 | 13 | 5 | 36 | 힙 할당 0회, 재시도 중 표 재작성 0회 |
| SLIMbus 채널 | 42 | 42 | 168 | 통과 |
| Taiko 재시작 | 46 | 26 | 144 | 통과 |

### 단일 브랜치에서 변경 분리하기

`e470s/3.10-magma-jactive`의 종전 기준은 `18f67aa3c31`이다. 07차까지의 작업과 BOOT10 진단을 포함한 이력에 RD1 도구와 Wi-Fi 실험을 각각 병합한 뒤 08차를 적용했다. 아래 01~07차의 로컬 브랜치 표기는 당시 작업 위치다. 개별 변경은 표의 커밋으로 추적할 수 있다.

| 경계 | 내용 |
|---|---|
| `3411a23c853` · `b973db6fce5` | 배포한 BOOT10의 커널 소스 및 그 검사 기준 |
| `1f2c62a3d56` | 오디오 01~07차 누적 |
| `f537560f456` | RD1 패키징 도구 병합. 기존 RD1과 대조 이미지 네 DT 조합 검사 통과 |
| `67c4725479e` | 선택형 BCM4335 지원 병합. 기본 설정에서 BCMDHD 비활성 |
| `2a118cabcd4` · `9cbc01d77d1` | 08차 보정표 수정과 시험 |

`jactivelteskt_defconfig`로 생성한 설정은 BOOT10의 빌드 설정과 바이트 단위로 일치했다. ARM GCC 4.8로 `vmlinux`, 모듈 17개와 두 보드 DTB를 빌드했다. 별도 출력에서 `check_dhd_lab.sh`로만 BCMDHD 모듈을 켰다. 모듈 참조 236개와 모듈 레이아웃 CRC, 네 가지 DT 선택에서 기존 속성의 참조 대상, 전원·감지 실패 처리와 START 재시도 및 STOP 제한을 확인했다. 선택형 WLAN 노드가 추가되어 DTB 전체가 BOOT10과 같지는 않다. 펌웨어 동작과 물리적 전원 전환은 미확인이다.

새 부팅 이미지는 만들지 않았다. 아래 해시는 이번 검증에 사용한 파일을 식별한다. 빌드 시각과 경로가 바뀌면 커널 해시가 달라질 수 있다.

| 08차 빌드 | SHA-256 |
|---|---|
| ARM vmlinux | `6db0cf270313785ed9eb31e1f0d219ea6c87e5ef58d21a24e7bcc0283f3b53f6` |
| r00 DTB | `298a417d542b7e8974d9c47f9b07afbe39aecf832f38169f9ae2a1cc9e080799` |
| r03 DTB | `c2b3a248542f76bc56a665f31e1fee9befb5ca9265255614aa75ba7ff10fbb23` |

## 07 · 오디오 MCLK 획득과 해제

**기준** — `38bfca3cc93`에서 시작해 실험 가지 `e470s/local-3.10-r00-buttons`에만 적용했다. 수정은 `06c9cc0fe61`, 시험은 `f82c8d5cbd2`이다. BOOT10의 설정은 `CONFIG_SND_SOC_MSM8974=y`, `CONFIG_SND_SOC_WCD9320=y`, `CONFIG_CLKDEV_LOOKUP=y`다. 네 DT에서 오디오 노드의 설정값 9,600,000 Hz를 읽었다. 주파수 설정, GPIO15 배선과 전원 정책은 그대로다.

### 삼성 3.4와 3.10 대조

- 삼성 3.4 `5cc10ab0`과 3.10 모두 SLIMbus RX0의 `msm-dai-q6-dev.16384`에서 `osr_clk`를 조회한다. 3.4의 `arch/arm/mach-msm/clock-8974.c:5306`과 3.10의 `arch/arm/mach-msm/clock-rpm-8974.c:267`에서 `div_clk1`에 연결된다. 이 대조는 장치 이름과 클럭 별칭이 맞는지 확인한 것이다. 현장에서 공급자가 등록된 시점은 알 수 없다.
- 3.4 `drivers/clk/clkdev.c:64–75`의 별칭 조회 실패는 `-ENOENT`다. 3.10은 OF와 별칭 조회가 모두 실패하면 같은 파일 136–161행에서 `-EPROBE_DEFER`를 반환한다. 오류 포인터를 전달하면 Qualcomm의 `clk_prepare`가 `-EINVAL`을 돌려준다. 여기서 커널 패닉이 발생했다고 볼 근거는 없다.
- 3.4 `sound/soc/msm/msm8974.c:746–789,1978`과 06차 모두 조회 오류를 걸러내지 않고 첫 사용자를 먼저 센 뒤 `clk_prepare_enable`의 결과를 버렸다. 두 버전의 Taiko는 켤 때 밴드갭 → 클럭 블록, 끌 때 클럭 블록 → 밴드갭 순서로 요청한다. 실제 Taiko 함수는 항상 0을 반환한다. 이 순서는 유지했다.
- 3.10 `include/linux/clk.h`의 인라인 함수는 준비가 실패하면 즉시 반환한다. 준비 후 활성화만 실패하면 준비 참조를 스스로 반납한다. 따라서 호출자가 추가로 비활성화하거나 준비 참조를 다시 반납하면 안 된다. 이 ARM 구성에서 `__clk_put`은 빈 매크로다. 핸들 반납 호출과 실제 하드웨어 전원 차단은 별개다.

### 실패를 재현한 지점과 수정

| 조건 | 06차에서 관찰한 동작 | 07차의 판정 |
|---|---|---|
| 조회 지연, 별칭 누락, 방어용 NULL | 보드 초기화가 0을 반환했다. 오류 포인터도 전역에 저장했다. | 각각 -517, -2, -19를 반환한다. 채널·AFE 진입과 잘못된 반납이 없고 같은 시험 인스턴스에서 재시도할 수 있다. |
| 준비 실패 -5 또는 활성화 실패 -16 | DAPM 요청이 0을 반환하고 Taiko를 켰다. 다음 요청은 실제 재시도를 건너뛰었다. 종료 때 모의 준비·활성화 잔량이 각각 -1이었다. | 성공 뒤에만 사용자 수를 올린다. 실패한 요청은 Taiko를 켜지 않으며 원래 오류를 반환한다. 실패 뒤 초기 잔량 0과 정상 재시도 후 켜기·끄기 각 1회를 확인했다. |
| DAPM과 이어잭 감지(MBHC) 교차 | 한 카운터만 사용했다. | 양쪽 요청 수를 분리했다. DAPM의 실패 뒤 MBHC가 켠 클럭을 늦은 DAPM 종료가 끄지 않는다. 정상 중첩의 마지막 반납에서만 끈다. |
| r00 보정과 잭 재판정 | 보정 시 클럭을 얻지 못해도 종료 콜백까지 진행했다. | 보정 실패가 보드 초기화까지 전달된다. IRQ 28이 등록되지 않고 재시도 시 등록된다. 재판정 실패 시 절전 방지 요청을 반납한다. |
| AFE 설정 실패, 정상 종료 | 클립 레지스터와 뱅크 선택 실패가 공통 정리를 건너뛰었다. 정상 카드 해제 뒤에도 핸들을 남겼다. | 유효한 핸들만 반납한다. 중복 초기화는 새로 얻은 핸들만 반납하고 -16을 반환한다. 사용자가 없는 카드 해제에서 등록 해제 호출 뒤 핸들을 반납한다. |

### 시험 범위

| ARM 실행 | r00 칩당 | r03 칩당 | 두 칩 합계 |
|---|---:|---:|---:|
| 06차 대조 시나리오 | 11 | 9 | 40 |
| 07차 MCLK | 15 | 10 | 50 |
| 06차 SLIMbus 채널 회귀 | 42 | 42 | 168 |
| 05차 코덱 재시작·종료 회귀 | 46 | 26 | 144 |

- 06차 시험은 조회 성공을 고정하고 아날로그 보정과 양쪽 MCLK 호출을 함께 건너뛰었다. 07차는 `msm_audrx_init`, `msm8974_mclk_event`, `msm_snd_enable_codec_ext_clk`, `wcd9xxx_onoff_ext_mclk`, `taiko_mclk_enable` 및 인라인 준비·실패 정리를 ARM으로 실행했다. 실제 보정 계산만 건너뛰고 켜기와 끄기 호출을 살렸다. r03은 외부 이어잭 감지로 분기한다.
- 클럭 조회·준비·활성화와 해제 API의 결과, Taiko 하위 리소스, 물리 IRQ와 잠금 실행, AFE와 ALSA 카드 등록 해제는 모의 처리했다. 실제 RPM 전송·응답, 자동 재탐색, 같은 시각에 진행되는 스트림과 카드 제거, 전기 신호와 소리는 미확인이다. DAPM은 이벤트 오류를 기록할 수 있어도 상위 사용자 공간까지 전파된다고 보장할 수 없다.
- ARM GCC 4.8로 별도 메모리에서 기존 BOOT10 설정의 오디오 관련 오브젝트 5개만 연결했다. C 변경의 checkpatch 결과는 오류 0건, 경고 0건이다. BOOT10 이미지, ZIP, 3.4 원복본의 SHA-256이 기존 기록과 일치했다. 작업 볼륨 잔량이 약 7 MiB여서 전체 빌드, 새 부팅 이미지, 파일 정리와 백업 복제를 진행하지 않았다.
- **보류** — 임피던스 측정에서 MCLK 획득 실패 후 코덱 뮤텍스를 풀고 복귀하는 소스와 ARM 분기를 확인했다. 해당 분기의 추가 동적 시험과 01~04차 재실행은 자동 승인 검토가 이전 보존 회차의 중복 실행 금지를 적용해 거절했다. 07차 통과 수에 포함하지 않았다. 이식 대상 외 WCD9xxx의 동작과 부팅 성공은 미검증이다.

## 06 · SLIMbus 채널 할당, 실패 처리와 재시도

**기준** · `e470s/local-3.10-r00-buttons`의 5차 `9a2fb450f77`에서 출발했다. BOOT10 설정에서 `CONFIG_SLIMBUS=y`, `CONFIG_SLIMBUS_MSM_NGD=y`, `CONFIG_SND_SOC_WCD9320=y`를 확인했다. 두 보드의 감지 방식이 갈리기 전에 공통으로 지나는 오디오 초기화 경로다.

**호출 순서** · `msm_audrx_init` → `snd_soc_dai_set_channel_map` → `taiko_set_channel_map` → `wcd9xxx_init_slimslave` → `slim_get_slaveport`와 `slim_query_ch`. 반납 경로는 `slim_dealloc_ch`다. ARM 빌드에서 채널 하나가 24바이트다. RX 13개와 TX 16개가 696바이트를 공유하고 TX 시작점은 312바이트 안쪽이다.

| 5차 코드에서 확인한 동작 | 수정과 판정 |
|---|---|
| RX 할당 중 실패하면 버퍼 시작점의 해제를 요청한 뒤 TX를 계속 처리했다. TX 실패 시에는 내부 주소를 해제하려 했다. | `7dbf60b7ee6` · 공통 드라이버에서 배열을 해제하지 않는다. 이미 조회한 채널만 반납하고 Taiko가 코덱 제거 시 공유 버퍼를 한 번 해제한다. |
| 매핑 전에 코덱을 제거한 뒤 버스 해제를 실행하면 초기값 0을 핸들로 29번 반납하려 했다. 모의 표의 0번 핸들을 소유한 다른 사용자의 참조가 1에서 0으로 줄었다. | 같은 수정에서 전체 매핑이 성공한 뒤에만 실제 포트 수를 기록한다. 설정 전 제거와 두 가지 해제 순서에서 타 사용자 참조를 보존했다. |
| TX 채널을 모두 다른 사용자가 보유한 조건에서 RX 요청이 실패해도 상위 함수가 오디오 설정으로 넘어가 성공을 반환했다. | `1032b602bf2` · 코덱과 보드에서 첫 오류를 호출자까지 돌려준다. 실패 시 오디오 프런트엔드(AFE)와 이어잭 감지를 시작하지 않고 유효한 클럭 참조를 반납한다. |
| 재등록과 TX11·12 피드백 목록 | 같은 매핑을 한 번 더 요청해도 채널 참조와 목록을 늘리지 않는다. 이미 사용 중인 매핑 교체는 `-EBUSY`, 범위를 벗어난 포트 수는 `-EINVAL`로 거부한다. |

### 재현 및 회귀 근거

`38ed6db4d72`의 ARM 시험은 실제 코덱 등록 후 보드 초기화 함수에서 시작한다. 배포 BOOT10에서 읽은 r00·r03과 두 칩 ID를 조합했다. 컨트롤러의 32칸 채널 표와 타 사용자의 점유 상태는 시험용이다. 커널의 채널 조회, 참조 변경, 반납과 피드백 목록 읽기를 ARM으로 실행했다. 실제 하드웨어의 채널 수나 부족 여부를 측정한 것은 아니다.

5차 대조본에서는 조합당 31건씩 124건을 실행했다. 할당기 경계에서 잘못된 해제 요청을 기록했다. RX 해제 요청 뒤의 흐름은 시험 메모리를 유지한 채 관찰했고 TX 내부 주소 해제 요청에서는 중단했다. 물리 메모리 손상이나 패닉 발생은 검증 대상에 포함하지 않았다.

| 6차 시나리오 | 조합당 | 네 조합 |
|---|---:|---:|
| 13개 RX·16개 TX 각 위치에서 채널 부족 후 같은 인스턴스 재시도 | 29 | 116 |
| 매핑 전 제거, TX 전체 공유 중 RX 실패, 컨트롤러 부재 | 3 | 12 |
| 타 사용자와 RX·TX를 공유한 상태에서 중간 실패 | 3 | 12 |
| 공유 성공, 중복·변경 요청, 재시작 후 TX11·12 재확인, 두 해제 순서 | 2 | 8 |
| 잘못된 포트 수와 매핑 성공 후 AFE 실패 | 5 | 20 |
| **통과** | **42** | **168** |

- 채널 부족은 실제 `slim_query_ch`가 `-EXFULL`을 반환하도록 표를 채워 재현했다. 마지막 TX 실패 시 기존 28개 참조가 모두 원상 복귀했다. 재시도는 시험 코드가 타 사용자 점유를 해제한 뒤 같은 인스턴스의 보드 초기화를 다시 호출했다. 자동 재시도는 확인하지 않았다.
- GCC 4.8로 보드, Taiko, MBHC, 자원 관리자, SLIMbus 드라이버의 ARM 오브젝트 5개를 다시 연결했다. 두 번 만든 시험 ELF가 바이트 단위로 일치했다. 기존 5차 144건, 4차 52건과 이전의 버튼·분리·재판정·r03 1만 입력 및 등록 실패 21단계, MagMa 키와 보정표 검사가 통과했다. C 변경의 checkpatch 경고와 오류는 모두 0건이다.
- BOOT10 ZIP 재개봉으로 CRC와 네 QCDT 항목을 확인했다. boot.img, 내장 RD1과 동봉한 3.4 원복본의 SHA-256은 아래 표와 일치했다. 전체 커널과 새 부팅 이미지는 만들지 않았다. 기기·PC 접근, 플래시와 원격 게시가 없었다. 전압·주파수·열 보호는 유지했다.

### 다른 소스에서 확인한 범위

- [Qualcomm의 동적 채널 매핑 변경](https://github.com/CAFans/android_kernel_lge_msm8974/commit/465ef6c5e27e07b025af29e30a728a1633455736)은 이식 기반인 LG 3.10 트리의 조상이다. 이 변경에서 Taiko의 묶음 할당과 공통 드라이버의 개별 해제 처리가 함께 들어왔다. [기존 중복 연결 수정](https://github.com/CAFans/android_kernel_lge_msm8974/commit/7ddef26d08a1a17cd0c4d68369784a39c5d4f587)은 가상 포트에 같은 RX를 다시 연결하는 경로에 적용된다.
- 삼성 [Taiko](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/sound/soc/codecs/wcd9320.c#L7682-L7687)와 [공통 드라이버](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/drivers/mfd/wcd9xxx-slimslave.c#L51-L122)는 3.4 부팅 확인본 `5cc10ab0`과 해당 파일이 같다. Nexus 5의 [Taiko](https://github.com/LineageOS/android_kernel_lge_hammerhead/blob/c5a14cf7a454abdf91515526b6b5c24e066f932b/sound/soc/codecs/wcd9320.c#L6642-L6648)와 [공통 드라이버](https://github.com/LineageOS/android_kernel_lge_hammerhead/blob/c5a14cf7a454abdf91515526b6b5c24e066f932b/drivers/mfd/wcd9xxx-slimslave.c#L51-L110)에서도 같은 소유권 불일치가 보인다. 두 3.4 소스는 대조에만 썼다.
- **한계** · 공통 WCD9xxx 파일의 변경은 해당 파일을 사용하는 다른 코덱에도 영향을 줄 수 있다. ARM으로 확인한 대상은 E470S의 WCD9320뿐이다. 실제 오디오 신호, 사용 중인 스트림과 동시 제거, 부모 장치 전체 해제, 실제 버스·ADSP·클럭의 동작은 미검증이다.

## 05 · 코덱 등록 실패와 다음 재시작

**검증 기준** · 04차 `c1934d062b3`과 수정 후 코드를 같은 BOOT10 설정으로 비교했다. 대상은 `e470s/local-3.10-r00-buttons`다. 두 칩 ID 각각 r00은 내부 이어잭 감지기(MBHC)를 시작하고 r03은 외부 감지기를 사용한다. 3.10의 r03도 코덱 등록 때 MBHC 기본 IRQ 6개를 요청한다. 따라서 감지 시작 여부만으로 종료를 결정하면 r03에 자원이 남는다.

| 경로 | 04차에서 확인한 문제 | 05차 수정 |
|---|---|---|
| r00 재시작, 기본 IRQ 6곳 중 하나가 `-EBUSY` | 이미 오류 정리로 알림과 잠금을 해제했다. SLIMbus IRQ 등록에 성공하면 0을 반환했다. 이어서 종료하면 미소유 IRQ 6개와 알림·잠금을 다시 해제하려 했다. | `bd92730f6d4` · 초기화 완료, 감지 시작, 다음 재시작 때 복구할 필요를 나눠 관리한다. 초기화 성공 뒤에만 debugfs 항목을 만든다. |
| r00 기본 등록 성공 후 스위치 IRQ 28 실패 | 기본 6개는 유지됐지만 감지 시작 실패가 가려지고 이후 재시작에서도 감지를 건너뛰었다. | 같은 커밋에서 기본 자원을 한 번만 정리한다. 다음 재시작 때 기존 감지를 복구한다. 명시적으로 종료하면 재시도하지 않는다. |
| 양쪽 보드의 SLIMbus IRQ 0 실패 | 다음 재시작 또는 제거 시 등록되지 않은 IRQ를 해제하려 했다. | `84b26287378` · SLIMbus IRQ를 실제로 얻었을 때만 해제한다. 표의 IRQ 번호는 코덱 내부 번호다. |
| 최초 코덱 등록 중 메모리, 보드 설정, IRQ 실패 | 등록 전부터 재시작 콜백을 노출했다. 실패 위치에 따라 IRQ나 알림이 남거나 이미 해제한 상태를 가리켰다. ASoC는 실패한 probe에 대해 remove를 호출하지 않는다. | `16e51a27de2` · 등록 성공 후 콜백을 연결한다. 실패 지점까지 얻은 자원을 역순으로 정리하고, 한 번 할당한 채널 배열의 두 참조를 비운다. 획득한 기준 전원 참조만 반납한다. |

**오류 전달과 복구 범위** · 보드 설정, MBHC, 기기별 오디오 설정, SLIMbus IRQ 복원 순서에서 처음 발생한 오류를 `wcd9xxx_slim_device_up`까지 유지한다. 다른 복원 단계도 실행한다. 상위 `drivers/slimbus/slimbus.c`의 `slim_report`는 현재 반환값에 따라 재시도하지 않는다. 후속으로 정상적인 하위 시스템 재시작(SSR)이 들어온 경우에만 재등록을 확인했다. 즉시 복구나 Android 알림 전달은 보장하지 않는다.

### 다른 기기와 원본 대조

- [삼성 LeeG 3.4 소스 기준](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/sound/soc/codecs/wcd9320.c)과 부팅 확인 로컬 `5cc10ab0`에서 JACTIVE의 보드별 감지 분기와 재시작 순서를 대조했다. 3.4의 리비전 조건을 3.10 종료 코드에 그대로 넣으면 r03 기본 등록을 놓친다.
- [LG G2 공통 DT](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/boot/dts/lge/msm8974-lge-g2-common/msm8974-lge-sound.dtsi)와 [한국형 G2 설정](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/boot/dts/lge/msm8974-g2-kr/msm8974-g2-kr-sound.dtsi)은 Taiko와 Maxim 외부 감지기를 기술한다. [이식 기반의 공통 코덱](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/sound/soc/codecs/wcd9320.c#L7154-L7226)에서 재시작 뒤 IRQ 결과가 앞선 오류를 덮는 순서를 확인했다. LG의 핀·전압·감지 설정은 옮기지 않았다.
- Qualcomm의 [기존 중복 해제 수정](https://github.com/CAFans/android_kernel_lge_msm8974/commit/a3e60bb734aef2ef33d402236e97c32e38af20f2)과 [재시작 뒤 IRQ 재등록](https://github.com/CAFans/android_kernel_lge_msm8974/commit/40d755d8b27f0458c04becf791cd8250d6efcb68)은 모두 현재 가지의 조상 커밋이다. 버튼 IRQ 중복 해제 수정과 정상 재등록은 유지했고, 실패 경로의 소유권과 반환값을 보완했다.
- Nexus 5에서 확인한 [LineageOS hammerhead 기준](https://github.com/LineageOS/android_kernel_lge_hammerhead/blob/c5a14cf7a454abdf91515526b6b5c24e066f932b/Makefile#L1-L3)은 3.4.0이다. [재시작 콜백](https://github.com/LineageOS/android_kernel_lge_hammerhead/blob/c5a14cf7a454abdf91515526b6b5c24e066f932b/sound/soc/codecs/wcd9320.c#L6350-L6380)은 감지 시작 성공 시에만 시작 상태를 기록한다. 이후 SLIMbus 등록 결과로 오류를 덮는 문제는 남아 있어 그대로 적용하지 않았다. 이 자료로 다른 Nexus 5 포팅본의 버전까지 판단하지 않았다.

### ARM 검증

`82f0bbba9fe`의 시험은 배포본 네 DT의 보드 분기를 읽고, 같은 코덱 인스턴스에서 `taiko_codec_probe` → `wcd9xxx_slim_device_down/up` → `taiko_post_reset_cb` → `taiko_codec_remove`를 실행한다. 재시도는 다음 down/up을 호출해 드라이버가 수행하도록 했다. 물리 IRQ, 할당, debugfs, 잠금과 레지스터, 클럭·보정, ADSP 준비와 오디오 설정 결과는 모의 입력이다. 알림 목록 및 기존 04차 잠금 경합 시험은 별도로 확인했다.

| 각 칩 ID에 적용한 시나리오 | r00 | r03 |
|---|---:|---:|
| 최초 등록 실패 10곳 × 코덱 버전 2종 | 20 | 20 |
| IRQ 실패 후 직접 제거 또는 다음 SSR을 거쳐 제거 | 16 | 2 |
| 정상 및 복수 오류의 우선순위 | 6 | 4 |
| 반복 실패 후 명시적 중단 또는 두 번의 정상 SSR | 4 | 0 |
| 합계 | 46 | 26 |

- 수정 전에는 정상 대조를 포함해 136건을 실행했다. 수정 후에는 공통 136건과 반복 실패 8건을 더해 **144건 모두 통과**했다. 04차의 52개 알림·잠금 순서와 기존 키 입력, 재판정, 분리·재연결, r03 1만 입력 및 21개 등록 실패 검사도 통과했다.
- ARM GCC 4.8로 관련 소스 네 개를 두 번 빌드해 동일한 시험 ELF를 확인했다. `git diff --check`와 커널 C 변경 대상 `checkpatch.pl --no-tree --no-signoff`를 통과했다. BOOT10 ZIP을 다시 열어 CRC, boot.img, 네 DT, RD1, 3.4 원복본 SHA-256을 확인했다.
- **검증 한계** · 정상 등록 뒤 채널 할당과 실제 오디오 신호, 제거와 별도 콜백이 동시에 진행되는 모든 순서는 미검증이다. 전체 커널이나 새 부팅 이미지는 만들지 않았다. 실기기·PC 접근, 원격 게시와 전압·클럭·보호 설정 변경은 없었다.

## 04 · 이어잭 알림 처리와 코덱 종료 순서

**기준** · 03차 `c8fa410c16b`의 `e470s/local-3.10-r00-buttons`에서 이어갔다. 배포한 BOOT10, Wi-Fi 실험 가지와 3.4 원복본은 수정하지 않았다.

| 조건 | 수정 전 ARM에서 관측 | 수정 후 |
|---|---|---|
| 알림 콜백이 잠금을 얻기 직전에 종료 | 파기된 잠금에 접근해 `kernel/mutex.c` 341행에서 경고 | 이미 진입한 콜백이 끝나면 잠금 파기 |
| 콜백이 잠금을 소유한 채 종료 | `kernel/mutex-debug.c` 106행에서 사용 중인 잠금 파기 경고 | 콜백이 잠금을 놓고 알림 처리를 끝낸 뒤 종료 진행 |
| 초기 부팅 중 클럭 알림과 종료가 겹침 | 알림 해제와 잠금 파기의 순서만 바꾼 대조본에서도 두 경고 재현 | WCD9xxx 알림을 해제한 뒤 남아 있던 콜백이 끝날 때까지 대기 |
| r03 외부 이어잭 | 내부 감지 설정이 없어 콜백이 잠금 획득 전에 복귀 | 기존 분기 유지 |

### 수정 근거

- **`6178e76812e`** · `wcd9xxx_mbhc_deinit`에서 자원 잠금을 놓은 뒤 알림을 먼저 해제하고 `mbhc_lock`을 파기한다. 기존 초기화 실패 처리와 같은 순서다. 삼성 3.4 `5cc10ab0`도 정상 종료 순서는 기존 3.10과 같지만 해당 3.4 빌드는 `CONFIG_DEBUG_MUTEXES`가 꺼져 `mutex_destroy`가 빈 함수다. BOOT10에서는 이 옵션이 켜져 있다.
- **`e12a8fe12fd`** · 이 트리의 `kernel/notifier.c`는 `SYSTEM_BOOTING` 상태에서 등록 해제 시 쓰기 잠금을 생략한다. 반면 알림을 처리하는 쪽은 읽기 잠금을 사용한다. 코덱 초기화 실패 처리와 제거는 이미 대기할 수 있는 경로다. 그래서 `wcd9xxx_resmgr_unregister_notifier`에서 해제 시작 시 부팅 중이었을 때만 같은 알림 목록의 쓰기 잠금을 얻었다가 놓아 기존 읽기 작업의 완료를 확인한다. 기존 반환값과 일반 실행 시 잠금 경로를 유지했다. 커널 공통 알림 코드나 전압·클럭·보호 설정에 변경은 없다.

### 시험 결과와 한계

`b96db45dcfe`에서 BOOT10 설정으로 `msm8974.c`, `wcd9320.c`, `wcd9xxx-mbhc.c`, `wcd9xxx-resmgr.c`를 ARM GCC 4.8로 다시 빌드했다. 두 개의 ARM 스택이 같은 메모리를 공유하도록 구성했다. 실제 `taiko_resume` 호출과 자원 관리자의 `PRE_MCLK_ON` 알림 입력을 각각 사용했다. 콜백, 알림 등록·해제, 읽기·쓰기 세마포어, 뮤텍스 및 경고 분기는 ARM 명령어로 실행했다. 스케줄링 시점과 깨우기, 물리 IRQ, 레지스터와 일부 잠금은 모의 처리했다.

| 시험 | 건수 | 결과 |
|---|---:|---|
| r00 알림과 종료의 순서 5가지 × 실행 상태 2종 × 칩 2종 | 20 | 읽기 잠금 전, 콜백 시작, 뮤텍스 보유, 읽기 잠금 해제 직전, 뒤늦은 알림 모두 통과 |
| r03 내부 감지 미사용 × 실행 상태 2종 × 칩 2종 | 4 | 키 처리용 잠금 진입 없음 |
| 6개 IRQ 등록 실패 × 실행 상태 2종 × 칩 2종 | 24 | 실패 코드 `-EBUSY` 유지. 정리 후 시험 코드에서 같은 객체를 직접 재등록하면 알림 한 번 전달 |
| 부팅 상태 전환 시점 2곳 × 칩 2종 | 4 | 대기 누락 없음. 이미 해제된 알림을 다시 해제할 때 `-ENOENT` 유지 |
| **합계** | **52** | **잠금 경고 0건** |

**기존 회귀** · 03차의 버튼 재시작 84회와 종료 42회, 플러그 재판정, 분리·재연결 등 126건, 키 매핑 및 ADC 대조를 통과했다. r03의 1만 입력과 초기화 실패 21단계도 통과했다. BOOT10 보관 ZIP을 다시 열어 CRC, RD1과 두 이미지의 SHA-256을 확인했다.

**보류** · 위 52건은 정해진 실행 순서를 검사한 결과다. 실기기에서 해당 시점에 실제로 알림이 발생했는지, 모든 CPU 경합에서 안전한지, 다른 WCD9xxx 코덱에서도 같은 결과가 나오는지는 미확인이다. 전체 커널 빌드나 새 부팅 이미지 제작, 플래시와 원격 푸시는 하지 않았다.

## 03 · 코덱 재시작과 종료

**범위** · 점검표 02의 `994e473f28a`에서 출발했다. 로컬 `e470s/local-3.10-r00-buttons`에서만 수정했다. 코드 네 커밋은 함께 검증했으며 특히 첫 번째 커밋의 잠금 순서는 세 번째 커밋에서 보완했다. 배포 BOOT10, Wi-Fi 실험, RD1, 3.4 원복본은 그대로다.

| 항목 | 수정 전 재현 | 변경과 최종 판정 |
|---|---|---|
| 긴 누름과 절전 방지 | 400ms 대기 중 종료하면 작업과 참조 1개가 남았다. 재등록 뒤 이전 키의 눌림이 입력 코어에 도착했다. 이미 눌린 키는 해제가 없었다. | `666d4401a42`와 `b71be2ad5ac` · Taiko에서 IRQ를 해제한 뒤 대기 작업을 취소하거나 실행 중인 작업을 기다린다. 보고된 키만 한 번 해제한다. 시험 종료 시 미처리 키와 작업별 참조 모두 0 |
| 감지 IRQ 소유권 | r03에서 내부 감지를 시작하지 않거나 r00에서 등록이 `-EBUSY`로 실패해도 로컬 IRQ 28을 해제했다. 별도 ARM 시험에서 등록 동작이 없는 IRQ 설명자를 주면 `__free_irq`가 `kernel/irq/manage.c:1294` 경고 분기로 진입했다. | `ca2619bc386` · 공통 WCD9xxx 코드에서 실제 등록 성공을 기록한다. 정상 7개, 두 예외 경로 6개씩 등록과 해제가 일치했다. 28은 코덱 내부 번호다. |
| 플러그 재판정 | 실제 기계식 감지 IRQ 함수가 재판정 작업을 예약했다. 종료와 재등록 뒤에도 작업과 절전 방지 참조 1개가 남았다. 작업은 자원 잠금을 잡은 채 임피던스 측정에서 코덱 잠금을 요청할 수 있었다. | `b71be2ad5ac` · Taiko 재시작 콜백에서 카드를 다시 온라인으로 전환하고 코덱 잠금을 얻기 전에 기존 감지를 종료한다. 재판정 작업을 기다릴 때 자원 잠금을 놓는다. 잠금 요청 순서와 정리 결과를 검증했다. 실제 교착 발생은 미확인 |
| 재시작 후 다음 감지 | Taiko가 `MAD_ANA_CTRL` 기본값을 다시 쓰지만 이전 `is_cs_enabled`가 1로 남아 다음 켜기 요청에서 설정을 생략했다. | `16933cee880` · 내부 감지를 다시 시작할 때 소프트웨어 상태만 초기화한다. 코덱 버전 1·2 경로에서 기존 기본값과 후속 설정 호출을 확인했다. 전압·보정표·바이어스 설정값은 그대로다. |

**삼성 3.4 대조** · `5cc10ab0`의 `wcd9320.c`는 `CONFIG_SAMSUNG_JACK`과 `CONFIG_SEC_JACTIVE_PROJECT` 조합에서 `system_rev < 3`일 때만 내부 감지기 MBHC를 초기화하고 종료한다. 3.10은 Taiko 코덱 등록 때 두 보드 모두 MBHC를 초기화한다. `msm8974.c`에서 외부 감지기를 선택하는 r03은 `taiko_hs_detect` 호출을 건너뛴다. 실제 BOOT10의 네 DT에서 `taiko_codec`은 `wcd9xxx-irq`의 0~30번을 참조한다. DT에 번호가 있어도 IRQ를 요청한 사실까지 보장하지 않는다.

두 커널 모두 기존 `wcd9xxx_mbhc_deinit`에서 버튼·재판정 작업을 기다리지 않았다. 3.10의 정상 재시작과 제거는 이 함수를 통과한다. `wcd9xxx_mbhc_stop`은 보드의 알림 등록 실패 때 호출되며 주로 펌웨어를 정리한다. E470S 3.10은 `read_fw_bin=false`이고 `mbhc_insert_dwork`는 초기화만 발견됐다. 이번 수정에서 펌웨어 처리와 전원 보호 설정은 유지했다.

### 검증 결과

- **버튼** · `6e5450bdfd2`의 ARM 시험에서 7가지 상태 × 키 3개 × 칩 2종으로 42개 순서를 통과했다. 각 순서에 재시작 2회와 최종 종료 1회가 들어간다. 대기, 실행 중, 이미 눌림, 취소, 짧은 누름, 긴 누름, 유휴 상태를 구분했다. 같은 잭과 입력 장치를 유지한 채 늦은 해제와 다음 키도 확인했다.
- **접점과 입력** · 02에서 빠진 연결 유지 디바운스 IRQ → 해제 → 다음 누름 12건을 추가했다. 6개 대조에서 ALSA가 같은 키에 보낸 `0, 1, 1, 0, 0`을 ARM `input_handle_event`에 통과시키면 핸들러로 넘기는 `EV_KEY`는 눌림 1회와 해제 1회였다. 사용자 공간 수신은 미확인이다.
- **재판정** · 대기·실행 중·완료·이미 취소·유휴의 5가지 조건을 칩 2종에서 확인했다. 10회 재등록과 10회 종료에서 남은 작업, 절전 방지 참조, 모의 MCLK 요청이 모두 0이었다. 재시작 콜백의 실행 순서와 임피던스 측정의 잠금 요청 지점은 별도 ARM 실행으로 확인했다.
- **기존 회귀** · 02의 버튼 분리 등 126건, 01의 키 매핑·ADC·MagMa 대조, r03 외부 감지의 입력 1만 건과 등록 실패 21단계, 절전 복귀, ARM 경계값 시험이 모두 통과했다. BOOT10 ZIP을 다시 읽어 CRC 및 이미지·RD1·원복본 해시를 확인했다.
- **보류** · BOOT10 ARM GCC 4.8 설정으로 오디오 오브젝트 3개를 빌드해 기존 심볼에 연결했다. 재시작 콜백과 MBHC 함수는 분리해 실행했다. 작업 큐·동시 실행 순서·IRQ 등록·시간·전원 참조·레지스터와 ADC는 모의 처리했다. 실제 음향, 전기 신호, 모든 경합, SLIMbus 중단부터 복구까지의 연속 실행 및 다른 코덱은 미검증이다. 전체 커널이나 새 부팅 이미지는 만들지 않았다.

## 02 · 이어폰을 뽑는 순간의 키 상태

| 상황 | 01 기준 `33ec44de770`에서 재현한 동작 | 수정 후 ARM 결과 |
|---|---|---|
| 버튼을 길게 누르고 플러그 전체를 분리 | 이미 전달한 키가 정상 해제됨 | 기존 동작 유지. 잭 분리 전에 한 번만 해제 |
| 400ms 지연 작업 대기 중 플러그 전체를 분리 | 눌림 없이 ALSA에 해제가 보고됨. Android까지 중복 입력이 전달됐다는 증거는 없음 | 대기 작업 취소 후 키 보고 없음 |
| 같은 대기 중 이어폰만 빼고 연장선 유지 | LINEOUT 전환 후 지연 작업이 뒤늦게 눌림을 보고함 | 지연 작업과 절전 방지 요청이 남지 않음 |
| 길게 누른 상태에서 연장선 유지 | 해제 IRQ가 없으면 내부 상태와 ALSA 입력에 눌림이 남음 | 기존 눌림 해제 뒤 LINEOUT 전환 |
| 접점이 튄 뒤 다른 키를 누름 | 취소된 키 비트가 다음 입력에 합쳐짐 | 새 키만 전달 |
| 직접 제거 처리 중 대기 작업 취소 | 내부 비트가 남음 | 내부 비트와 ALSA 상태 모두 해제 |

**변경** · `9486c1ef4ad`에서 공통 WCD9xxx 드라이버의 `wcd9xxx_report_plug`가 실제 제거와 장치 종류 교체에 같은 정리 함수를 쓰도록 했다. 기존 동기 취소가 끝난 뒤 ALSA가 눌림으로 기록한 키만 해제한다. 스위치 접점이 튄 경우에는 취소된 입력 중 이미 전달된 것만 유지한다. 키 지연 시간, 키 배치, ADC 판정표와 전압 설정은 유지했다.

**회귀** · `89103d0a915`에서 21개 시나리오 × 통화·볼륨 상·하 × 칩 2종으로 총 126개를 통과했다. 세 분리 경로에 각각 대기·실행 중·긴 누름 등 6가지 순서를 적용하고, 접점 튐과 잘못된 분리 감지 3가지를 더했다. 분리 경로 108건은 늦은 해제 신호가 두 번 들어온 뒤 같은 입력 장치에 이어폰을 다시 연결하고 다른 키가 정상 동작하는지까지 검사했다. r03은 외부 감지 분기를 유지했고 기존 1만 입력과 초기화 실패 21단계, 절전 복귀, ARM 경계 회귀가 통과했다.

**검증 범위** · 기존 ARM 커널 심볼에 두 오디오 오브젝트를 연결해 DCE 버튼 IRQ, 긴 누름 작업, 분리 및 해제 함수와 ALSA 보고를 실행했다. 장치 레지스터, 시간, 잠금, 절전 방지, 작업 큐와 입력 이벤트 수신은 모의 처리했다. 작업이 이미 실행 중인 경우는 동기 취소가 반환하기 전 실제 ARM 작업 함수를 끝내는 순서로 검사했다. 실제 동시 실행의 모든 순서를 보장할 수는 없다. 공통 드라이버를 사용하는 다른 기기 및 실기기의 전기 신호와 Android 입력은 미검증이다. 전체 커널과 새 부팅 이미지는 만들지 않았다.

## 기준과 변경 위치

| 구분 | 브랜치와 근거 SHA | 적용 범위 |
|---|---|---|
| 배포한 BOOT10 | `e470s/local-3.10-boot10-s1-vote` · 커널 `3411a23c853` · 검사 추가 후 HEAD `b973db6fce5` | S1 인계 진단용. 일반 부팅 성공 미확인. 이번 변경 없음 |
| MagMa RD1 | `334bc2ddef7` | VX PCE E470용 램디스크. BOOT10에 들어간 파일의 해시 확인 |
| Wi-Fi 실험 | `e470s/local-3.10-bcmdhd-link` · `ee23786cd9c` | 별도 선택 모듈과 보드 연결. BOOT10은 BCMDHD 비활성 |
| 3.4 원복본 | `e470s/leeg-3.4-maintenance` · `5cc10ab0` | 사용자 부팅 성공 보고. 기존 BOOT10 묶음에 있는 원복본과 같은 파일 |
| 01 이어잭 키 연결 | `e470s/local-3.10-r00-buttons` · 수정 `d9535645aae` · 회귀 `5ca450e65c4` | BOOT10 검사 HEAD에서 분기. 소스와 ARM 시험만 반영. 배포 이미지 없음 |
| 02 이어잭 분리 | `e470s/local-3.10-r00-buttons` · 수정 `9486c1ef4ad` · 회귀 `89103d0a915` | 01 후속. 두 ARM 오브젝트와 호스트 회귀만 검증 |
| 03 코덱 재시작 | `e470s/local-3.10-r00-buttons` · `666d4401a42`, `ca2619bc386`, `b71be2ad5ac`, `16933cee880` · 회귀 `6e5450bdfd2` | Taiko 종료·재등록, 잭 감지 IRQ 소유권, 입력 코어 검증. 배포 이미지 없음 |
| 04 코덱 알림 | `e470s/local-3.10-r00-buttons` · `6178e76812e`, `e12a8fe12fd` · 회귀 `b96db45dcfe` | 알림 해제와 잠금 수명. 배포 이미지 없음 |
| 05 코덱 오류 복구 | `e470s/local-3.10-r00-buttons` · `bd92730f6d4`, `84b26287378`, `16e51a27de2` · 회귀 `82f0bbba9fe` | 초기화 실패와 다음 SSR, 제거 검증. 배포 이미지 없음 |
| 06 오디오 채널 매핑 | `e470s/local-3.10-r00-buttons` · `7dbf60b7ee6`, `1032b602bf2` · 회귀 `38ed6db4d72` | SLIMbus 참조와 공유 버퍼 정리. 배포 이미지 없음 |
| 07 MCLK | `e470s/local-3.10-r00-buttons` · `06c9cc0fe61` · 회귀 `f82c8d5cbd2` | 보드와 MBHC의 클럭 획득 오류 전달, 사용 요청과 반납 균형. 배포 이미지 없음 |
| 08 보정표 | `e470s/3.10-magma-jactive` · `2a118cabcd4` · 회귀 `9cbc01d77d1` | 보드 기본 보정표 재사용. 배포 이미지 없음 |
| 09 ADSP | `0a4d22595d2` · `81eca5d0c23` · 시험 `6f05150d0ab` | 공급자 오류 전달, 카드 해제·재등록 |
| 10 오디오 GPIO | `46b6e9913b4` · `9d86536644d` · 시험 `1be4ac8548d` | MCLK 및 AUXPCM 소유권, 요청 실패 후 재시도 |
| 11 SSR·PIL | `e66cbea864b` · `5be6863e7c9` · `36f77d7e9f7` · 시험 `705e973aa3b` | 등록 오류 전달, 참조·번호·IRQ와 모뎀 작업 큐 정리 |
| 12 QMI·sysmon | `93457f2a4a3` · `f549836d5f4` · 시험 `f62377249c7` | 등록 실패 정리, 즉시 재시도, SLIMbus·서비스 주소별 이벤트 |
| 13 sysmon 종료 | `aedc766bfdd` · 시험 `6fa83874bc1` | 등록 철회, 작업 동기 취소, 클라이언트 해제와 재등록 |
| 14 QMI 연결 | `0fe7cd4aa05` · 시험 `59023dea3d1` | 실패 시 임시 주소 반납과 정상 재연결 |
| 15 SLIMbus 수신 종료 | `54de59fb697` · 시험 `946179d1d0d` | 수신 예약 중단, 대기·실행 작업 완료, 핸들 해제 및 재등록 |
| 16 ADSP 재시작 | `87b8920f949` · 시험 `f33b04fcc79` | NGD 종료와 재등록 순서, 실패 후 PM 참조 및 늦은 응답 |
| 17 SLIMbus 알림 등록 | `536f512bd7d` · 시험 `f33e2bddbf2` | 최초 구독 실패 후 복구, 장치 준비 및 구독 해제 |
| 18 NGD 수신 종료 | `793f799fc27` · `73c26622226` · `7494a2c27ec` · `56c66db92bd` · 시험 `456f35e9682` | 대기 종료, 생성 실패 정리, 수신 성공 조건과 메모리 할당 |
| 19 SPS 복귀와 통합본 | `2b6cb05c7e7` · `7414e828e0b` · 시험 `e57d1209e23` | 연결 및 포트 정리, 레지스터 수신, INT19 패키지 검증 |
| 20 NGD 연결 해제 | `1a2eb1f0803` · 시험 `e0f0970c311` | 복합 오류 때 버퍼와 핸들 보존, 레지스터 송수신 및 해제 재시도 |

## 기능별 진척

‘확인’은 해당 항목의 소스·이미지 또는 기록 확인을 뜻한다. ‘수정·회귀 통과’는 표에 적은 소프트웨어 시험 범위에 한정한다. ‘미검토’는 해당 조합을 판정할 근거가 없다는 뜻이다. 앞선 회차의 검증은 해당 SHA 기록을 인용했다.

| 기능 | 상태 | 확인한 범위와 근거 SHA | 남은 항목 |
|---|---|---|---|
| zImage 진입, 초기 MMU, 보존 로그 | 수정·회귀 통과 | `a449831ceec`, `4d558ae2613`, `00c9b49fa38`, `b973db6fce5` · 네 DT 선택과 ARM 진입, 로그 경계 | BOOT10 현장 표식은 실기기 필요 |
| PMIC 핀, USB 전원 참조, 오디오 MCLK | 수정·회귀 통과 | `453878a61d3`, `4ad8975991d`, `5bc15fee3f9`, `c7c25bf442e`, `ec8fe4553b6` · MPP1/5, MVS1, GPIO15와 공급자 | USB 호스트·오디오 전기 동작은 실기기 필요 |
| Taiko MCLK 요청·반납 | 수정·회귀 통과 · 일부 보류 | `06c9cc0fe61`, `f82c8d5cbd2` · 조회·켜기 실패, 재시도와 정상 종료 | 실제 RPM과 오디오, 사용 중 제거 및 임피던스 실패의 동적 검증 |
| SSR·PIL | 수정 · ARM 회귀 통과 | `e66cbea864b`, `5be6863e7c9`, `36f77d7e9f7` · 두 probe, 네 장치 등록 실패·재시도 | QMI 등록 실패는 12차에서 검사. 실제 IRQ와 동시성 미확인 |
| QMI·sysmon | 수정 · ARM 회귀 통과 | `93457f2a4a3`, `f549836d5f4` · 등록 실패 시 목록·잠금과 제어 포트, 재시도 | 해제 시 예약 작업은 13차에서 검사. 실제 통신 미확인 |
| sysmon 종료 | 수정 · ARM 회귀 통과 | `aedc766bfdd` · 연결·수신·종료의 대기 및 실행 중 취소, 동기 요청과 해제 | 실제 작업 스케줄링과 IPC 전송 미확인 |
| QMI 연결 | 수정 · ARM 회귀 통과 | `0fe7cd4aa05` · 조회 실패와 리셋 시 임시 주소만 해제 | 실제 IPC 통신 미확인. SLIMbus 수신 종료는 15차에서 검사 |
| SLIMbus 수신 종료 | 수정 · ARM 회귀 통과 | `54de59fb697` · 인스턴스 선택 실패와 ADSP 종료, 재연결 | 상위 작업은 16차에서 검사. 실기기 통신 미확인 |
| NGD 해제 재시도 | 수정 · ARM 회귀 통과 | `e0f0970c311` · 96건. 19차 배포 후 로컬 변경 | 실제 BAM·IRQ 타이밍과 최종 제거 미확인 |
| NGD 재시작·SPS | 수정 · ARM 회귀 통과 | `e57d1209e23` · 84건과 INT19 ARM 인계 | 실제 BAM·ADSP 및 수신 미확인 |
| NGD 수신 종료 | 수정 · ARM 회귀 통과 | `456f35e9682` · 종료 대기, 오류 후 재등록, 수신 건수와 PM 참조 | 실제 BAM 동작·장치 제거 미확인 |
| SLIMbus 알림 등록 | 수정 · ARM 회귀 통과 | `536f512bd7d` · 구독 자동 복구, 준비 이벤트 분리와 종료 | 수신 스레드 종료는 18차에서 검사. 실기기 미확인 |
| ADSP 재시작 | 수정 · ARM 회귀 통과 | `87b8920f949` · 기존 클라이언트 종료, 재시작, 중복 알림 및 재시도 | 최초 구독은 17차에서 검사. 실기기 미확인 |
| ADSP 알림 | 수정 · ARM 회귀 통과 | `0a4d22595d2`, `81eca5d0c23`, `6f05150d0ab` · 생성 오류, 해제와 재등록 | 실제 ADSP 재시작, 병행 콜백 대기 미확인 |
| 오디오 GPIO | 수정 · ARM 회귀 통과 | `46b6e9913b4`, `9d86536644d`, `1be4ac8548d` · GPIO15, 주·보조 AUXPCM 양쪽의 실패 복귀 | 실제 음성 경로·핀 전기 상태·동시 실행은 미확인 |
| 이어잭 보정표 수명 | 수정 · ARM 회귀 통과 | `2a118cabcd4`, `9cbc01d77d1` · 중복 할당 제거, 값 보존 | 물리 버튼·ADC 실측 미확인 |
| S1 AO 전원 인계 | 확인 · 실기기 필요 | `40aa367b964`, `10f2da9b044` · BOOT9 한 구간에서 ACK 및 S1 disable 반환 뒤 `P7_S1_VOTE_IN`까지 기록. `3411a23c853`, `b973db6fce5` · 후속 진단과 ARM 모의 | 후속 전압 요청 여부·반환, `-362`와 `+363` 미확인. 패닉·자동 리셋·물리 전압 강하를 확정할 수 없음 |
| RD1, init, 파일시스템 | 확인 · 실기기 필요 | `334bc2ddef7`, `faaf8056d31`, `3411a23c853` · 램디스크 출처, init 표식과 해시 | 실제 PID 1, 마운트, Android 부팅 완료 미확인. 과거 TWRP의 I/O 오류는 별개 |
| 화면 S6D6FA0, DSI/MDSS | 수정·회귀 통과 | `e717e04b1a5`, `80afd887a73`, `c2073269451` · 패널 인계와 VSYNC 경로 | 로고 이후 첫 프레임과 절전 복귀는 실기기 필요 |
| 터치, USB ACM, 외장 SD, NFC | 확인 | `2b6dda55911`, `2116455fbac`, `768fc8754ae`, `227db3c2170`, `efea6c44922` · 배선 또는 드라이버 경로 | 멀티터치, USB 열거, 카드 감지, NFC 태그는 실기기 필요 |
| 배터리와 충전 상태 | 확인 · 일부 미검토 | `91036a32f9c`, `81ede049a1a`, `a676f75c7ae` · MAX17048과 MAX77803 읽기 | 온도·충전 제어 통합 미확인. 입력 제한값으로 방전량을 계산하지 않음 |
| ICE4와 SDCC2 가상 감지 | 수정·회귀 통과 | `9370bbb06dd`, `5520b73515a`, `346607768da`, `a2f3292a5f0` · 공급자, 호스트, 감지 순서·실패 정리 | 물리 WLAN_EN과 SDIO 열거는 실기기 필요 |
| Wi-Fi 선택 기능 | 수정·회귀 통과 · 일부 보류 | `ab234f463a7`, `ee23786cd9c` · 보드 콜백과 START 실패 전달, 정상 반복·재시도 | STOP은 `-EOPNOTSUPP` 유지. 실제 펌웨어, 재기동과 무선 연결은 실기기 필요 |
| Bluetooth UART8 | 확인 · 후속 보류 | `2f15dc961be`, `9d12db0ab88` · ttyHS0와 UART8 경로 | 별도 PM 작업은 미커밋·검증 미완료 상태로 보존. 이번 회차 재실행 없음 |
| r03 유선 헤드셋 | 수정·회귀 통과 | `98377a8b49d`, `18f67aa3c31`, `5ca450e65c4` · 외부 sec_jack 경로, 1만 입력, 21개 초기화 실패 단계, ADC 경계·절전 복귀 | sec_jack은 연결 전에도 등록됨. 음성·마이크와 실제 버튼은 실기기 필요 |
| r00 유선 헤드셋 | BOOT10 결함 → 실험 가지 수정·회귀 통과 | `66206761281`, `3411a23c853`에서 FSA8038과 키 누락 확인. `d9535645aae`, `5ca450e65c4`에서 키 연결과 중복 설정 검증. `9486c1ef4ad`, `89103d0a915`에서 분리·재연결 회귀 통과 | 실제 보정표 선택과 62mV 경계는 실기기 필요 |
| 코덱 재시작과 제거 | 실험 가지 수정·회귀 통과 | `6e5450bdfd2` · r00 작업과 키 상태, r03 내부 감지 미시작, r00 IRQ 등록 실패, 네 DT | 알림과 종료가 겹치는 순서는 04에서 검증 |
| 코덱 알림과 잠금 | 실험 가지 수정·회귀 통과 | `b96db45dcfe` · 종료·오류 정리·등록 해제·상태 전환 52건 | 재시작 실패와 후속 제거는 05에서 확인 |
| 코덱 등록·복구 실패 | 실험 가지 수정·회귀 통과 | `82f0bbba9fe` · 네 DT 144건 | 채널 할당 오류는 06에서 ARM 검증 |
| SLIMbus 채널 매핑 | 실험 가지 수정·회귀 통과 | `38ed6db4d72` · 네 DT 168건 | 물리 버스·오디오 출력 및 동시 제거 미검증 |
| 카메라 HAL | 부분 확인 | 35차 ARM 초기화 요청·반환과 슬롯별 전원 인덱스 대조 | 실제 MagMa HAL 요청, 물리 센서와 전후면 동작 미확인 |
| SSP 센서허브, 모뎀·통화 | 미검토 | `703a65b9a0a`의 PIL·SMD 부분 검증 및 `b973db6fce5` 기준 잔여 범위 | 각 HAL과 끝까지 연결되는지는 미확인 |

## 01 · r00의 볼륨 키 연결과 보정표

3.4의 WCD9320은 슬롯 0·1·2에 미디어·볼륨 상·하를 지정한다. BOOT10은 미디어만 지정해 1·2가 Linux 257·258로 남았다. [MagMa-NX VX PCE 배포본](https://drive.google.com/file/d/1RVbfVSueIMUH7tGZi8JG84uLyrLseabn/view)의 E470 설치 경로와 `system/usr/keylayout/Generic.kl`을 대조했다. 이 파일은 257·258을 일반 버튼으로, 226·115·114를 통화·볼륨 상·하로 해석한다.

설치 스크립트 124행은 WCD9320 보정 파일을 `/data/misc/audio/mbhc.bin`에 연결한다. 1857행은 E470 전용 파일을 설치한다. 배포본의 `libacdbloader.so`에서 `send_mbhc_data`가 요청하는 모듈 0x112e5의 0x112e6~0x112ea 다섯 블록을 E470용 `Global_cal.acdb`에서 순서대로 재구성했다. 3.4의 ARM 검증 함수는 154바이트를 받아들이고 마지막 한 바이트가 빠지면 거부했다. 이 파일이 실제 단말에서 생성·선택됐는지는 확인되지 않았다.

| 합성 입력 | 3.4 보정 실패 시 기본표 | 3.4에 MagMa 보정표를 제공한 모의 경로 | BOOT10 | 수정한 ARM 경로 |
|---|---|---|---|---|
| 0mV | 통화 | 통화 | 통화 | 통화 |
| 40mV | 통화 | 볼륨 상 | BUTTON_2 | 볼륨 상 |
| 62mV | 통화 | 볼륨 상 | BUTTON_3 | 볼륨 하 |
| 100mV | 통화 | 볼륨 하 | BUTTON_3 | 볼륨 하 |
| 200mV | 볼륨 상 | BUTTON_6 | BUTTON_6 | BUTTON_6 |
| 400mV | 볼륨 하 | 미분류 | BUTTON_8 | BUTTON_8 |

- **수정 범위** · E470S에 FSA8038이 있고 외부 잭 참조가 없는 경우에만 1·2번 키를 설정한다. 공통 WCD9xxx 코드에서는 이미 등록된 같은 키만 재설정하지 않는다. 변경된 키와 최초 등록은 원래 경로를 따른다. 재설정 모의 때 키만 추가한 대조군의 경고 2회가 수정 후 0회였다. 기존 BOOT10은 볼륨 키 자체를 설정하지 않아 경고도 없었다.
- **측정 보류** · MagMa와 BOOT10은 첫 세 구간에서 62mV 판정이 다르다. 3.4 보정 실패 시의 3버튼 기본표는 21~104mV 모두를 통화 키로 본다. BOOT10은 외부 보정 파일을 읽지 않는다. 3.4 기본표 전체 복사는 코덱의 감지·해제 기준까지 바꾼다. 전압 구간, 바이어스와 보정 활성화 설정은 유지했다.
- **검증 한계** · 두 기존 vmlinux와 boot.img의 zImage 일치를 확인했다. 변경한 두 오브젝트를 BOOT10 ARM GCC 4.8 설정으로 다시 빌드하고 기존 심볼에 연결한 시험용 ELF에서 검사했다. 각 칩에서 정수 입력 −51~731mV 783개를 비교했다. 기존 158바이트 보정 데이터와 일치했다. r03은 외부 감지로 분기했고, 타 보드·FSA 누락·잘못된 외부 참조에도 볼륨 키를 강제로 적용하지 않았다. OF 조회, 메모리 할당, 입력 등록과 이벤트 수집은 모의 처리했다. 전체 커널 재빌드나 기기 부팅, 음향, 실제 IRQ, Android 서비스 동작은 검증하지 않았다.

## 재현과 추적

`tools/testing/e470s`에서 다음과 같이 재현한다. 기존 두 빌드, 배포본에서 꺼낸 원본 파일, 쓰기 가능한 임시 경로 TMPDIR, ARM GCC 4.8, Unicorn 2.1.4가 필요하다. ELF 주소는 해시가 일치하는 빌드에 한정한다. 출력 ELF는 호스트 회귀 전용이다.

이전 버전 대조용 ELF는 해당 커밋의 `build_r00_mbhc.py`로 만든다. 01 `33ec44de770`과 02 `994e473f28a`는 기본 옵션으로, 03 `c8fa410c16b`는 `--taiko`로 만들고 각각 BEFORE, BEFORE02, BEFORE03에 지정한다. 수정 후만 확인할 때는 `--before`와 그 인자를 생략한다. 04 `c1934d062b3`은 `--taiko`로 만들어 BEFORE04에 지정한다. 05 `9a2fb450f77`은 `--taiko`로 만들어 BEFORE05에 지정한다. 06 `38bfca3cc93`은 `--taiko`로 만들어 BEFORE06에 지정한다. 07 `1f2c62a3d56`은 `--taiko`로 만들어 BEFORE07에 지정한다. 06부터 SLIMbus 시험을 실행하려면 `drivers/mfd/wcd9xxx-slimslave.c`도 체크아웃에 포함한다. 04부터 `--taiko`는 코덱과 자원 관리자를 모두 연결한다. 소스 경로 문자열이 ELF 해시에 영향을 줄 수 있다.

```sh
python3 -B build_r00_mbhc.py "$BUILD10" "$TMPDIR/r00.elf" --taiko
python3 -B check_r00_mbhc.py "$BUILD34" "$IMG34" "$BUILD10" "$IMG10" \
    "$GENERIC_KL" "$E470_GLOBAL_ACDB" "$TMPDIR/r00.elf"
python3 -B check_r00_unplug.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE"
python3 -B check_r00_restart.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE02"
python3 -B check_r00_correction.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE02"
python3 -B check_mbhc_notify.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE03"
python3 -B check_taiko_reset.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE04"
python3 -B check_taiko_channels.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE05"
python3 -B check_taiko_mclk.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE06"
python3 -B check_taiko_calibration.py "$BUILD10" "$IMG10" "$TMPDIR/r00.elf" --before "$BEFORE07"
E470S_ARM_HEADSET=1 python3 -B check_r03_headset.py
```

| 확인한 파일 | SHA-256 |
|---|---|
| BOOT10 boot.img | `e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18` |
| RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| 동봉 3.4 원복본 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| MagMa Generic.kl | `25d48a940da1f5c62fe5c9276427860b94619a642fdcd38adbb3c245abd177b4` |
| E470 Global_cal.acdb | `e7c862623330d78df129aa76fc079379d9dc1e7db2a3808110e0f075aa1ae15d` |
| MagMa libacdbloader.so | `143db58da85bb80dba92b7dd1e93a2f7116861da381596c897b6c3d1cea3070b` |
| 01 ARM 회귀 ELF | `2d9b1fbc8806c8bd56f67afe9c5949be72cdba2cfa85dcba4e5209176768f3e4` |
| 02 ARM 회귀 ELF | `76673b33cb02e4d624285715af26f71e96a0365a7b84d2ffd4a4c7196e930b82` |
| 03 ARM 회귀 ELF | `e4317a3af30a812769d9dd4215df6f501fa34c78018c605da25bb78bfa1d95ff` |
| 04 ARM 회귀 ELF | `b1aeefe5d9ae5cd68d4e7b2100c18c2c0e9b33ef2f1304f65ca0c70a637fd7fc` |
| 05 ARM 회귀 ELF | `da3d246acc8e3e33cf01cf8e6245d23be8bd6b4ee6cc6fac85e1f99888896fc7` |
| 06 ARM 회귀 ELF | `bd36fb0db6c019ff415af62074517a947e0f29eab4a40d585313da79f546bd6e` |
| 07 ARM 회귀 ELF | `6f77f6b567dafeef36c11c2213ddf8e466dff2d59aaf17b79c9e4984693e2e78` |
| 08 ARM 회귀 ELF | `a92601f54626793dbcdc274ab1144023875565c6d59f967a1c2de8120b2a3034` |
| BOOT10 ZIP | `889282c479947ba8f84b98bc4c662ebb0e59661cd2c0b71f7b9975738c070044` |

**다음 한 가지** — C8과 일치하는 첫 부팅 기록에서 PID 1의 대기 반환 `S8_WAIT_OUT` 이후 초기 메모리 준비 진입 `S6_MM_IN`이 이어지는지 확인한다.

### INT60 · S1 AO 인계 중 전송 실패와 미전송 값 정리

- 기준 `97d2918f9c0`, 빌드 `e2610c981f5f850d841be42d0756f0906e0e6908`, 식별자 `I60_97D2918F`, S44V9. INT59의 첫 일반 부팅 1–2,124행은 `P9_LOCKED rc=148`까지 남았다. 148은 요청 번호다. 대기 항목을 찾아 뮤텍스를 획득한 뒤의 기록이므로 아래 세 전송 실패로 이 끝점을 설명할 수 없다. ACK 도착과 대기 반환은 미확인이다. INT58의 CPU2 SGIR 기록은 다른 부팅에 속한다.
- 4개 DT에서 SMD edge 15, SPI 168, irq-no-suspend를 확인했다. 링크된 초기화 순서는 RPM 드라이버 → SMD → 레귤레이터(arch) → proxy 해제(late sync)다. 채널을 여는 probe는 smd_open 완료 후 자식 장치를 게시한다. 초기화 함수 순서만으로 실물 채널의 ACK 전달까지 보장할 수 없다.
- [삼성 3.4](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/5cc10ab0f1b1af614dbfa24fba23ec592f95ad78/arch/arm/mach-msm/rpm-smd.c#L1112), [LG G2 CAF](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/soc/qcom/rpm-smd.c#L1159), Hammerhead 참조 `2063d180f1aa`의 `arch/arm/mach-msm/rpm-smd.c` 1127행에도 대기 등록 결과 미검사와 unsigned 길이 비교가 있다. 동일 실기기 증상의 해결 사례를 확인하지 못했다. CPU 복귀 쪽은 3.10과 [LG의 sleep.S](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/kernel/sleep.S#L114) 모두 MMU 복구 후 cpu_init을 호출한다. 삼성 3.4의 C 호출을 추가하거나 S:7, IRQ, 보호 정책을 바꾸지 않았다.

```sh
python3 -B tools/testing/e470s/check_int60_s1.py "$INT59" "$INT60" "$READER60"
```

| ARM 공급자 경계에 넣은 일반 오류 | INT59 | INT60 |
|---|---|---|
| 대기 항목 할당 실패 | 전송 1회, 성공 반환 | 전송 0회, -12 |
| SMD 쓰기 -EFAULT | 성공 반환, 원래 대기 항목 1개 잔존 | -12, 잔존 0 |
| SMD 쓰기 0바이트 | -12, 다음 전압 요청에 취소한 swen=0도 실림 | -12, 전압 키만 전송 |

- E470S의 동기식 S1 AO proxy 활성 요청에만 전송 실패 처리와 미전송 키 무효화를 적용했다. 전송 API는 실패 ID 0을 내고 기존 대기 API가 이를 -ENOMEM으로 변환한다. -12만으로 하위 원인을 판정하지 않는다. 오류에서 상태와 카운트가 되돌아왔고, 명시적으로 다시 호출하면 동일 값도 재전송됐다. 자동 재시도는 추가하지 않았다.
- 실제 ARM `regulator_proxy_consumer_remove_all`을 통해 정상 및 0바이트 양쪽과 수정본의 할당 실패·음수 전송을 확인했다. 상위 함수는 disable 실패를 기록하고 전압 투표 정리를 계속하며 전체 반환은 0이다. 이 반환을 개별 작업 성공으로 세지 않았다. 독립 disable·unvote 시험에서 공유 소비자, 엇갈린 ID 후 정상 응답, 완료 0→1→0, 실패 후 재시도를 확인했다. 소비자 초기 그래프와 투표, 할당, 잠금 일부, SMD 쓰기 결과·수신 패킷·IRQ 시점, regulator_put 및 해제 효과는 모의했다. 전압 표본은 실측값이 아니다.
- 반환 이미지 재추출 후 빌드 Image와 일치했다. ARM 진입, 모듈 17개와 심벌 버전, r00/r03 × 0x7e015201/0xb8015201, 램디스크·QCDT·설정·헤더를 검증했다. INT60에서 CPU PM 거절과 재시도, 절전 16전이, CPU2 S:7 경합 7조건, 응답 시점별 대기 회귀와 각 DT의 exec 16·완료 8개 공유 코드 대조가 통과했다. 고정 INT49/50 기본 검사는 INT50의 알려진 거절 결함을 기대대로 재현했다. INT60 R2는 합성 111건 중 48건을 판독하고 63건은 미확인으로 분류했으며 INT59 원본은 거부했다.
- Library에서 다시 받은 INT60 램디스크를 `vboard_magma.run`에 넣어 MagMa R5와 E470 오버레이, 별도 VExpress-A15 관측 커널에서 2회 검사했다. 동일 합성 SD에서 정상 5개 마운트와 efs 별칭 제거 시 마지막만 -2, mountinfo 20개 관측 및 Binder 양성·음성 대조를 확인했다. 가상 장치 별칭을 제공한 사용자 공간 회귀다. 해당 VM은 INT60의 MSM8974 커널을 실행하지 않는다.
- INT60 IMG 10,108,944바이트 SHA-256 `d3779a87e32ba078d87b5200c411abc9689143018d3176d9b5bcb2197d1041a3`. 전용 판독기 12,891바이트 SHA-256 `64714643bafdc111a49b4b09fd21078daee86acf6b84ab964354ceffb291714d`. 두 파일과 3.4 5cc10ab0 원복본은 재다운로드 후 각각 원본과 바이트가 일치했다.
- 다음 확인은 첫 일반 부팅의 같은 ID에서 `P9_LOCKED → P9_MATCH → P9_WOKE`와 `P8_A_ACK_RET`, `P7_S1_DIS_RET`까지의 연결이다. 초기에 응답이 오면 MATCH가 LOCKED보다 앞설 수도 있다. CPU2 IRQ 수신과 PID 1 복귀는 별도 관측이 필요하다. 실기기 부팅과 정체 해소는 미검증이다.

### INT60 후속 · 같은 요청의 완료 통지, 기록 순서와 해제 결과

`python3 -B tools/testing/e470s/check_int60_order.py "$INT60" "$READER60"`

- 해시 고정 INT60과 전용 R2에서 기록 순서 3개와 정상 응답·지원하지 않는 자원에 대한 거절 응답을 교차해 6건을 확인했다. 같은 148번 요청에서 `P9_MATCH`는 ① `P9_WOKE` 전, ② `P9_WOKE` 뒤이자 `P8_A_ACK_RET` 전, ③ `P7_S1_DIS_RET` 뒤에도 남았다. 기록 순서만으로 응답 누락이나 실패를 판정할 수 없다.
- `msm_rpm_process_ack`가 오류 값을 저장하고 complete를 호출한 뒤 목록 잠금을 해제해야 MATCH를 쓴다. 지연 대조는 이때 CPU2의 수신 잠금이 유지되고 목록 잠금은 풀린 상태임을 ARM 티켓 값으로 확인했다. CPU0은 같은 완료 객체의 0→1→0을 거쳐 대기 항목을 반환했다.
- 각 순서에서 성공과 거절의 P9 기록은 동일했다. 148번 `P8_A_ACK_IN`과 해제 구간을 기준으로 `P8_A_ACK_RET`, `P8_AGG_RET`, `P8_PROVIDER_RET`, `P8_CORE_RET`, `P7_S1_DIS_RET`가 성공이면 모두 0, 거절이면 모두 -22였다. 해제 후 사용 수는 각각 0과 1이었다. 뒤따른 149번 전압 요청과 전체 proxy 정리 반환은 둘 다 0이어서 앞선 해제의 성공 근거로 쓸 수 없다.
- 배포 ARM의 proxy 정리, 태스크릿·응답 해석, 완료 소비와 실제 기록기를 실행했다. IRQ 전달, SMD 응답, 시작 상태와 CPU 교대는 모의했다. 대기 함수 첫 명령에서 CPU0을 보류했으므로 실제 수면 뒤 스케줄러가 깨우는 시간은 측정하지 않았다. R2는 합성 세션의 첫 부팅과 빌드를 확인했고 요청별 성공 여부는 시험이 원문에서 대조했다. INT49·50 기본 검사는 기존 INT50 거절 오류를 포함해 기대와 일치했다.
- 이번 회차에 새 실기기 로그는 없었다. 다음 첫 일반 부팅은 같은 해제 구간의 ACK 반환값과 `P7_S1_DIS_RET`를 함께 본다. 한쪽이 안 보이면 미관측으로 남긴다. 커널과 배포본은 유지했다.

### INT60 후속 · 전송 취소 뒤 대기 항목 재사용과 앞선 유효 응답

`python3 -B tools/testing/e470s/check_int60_retry.py "$INT60" "$READER60"`

- 전송 경계는 `drivers/soc/qcom/smd.c`의 `smd_packet_write()` 1607행부터 확인했다. 헤더 쓰기가 실패하면 본문 전달 전에 -EFAULT로 반환한다. 이 실패에 대한 ACK는 만들지 않았다. 배포 ARM의 `msm_rpm_send_data`가 대기 항목을 해제했고, 같은 메모리에 다음 번호를 등록한 뒤에도 실제 `msm_rpm_get_entry_from_msg_id`에서 취소된 번호 조회는 NULL이었다.
- 전송과 대기 API가 분리돼 있어 별도 핸들로 먼저 보낸 148번의 처리를 늦출 수 있다. 149번 S1 쓰기를 실패시킨 뒤 150번을 등록했다. 앞선 요청이 없는 대조는 148번 취소 후 149번 등록이다. 동일 disable 명시 재호출과 proxy가 뒤이어 쓰는 전압 요청을 각각 네 경우로 대조했다. 자동 재시도를 추가하지 않았다.
- 148번만 처리하면 이전 객체의 완료 값만 1이 됐다. 150번의 ack_recd와 완료 값은 0, 오류 필드는 INIT_ERROR로 유지됐다. 대기 노드가 연결돼 schedule_timeout 입구에 도달한 지점에서 관찰을 끝냈다. 만료나 정지를 뜻하지 않는다. 150번도 처리한 별도 대조는 자기 완료 값 0→1→0 한 번과 반환 0, 각 대기 항목 해제와 빈 목록까지 확인했다.
- IRQ 카운터는 공급한 인터럽트마다 1씩 증가했다. 앞선 148번 응답만으로도 현재 감시 번호 150의 P9_DATA·TASK가 남고 채널 표본 두 칸을 소비했다. 150의 RX 표본은 유지됐고 RX·MATCH·WOKE는 150번이 도착해야 남았다. 148번을 재등록 직전 또는 직후 처리한 두 성공 대조에서 최종 P8 ACK·P9 기록은 동일했다. 따라서 DATA·TASK나 총 IRQ 수로 개별 응답을 세지 않는다.
- 고정 INT60의 ARM 코드와 R2 첫 세션 판독 8건을 확인했다. 할당 주소 재사용, SMD 쓰기 결과·패킷, CPU 교대와 IRQ 전달 시점, 초기 소비자와 일부 잠금은 모의했다. 실제 RPM의 지연 여부와 새 실기기 부팅은 미확인이다. INT49·50 기본 가상보드는 알려진 INT50 거절 오류까지 기대와 일치했다. 커널·배포본은 유지했다.
- 다음 확인은 첫 일반 부팅의 같은 요청 번호에서 RX·MATCH·WOKE와 해당 ACK 반환을 대조하는 것이다. 뒤따른 전압 요청의 성공을 앞선 해제의 성공으로 합치지 않는다.

### INT60 후속 · S1 전압 요청 해제부터 다음 초기화 함수 진입까지

`python3 -B tools/testing/e470s/check_int60_next.py "$INT60" "$READER60"`

- 배포본 `e2610c981f5f`의 해시와 설정·램디스크·DT 네 조합을 확인했다. `kernel_init_freeable+0x194`에 7단계 반복문의 첫 검사 위치와 S1 AO 한 항목만 남은 목록을 준비했다. 이후 같은 CPU0 스택에서 ARM의 `do_builtin_initcall`과 `do_one_initcall`이 원래 테이블의 연속 두 칸을 직접 호출했다. 0x362는 `regulator_proxy_consumer_remove_all`, 0x363은 `clock_late_init`이다.
- 새 대조 4건 모두 시작 시 사용 수와 열린 핸들 수를 각각 1로 맞췄다. 148번 disable이 성공하면 사용 수가 0, 지원하지 않는 자원으로 거절되면 1이었다. 두 경우 모두 같은 핸들에 `regulator_set_voltage(reg, 0, INT_MAX)`가 호출됐다. 모의 공급자의 전압 요청과 실제 레일 전압은 구분한다.
- 149번 응답을 준 두 경우에는 완료 값이 요청별로 0→1→0을 한 번씩 거쳤다. ARM `regulator_put`·`_regulator_put`이 핸들을 목록에서 제거하고 열린 수를 0으로 내렸다. proxy 목록도 비었고 `P7_DONE → -362=0 → +363 → C20_ENTER`까지 이어졌다. 148번이 -22인 경우 사용 수는 여전히 1이었다. 따라서 정리 반환값이나 다음 함수 진입만으로 disable 성공을 판정할 수 없다.
- 149번 응답을 보류한 두 경우에는 `proxy_consumers_removed`가 이미 참이지만 proxy와 열린 핸들이 남았다. 149번 대기 노드가 연결된 `schedule_timeout` 입구에서 관찰을 끝냈다. `P7_S1_VOTE_RET`·put·다음 호출은 없었다. 시간 만료나 물리 RPM 무응답을 확인한 것은 아니다.
- 첫 세션과 빌드는 해시 고정 R2 CLI로, 호출 대상과 반환은 ARM 실행과 기록 원문으로 확인했다. 이전 초기화, 소비자·스택 초기값, SMD 패킷과 IRQ 전달 시점, CPU 교대, 일부 잠금·할당·해제 및 sysfs 처리는 모의했다. 성공 경로는 `C20_ENTER` 기록 직후 첫 printk 전에 멈췄다. 클럭 정리 완료와 실기기 부팅은 미확인이다. INT49·50 기본 검사도 기존 INT50의 알려진 거절 오류까지 기대와 일치했다. 제품 코드는 유지했다.
- 다음 확인은 같은 초기화 호출에서 `C20_ENTER` 뒤 `e470s_mmss_late()`의 실제 반환과 `C20_LOCK_IN` 도달 여부다.

### INT60 후속 · MMSS 소유자 반환과 클럭 인계 목록의 전압 요청 해제

`python3 -B tools/testing/e470s/check_int60_clock.py "$INT60" "$READER60"`

- `805e8b1e69a`의 정상 S1 경로를 재사용했다. 고정 INT60 `e2610c981f5f`의 같은 CPU0 스택에서 0x362 정리부터 0x363의 실제 반환과 `-363=0` 기록까지 실행했다. 다음 호출 전 반복문에서 멈췄다.
- `arch/arm/mach-msm/clock-rpm-8974.c`의 보드·준비 플래그와 기존 소유자 상태 0을 초기 조건으로 두었다. 40 MHz 요청 획득은 이 시험에 포함하지 않았다. `M2_OWNER_RET`은 소유자 잠금을 잡은 상태였다. 잠금 해제 후 `e470s_mmss_late()`에서 호출자로 복귀한 r0이 0임을 별도로 확인했다.
- 클럭 구간의 세 mutex는 배포 ARM 본문을 실행했다. `C20_LOCK_IN`에서 초기화 잠금의 count는 1이고 소유자가 없었다. `C20_LOCKED`에서는 count가 0이고 현재 태스크가 소유했다. `C20_UNLOCK` 시점에는 여전히 소유 중이었고 `C20_DONE`에서 해제됐다. 경합 없는 합성 태스크로 검사했고 S1 구간의 기존 모의 잠금, 수면 진단과 printk 대체는 유지했다.
- 같은 이름의 GCC 클래스와 구별하기 위해 `mdp_clk_src`가 참조하는 MMSS `vdd_dig`와 배포 코너 테이블을 사용했다. 콜백과 클럭 개별 인계 목록은 비워 두고 전압 인계 하나, NOMINAL 및 HIGH 각 1표와 현재 단계 3을 합성했다. ARM의 `unvote_vdd_level`·`update_vdd`가 HIGH 1표를 빼고 코너 5~7로 요청했다. 이때 `regulator_set_voltage`의 반환만 0과 -EIO로 바꿔 비교했다.
- 신규 두 조건에서 성공하면 단계 2와 NOMINAL 1표만 남았다. -EIO이면 단계 3 유지와 HIGH 1표 복원을 확인했다. 둘 다 `C20_R_VDD_DIG`에서 노드는 연결돼 있었고 이후 목록에서 빠지고 kfree 호출을 거쳐 빈 목록과 `C20_DONE=0`으로 끝났다. 메모리 반환은 호출만 관측했다. 두 기록은 `C20_R_VDD_DIG`의 0과 -5를 제외하면 동일했다. `drivers/clk/qcom/clock.c`의 개별 해제 결과 rc와 초기화 반환 ret은 별개다.
- 고정 R2로 합성 TAR·SHA 첫 세션을 확인하고 세부 표식은 ARM 기록 원문에서 대조했다. S1 회귀 4건과 INT49·50 기본 가상보드도 기존 INT50 거절 오류까지 예상과 일치했다. 신규 실기기 자료는 없었다. 실기기 투표 상태, 물리 전압·클럭과 부팅은 미확인이다. 제품 동작과 배포본은 유지했다.
- 다음 확인은 `vdd_class_init()`에서 최초 HIGH 요청이 실패했을 때 인계 항목이 등록되는지, 이후 정상 소비자의 HIGH 요청과 어떻게 구별되는지다.

### INT60 후속 · 초기 HIGH 투표 실패 후 활성 MDP 투표 보존

- 배포 INT60 `e2610c981f5f`와 통합 기준 `7eeddc0bb515`의 제품 소스는 같았다. 배포 ARM의 `msm_clock_register()`는 `vote_vdd_level()`이 오류로 투표 수를 복구한 후에도 해당 클래스의 인계 노드를 추가했다. `clock_late_init()`은 그 노드를 근거로 HIGH 한 표를 무조건 해제했다. 두 경로 모두 외부 반환은 0이었다.
- `clock-mmss-8974.c`의 `msm_mmsscc_8974_probe()`는 `of_msm_clock_register()`를 통해 MMSS 표를 넘긴다. 시험은 이 표 전체 190행을 사용해 `msm_clock_register()`부터 실행했다. 22행이 `mdp_clk_src`와 같은 MMSS 클래스 주소를 가리켰다. GCC의 `usb_hs_system_clk_src`도 클래스 이름이 `vdd_dig`지만 클래스와 투표 배열 주소가 별개였고 GCC 상태는 유지됐다.
- 임시 요청에서만 공급자 `regulator_set_voltage()` 결과로 0 또는 -EIO를 제공했다. 별도 활성 사용자는 등록 후 인계 정리 전에 같은 MMSS 객체에 `clk_prepare()`·`clk_enable()`로 HIGH를 요청했다. 클럭 표의 320 MHz 항목을 초기값으로 사용했다. 아래 수는 같은 클래스의 HIGH 표만 센 결과다.

| 초기 요청 | 활성 MDP | 정리 직전 | INT60 정리 후 | 수정 후 |
|---|---|---:|---|---|
| 성공 | 없음 | 1 | 0 | 0 |
| 성공 | 있음 | 2 | 1 | 1 |
| 실패 | 없음 | 0 | 0, 참조 수 경고 | 0, 경고 없음 |
| 실패 | 있음 | 1 | 0, 공급자 비활성화 호출 | 1, 비활성화 호출 없음 |

- 실패 후 활성 대조에서 원본은 클럭 count와 prepare_count가 모두 1인데도 마지막 표를 제거했다. 경고 없이 `C20_R_VDD_DIG=0`과 `C20_DONE=0`이 남았다. 수정본은 인계 노드에 최초 결과를 저장해 동일 클래스에 중복 요청하지 않고, 실패 노드는 투표 해제와 그에 해당하는 V/R 기록 없이 목록에서 제거한다. 성공한 임시 투표의 해제 절차는 유지한다.
- 수정 후 네 조건 모두 인계 항목을 한 번 정리했다. 활성 클럭은 직접 disable·unprepare할 때 마지막 한 표를 반환했고, 비활성 대조에서도 정리 뒤 새 소비자의 준비·활성화·종료가 정상 처리됐다. 정상 두 조건의 진단 표식과 반환값은 원본과 같았다.
- 같은 ARM 메모리에서 각 진입점을 순서대로 불렀다. 투표 집계, 잠금, 준비·활성 참조 수와 목록 정리는 링크된 ARM 명령으로 실행했다. 태스크와 호출 순서, 부모가 없는 구성 및 주파수 상태, 개별 장치 인계·등록, 공급자·할당·경고 출력은 모의했다. 신규 실기기 로그가 없어서 실제 초기 요청 실패와 물리 전압·부팅 지연의 인과는 미확인이다. 전압표, 동작 주파수, 보호 설정과 배포 이미지는 유지했다.

수정 커밋 `828756d531650c18e5a239517c25d27c37409f54`의 제품 소스로 검증했다. 새 단말 이미지는 만들지 않았다. GCC 4.8, 기존 jactivelteskt_defconfig, `KERNELRELEASE=3.10.84-e470s-dsi-boot6`로 vmlinux만 링크했다. 빌드 시각에 따라 해시가 달라질 수 있으므로 비교하려는 검증 커널의 SHA-256을 별도로 지정한다. 이 회차의 ELF는 `cae2fb38f14050205c12611a2228f0b31b9b53d83858c670b6caec4f08b5902f`, 아래 추출 파일은 `63bf24a93a8d3687728bd0ce2a81aefe26c677e5dfe2ae3d920095031e47958a`이다.

```sh
arm-eabi-objcopy -O binary -R .comment -S "$OUT/vmlinux" "$OUT/linked-arm.bin"
python3 -B tools/testing/e470s/check_int60_owner.py "$INT60" \
  --candidate "$OUT/linked-arm.bin" --sha256 "$EXPECTED_ARM_SHA256"
python3 -B tools/testing/e470s/check_clock_handoff.py "$OUT"
python3 -B tools/testing/e470s/check_clock_late.py "$OUT"
```

- 원본의 `KNOWN FAILURE` 2건은 결함 재현이다. 수정 후 4건 통과와 별도로 클럭 인계 64건·정리 11건, 기존 S1 4건과 MMSS 공급자 정상·오류 2건을 수정 ARM에서 재확인했다. INT49·50 기본 가상보드도 알려진 INT50 거절 오류까지 예상과 일치했다.
- 다음 확인은 개별 장치 인계 대체를 걷어내고 `__handoff_clk()`가 이미 켜져 있는 클럭에서 자체 전압 요청 실패를 만났을 때 인계 정리가 다른 소유자의 투표를 보존하는지 검증하는 것이다.

### INT60 후속 · 이미 켜진 MDP 클럭의 개별 전압 투표 거절

- 개별 클럭 수정은 `b5555441fda3e59bdb6fe987ea16fb6049ca1e36`이다. 배포 INT60과 공용 클래스 정리만 수정한 `902f7f604e1e` 양쪽에서 같은 문제가 재현됐다. 새로운 INT60 실기기 자료는 없었다.
- ARM32에서 `msm_clock_register()`의 실제 MMSS 190개 항목을 사용했다. `mdp_clk_src.c`의 포인터와 그 객체가 가리키는 전압 클래스를 추적했다. 이름이 같은 GCC 클래스의 투표 배열과 현재 단계는 전후에 동일했다. C20 이름이나 순번으로 객체를 추정하지 않았다.
- MMSS 공용 HIGH가 성공하면 200 MHz MDP의 NOMINAL 투표는 공급자 호출 없이 성공한다. 개별 거절 조건에서는 공용 HIGH를 먼저 거절하고, 이후 같은 MDP의 `__handoff_clk()`에서 실제 `vote_rate_vdd()`가 공급자에 도달할 때만 `-EIO`를 돌려줬다. 투표 함수의 결과나 참조 수를 시험기가 바꾸지 않았다.
- 수정 전에는 실패해도 준비·활성 참조가 각각 1로 남았다. 같은 클럭을 드라이버가 준비·활성화하면 둘 다 2로 늘면서 필요한 전압 투표는 0이었다. 정리 후 드라이버가 마지막 참조를 놓으면 다른 사용자의 같은 단계 투표를 빼거나 참조 수 경고를 냈다. 드라이버가 없으면 인계 정리 시점에 같은 문제가 발생했다.

| 개별 요청과 소비자 | 직전 통합본 | 수정 후 |
|---|---|---|
| 성공, 드라이버 1개 | NOMINAL 1표 유지 | 추가 요청 없이 1표 유지, 마지막에 한 번 해제 |
| 거절, 드라이버 1개 | 요청 1회, 성공 0회, 해제 시도 1회 | 요청 2회, 성공 1회, 마지막 해제 1회 |
| 거절, 드라이버 없음 | 거절된 투표 해제 시도 1회 | 추가 요청·해제 0회, 인계 참조만 정리 |
| 거절, 첫 재요청도 거절 | 재요청 없이 준비 성공 반환 | 준비에서 -5 반환, 두 참조 1 유지, 재시도에서만 증가 |
| 거절 후 독립 NOMINAL 1표와 드라이버 1개 | 정리 후 1표, 드라이버 종료 후 0표 | 정리 후 2표, 드라이버 종료 후 1표, 독립 소비자 종료 후 0표 |

- 수정은 인계 시 실패한 투표만 표시하고 기존 준비 잠금 안에서 새 사용자에게 참조를 주기 전에 재시도한다. 성공한 주파수 변경은 새 투표를 유지하며 미확보한 이전 투표를 빼지 않는다. 변경 실패 시에는 기존 상태를 보존한다. 공급자 거절 경고는 유지했다. 강제 차단이나 전압·주파수 표, 보호 설정 변경은 없다.
- 각 입력에 같은 12개 조건을 적용했다. 공용 투표 실패를 포함해 배포 INT60에서 11개, 공용 수정본에서 9개 조건이 기존 오류를 드러냈다. 이는 조건 수이며 독립 결함 수가 아니다. 새 수정본은 12개 모두 통과했다. 두 사용자, 정리 이후 다시 준비, 같은 단계의 200→240 MHz 변경 성공·공급자 거절·장치 콜백 오류도 포함한다. 기존 공용 4개, RPM 인계 64개, 정리 11개, S1 4개 및 MMSS 공급자 2개 회귀도 통과했다. INT49·50 가상보드 기본 검사는 기존 INT50 CPU PM 거절 오류까지 예상과 일치했다.
- 링크된 ARM의 실제 등록·개별 인계·투표·준비·활성·정리 코드를 실행했다. 초기 활성 및 주파수 상태, 부모 없음, 다른 장치의 인계, 공급자와 장치 콜백, 독립 소비자 요청 시점, 할당과 경고 출력은 모의했다. 실물 전압, 해당 거절의 기기 발생 여부 및 부팅 정체와의 인과는 미확인이다. 배포본을 교체하지 않았다.

같은 설정으로 ARM vmlinux만 링크했다. 이번 ELF SHA-256은 `b2a1e3a59f20e4f78bbb31ea3f865301ca27bac8bf43ea66a7398b3f21dc5ff0`, 아래 비압축 ARM은 `df1a2a529810303b5b913da1eef7620850e44d640739ca05c1960b0405ba1f16`이다. 직전 비압축 대조군은 `63bf24a93a8d3687728bd0ce2a81aefe26c677e5dfe2ae3d920095031e47958a`로 고정했다. 이 대조군이 없으면 아래 두 번째 위치 인자를 생략해 배포본과 새 수정본만 비교할 수 있다.

```sh
arm-eabi-objcopy -O binary -R .comment -S "$OUT/vmlinux" "$OUT/linked-arm.bin"
python3 -B tools/testing/e470s/check_int60_live.py "$INT60" "$PREVIOUS_ARM" \
  --candidate "$OUT/linked-arm.bin" --sha256 "$EXPECTED_ARM_SHA256"
```

- 다음 확인은 활성 자식 `mdss_mdp_clk` 인계 중 부모 `mdp_clk_src`의 재요청이 거절되는 경우에 부모와 자식의 참조가 어떻게 정리되는지다.

### INT60 후속 · 두 MDP 자식 인계에서 부모 재요청 거절

- 검증 기준은 `67b142ef126e`의 제품 소스 `b5555441fda3`로 링크한 ARM32이다. 비압축 ARM SHA-256을 `df1a2a529810303b5b913da1eef7620850e44d640739ca05c1960b0405ba1f16`로 고정했다. 배포 INT60은 설정·부트 구성·DT 대조에 사용했다. 새 실기기 로그는 없었다.
- 배포 r00/r03 × 두 칩의 MDSS GDSC에서 `core_clk`와 `lut_clk`가 같은 MMSS 공급자를 가리킨다. 통합 ARM의 `of_clk_src_get()`에 이 두 번호를 넣은 결과가 `clk_get_sys("mdp.0", ...)` 이름 조회와 일치했다. 두 자식 A(`mdss_mdp_clk`), B(`mdss_mdp_lut_clk`)의 부모 포인터는 P(`mdp_clk_src`)였다. 이 표의 조회에는 별도 컨트롤러의 `msmclk_clk_get()`에서 쓰는 INIT_DONE 조건이 없다.
- `of_msm_clock_register()`에서 시작해 원래 190행과 두 ARM 호출 지점의 반환값을 확인했다. A의 별칭 5행이 모두 B보다 앞선다. 네 조건 모두 전체 등록은 0이었다. 표의 재호출은 B까지 처리한 뒤 A에 직접 호출한 `__handoff_clk()`이고, 준비는 A에 대한 일반 `clk_prepare()`이다.

| 공급자 조건 | A 첫 반환 / 이후 별칭 4개 | B 반환 | 등록 종료 A·B / 인계 순서 | 부모 준비·활성 | A 재호출 / 준비 |
|---|---|---|---|---|---|
| 모두 정상 | 0 / 0 | 0 | DONE·DONE / PAB | 3·3 | 0 / 0 |
| A에 한 번 -EIO, B에서 회복 | -5 / -6 | 0 | ERR·DONE / PB | 2·2 | -6 / 0 |
| 지속 -EIO | -5 / -6 | -5 | ERR·ERR / P | 1·1 | -6 / -5 |
| A에 -EPROBE_DEFER, B에서 회복 | -517 / -517 | 0 | DONE·DONE / PBA | 3·3 | 0 / 0 |

- 정상 대조는 공용 HIGH와 개별 NOMINAL이 각 1표다. 공급자는 HIGH만 받았다. 나머지는 공용 HIGH와 P의 최초 NOMINAL을 먼저 거절했다. 이후 실제 부모 재요청은 A와 B에서 각각 1회였다. B가 성공하면 NOMINAL 1표가 남았다. -517일 때만 A가 orphan 목록에 들어가서 B 성공 뒤 자동 재인계됐고 추가 공급자 호출은 없었다. 지속 거절에서는 일반 준비 시 공급자까지 다시 도달해 -5가 전달됐다.
- 일시 -5에서 A 재호출은 INIT_ERR로 -ENXIO였다. 일반 준비는 성공해 부모 준비·활성이 2·2 → 3·2 → 인계 정리 후 1·0 → 사용자 반납 후 0·0으로 변했다. 준비만 요청했으므로 드라이버가 게이트를 켰다고 해석하지 않는다. 12조건 모두 마지막 참조·투표와 인계 목록이 비었다. 다만 인계 목록에 없던 A에는 정리 시 disable 호출이 없고, 지속 거절에서는 A와 B 모두 없었다. 모의 CBCR의 켜짐 비트가 그대로 남는 것과 실제 신호 상태는 구분한다. `C20_DONE`만으로 개별 인계 성공을 알 수 없다.
- 등록·분기 클럭 인계 및 해제·별칭 조회·부모 준비와 활성 참조·투표·orphan 재시도·정리는 ARM 명령으로 실행했다. 상위 부모가 없는 200 MHz 소스, 두 분기 레지스터의 초기 활성과 상태 응답, 공급자, 할당·OF 등록 콜백·디버그 등록과 나머지 클럭 인계는 모의했다. 실물 공급자 오류 및 부팅 정체와의 인과는 미확인이다. 일반 준비가 회복돼 -EIO를 일괄 지연 처리하지 않았고 제품 코드는 유지했다.

```sh
python3 -B tools/testing/e470s/check_int60_family.py "$INT60" "$PINNED_ARM"
```

- 각 행에서 재호출 단독, 준비 단독, 재호출 후 준비를 독립 실행해 12건이 기대값에 맞았다. 별도 회귀는 기존 개별 투표 12건, 인계 64건, 정리 11건 통과. 기본 가상보드는 INT50의 알려진 CPU PM 거절 오류까지 예상과 일치했다.
- 다음 확인은 A 인계 실패 후 일반 준비가 회복된 경로에서 실제 드라이버의 enable과 마지막 disable까지 연결해 A의 게이트와 부모 참조가 함께 정리되는지 확인하는 것이다.

### INT60 후속 · MDSS 코어 요청과 CBCR 상태를 독립 제어한 ARM 검증

- 기준 `9ff76a54ff5b`에서 직전 공유 부모 시험의 일회 거절 조건을 이어 갔다. 제품 소스 `b5555441fda3`의 고정 ARM SHA-256은 `df1a2a529810303b5b913da1eef7620850e44d640739ca05c1960b0405ba1f16`이다. 배포 INT60은 설정과 부트 구성 및 DT 네 조합의 입력이다. 새 실기기 자료는 없었다.
- 부모 P(`mdp_clk_src`)의 초기 전압 요청과 첫 자식 A(`mdss_mdp_clk`) 인계 중 재요청은 거절되고, 형제 B(`mdss_mdp_lut_clk`)에서 성공했다. 인계 목록은 P와 B였다. 같은 ARM 상태에서 `mdss_mdp_clk_update(MDSS_CLK_MDP_CORE, 1)`로 준비와 활성화를 실행하고 `clock_late_init()` 뒤 같은 드라이버 함수의 비활성화 분기로 반납했다. 상위 런타임 PM과 전체 패널 초기화는 실행하지 않았다.
- `clock-local2.c`의 실제 분기 클럭 코드가 쓴 32비트 값과 HALT 루프가 읽은 값을 따로 기록했다. 가상 장치는 요청 bit 0에 관계없이 각 구간에 지정한 상위 4비트만 제공했다. ARM 쓰기는 요청 비트 외 값을 보존했고, 상태 모의는 하위 28비트를 보존했다. 서로 다른 검사값 A `0x045a5a94`, B `0x02834562`로 비관련 비트도 확인했다. 최초 A 요청은 인계 당시 이미 1이었고, B를 사용하는 대조에서 A를 한 번 끈 뒤 다시 켜 실제 0→1 쓰기도 확인했다.

| A 호출 | bit 0 | 상태 [31:28] | 실제 HALT 읽기 / 지연 호출 | 추가 경고 | MDSS 반환 |
|---|---|---|---|---|---|
| 켜기 | 1 | 0 또는 2 | 1 / 0 | 없음 | 0 |
| 켜기 | 1 | 8 | 500 / 500 | status stuck off | 0 |
| 끄기 | 0 | 8 | 1 / 0 | 없음 | 0 |
| 끄기 | 0 | 0 또는 2 | 500 / 500 | status stuck on | 0 |

- 예를 들어 켜기 쓰기 `0x045a5a95` 뒤 `0x845a5a95`가 500회 읽혔다. 반대로 끄기 쓰기 `0x845a5a94` 뒤 `0x045a5a94`가 500회 읽혀도 정리는 계속됐다. 경고는 인계 시의 기존 전압 요청 경고와 별도로 함수 인자 및 방향을 검사했다. `branch_clk_enable()`은 경고 후 0을 반환하고 `clk_disable()`은 반환값이 없다. 끄기의 0은 MDSS 호출자가 설정한 값이다.
- A만 사용할 때 P의 준비·활성 참조는 2·2 → 준비 직후 3·2 → 활성화 3·3 → 인계 정리 1·1 → 마지막 해제 0·0이었다. A와 B 모두 사용하면 인계 정리 후 P는 2·2, A를 끈 뒤 1·1과 NOMINAL 1표가 유지됐다. B를 마지막으로 끌 때 0·0과 0표가 됐다. 상태 불일치에서도 최종 참조와 투표는 같았다. 소프트웨어 정리만으로 물리 클럭 전환은 판정할 수 없다.
- 켜기·끄기 상태 쌍 (0,8), (2,8), (8,8), (0,0), (2,2), (8,0)을 A 단독 및 B 유지 조건에 각각 적용한 신규 12건이 기대와 맞았다. 기존 공유 부모 12건과 인계 정리 11건은 직전 출력과 일치했다. 고정 기본 가상보드는 알려진 INT50 CPU PM 거절 오류까지 예상대로 재현했다.
- 합성 MDSS 객체(SVS+ 특례 없음), 공급자 응답, CBCR 상태, 지연과 진단 출력 대체를 사용했다. 실제 시간, 경고 출력 이후 기기 동작, MSM8974 전원과 실물 신호는 미확인이다. 공용 경고 처리와 제품 코드는 유지했다.

```sh
python3 -B tools/testing/e470s/check_int60_cbcr.py "$INT60" "$PINNED_ARM"
```

- 다음 확인은 일반 준비에서 실제 오류가 반환될 때 상위 `mdss_mdp_clk_ctrl()`의 활성 상태와 이후 반납 대상이 확보한 참조와 맞는지다.

### INT61 · 클럭 인계 시 전압 요청의 소유권과 재시도 검증

- INT60 `e2610c981f5f`에서 기준 `c8bdc0500d68`까지 제품 차이는 `828756d53165`와 `b5555441fda3`의 공용·개별 인계 투표 처리 두 파일이다. 빌드 `454c5b50ad7a`는 `init/main.c`에서 부팅 표식만 `I61_C8BDC050`으로 구별했다. 그 이후 이 항목의 변경은 시험과 기록에 한정한다.
- 별도 체크아웃에서 ARM GCC 4.8, jactivelteskt_defconfig, HOSTCC='gcc -fcommon', KCFLAGS=-g0, KAFLAGS=-g0, KBUILD_BUILD_VERSION=61로 빌드했다. 빈 .scmversion으로 배포 릴리스 문자열을 유지했다. 추가 GPIO·디스플레이 변경은 없다.
- 기존 MagMa R5 INT60 부트 헤더에서 커널 길이·이미지 ID만 갱신했다. 재추출한 zImage와 비압축 ARM이 빌드 결과와 일치한다. 내장 설정, 램디스크, 부트 인자와 QCDT 4개 항목은 INT60과 같다. 칩 7e015201·b8015201 × r00·r03 모두 ARM 모의에서 패키지의 압축 해제와 start_kernel 입구까지 확인했다. 각 변형의 코드는 공유한다.
- Boot IMG 10,108,944바이트 SHA-256 `26760887006da53cee3e9d28946b75ed0735bc1e2a77f684a8892b6a99730b9a`. 판독기 12,877바이트 SHA-256 `79e16ca50e0527b1b4dab1a593bc2e40f554c7e0afb4bf4c8d7eacf6a0981b5a`. 두 회수본 모두 바이트 일치. 새 판독기는 S44V9 형식을 유지하며 첫 일반 부팅만 선택한다. 합성 TAR에서 INT60 우선, 혼합 표식, SHA 불일치를 거부했다.
- 두 배포 IMG에서 각각 공용 투표 4조건 및 개별 투표 12조건을 실행했다. 공용 HIGH 거절 후 별도 소비자 1표가 정리 때 INT60에서는 0표가 됐고 INT61에서는 1표를 유지했다. 활성 클럭의 개별 요청 실패 후 재준비, 같은 단계의 다른 소비자 보존, 재시도와 반납이 기대와 일치했다. 전압 공급자와 초기 활성 조건은 합성했다.
- 양쪽 커널의 내보낸 심벌 7,607개 중 클럭 관련 16개의 CRC가 바뀌었다. 새 모듈 17개의 827개 참조 CRC가 일치한다. mcDrvModule.ko와 tspp.ko는 이전 커널 모듈과 섞지 않는다. 이번 Boot 램디스크에는 .ko가 없으며 이미지 설치로 외부 모듈이 교체되지는 않는다.
- INT61 ARM에서 S1 요청 실패·짧은 쓰기·재시도 및 ACK/NACK와 다음 호출 대조를 확인했다. 두 번째 ACK 보류 시 C20_ENTER가 없고, 완료 시 첫 요청의 성공과 거절 모두 C20_ENTER까지 진행했다. RPM 인계 64건, 정리 11건, SFPB 13조건, CPU2 경합 7조건, CFS 선택·복원 6조건, CPU PM 거절 24건과 재시도 12건, 절전 전이 16건도 통과했다. 기존 INT49/50 기본 가상보드는 INT50의 알려진 거절 오류까지 예상대로 재현했다.
- 실제 전압, RPM·IRQ 전달, 펌웨어와 기기의 부팅은 미검증이다. MMIO 응답·코어 교대·공급자·인터럽트 시점은 모의 입력이며 개별 시험은 연속 부팅이 아니다. 다음 확인은 첫 일반 부팅에서 S1 해제 반환과 C20_DONE이 같은 세션에 남는지다.

```sh
python3 -B tools/testing/e470s/check_int61.py "$INT61" "$READER61" "$INT60" "$READER60" --build "$KBUILD_OUTPUT"
```

### INT61 · 첫 일반 부팅의 S1 반환과 클럭 정리 판독 보완

- 기준 `811097eba195`, 빌드 표식 `I61_C8BDC050`. 기존 INT61 R2의 `errors`에는 P7과 C20이 포함되지 않는다. 별도 소스 `read_int61_power.py`가 배포 R2의 SHA-256과 판독 결과를 확인하고, 같은 TAR 해시의 `last_kmsg.txt`에서 R2가 고른 첫 일반 부팅 행 범위와 세션 ID만 읽는다.
- `P7_S1_DIS_RET`, `P7_S1_MODE_RET`, `P7_S1_VOTE_RET`는 각각의 반환이다. `P7_DONE`과 `C20_ENTER`는 도달 표식이다. `C20_DONE`은 클럭 정리 함수가 반환 직전에 남긴 값이며 앞선 실패를 상쇄하지 않는다. 단일 단계가 중복되면 `ambiguous`와 원래 기록을 보존한다.
- 공용 임시 요청 실패 노드는 정리 순번 증가 전에 빠진다. `supply_events`에 V의 순번과 R의 해제 반환값을 원문 순서로 따로 남긴다. 같은 이름과 순번으로 GCC·MMSS를 지정하거나 누락된 호출과 반환을 짝짓지 않는다. 공백과 빈 목록은 미관측이며 `negative_returns`는 관측된 음수 반환만 모은다.
- 합성 TAR·SHA 13건을 보완 CLI와 고정 R2로 확인했다. 정상, S1 거절 뒤 후속 성공, 진입만 기록, 같은 이름 반복과 개별 해제 실패, 누락, 중복, 후속 부팅 분리, 기록 한도 등 8건을 판독했다. 잘못된 첫 빌드, 빌드 혼합, 불완전한 행, TAR 해시 오류, 다른 판독기 5건은 `UNKNOWN`으로 거부했다. 커널·배포물 변경은 없고 실기기 동작은 미확인이다.

```sh
python3 -B tools/testing/e470s/check_int61_power.py "$READER61"
python3 -B tools/testing/e470s/read_int61_power.py "$READER61" E470S-logs.tar
```

- 다음 확인은 같은 첫 일반 부팅에서 S1 해제 반환과 각 C20 해제 반환, 정리 완료 값이 함께 남는지다.
