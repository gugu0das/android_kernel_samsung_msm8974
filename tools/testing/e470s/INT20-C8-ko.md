# E470S MagMa-NX 3.10 INT20-C8 · 첫 PID 1 실행 재개 추적

## C7 원본 판독

대상 빌드 `3c40ae8f85f836172f8806bcd36cd4d53459216d`, 검증 기준 `66ef29ff803`. 원본 TAR 113,152바이트의 SHA-256은 `ea607ce36b97bd4be690a14fd4dfa8bdee3e5ba0de9eac637628107bcaa84559`이며 동봉 파일과 일치한다. status.tsv와 last_kmsg 110,045바이트가 일치했고 pstore는 마운트되지 않았다. 첫 1~4,589행 102,346바이트의 SHA-256은 `cabdd2c83237b63450ee374c7a77aeb02085042f48f442c3bac664db9bc32249`다. 4,590행의 다음 로더와 4,751행의 복구 부팅은 제외했다. 263행 I20C7_BUILD와 단일 세션 00001d4d가 있다. ID는 다른 부팅에서도 재사용되므로 빌드와 로더 경계를 함께 확인했다.

* C6와 공통인 766개 표식이 같은 순서로 나타났다. X3_QUEUE 151~167 각각 IRQ, 이벤트, 태스크릿 등록 복귀, 실행, 패킷, ID 일치, 완료, 대기 복귀가 기록됐다. 158은 3,458~3,488행, 36번 해제는 3,528행에 끝났다. R7_LOG_LOST, X3_WRITE_ERR 및 X3_QUEUE_ERR은 없었다. C7의 오류 처리 수정이 이 진행을 일으켰는지는 판단할 수 없다.
* 클럭 88개의 D/U/F와 846개 initcall의 진입·반환 짝을 확인했다. 4,564행 C20_DONE과 4,565행 -363=0, 364·365 반환, 동기화 완료가 있다. 07c 및 07d의 -1, 21a의 -19, 33e의 -12는 C4~C7에 공통이다. 1,072행 DSI_RET=-19도 반복됐다. 이번 변경에서 디스플레이 경로는 제외했다. 패널 등록만으로 첫 프레임을 확인할 수 없다.
* 4,577행 INIT_TRY 이후 4,583행 E5_OPEN_RET=0은 /init 열기 성공이다. ELF 적재나 Android 서비스 실행 여부는 모른다. 4,585행 S6_SCHED_IN=0은 그 시점의 CPU, 4,587행 S6_STOP_IN=2는 선택한 대상, 4,589행 S6_WORK_OUT=2는 작업 콜백 안에서 task_cpu(PID 1)로 읽은 배정 CPU다. 둘 다 오류 코드가 아니다. C7 ARM에서 __migrate_task 호출은 c015783c, CPU 관측 표식 호출은 c0157860, 콜백 반환 명령은 c0157868이다. 작업 스레드는 c018dd6c에서 콜백을 호출하고 선점 복원 후 c018ddf0에서 cpu_stop_signal_done을 호출한다. 대기자는 c018df70에서 wait_for_completion을 호출한다. 마지막 표식만으로 콜백 자체의 반환, 완료 통지, CPU 2에서 실제 PID 1 실행, 교착 또는 패닉을 단정하지 않는다.

## 비교한 구현과 변경 이력

| 기준 | 이동 및 완료 처리 | CPU 상태 변화 |
|---|---|---|
| 삼성 E470S 3.4 `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78` | kernel/sched/core.c 2843, 5451, 3832, 3864, 3912행. kernel/stop_machine.c 105~113, 281~292행. | kernel/cpu.c 363행 CPU_ONLINE과 [기준 소스의 notifier](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/kernel/stop_machine.c#L302)에서 스레드와 활성 비트를 관리한다. 이 파일들의 로컬 이력은 삼성 트리 가져오기까지 확인된다. |
| LG G2 CAFans 3.10 `251c5495f8380c0d8d6c21282a83cb394fcbc41f` | [core.c](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/kernel/sched/core.c#L4463) 4463, 6985, 5108, 5140, 5199행. C7의 차이는 기존 PID 1 계측이다. E470S에서 CONFIG_SCHED_HMP는 꺼져 있다. | [stop_machine.c](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/kernel/stop_machine.c#L260) 107, 260, 308, 322행. SMP와 PREEMPT 및 HOTPLUG_CPU가 켜진 E470S의 기준이다. |
| Nexus 5 Hammerhead 3.10 `2063d180f1aab4f86d14f3ed53e7bdaead705e2a` | [core.c](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/kernel/sched/core.c#L2833) 2833, 5102, 3462, 3494, 3553행. | [stop_machine.c](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/kernel/stop_machine.c#L260), smpboot.c 및 kthread.c는 LG와 각각 같은 Git blob이다. 두 쪽 모두 kernel/cpu.c 428행 unpark, 431행 CPU_ONLINE 순서다. |

세 구현 모두 completion 카운트를 올린 뒤 배타적 대기 항목을 깨운다. 먼저 완료되면 대기자가 카운트만 소비할 수 있다. 이미 휴면 상태라면 큐에서 깨운 뒤 실행 재개가 별도로 필요하다. 삼성은 iowait 인자로 대기 동작을 고르고 두 3.10은 686855f5d833의 공통 함수와 schedule_timeout을 이용한다. 이 경로에 임의 제한 시간을 두지 않았다.

LG 이력에서 14e568e78f6f의 smpboot 전환, [46c498c2cdee](https://lkml.rescloud.iu.edu/1302.3/01045.html)의 조기 활성화, [f2530dc71cf0](https://github.com/CAFans/android_kernel_lge_msm8974/commit/f2530dc71cf0822f90bb63ea4600caaef33a66bb)의 unpark 순서, 677616e3ecaa의 등록 중 CPU 상태 보호를 확인했다. 두 3.10 모두 smpboot.c 222~224행에서 pre_unpark를 kthread_unpark보다 먼저 호출한다. 46c498c2cdee는 재적용하지 않았다. b9bf68a30e1은 affinity 변경, 6ad4c18884e8은 부하 균형과 hotplug에 관한 수정이다. 이력과 자료에서 이번 E470S와 동일한 실기기 증상을 해결한 사례는 확인하지 못했다.

## C8 진단 전용 변경

소스 `a16e7d375b49339e8d1737045d2549b9e8c1360c`. 동기식 PID 1 exec 이동 인자만 표시한다. affinity 변경, 다른 태스크 및 stopper 비활성 경로를 구분한다. cpu_stop_done의 기존 정렬 여유에 플래그 한 바이트를 둔다. 완료 주소는 동일성 비교에만 사용하고 대기자가 자기 스택에서 빠져나가기 전에 지운다. 작업 스레드는 완료 이후 지역 변수만 읽는다. __wake_up_common에서 기존 잔여 배타 할당 수를 돌려받는다. 호출 횟수, 대기 해제 조건과 우선순위는 같다. 큐 락을 풀고 표식을 쓴다. 카운트와 대기 항목의 상태를 바꾸는 추가 쓰기는 없다.

| 표식 | 해석 |
|---|---|
| S8_CB_RET → S8_SIG_IN → S8_COMPLETE | 이동 콜백의 실제 반환값, 완료 처리 진입, 카운터가 0에 도달해 complete 호출 직전. |
| S8_CREDIT=0 | 큐에 대기자가 없어 완료 카운트가 먼저 쌓였다. 정상 가능한 순서다. |
| S8_WAKE=1 또는 0 | 대기 항목이 있었고, 1은 배타 깨움이 수락됐다. 0은 이미 실행 가능한 경우도 있어 실패로 단정하지 않는다. |
| S8_SIG_OUT | 작업 스레드가 cpu_stop_signal_done에서 돌아왔다. 대기자가 먼저 실행될 수도 있다. |
| S8_SWITCH | 이동 요청 범위에서 PID 1이 실제 context_switch에서 돌아온 첫 CPU. 대기 전 선점에서도 나올 수 있다. 스위치가 필요 없으면 생략된다. |
| S8_WAIT_IN → S8_WAIT_OUT | PID 1이 대기 함수 호출 직전과 반환 직후 직접 관측한 CPU. WAIT_IN만으로 휴면 여부를 알 수 없다. |
| S6_STOP_RET → S6_SCHED_OUT | stop_one_cpu의 결과와 sched_exec 복귀 CPU. 원래 CPU의 작업 스레드가 비활성이면 -2가 가능하다. |
| S6_MM_IN → S6_ALLOC_RET → S6_STACK_RET → E5_MM_RET | 주소 공간 준비, 할당, 초기 스택 및 MM 준비 결과. ELF 및 첫 사용자 실행과 별개다. |
| S8_GAP, S6_LOG_LOST | 대기 복귀와 MM 종료 시점의 누적 기록 누락 수. 합산하지 않는다. 마지막 기록들 전체가 누락되면 보고도 유실될 수 있다. |

신호를 보낸 쪽과 받은 쪽의 행이 섞일 수 있다. 마지막 한 행으로 원인을 고르지 않는다. S8_WAIT_OUT이 있으면 PID 1의 대기 복귀가 확인된다. 이때 S8_SWITCH 없이도 완료가 가능하다. S8_WAKE 또는 S8_CREDIT 이후 S8_WAIT_OUT이 없으면 완료와 호출자 복귀 사이의 관측이 부족하다. 전압, 클럭, 열 제어, 워치독, RD1과 CPU 선택, 실제 대기 조건은 그대로다.

## 빌드 및 격리 검증

클린 소스와 별도 출력 디렉터리에서 ARM GCC 4.8, jactivelteskt_defconfig, HOSTCC="gcc -fcommon", KCFLAGS=-g0, KAFLAGS=-g0로 zImage, 모듈 17개, r00·r03 DTB를 빌드했다. 모듈을 별도로 RD1 안에 삽입하지 않았다. 호스트 도구와 ARM return_address.c의 기존 경고는 유지된다.

| 산출물 | SHA-256 |
|---|---|
| SHV-E470S-MagMa-NX-3.10-INT20-C8-PID1-RESUME-BOOT.img, 10,102,800바이트 | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| zImage | `c8d17e3306104de57ef3ac7189751a6a45f626fcaf0a3937303ba03faffab363` |
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| QCDT | `566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd` |
| MagMa RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| C7 | `bfc44d1e407f7ce50bfa0cd8a387877c460c044b16150a4446ef7f1db88b768c` |
| 3.4 5cc10ab0 원복 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |

0x7e015201 및 0xb8015201 각각 r00·r03의 네 QCDT 선택자를 풀어 DTB, 헤더, 명령행, RD1을 확인했다. 부트 헤더의 길이와 이미지 식별값을 제외한 C7 필드가 유지됐다. zImage를 풀어 Image와 vmlinux에서 추출한 바이트를 대조했다.

check_stop_resume.py는 C7과 C8 각각 네 선택자에서 공통 ARM 코드를 8조건으로 실행한다. 비어 있는 작업 큐의 park와 unpark, 대기 전 완료, 대기 큐에 들어간 뒤 깨우기, 이미 깨운 태스크, 한 개 기록 손실, 마지막 구간 전체 손실, PID 1이 작업 스레드의 최종 표식보다 먼저 돌아오는 순서를 확인했다. C8에서 대기 함수 복귀 지점은 c018e100, 완료 통지 복귀는 c018df30, 스위치 표식 호출은 c0a759a8이다. 비활성 stopper는 콜백 없이 -2를 반환했고, unpark 뒤에는 정상 종료했다. C7에서 완료 직전과 직후 모두 S6_WORK_OUT=2를 마지막으로 관측할 수 있다. 마지막 기록을 전부 잃은 모의 조건에서도 같은 끝 행이 남았다.

링크된 작업 큐와 completion 대기열, __wake_up_common, 기본 깨움 콜백과 wait_for_completion의 분기를 실행했다. CPU 선택, 실제 이동, 스케줄링, try_to_wake_up의 결과, 잠금과 할당 환경은 대체했다. context_switch 뒤 표식 호출부를 모의 PID 1 스택에서 별도 실행했다. 실기기의 인터럽트 순서, CPU 진입과 실제 Android 부팅은 검증하지 못했다.

실행 환경에 ARM binutils 및 Unicorn을 두고 저장소 루트에서 실행한다. C7 캡처 대조는 선택 사항이며 원본은 저장소에 포함하지 않는다.

```sh
T=tools/testing/e470s
python3 -B "$T/check_stop_resume.py" "$C7_BUILD" "$C7_IMG" --capture "$C7_TAR"
python3 -B "$T/check_stop_resume.py" "$C8_BUILD" "$C8_IMG" --capture "$C7_TAR"
python3 -B "$T/check_exec_window.py" "$C8_BUILD" "$C8_IMG"
python3 -B "$T/check_pid1.py" "$C8_BUILD" "$C8_IMG" "$C7_IMG" "$ROLLBACK"
python3 -B "$T/check_rpm_rx.py" "$C8_BUILD" "$C8_IMG"
python3 -B "$T/check_integrated20c3.py" "$C8_BUILD" "$C8_IMG" "$ROLLBACK" "$BOOT10_KIT" "$C7_IMG" "$RD1" --c8 --enter
python3 -B "$T/read_int20c1.py" "$CAPTURE" --first --c8
```

최종 회귀에서 네 선택자 각각 완료 및 복귀 8건, 초기 exec·MM 16건, RPM 수신 13건을 통과했다. 기존 S1, MMSS, CXO, CNOC, 846개 슬롯 호출 순서, TWRP 회수, ELF·PID 1, NGD 및 프레임버퍼 범위 검사도 통과했다. C7과 initcall 표가 동일했다. 비공개 Library 사본은 원본과 바이트가 같았고 재분해, ARM 진입, 완료·복귀, PID 1과 RPM 수신 검증을 반복해 결과가 같았다. 실기기 부팅은 확인하지 않았다. 반복된 DSI 반환값은 별도 조사 대상으로 남긴다.
