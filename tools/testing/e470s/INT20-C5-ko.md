# SHV-E470S MagMa-NX 3.10 INT20-C5 · PID 1 진단

## C4 첫 부팅

실행 표식 I20C4_BUILD는 263행, 기록 ID는 00001d4d다. C4 소스는 7eba9fdefcaf33955d94ce342c0eb31b9441155d다. 기기 파티션을 직접 해시하지 않았다. SHA-256 짝이 일치하는 LogKit TAR에서 다음 sbl1_ddr_init 직전까지 97,937바이트, 4,441행만 사용했다. TWRP 진입용 재부팅은 제외했다.

- TAR SHA-256 `db484b15b0cb404bcc4425218c23a34e96e9c97a4fafd7cd02cbf04aafeb1088`
- 첫 구간 SHA-256 `0701ced5df0a9486124854ab69acfdcc2c501d48ab56a20163a5d3ddb1128860`

| 원문 행 | 확인한 사실 |
|---|---|
| 2212, 2221 | S1 전압 요청 해제와 362번 반환 0 |
| 2286, 2316, 2458, 2494, 2716 | MMSSNOC 40,000 kHz 요청과 4번 정리, CXO_A2 151번 매칭과 9번 정리, CNOC_MSMBUS_CLK 16번 정리 |
| 4392, 4428–4429 | 클럭 1~88번의 D/U/F가 같은 순서로 모두 기록됐다. 부모 클럭 반환 9개는 0, 요청 151~167의 QUEUE/MATCH/WOKE가 일치한다. C20_DONE=0, clock_late_init -363=0 |
| 4430–4433 | +364 alsa_sound_last_init, +365 initialize_hashrnd 모두 0 반환 |
| 4435, 4437, 4439 | CALLS_OUT, BASIC_OUT, P7_SYNC_DONE |
| 4441 | INIT_TRY rc=0. C4 run_init_process가 do_execve 호출 직전에 상수 0을 기록한다. INIT_EXEC는 관측되지 않았다. |

실행된 초기화 호출 846개는 진입과 반환이 모두 짝을 이룬다. 07c와 07d의 msm_jtag_etm_init, msm_jtag_dbg_init은 -1, 21a의 msm_led_trigger_add_driver는 -19, 33e의 kmemleak_late_init은 -12를 반환했다. 이 뒤에도 진행했으며 이 네 건과 검은 화면 사이의 인과관계는 확인할 수 없다. 첫 화면, 패닉, PID1_MOUNT, 안드로이드 부팅 완료를 입증할 표식도 확보되지 않았다.

## 다른 트리와의 대조

- 삼성 LeeG 3.4 부팅 기준 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78. init/main.c 952와 arch/arm/kernel/sys_arm.c 222–262에서 kernel_execve 성공 시 사용자 레지스터를 스택으로 옮겨 ret_to_user로 분기한다. fs/exec.c 1544, 1567, 1584에서 열기, 헤더 준비, 핸들러 선택을 하고 fs/binfmt_elf.c 708, 730, 817, 987에서 flush, 인자 페이지, 매핑, start_thread 순으로 진행한다. drivers/char/mem.c 858의 kmsg_writev는 printk를 사용하며 kernel/printk.c 285, 412에 Samsung sec_log 매핑이 있다.
- [LG G2 CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/init/main.c#L810-L835). init/main.c 810, 832는 do_execve 반환값을 커널에서 검사한다. fs/exec.c 1523, 1546, 1563과 fs/binfmt_elf.c 722, 742, 830, 1000을 확인했다. 두 파일과 arch/arm/kernel/process.c, arch/arm/kernel/entry-common.S, kernel/printk.c는 C4와 바이트가 같다.
- [Nexus 5 Hammerhead 2063d180f1aab4f86d14f3ed53e7bdaead705e2a](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/init/main.c#L808-L833). init/main.c 808, 830과 fs/exec.c 1520, 1543, 1560 및 fs/binfmt_elf.c 722, 744, 832, 1002에서 같은 호출 순서를 확인했다. 별도 free_area_cache와 cached_hole_size 설정을 옮길 근거는 없다.
- 3.10 양쪽 arch/arm/kernel/process.c 503 또는 509에서 copy_thread가 ret_from_fork로 연결된다. C4와 같은 entry-common.S 88–96에서 커널 스레드 함수가 반환한 다음 ret_slow_syscall과 restore_user_regs로 이어진다. 3.10에서 정상 복귀하면 INIT_EXEC 기록 호출이 먼저다. C4의 부재만으로 exec 실패나 사용자 코드 실행을 판정할 수 없다. 양쪽 kernel/printk.c 542 또는 422에서 devkmsg_writev가 printk_emit을 호출한다. C4의 E470D1 전용 회수 영역에는 모든 printk가 자동 복사되지 않는다. 비교 범위에서 같은 실기기 증상을 해결한 선례를 확인하지 못했다.
- [Linux init 진단](https://www.kernel.org/doc/html/latest/admin-guide/init.html)의 실행 오류 코드 분리와 [AOSP 6.0.1 init](https://android.googlesource.com/platform/system/core/+/android-6.0.1_r1/init/init.cpp#1008)의 초기 mount와 klog_init 순서를 참조했다. [mount_all 호출부](https://android.googlesource.com/platform/system/core/+/android-6.0.1_r1/init/builtins.cpp#398)는 자식에서 fs_mgr_mount_all을 실행할 수 있다. 이 소스가 MagMa 바이너리와 동일하다고 가정하지 않았다.

## C5 판독

C4·C5의 RD1과 3.4의 램디스크 전체는 서로 다르다. 세 이미지에서 추출한 /init은 모두 797,540바이트, 모드 0750, SHA-256 `dd9e4ae346ae188c7d88018a5de748aaade16c94121a9ba6cd9f8b805bc54f99`다. ARM32 EABI5 ET_EXEC, 진입점 0x8cdc, PT_LOAD 두 개와 PT_INTERP 부재를 확인했다. RD1의 qcom 하드웨어 지정, init.rc 9·20과 init.qcom.rc 29, init.target.rc 44–47의 기존 지시를 확인했다.

| 표식 | 해석 |
|---|---|
| I20C5_BUILD, INIT_TRY, E5_EXEC_IN | 첫 부팅의 C5 식별과 /init 실행 함수 진입 |
| E5_OPEN_IN/RET, E5_MM_RET, E5_READ_RET, E5_HANDLER_IN | 파일 열기, mm 준비, 헤더 읽기, 핸들러 탐색. READ_RET의 양수는 바이트 수다. |
| E5_ELF_IN, E5_PHNUM, E5_FLUSH_IN/RET, E5_STACK_RET | ELF 진입, 프로그램 헤더 수, 기존 실행 문맥 정리, 인자 스택 준비 |
| E5_MAP_IN/OK, E5_LOADS_OUT, E5_TABLES_RET, E5_REGS | 각 PT_LOAD의 헤더 인덱스 0과 1, 루프 종료, 사용자 스택 표 생성, 레지스터 준비 |
| E5_ELF_RET, E5_HANDLER_RET, INIT_EXEC | 각 반환값. 음수이면 해당 오류 코드를 우선 확인한다. |
| E5_INIT_OUT | 램디스크 실행 성공 후 kernel_init이 반환하기 직전 |
| U5_TID | 사용자 레지스터와 USER_DS를 확인한 PID 1의 set_tid_address. 첫 사용자 명령 자체를 기록하지 않는다. 다른 실행 파일로 넘어간 경우는 INIT_EXEC와 함께 해석한다. |
| PID1_MOUNT, U5_KMSG | 기존 PID 1 mount 호출 진입과 PID 1의 첫 devkmsg 출력 경로 통과를 각각 표시한다. |
| U5_EARLY, U5_MOUNT_IN, U5_MOUNT_OUT | 기존 RD1의 세 문구를 정확히 인식했다. OUT은 mount_all 명령이 반환해 다음 write가 실행됐다는 뜻이다. |
| MOUNT_SYSTEM, MOUNT_DATA, MOUNT_CACHE | 해당 경로에서 do_mount가 반환한 값. 자식 호출도 포함되며 성공과 실패를 각각 한 번 기록한다. |

추가 표식은 기존 예약 영역에 고정 이름과 수치만 기록한다. trylock 경합 등으로 누락될 수 있다. 후속 표식이 있으면 앞쪽 누락만으로 정지로 해석하지 않는다. Android 정상 실행과 화면 출력은 별도 실기기 판정이 필요하다.

## 빌드와 검증

소스 `1d32e31338cafb9eb41311504356e9420723fe0c`. C4의 jactivelteskt_defconfig 최종 설정과 일치한다. ARM GCC 4.8로 zImage, 모듈 17개, r00/r03 DTB를 새로 빌드했다. 단독 부트 이미지에 별도 모듈을 설치하지 않았다. 실행 파일, 래퍼, ROM, 장치 트리, 전원, 전압, 클럭, 열 보호, 워치독, 보안 설정은 변경하지 않았다.

- `SHV-E470S-MagMa-NX-3.10-INT20-C5-PID1-BOOT.img` 10,100,752바이트, SHA-256 `d7f61787246c9db06f8eebef0b2ac2006b49a3e0b2e919aa2e2f4657877c78a5`
- zImage `2f5c1f3f6fd0df5cdc5307bb76fe4463f932a77da463b213cffcacf6172d5447`
- RD1 `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c`
- QCDT `566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd`
- C4 `17cbbd81c6b1005d35dfa1f0b1dbbcb02573478f9873aadc054467843915b86e`
- 3.4 원복 `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f`

Library에서 내려받은 파일을 바이트 비교하고 재분해했다. C4와 헤더의 크기 및 digest 필드 외에 명령줄, RD1과 QCDT가 같다. 7e015201 및 b8015201의 r00·r03 선택자, vmlinux에서 추출한 Image와 압축 해제 결과, ARM 진입부터 start_kernel까지 검증했다. 기존 check_boot_ring, clock_handoff, clock_late, mmss_wire, mmss_chain, mmss_ahb, xo_handoff, cnoc_handoff, ngd_cleanup, framebuffer 시험을 통과했다.

check_pid1은 네 선택자의 공통 커널에서 ret_from_fork → kernel_init → run_init_process와 성공·오류 반환 분기, 초기 실패, 실제 ELF 헤더와 두 매핑 계산, 첫 사용자 SVC 256과 시스템 호출표, devkmsg_writev의 우선순위 처리, 표식 중복·경합·제외 조건, mount 결과와 재부팅 구간 분리를 검증한다. 스케줄링, VM, VFS 읽기, 콘솔과 사용자 복사는 모의 처리한다. ELF 시험은 set_brk 직전에 멈춘다. 사용자 모드 시험은 합성 스택에서 실제 /init의 첫 SVC까지 독립 실행한다. 전체 Android 부팅, 하드웨어 또는 실제 마운트를 수행하지 않았다.

```sh
# tools/testing/e470s 경로에서 실행. BUILD는 이 빌드의 출력 디렉터리.
arm-eabi-objcopy -O binary -R .comment -S "$BUILD/vmlinux" "$BUILD/../from-c5.elf.bin"
python3 -B check_integrated20c3.py "$BUILD" "$C5" "$ROLLBACK" "$KIT" "$C4" "$RD1" --c5 --enter
python3 -B check_pid1.py "$BUILD" "$C5" "$C4" "$ROLLBACK"
python3 -B read_int20c1.py E470S-logs.tar --c5 --first
```
