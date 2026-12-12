# SHV-E470S MagMa PCE 3.10.84 BOOT4

## 확인된 경계

전원 유지 수집본의 TAR SHA-256은 fb2d0dc61d2438eca31c4b02c89901c8dd8d878b4cffe531933bb2462a6aa151이다. 동봉 해시와 일치한다. last_kmsg는 170,534바이트다. 첫 Linux 배너는 TWRP의 3.4다. 1,798행부터 2,767행까지 일반 부팅 5회에서 각각 DT 업데이트 완료, sec_log 및 sec_dbg가 들어 있는 명령행 일부, UART 비활성화 메시지와 Booting Linux를 확인했다. 각 구간 뒤에는 다음 SBL과 warm reset 값 0xa0이 있다. 이 값만으로 재시작 원인을 판정하지 않았다.

로더가 읽은 정렬 크기 9,660,416바이트와 램디스크 2,275,852바이트는 BOOT3과 일치한다. BOOT4도 정렬하면 같은 크기다. 로더 크기로는 실행 SHA나 선택된 DT를 구별할 수 없다. 일반 부팅의 3.10 배너, E470D1, 패닉 추적이 없다. 커널 진입 여부, 패널 등록·첫 프레임, USB, init 및 마운트 성공 여부가 모두 미확인이다. TWRP에서 보인 저장장치 오류는 이번 변경의 근거로 쓰지 않았다.

## 수정과 근거

* BOOT3의 arch/arm/boot/compressed/misc.c는 do_decompress 직전에 문자열을 보낸다. arch/arm/mach-msm/Kconfig의 DEBUG_LL 선택으로 DEBUG_MSM8974_UART와 고속 UART가 켜졌다. DEBUG_LL_UART_NONE도 설정돼 있으나 실제 바이너리는 0xf991e000의 장치에 접근한다.
* arch/arm/mach-msm/include/mach/uncompress.h의 putc는 SR(+0xa4) 비트 0x08이 없으면 ISR(+0xb4) 비트 0x80을 무제한 기다린다. BOOT3 zImage 오프셋 0x8e8의 읽기 명령으로 돌아가는 분기를 확인했다. 두 비트가 모두 0인 모형에서 재배치된 PC 0x012abc48, ISR 읽기 1,024회 시점에 시험을 중단했다. UART 쓰기 0회, 시작 주소에는 여전히 원래 zImage가 있었다. 즉시 응답과 지연 응답에서는 모두 압축이 풀렸다. 로더의 Disable uart 문구는 레지스터 실측이 아니므로 현장 원인으로 단정하지 않는다.
* a449831c는 jactivelteskt_defconfig의 저수준 디버그 UART를 끄고 버전을 바꾼다. 이로 인해 EARLY_PRINTK도 빠진다. 일반 HSL, Bluetooth UART8, E470D1, 화면, 온도·전압·워치독 설정 및 저장장치 경로를 유지한다. 부팅 가능한 3.4와 원본 TWRP도 ARM 재생 중 이 디버그 장치에 접근하지 않았다. 다른 ROM에 재사용할 부분은 보드 설정과 검증이며 RD1은 MagMa 전용이다.

## ARM 실행 결과

아래 값은 물리 주소로 끝 주소는 포함하지 않는다. zImage 시작과 압축 해제 목적지는 모두 0x8000이다. 복사 대상은 압축을 풀기 전에 옮긴 실행 코드와 입력이다.

|이미지|압축|압축 해제 끝|복사 대상|힙 끝|BSS 끝|램디스크 끝|
|---|---|---|---|---|---|---|
|BOOT3|gzip|0x12aabdc|0x12ab400–0x19b5620|0x19c6630|0x1458134|0x222ba0c|
|BOOT4|gzip|0x12aab9c|0x12ab400–0x19b5600|0x19c6608|0x14580f4|0x222ba0c|
|LeeG 5cc10ab0|XZ|0x11da540|0x11dad00–0x16d0140|0x16e1548|0x1875504|0x222f5ca|
|원본 TWRP|XZ|0x11fbb38|0x11fc300–0x17222c0|0x17336d8|0x1894a0c|0x26b0348|

* 선택된 DTB는 0x1e00000부터 최대 0x1e40000까지, 램디스크는 0x2000000부터다. QCDT 전체도 그 사이보다 작다. 각 시점에 사용 중인 압축 입력·출력, 힙, DTB, 램디스크 간 충돌을 재현하지 못했다. BSS 초기화는 압축 해제 코드에서 돌아온 뒤다. BOOT3과 BOOT4의 DTB, RD1 및 헤더 인자는 동일하다. 3.4와 3.10은 QCDT v1, 원본 TWRP는 v2다.
* Unicorn 2.1.4 ARMv7 Cortex-A15 모형에 실제 zImage와 DTB 및 램디스크를 배치했다. 압축 해제 결과를 호스트에서 별도로 푼 Image와 바이트 단위로 맞췄다. 커널의 MIDR 읽기 직후에만 복구 로그의 CPU ID 0x512f06f0을 주입했다. 가상 LK의 초기 r0=0, r1=0xffffffff, r2=0x1e00000 중 r1은 시험값이다. 원본 DTB에는 로더가 덧붙인 런타임 속성이 없다.
* 실제 ARM 코드가 만든 페이지 테이블과 MMU 전환을 거쳐 가상 주소 0xc1000260에서 BSS를 지운 뒤 CPU ID·머신 값·DT 포인터가 유지됐다. BOOT4의 네 QCDT 항목에서 모두 start_kernel(0xc1000704) 직전까지 도달했다. r00은 UART 미매핑, r03은 응답 0으로 설정했다. 이 장치에 대한 읽기와 쓰기는 모두 0회였다. 대조군은 0x7e015201/r03에서 실행했다. 실제 Krait, 캐시, 전원, LK 수정 후 메모리와 C 본문 이후의 동작은 모의 범위 밖이다.
* 별도 ARM 검사에서 일반 부팅 로그에 보이는 명령행 246바이트를 네 DT에 적용했다. 예약과 매핑이 성공하고 LOGM이 유효한 조건에서 BEGIN 55바이트가 기록됐다. TWRP 복사 루프는 원문 170,534바이트와 표식을 삽입한 모형 170,589바이트를 각각 정확히 복사했다. 실측 표식은 없다. 이 기록기는 early_initcall 51개 중 23번째라 압축 해제 이전 정지를 볼 수 없다. 확인되지 않은 RAM·저장장치 위치에 새 기록을 추가하지 않았다.

## 재현

ARM EABI GCC 4.8, Python 3, Unicorn 2.1.4를 사용했다. 별도 출력 폴더에서 빌드한다. BOOT3, ROLLBACK, TWRP는 각각 패키지의 이전 시험 이미지, 3.4 부팅 확인본, 원본 복구 이미지 경로다. TRIAL은 새 파일 경로다. 아래의 마지막 검사는 별도 보관한 LogKit 이미지와 원본 TAR·SHA 쌍 세 디렉터리가 필요하다. 개인 로그는 패키지에 실리지 않는다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make O="$OUT" HOSTCC="gcc -fcommon" zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/pack_magma.py" "$BOOT3" "$OUT" "$TRIAL"
python3 -B "$T/check_arm_entry.py" "$BOOT3" "$ROLLBACK" "$TWRP" "$TRIAL"
E470S_ARM_DISPLAY=1 python3 -B "$T/check_driver_logic.py"
python3 -B "$T/check_ice4.py" --arm
python3 -B "$T/check_uart8_probe.py" "$OUT"
python3 -B "$T/check_recovery_diag.py" "$TWRP"
python3 -B "$T/check_framebuffer.py" "$ROLLBACK" "$OUT/arch/arm/boot/dts/qcom" --dtc "$OUT/scripts/dtc/dtc"
python3 -B "$T/check_boot_ring.py" "$OUT" "$TRIAL" "$ROLLBACK" "$TWRP" "$LOGKIT" "$OLDER" "$RECENT" --normal-log "$NORMAL"
```

다음 판별점은 전원 유지 로그에서 E470D1 3.10.84-e470s-dsi-boot4 BEGIN이 실제로 남는지다. 표식이 없으면 예약·매핑·로그 보존 실패도 가능하다. 표식이 있더라도 화면이나 Android 부팅의 성공은 각각 별도 확인이 필요하다.
