# SHV-E470S MagMa-NX 3.10 INT20-C6 · 첫 /init의 CPU 선택과 주소 공간 준비

## 확인 범위

C5 빌드 1d32e31338cafb9eb41311504356e9420723fe0c, 검사 기준 3048dad21491ca618369f6ebe3ea5fffe4ee8b22. SHA-256 짝이 일치한 LogKit TAR은 113,664바이트, `b397703843238b718e135e8961559613c924abd0d33b3f8630b1bc66dd01fd11`이다. status.tsv와 last_kmsg 110,358바이트가 일치했다. pstore는 마운트되지 않았다. 1–4,447행 98,124바이트만 사용했다. 이 구간의 SHA-256은 `1fcc4243af99841f8473aa93a934d54884a570e614964952f48efe7865838539`이다. 4,448–4,580행의 볼륨 하단 키 진입과 그 뒤 복구 부팅은 분석에서 제외했다.

263행 I20C5_BUILD와 단일 세션 ID 00001d53을 확인했다. 88개 클럭 정리, 846개 초기화 호출과 반환, C20_DONE과 -363=0 및 364·365의 반환 기록이 있다. 이전에 기록된 07c, 07d, 21a, 33e는 이번에도 음수였다. 4,441행 INIT_TRY, 4,443행 E5_EXEC_IN, 4,445행 E5_OPEN_IN, 4,447행 E5_OPEN_RET=0 뒤에 다음 로더 구간이 시작된다.

C5 vmlinux의 do_execve에서 0xc0207cd4는 열기 결과 기록, 0xc0207ce4는 sched_exec, 0xc0207cf4는 mm_alloc, 0xc0207dac는 insert_vm_struct, 0xc0207e50은 E5_MM_RET 기록 호출이다. 마지막 관측으로 입증되는 것은 /init 파일 열기 성공까지다. E5_MM_RET·ELF 적재·사용자 코드 실행·첫 프레임·패닉은 확인되지 않았다. 마지막 표식만으로 물리 정지 위치를 정할 수 없다.

## 커밋별 호출 순서

| 기준 | fs/exec.c | kernel/sched/core.c | kernel/stop_machine.c | 초기 주소 공간 |
|---|---|---|---|---|
| 삼성 E470S LeeG 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 | 1549 → 1555 | 2843 선택, 2858 stop_one_cpu, 5451 콜백 | 65 큐, 105–113 대기·반환, 281–292 실행·완료 | kernel/fork.c 553, fs/exec.c 379–388과 258–288 |
| [LG G2 CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/kernel/sched/core.c#L4463-L4486) | 1528 → 1534 | 4463 선택, 4481 stop_one_cpu, 6985 콜백 | 65 큐, 107–115 대기·반환, 285–296 실행·완료 | kernel/fork.c 638, fs/exec.c 358–373과 246–272 |
| [Nexus 5 Hammerhead 2063d180f1aab4f86d14f3ed53e7bdaead705e2a](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/kernel/sched/core.c#L2833-L2854) | 1525 → 1531 | 2833 선택, 2848 stop_one_cpu, 5102 콜백 | LG와 동일한 파일 | kernel/fork.c 604, fs/exec.c 358–373과 246–272 |

세 트리는 open_exec 성공 → sched_exec → bprm_mm_init 순서다. C5의 core.c, fair.c는 LG와 같다. LG의 HMP 조기 반환은 E470S 최종 설정에서 비활성이다. 삼성과 Nexus의 sched_exec 본문은 같다. 세 트리의 migration_cpu_stop은 동일하며 __migrate_task가 실제 이동하지 않아도 0을 반환할 수 있다. 선택, 콜백 종료, 대기 반환과 다시 실행된 CPU를 각각 읽어야 한다. 대상 CPU 비활성과 원래 CPU의 stopper 비활성도 다르다.

삼성은 큐에 stopper 포인터를 넘기고 3.10은 CPU 번호와 별도 스레드 포인터를 쓴다. 모두 큐 등록 후 완료를 기다리며 실행되지 않은 경우 -ENOENT를 반환한다. 두 3.10과 C5의 stop_machine.c Git blob은 c09f2955ae3055b42f1edde601ee1eb431bfc18a로 같다. [46c498c2cdee5efe44f617bcd4f388179be36115](https://github.com/torvalds/linux/commit/46c498c2cdee5efe44f617bcd4f388179be36115)는 smpboot 전환 뒤 다중 CPU stop_machine이 대기하는 문제를 다룬다. 이미 C5의 조상이고 kernel/stop_machine.c 339 및 kernel/smpboot.c 222–224에서 unpark 직전 활성화 순서를 확인했다. 이 기록과 일치하는 실기기 수정 사례를 확인하지 못했다.

mm_alloc과 mm_init은 mm과 페이지 디렉터리를 준비한다. 3.4는 arch/arm/mm/context.c 111에서 ASID와 락을 초기화한다. 두 3.10의 arch/arm/include/asm/mmu_context.h 28은 ASID를 atomic64_set으로 초기화한다. 비 LPAE에서 arch/arm/mm/pgd.c는 2차수 페이지를 할당한다. 두 3.10의 초기 스택 준비는 동일하며 VMA 할당, mmap_sem, STACK_TOP_MAX의 한 페이지, insert_vm_struct 순이다. 삼성의 기존 매핑 검사와 낮은 벡터 처리 차이로부터 이식 결함을 입증할 수 없다. 설정과 검증 경로를 유지했다.

## C6 판정표

소스 `0625db1f84e82e8bc871758ebbb29983fe24c6a0`. 일반 경로 결함을 재현하지 못해 진단만 추가했다. 기존 예약 링과 한 번만 시도하는 기록 함수를 재사용한다. CPU 선택 중 pi_lock, runqueue 락, mmap_sem을 잡은 채 추가 기록하지 않는다. 작업 콜백은 해당 /init 이동 인자에만 표시를 달고 로컬 인터럽트를 복구한 후 한 번 기록한다. 실제 큐, 대기, CPU 할당, 잠금 정책, /init, RD1, SELinux, 전압, 클럭, 열 보호, 워치독을 변경하지 않았다.

| 표식 | 판정 |
|---|---|
| I20C6_BUILD, E5_OPEN_RET=0 | 빌드와 파일 열기 확인 |
| S6_SCHED_IN | sched_exec 진입 시 관측한 CPU |
| S6_SAME 또는 S6_INACTIVE | 같은 CPU를 선택했거나 선택한 CPU가 비활성이라 이동 요청이 없었다. |
| S6_STOP_IN | 다른 활성 CPU를 선택하고 이동 요청을 호출하기 직전이다. 값은 대상 CPU다. |
| S6_WORK_OUT | __migrate_task가 반환하고 콜백이 종료되기 직전에 관측한 PID 1의 CPU다. 완료 통지는 이 뒤다. |
| S6_STOP_RET | stop_one_cpu 대기 후 반환값. 0이면 작업 실행과 완료 통지를 거쳤고 -2는 콜백 미실행이다. 0만으로 실제 이동을 단정하지 않는다. |
| S6_SCHED_OUT | sched_exec 호출자가 다시 실행된 CPU |
| S6_MM_IN, S6_ALLOC_RET | bprm_mm_init 진입과 mm_alloc의 주소 공간·페이지 디렉터리 준비 결과. -12는 해당 단계 할당 실패다. |
| S6_STACK_IN, S6_STACK_RET | ASID 준비 이후 초기 스택 VMA 준비의 시작과 반환. 이후 ELF 인자 페이지 배치와 구분한다. |
| E5_MM_RET | 필요시 정리까지 마친 bprm_mm_init 반환. 이후 E5_READ_RET, E5_ELF_IN, INIT_EXEC, U5_TID를 별도로 본다. |
| S6_LOG_LOST | 이번 구간의 기록 실패 수. 손실이 있을 때만 최종 보고를 시도한다. 이 보고까지 누락될 수 있다. |

관측 CPU는 표식 시점의 표본이다. 후속 단계가 보이면 중간 누락을 정지로 해석하지 않는다. 어떤 표식도 없을 때 단일 지점을 확정할 수 없다.

## 빌드 및 시험

ARM GCC 4.8에서 jactivelteskt_defconfig로 별도 디렉터리에 zImage, 모듈 17개, r00·r03 DTB를 전부 빌드했다. 호스트 도구와 ARM return_address의 기존 경고가 있었고 빌드는 성공했다. 별도 모듈은 이 이미지로 설치되지 않는다.

| 대상 | SHA-256 |
|---|---|
| SHV-E470S-MagMa-NX-3.10-INT20-C6-EXEC-MM-BOOT.img 10,102,800바이트 | `d31e24a140086e549340a8de23e63a3327e241e262004dcbf9dce846b47f955a` |
| C6 zImage | `e76e95775a1618bca215186c8ba7d55dc5c5545c671912e1c53396e312da8144` |
| C5·C6 설정 | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| QCDT 4개 항목 | `566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd` |
| MagMa RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| C5 | `d7f61787246c9db06f8eebef0b2ac2006b49a3e0b2e919aa2e2f4657877c78a5` |
| 3.4 원복 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |

Library 재다운로드 후 전체 바이트, Android 헤더, 명령줄, 식별자, 패딩, 끝 표식, RD1과 QCDT를 재검사했다. C5와 헤더 크기 및 digest 필드 외 고정 메타데이터는 같다. vmlinux에서 추출한 Image와 최종 zImage 압축 해제 결과가 같다. 0x7e015201 및 0xb8015201 각각 r00·r03에서 ARM 진입과 DTB 일치, 부팅 기록 영역과 TWRP 회수 모의 시험을 통과했다.

- check_exec_window는 동일한 16개 경우를 C5와 C6의 네 선택자에서 각각 실행한다. 링크된 do_execve의 open_exec 성공 직후부터 MM 결과 기록 직후까지와 sched_exec, stop_one_cpu, 큐 등록, cpu_stopper_thread, migration_cpu_stop, mm_alloc, pgd_alloc, 초기 스택 준비 분기를 실행했다. 작업 대기와 콜백 종료에서 의도적으로 모의 실행을 중단한 경우도 포함했다. 두 경우 모두 C5는 E5_OPEN_RET가 마지막이고 C6는 S6_STOP_IN 및 S6_WORK_OUT으로 구분된다.
- 같은 CPU, 비활성 대상, 이동·미이동, 원래 CPU의 stopper 비활성(-2), 대기 중단, 콜백 이후 중단, 다른 PID, 두 번째 실행, mm·PGD·VMA 할당 및 VMA 등록 실패, 중간·마지막 한 건 누락, 지속된 기록 실패를 확인했다. 일반 할당 실패는 -12로 반환했다. 단발 실패는 S6_LOG_LOST=1로 구분됐고, 지속된 실패에서 마지막 표식은 두 버전 모두 E5_OPEN_RET였다.
- CPU 선택과 실제 태스크 이동, 스핀락·세마포어, 완료 대기 기본 함수, 메모리 공급 및 캐시 동작, VMA 등록 등은 대역을 사용했다. 공유 코드를 각 DT 선택자에 연결해 검사했다. 장치별 실행 시간, 실제 경합 또는 실기기 장애 재현을 뜻하지 않는다.
- check_pid1의 ELF 두 구간, 커널 반환과 별도 /init 첫 SVC, devkmsg_writev, 초기 마운트 표식, 첫 구간 분리 시험을 통과했다. check_boot_ring의 S1·RPM과 initcall 846건, clock_handoff, clock_late, mmss_wire, mmss_chain, mmss_ahb, xo_handoff, cnoc_handoff, ngd_cleanup, framebuffer 회귀를 통과했다. C5와 initcall 대응표가 일치했다.
- 실기기 부팅, Android 사용자 공간, 화면과 USB 동작은 미확인이다. 추가 동작 변경 없이 다음 첫 부팅에서 이동 호출과 주소 공간 준비 반환을 먼저 판독한다.

```sh
# tools/testing/e470s에서 각 빌드 디렉터리와 보존한 파일을 지정해 실행한다.
arm-eabi-objcopy -O binary -R .comment -S "$BUILD/vmlinux" "$BUILD/../from-c6.elf.bin"
python3 -B check_integrated20c3.py "$BUILD" "$C6" "$ROLLBACK" "$KIT" "$C5" "$RD1" --c6 --enter
python3 -B check_exec_window.py "$BUILD_C5" "$C5" --c5
python3 -B check_exec_window.py "$BUILD" "$C6"
python3 -B check_pid1.py "$BUILD" "$C6" "$C5" "$ROLLBACK"
python3 -B read_int20c1.py E470S-logs.tar --first --c6
```
