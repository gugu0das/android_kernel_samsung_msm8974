# SHV-E470S MagMa PCE 3.10.84 BOOT5

## 발견한 결함

이 트리에서 추가한 BOOT4의 진단용 메모리 제외 범위가 ARM 저메모리 매핑을 깨뜨릴 수 있었다. 4 KiB 단위로 반올림한 예약이 0x10101000에서 끝났다. 로그 헤더가 8바이트라 1 MiB 경계를 한 페이지 넘었다. 다음 일반 RAM 구간이 0x10101000에서 시작했다.

최종 설정은 STRICT_MEMORY_RWX가 켜진 비 LPAE ARM이다. arch/arm/mm/mmu.c의 map_lowmem은 해당 구간을 MT_MEMORY_RW로 넘긴다. 이 형식은 prot_sect만 갖고 prot_l1은 0이다. create_mapping은 주소 또는 길이가 섹션에 맞지 않으면 그 구간 전체를 건너뛴다. 실제 BOOT4 ARM 코드에서 경고 형식 문자열과 인자 0x10101000, 0xd0101000을 확인했다. 가상 주소 0xd0200000의 L1 항목이 비어 있었고, 초기 할당 메모리를 처음 사용하는 주소에도 유효한 항목이 없었다. 이 결과는 모의 시험에서 얻었다. 실기기 덤프에는 해당 커널 경고가 없다.

같은 ARM 이미지를 패키지 헤더의 명령행만으로 실행한 대조 시험에서는 진단 영역이 예약되지 않았고 해당 매핑이 정상이었다. 이 대조 시험은 가상 메모리에서만 했다.

|비교한 항목|3.4|BOOT4 및 90885109|4d558ae2|
|---|---|---|---|
|가상 0xd0200000의 L1 값|0x1021141e|0x00000000|0x1021141e|
|1 GiB 모형의 첫 상위 RAM 접근|0xf8dfffc0|0xe97fff60|0xe97fff60|
|해당 접근의 L1 값|0x38d1141e|0x00000000|0x2971141e|
|2 GiB 모형의 0xf79fff60 L1 값|검사 대상 밖|0x00000000|0x3791141e|

3.10에서 처음 확인한 상위 RAM 쓰기 명령은 0xc0341424의 __memzero+0x24다. 초기 메모리 할당을 지우는 이 명령은 새 진단 표식보다 먼저 실행된다. 저메모리 매핑 합격 조건은 두 로그 섹션을 일반 매핑에서 제외하면서 0x10200000 이후와 실제 접근 지점의 올바른 섹션을 유지하는 것이다.

## 변경 범위

* 90885109는 표식 세 개를 추가한다. 이 중간 커밋만 적용한 대조본에서도 매핑 누락이 재현됐다. 대조본 이미지는 배포하지 않는다.
* 4d558ae2는 memblock이 제외할 구간을 ARM SECTION_SIZE 단위로 정렬한다. 최종 범위는 [0x10000000, 0x10200000)이다. 이전보다 일반 메모리에서 1,020 KiB를 더 제외한다. 삼성 3.4와 원본 TWRP 두 DT에 존재하는 [0x06c00000, 0x10200000) 범위 안에 있다. 이 넓은 구간 전체를 3.10에서 제거하지 않는다.
* E470S 호환명, 칩과 보드 ID, 정확한 두 인자, 전체 구간의 가용 여부와 다른 소유자의 예약 여부를 확인한다. 충돌·누락·제거 실패 시 기록을 포기한다. 이미 예약한 뒤 제거가 실패하면 예약을 되돌린다. 저메모리 매핑 전 예약과 제거가 끝나야 한다.
* ioremap 요청 크기는 계속 0x100008바이트다. LOGM을 확인하고 위치 필드와 기존 1 MiB 버퍼에만 기록한다. sec_dbg 및 추가로 제외한 여유 공간에는 쓰지 않는다. 영구 저장소와 부트로더 설정은 바꾸지 않는다. 유효한 매핑은 원래 기록기와 공유하고, 초기 매핑 실패 시 기존 초기화 시점에 다시 시도한다.
* BOOT4와 비교한 최종 설정의 차이는 버전 문자열뿐이다. 화면, 전압, 열 보호, 워치독, RD1, QCDT와 부팅 인자를 보존했다. 보드 진단은 CONFIG_E470S_BOOTDIAG로 구분한다. 다른 ROM에 적용할 때는 부트로더와 예약 메모리 계약, 램디스크를 별도로 검증해야 한다.

## 실행 단계별 비교

|구간|LeeG 5cc10ab0|BOOT4 및 BOOT5|
|---|---|---|
|zImage|XZ, 0x8000에 압축 해제|gzip, 0x8000에 압축 해제|
|초기 MMU|__mmap_switched 0xc1000260, start_kernel 0xc100083c|__mmap_switched 0xc1000260, start_kernel 0xc1000704|
|CPU·기종|setup_processor에서 CPU 표 검색과 cpu_init, setup_machine_fdt에서 MSM8974 선택|동일한 순서로 CPU 표와 기종을 선택|
|DT·ATAG|R2의 DTB를 먼저 검사하고 실패하면 태그 처리|같은 우선순위. 유효한 FDT가 없으면 이 진단의 예약 조건도 충족하지 못함|
|메모리|init_very_early에서 삼성 메모리 구멍 처리, arm_memblock_init, paging_init|early_param에서 로그 인자 확인, 플랫폼·FDT·CMA 예약 후 e470s_diag_reserve, paging_init|
|기록|일반 __setup 처리 후 device initcall의 printk_remap_nocache에서 이전 로그 복사 및 초기 printk 내용 기록|BOOT4는 smp_prepare_cpus 후 early_initcall에서 최초 기록. BOOT5는 vmalloc_init과 early_irq_init 후 같은 영역에 먼저 기록|

BOOT5에서 E470D1 줄은 다음 순서다. 각 표식은 해당 호출이 반환했는지 판단하는 데 쓴다. 주변 장치의 정상 작동까지 입증하지 않는다.

|마지막 표식|확인 범위|
|---|---|
|없음|초기 실행 중단, 예약·매핑·로그 보존 실패가 모두 가능|
|PRE_IRQ|초기 메모리 처리와 early_irq_init을 거쳐 init_IRQ 호출 직전까지 실행|
|IRQ_DONE|init_IRQ가 반환함|
|TIME_DONE|타이머와 시간 초기화 경로에서 time_init이 반환함|
|BEGIN|기존 early_initcall에 도달함. 초기 매핑이 실패했으면 앞 표식 없이 BEGIN부터 나올 수 있음|

## 현장 증거와 한계

사용자가 BOOT4 사용을 확인했다. 16,408바이트 수집본 425줄에서 일반 부팅의 마지막 Booting Linux는 193행이다. 194행은 다음 SBL, 232행은 LK 종료, 233행부터 리커버리 진입이다. 커널의 실행 SHA, 실제 메모리 지도 및 리셋 시점의 CPU 레지스터는 이 파일에 없다. E470D1과 3.10 배너, 패닉 원문도 없다. 실기기 재시작 원인, 패널, USB, init 및 마운트 성공 여부는 미확인이다.

Unicorn 2.1.4에서 패키지의 실제 ARM 코드를 구간별로 실행했다. zImage부터 start_kernel 진입까지는 압축 해제 결과를 독립 디코더와 대조했다. setup_arch부터 bootmem_init 진입까지는 별도 가상 메모리 모형에서 실행했다. Krait MIDR 0x512f06f0을 대입하고 나머지 CPU 기능은 Cortex-A15 모형에 의존한다. 실제 DTB에 로더가 표시한 명령행 246바이트와 램디스크 범위, 시험용 단일 메모리 뱅크를 넣었다. r00/r03과 칩 ID 두 개를 검사했다. 3.10에서 0x7e015201은 1 GiB, 0xb8015201은 2 GiB의 시험값을 사용했다. 이 값은 칩별 하드웨어 규격을 뜻하지 않는다.

페이지 테이블을 소프트웨어로 검사했다. 실패 대조군도 표를 끝까지 확인하려고 에뮬레이터에는 별도로 메모리를 공급했다. 실기기에서 발생할 수 있는 데이터 어보트를 실제 관찰하지 않았다. 개별 기록기 시험은 도달 여부와 구분한다. IRQ·타이머 호출부 시험은 하위 장치 동작을 대체했고 ioremap은 주소 및 PFN 검사를 실행한 뒤 가상 공간 할당과 PTE 설치를 모의했다. printk, 로그 추적, 잠금, 일부 할당, 알림 등록도 모의했다. 실제 TWRP 복사 루프에서 각 표식 뒤에 수집본의 나머지 부트로더 기록을 넣어 복원했다. 이 시험은 하드웨어의 리셋 후 RAM 보존을 보장하지 않는다.

## 재현

별도 O 출력 디렉터리와 ARM EABI GCC 4.8을 사용한다. BOOT3와 BOOT4는 각 이전 시험 이미지, LEEG와 TWRP는 부팅 확인 3.4 및 원본 복구 이미지다. LOGKIT은 기존 로그 수집용 복구 이미지다. OLD, RECENT, NORMAL, CLEAN은 각각 524288·7586·170534·16408바이트의 last_kmsg를 포함하는 체크섬 쌍의 디렉터리다. 원본 개인 로그는 배포하지 않는다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make O="$OUT" HOSTCC="gcc -fcommon" zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/pack_magma.py" "$BOOT4" "$OUT" "$TRIAL"
python3 -B "$T/check_arm_entry.py" "$BOOT3" "$LEEG" "$TWRP" "$TRIAL"
python3 -B "$T/check_boot_ring.py" "$OUT" "$TRIAL" "$LEEG" "$TWRP" "$LOGKIT" "$OLD" "$RECENT" --normal-log "$NORMAL" --boot4-log "$CLEAN" --leeg-build "$OUT34"
E470S_ARM_DISPLAY=1 python3 -B "$T/check_driver_logic.py"
python3 -B "$T/check_ice4.py" --arm
python3 -B "$T/check_uart8_probe.py" "$OUT"
python3 -B "$T/check_recovery_diag.py" "$TWRP"
python3 -B "$T/check_framebuffer.py" "$LEEG" "$OUT/arch/arm/boot/dts/qcom" --dtc "$OUT/scripts/dtc/dtc"
```

대조군은 같은 검증 스크립트에 해당 출력 폴더와 패키지 이미지를 사용한다. 90885109 대조본에만 --expect-page-gap을 추가한다. BOOT4와 중간 대조본의 rejected 표시는 결함 재현에 성공했다는 뜻이다.
