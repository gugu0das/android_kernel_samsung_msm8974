# SHV-E470S MagMa PCE 3.10.84 DSI-BOOT3 검토 기록

## 두 수집본에서 확인한 범위

수집 TAR와 동봉한 SHA-256을 각각 대조했다. 두 파일의 이름은 같다. 개인 식별 정보가 있어 원문은 배포 파일에서 제외했다.

|수집본|확인한 기록|판정|
|---|---|---|
|이전 2ba67044… / 524,288바이트|3.4 복구 세션 말미에 SysRq remount, mmcblk0p25 저널 갱신 -5, recovery 재시작 0x77665502. 뒤이은 LK 전원 사유 0x20040|3.10 실행 증거 없음|
|최근 a413986e… / 7,586바이트, 193줄|29행 LOGM, 108~126행 패널 전원·ID 50 10 10·레인 검사 성공, 158행 RECOVERY BOOTING, 185행 복구 명령행, 187행 램디스크 6,992,310바이트, 189행 continuous splash 유지, 193행 Booting Linux|해당 복구 진입의 SBL/LK만 확인. 3.10 배너와 E470D1 없음|

최근 전원 사유 0x40, is_reboot_case=0, reset_reason=0x0만으로 직전 Linux의 종료 원인이나 RAM 보존 여부를 알 수 없다. warm_reset 문구도 별도 재부팅 원인 코드로 쓰지 않았다. /proc/last_kmsg 수집 상태는 OK이며 pstore는 NOT_MOUNTED다. BOOT2에서 CONFIG_PSTORE는 꺼져 있다.

두 수집본의 splash Partition invalid와 SPMI 오류 뒤에도 LK의 레인 검사가 성공했다. 화면 깨짐은 화면 인계 경로 조사에 사용했다. 3.10의 DSI 호스트, 패널 등록, 첫 프레임, USB, init 실행, system/data/cache 마운트, 패닉 발생 여부와 실행 SHA는 모두 미확인이다.

## 초기 로그가 보이는 조건

* BOOT2 헤더와 5cc10ab0의 명령행은 같다. console=null, androidboot.hardware=qcom, user_debug=31, msm_rtb.filter=0x3F, androidboot.bootdevice=msm_sdcc.1이다. BOOT3도 같다. 네 QCDT 항목 모두 /chosen은 비었고 /memory/reg는 0,0이다. 복구 이미지 헤더에도 sec_log와 sec_dbg가 없다.
* 복구 LK E470SKSUCOH1이 출력한 최종 명령행에서만 sec_log=0x100000@0x10000008 및 sec_dbg=0x80000@0x10100008을 확인했다. 정확히 대응하는 삼성 LK의 일반 부팅 소스나 최종 인자는 확인하지 못했다. sec_rev 6과 모델 7e015201, 네 후보 열거는 확인했지만 실제 선택 행은 없다. REV06을 r03으로 단정하지 않았다.
* arch/arm/kernel/setup.c의 setup_machine_fdt 우선 경로에서 devtree.c와 drivers/of/fdt.c가 /chosen/bootargs를 최대 1,023바이트로 복사한다. CONFIG_CMDLINE은 빈 문자열이다. CONFIG_ATAGS=y이나 ARM_APPENDED_DTB는 꺼져 있어 압축 해제 단계의 ATAG 병합을 기대할 수 없다. FDT 없이 인자만 파싱해도 기록용 보드 검증을 통과하지 못한다.
* parse_early_param 이후 arch/arm/mm/init.c에서 플랫폼·FDT·CMA 예약 후 e470s_diag_reserve가 실행된다. 고정 DT 예약 끝은 각각 0x05100000, 0x0da00000, 0x0ff00000이다. 런타임 할당·메모리 구멍은 별도다. 예약 범위 [0x10000000,0x10101000)는 4 KiB 단위다. 기록은 앞 8바이트 헤더의 위치 필드와 그 뒤 1 MiB 내에서만 한다. 마지막 페이지의 sec_dbg 시작 부분은 쓰지 않는다.
* drivers/soc/qcom/e470s_bootdiag.c는 예약 시점에 표식을 쓰지 않는다. init/main.c의 smp_prepare_cpus 이후, smp_init 전 early_initcall 51개 중 23번째에 e470s_diag_init이 실행된다. 매핑과 LOGM을 확인하고 BEGIN을 시도한 다음 패닉 알림을 등록한다. 그보다 이른 중단이나 매핑 실패는 이 경로로 확인할 수 없다.

|실제 ARM 코드에 넣은 모의 조건|관측한 결과|
|---|---|
|헤더만 전달, 인자 누락·중복·표기 변경·잘림, FDT 없음, 잘못된 호환명 또는 가상의 rev 6|예약하지 않음|
|예약 영역 충돌·끝 페이지 누락·예약/제거 실패|기록 없음. 제거 실패 시 예약 원복|
|두 정상 인자, 보드 2종 × r00/r03, 정상 메모리와 LOGM|각각 BEGIN 55바이트 기록|
|매핑 실패·매직 불일치·32비트 위치 초과|기록 0바이트|
|TWRP 위치 7,586, 앞에 LK 기록만 있음|수집본과 바이트 단위 일치|
|동일한 앞부분과 위치, 위치 뒤에 이전 표식 잔존|역시 동일. 위치가 실제로 초기화됐는지는 미확인|
|현재 위치 안에 BEGIN 55바이트와 LK 기록이 앞뒤로 공존|7,641바이트에 표식 확인|
|위치 1 MiB + 7,586 또는 512 KiB 이상|524,288바이트 반환. 단순 링 순환으로 7,586바이트가 되지 않음|

원본 복구와 LogKit의 커널 바이트는 동일하다. [삼성 3.4 printk.c](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/kernel/printk.c#L254-L269)의 sec_log_save_old와 배포 TWRP ARM 복사 루프는 LOGM, +4 누적 위치, +8 데이터, min(위치, 512 KiB) 규칙과 일치한다. 상태를 재구성해 복사 루프에서 할당만 대체했다. 실제 부트로더가 이전 데이터를 보존했는지 또는 누구에 의해 위치가 바뀌었는지는 판별되지 않는다. 따라서 인자·예약·기록 코드는 그대로 두었다.

## 화면 경로 수정과 대조 근거

1. 68d5bbef의 [삼성 대조 경로](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/drivers/video/msm/mdss/mdss_mdp_overlay.c#L1079-L1159)는 ctl을 검사하며 attach/start 실패 시 PM 참조를 반환한다. 3.10은 일부 실패에서 참조가 남았다. 이 트리의 __pm_runtime_resume은 실패 전에도 usage_count를 올린다. 재개 실패에는 put_noidle, 이후 실패에는 취득한 참조만 put한다. idle-PC 명령 패널과 성공 시의 소유권을 구분했다.
2. c636e98b에서 JACTIVE 인계 오류 뒤 재시도를 고쳤다. [Nexus 5 계열의 인계 구현](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/499a7d7d033a4714f6fab82d42dcd17ead213197), [CAF의 VSYNC 대기](https://github.com/cancro-dev/CAF_MSM8974_Kernel-3.10/commit/9bf4224f24513c91f25ece970d89bab1e1930f06), [LG 계열 pan_display의 IOMMU 순서](https://github.com/CAFans/android_kernel_lge_msm8974/commit/6337198c78339133772e2fdb4a1d2a32cfd1db72)를 대조했다. BOOT2의 mdss_mdp_splash_cleanup은 프레임 대기와 정지 오류를 전파하지만 overlay_start가 이미 켠 ctl을 폐기했다. ctl_free는 video_stop을 호출하지 않는다. 다음 kickoff는 ctl이 없으면 -ENODEV이고, 인터페이스 참조가 남은 상태로 재할당하면 -EBUSY가 가능하다. 이제 최초 오류는 전달하고 ctl과 notifier, PM 참조를 유지한다. 기존 화면 정지까지 실패한 경우 다음 호출에서 정지만 다시 시도한다. 실패가 계속되면 버퍼를 보존하고 오류를 반환한다. 새 요청을 자체 생성하지 않는다.
3. c2073269에서 [폴링 시 프레임 이벤트](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/211eff0ad8ba6e2767083e3d6bdef9c1a034bfb1)는 유지했다. IRQ가 이미 완료를 알리고 다른 인터페이스의 상태 비트만 남은 경우 중복 VSYNC 콜백을 보내던 조건을 해당 인터페이스 마스크로 좁혔다. 이 수정과 PM 오류 처리는 공통 MDSS 코드에도 적용된다.

[LG 계열의 MDP LUT 읽기 순서 수정](https://github.com/CAFans/android_kernel_lge_msm8974/commit/0f6d7ddfa75b38c1c69b858d82f3e75fd47b7fd2)은 이미 들어 있다. DSI 클럭·offlock·L2 정책·전압·열·워치독·USB·스토리지는 변경하지 않았다. [삼성 mmc_queue_suspend](https://github.com/gugu0das/android_kernel_samsung_msm8974/blob/54ec8a5e8bac69f5bf0629abd61ab0e284f3a839/drivers/mmc/card/queue.c#L472-L508)의 종료 시 대기 요청을 -EIO로 끝내는 분기가 이 3.10의 같은 함수에는 없다. TWRP에서 관측한 오류의 원인과 저장장치 건전성은 이 비교로 판정할 수 없다.

## 재현과 한계

ARM EABI GCC 4.8, 호스트 C 컴파일러, Python 3, Unicorn을 사용했다. 저장소 루트에서 아래 명령을 실행한다. 마지막 두 인자는 각각 동봉 SHA-256 파일과 TAR를 보존한 이전·최근 폴더다. 리커버리 인자는 TAR에서 추출한 원본과 LogKit의 recovery.img다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make O="$OUT" HOSTCC="gcc -fcommon" zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
E470S_ARM_DISPLAY=1 python3 -B "$T/check_driver_logic.py"
python3 -B "$T/check_ice4.py" --arm
python3 -B "$T/check_uart8_probe.py" "$OUT"
python3 -B "$T/check_recovery_diag.py" "$TWRP"
python3 -B "$T/pack_magma.py" "$BOOT2" "$OUT" "$TRIAL"
python3 -B "$T/check_boot_ring.py" "$OUT" "$TRIAL" "$ROLLBACK" "$TWRP" "$LOGKIT" "$OLDER" "$RECENT"
```

화면 회귀는 실제 C 함수를 추출해 전원·레지스터·이벤트의 응답을 모의했다. 로그 검증은 패키지에서 푼 실제 커널의 함수와 System.map을 쓴다. 메모리는 1 GiB 모형이고 IRQ 잠금·매핑·일부 추적·알림 등록은 대체했다. 전체 SoC나 실기기 부팅을 재현하지 않았다. 이 세 결함이 현장 증상과 연결됐다는 증거는 없다.
