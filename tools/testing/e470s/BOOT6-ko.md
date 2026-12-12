# SHV-E470S MagMa-NX PCE · BOOT6 초기화 추적

실기기 동작 미확인. 자동 설치 스크립트가 없는 ZIP이다. 부팅 후보는 한 개다.

|구분|파일|SHA-256|
|---|---|---|
|3.10.84 BOOT6|candidate/3.10-b657a90d-BOOT6-boot.img|9f15247293b80e064ac8daef3a46c5a3606f9bd5d3a919956deb88d4ad746c47|
|부팅 보고가 있는 LeeG 3.4 원복본|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|후보에 포함된 RD1 사본|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

커널 소스 b657a90dc9aa07ffd5ef0c7473b9c189325ccd94. jactivelteskt_defconfig의 버전만 바꿨다. MagMa-NX VX PCE E470 R5 원본에 기존 RD1 패치를 다시 적용해 BOOT5 동봉본과 비교했다. DT, 전압, 열 보호, 워치독, 패널 명령, USB 동작, 저장장치, ROM과 리커버리는 그대로다. 모듈 17개는 빌드와 ABI 검사 후 해시만 수록했다. 기기에 연결하거나 기록하지 않았다.

## BOOT5에서 확인된 범위

제공된 31,274바이트 810행에서 일반 부팅 세 번 모두 3.10.84-e470s-dsi-boot5가 PRE_IRQ, IRQ_DONE, TIME_DONE, BEGIN을 순서대로 남겼다. 각각 195–201, 401–407, 607–613행이다. 세 ID는 각 부팅의 첫 표식 앞 위치인 7482, 15412, 23342바이트와 일치한다. 다음 줄은 모두 SBL이다. 부트로더 명령행의 reset_reason은 일반 부팅 순서로 0x9, 0x0, 0x0이다. 이 값과 파란 화면만으로 리셋 원인을 정할 수 없다. pstore는 수집 때 마운트되지 않았다. 실행 바이너리의 SHA는 기기에서 읽지 못했다.

배포 BOOT5의 boot.img SHA-256은 378c87d769fd697f4571c5e341f53920e46092516ba1959d7027c7ac7e0e92db다. 압축 해제한 Image와 원본 빌드가 일치했다. 초기화 표 0xc1158d08이 가리키는 e470s_diag_init은 0xc1028bb0이다. SMP 준비 뒤, 보조 코어 활성화 전 early_initcall 51개 중 23번째다. 0xc1028bc8에서 BEGIN을 기록하고 0xc1028bd4에서 atomic_notifier_chain_register를 호출한다. BEGIN은 기록 함수의 실행을 확인해 준다. 그 직후 정지했는지, 더 진행한 뒤 기록이 끊겼는지는 미확인이다. BOOT5에는 패널 등록·첫 프레임, USB, /init 실행, 마운트 또는 패닉 알림의 기록이 없다.

## BOOT6에서 한 번의 기록으로 확인할 항목

* PANIC_REG는 패닉 알림 등록의 반환값이다. PANIC_ENTER는 panic 잠금을 얻은 뒤, 콘솔과 다른 CPU 정지 전이다. PANIC_NOTIFY는 다른 CPU 정지와 kmsg_dump 뒤의 기존 알림이다. 둘 다 없을 때도 초기 예외, 정지, 리셋, 기록 유실을 배제할 수 없다.
* +018은 init_memory_dump 진입, -018=0은 반환값 0이다. 019는 xpu_err_fatal_init이다. 번호는 이 이미지의 1부터 시작하는 16진수다. tools/initcalls.tsv에서 대조한다. 진입만 있으면 해당 구간을 먼저 살핀다. 중첩된 비동기 작업, 패닉, 잠금 경합으로도 반환 기록이 빠질 수 있다. 음수는 호출별 의미가 달라 그 자체로 실패 원인을 확정하지 않는다.
* 초기 호출 51개 뒤 LOCKUP, SMP, SCHED, BASIC, DRIVER와 PLAT을 구분한다. CPU_UP_ID의 rc 필드는 코어 번호이고 CPU_UP_RET은 실제 반환값이다. 활성화 시도 자체가 없는 코어는 표시하지 않는다. IN과 OUT은 void 호출 전후의 통과 지점이다.
* 06f customize_machine에서 루트와 /soc 장치 열거, SMEM, SoC 정보, 핀, 전원 공급자 초기화를 구분한다. 074·075·076·08a는 RPM·GCC·MMSS·Krait 클럭 드라이버 등록이다. 17d·17e는 MDP·DSI 등록, 1e0은 DWC3 MSM 등록이다. 등록 반환값과 실제 장치 probe 결과는 별개다.
* MDP·DSI의 TRY는 최초 진입, DEFER는 공급자 대기(-517), RET는 그 밖의 첫 실패와 첫 성공이다. 중복은 생략한다. DSI_HOST, PANEL_REGISTER, FRAME_WAIT, DWC3_PROBE, USB_CONFIGURED, INIT_TRY, INIT_EXEC 및 각 MOUNT 표식은 따로 판정한다.
* 이미 확보한 LogKit의 E470S-logs.tar와 E470S-logs.sha256을 같은 폴더에 두고, 압축을 푼 패키지 루트에서 Python 3으로 아래 명령을 실행하면 원본 변경 없이 판독한다. 사용자 로그는 이 배포 ZIP에 넣지 않았다. 이 표는 BOOT6 전용이다.

```text
python tools/read_boot6.py E470S-logs.tar
```

## 경계와 회귀

기존 BOOT5와 같은 조건에서만 예약한다. 0x10000000 이상 0x10200000 미만의 전체 구간이 비어 있어야 하며 DT 식별자, sec_log와 sec_dbg 인자, LOGM이 필요하다. 위치 필드는 0x10000004의 4바이트, 데이터는 0x10000008 이상 0x10100008 미만이다. 로그 다음 sec_dbg와 정렬 여유에는 쓰지 않는다. 32비트 커서 포화 시 새 기록을 포기한다. 기존 링은 감기면 오래된 내용을 대체하며 TWRP는 마지막 512 KiB까지 복사한다. 새 표식은 잠금 경합 시 생략한다. 기록 비용이 타이밍에 영향을 줄 수 있다.

전체 869개 중 BEGIN 뒤 846개에 짧은 진입·반환 표식을 사용한다. 실제 ARM 반복문 본문을 사용하고 대상 함수의 반환을 모의한 한 회차에서 BEGIN 및 PANIC_REG 포함 10,268바이트였다. 이 수치는 추가 보드 표식과 다른 부팅 로그를 제외한다. 실제 846개 장치 초기화가 성공했다는 의미는 없다.

ARMv7 명령어 시험에서 네 DT 선택, 메모리 매핑, 리커버리의 복사 루프 및 기록 경계를 확인했다. IRQ, 타이머, 락, CPU 활성화, 전원 공급과 장치 열거 등은 일부 대체했다. 실제 Krait, 모뎀, 펌웨어, 전원 보존과 디스플레이는 모델링하지 않았다. 기존 return_address.c의 unwind tables 경고가 남아 있다.

재현은 저장소의 tools/testing/e470s/BOOT5-ko.md 절차에서 pack_magma.py의 입력을 배포 BOOT5로 바꾼다. check_boot_ring.py에 --boot5-log 및 --slot-table을 추가한다. 각 LOG 인자는 해당 원본 체크섬 쌍이 있는 로컬 디렉터리다.

```sh
T=tools/testing/e470s
python3 -B "$T/pack_magma.py" "$BOOT5" "$OUT" "$TRIAL"
python3 -B "$T/check_arm_entry.py" "$BOOT3" "$LEEG" "$TWRP" "$TRIAL"
python3 -B "$T/check_boot_ring.py" "$OUT" "$TRIAL" "$LEEG" "$TWRP" "$LOGKIT" "$OLD" "$RECENT" --normal-log "$NORMAL" --boot4-log "$CLEAN" --leeg-build "$OUT34" --boot5-log "$LOG5" --slot-table initcalls.tsv
```

source의 bundle과 mbox는 00c9b49f 이후 같은 두 커밋이다. 기존 BOOT5 소스를 복원한 뒤 한 방식만 사용한다. 전체 파일 해시는 SHA256SUMS.txt에 있다.
