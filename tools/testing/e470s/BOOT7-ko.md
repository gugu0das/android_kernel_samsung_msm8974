# SHV-E470S · MagMa-NX PCE · BOOT7 전원 요청 진단

**시험 후보는 BOOT7-PROXY/boot.img 하나입니다.** 6C에서 마지막으로 기록된 초기화 함수의 진행과 반환을 확인합니다. 실기기 부팅, 화면, USB, 리셋 원인은 미확인입니다. 전원 해제 동작과 보호 조건을 유지했습니다.

|용도|ZIP 안 파일|SHA-256|
|---|---|---|
|시험|BOOT7-PROXY/boot.img|2525f19f7b1b7fdb2953fc0665883952f4d5e967708c410cad7d4c46adb32d37|
|부팅 확인된 LeeG 3.4 원복용|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|6C에서 그대로 가져온 RD1 사본|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

## 한 번만 시험하는 방법

1. SHV-E470S와 해당 MagMa 환경인지 확인하고 기존 Boot 백업, TWRP 진입 수단과 원복 파일을 먼저 확보합니다. ZIP을 풀고 폴더에서 PowerShell로 `Get-FileHash .\BOOT7-PROXY\boot.img -Algorithm SHA256`을 실행해 위 값과 대조합니다. 해시나 대상이 다르면 중단합니다.
2. TWRP에서 **Install → Install Image → BOOT7-PROXY/boot.img → Boot**를 확인해 한 번만 시험합니다. ZIP 자체나 RD1을 따로 설치하지 않습니다. Recovery·System·Data 선택, ROM 교체, Wipe와 포맷은 필요 없습니다.
3. 정지 또는 재시작 시 가능하면 배터리를 빼지 말고 첫 TWRP 진입에서 **Advanced → Boot Logs (MTP)** 로 기록을 보존합니다. 추가 부팅이나 배터리 분리는 로그를 바꿀 수 있습니다. `E470S-logs.tar`와 `E470S-logs.sha256`을 한 폴더에 함께 보관하고 사용한 이미지 이름을 남깁니다. 원본 로그에 기기 정보가 포함될 수 있습니다.
4. 원복이 필요하면 기록 보존 후 **Install Image → rollback/3.4-5cc10ab0-boot.img → Boot**를 사용합니다. 두 이미지를 연속으로 설치하는 절차는 없습니다.

## 판독

Windows에 Python 3가 있으면 압축을 푼 폴더에서 `py -3 tools/read_boot7.py E470S-logs.tar`를 실행합니다. 두 파일의 SHA-256과 수집 길이를 확인합니다. 모듈 호환을 위해 배너는 6C와 같은 `3.10.84-e470s-dsi-boot6`입니다. `P7_BUILD`가 없는 구간은 이 판독기가 BOOT7로 분류하지 않습니다. 표식은 세션 구분용이며 이미지 해시를 인증하지 않습니다.

|기록|판독 기준|
|---|---|
|+362 → P7_LOCK_IN → P7_LOCKED|호출 직전 → 목록 잠금 시도 → 잠금 후. +362 하나만으로 함수 내부 실행 여부는 알 수 없습니다.|
|P7_PRINT_IN → P7_PRINT_OUT|목록이 있을 때 기존 pr_info를 호출한 전후입니다. 일반 printk 출력 전체가 이 영속 기록에 복사되지는 않습니다.|
|P7_L12, P7_S2, P7_S1|각각 PM8941 L12, PM8841 S2 Corner, PM8841 S1 AO입니다. 등록 성공 순서에 따라 출력 순서가 달라집니다.|
|USERS_PRE → DIS_IN → DIS_RET → USERS_POST|해당 공급자의 use_count 표본, disable 직전, 반환 코드, 이후 표본입니다. 2→1이면 같은 공급자에 요청이 남은 정황입니다. 1→0 하나만으로 실제 전압이나 물리 전원 차단은 판정할 수 없습니다.|
|VOTE_IN → VOTE_RET|S2와 S1의 기존 임시 전압 요청 철회 전후입니다. 음수는 오류입니다. S2의 7은 코너 번호입니다.|
|PUT_IN → PUT_OUT|반환값이 없는 regulator_put의 전후입니다. 0은 성공 상태 코드가 아닙니다.|
|P7_UNLOCK_IN → P7_DONE → -362=0 → +363|잠금 해제 직전, 해제 후, 호출 반환, clock_late_init 진입 직전입니다. 개별 오류가 있어도 바깥 함수는 0을 반환할 수 있습니다.|
|CALLS_OUT → P7_SYNC_DONE → INIT_TRY → INIT_EXEC|기본 호출 종료, 비동기 초기화 동기화 완료, /init 실행 시도와 do_execve 결과입니다.|
|PID1_MOUNT|사용자 주소 공간의 PID 1이 mount에 들어왔습니다. 성공 여부는 MOUNT_SYSTEM·MOUNT_DATA·MOUNT_CACHE의 반환값으로 따로 확인합니다. Android 부팅 완료 여부도 별도입니다.|

표식은 기존 예약 영역의 경계 검사와 비차단 쓰기를 사용합니다. 잠금 경합이나 재시작으로 일부 기록이 빠질 수 있습니다. 마지막 행 단독으로 원인이나 패닉 여부를 판정하지 마세요.

## BOOT6C에서 확인한 사실

* 사용자가 6C를 사용했다고 확인했습니다. TAR SHA-256은 d3e9866e84a95d384bc4212553c947e5fdba938c358da313768facf42aa0e9af입니다. 28,569바이트, 2,186행 중 999행 -17b=0, DSI_HOST=0, PANEL_REGISTER=1(로고 유지 플래그), DSI_RET=0 및 -19(컨트롤러 구분 불가), SPLASH_IMPORT=0이 남았습니다. 첫 프레임과 USB, /init, 패닉 진입은 확인되지 않았습니다.
* 018부터 361까지 842개가 반환했습니다. 1987행 -361=0 다음 1988행 +362 이후 1989행은 SBL입니다. 6C ARM 슬롯 0xc1159a34가 가리키는 함수는 0xc102ba98 regulator_proxy_consumer_remove_all입니다. mutex_lock 호출은 0xc102baa4, 조건부 printk는 0xc102bad0, 각 요청 해제는 0xc102bae4, mutex_unlock은 0xc102baf8에 있습니다. 34f regulator_init_complete와 351 deferred_probe_enable_fn은 앞선 호출입니다.
* 두 보드와 두 칩 ID에서 3.4와 3.10의 활성 RPM 공급자를 phandle로 추적했습니다. 동일 이름의 비활성 QPNP L12 노드는 제외했습니다. L12는 두 세대 모두 DSI0 vddio에 연결됩니다. 3.4와 3.10의 drivers/video/msm/mdss/mdss_dsi.c에서 로고 유지 시 패널 전원 요청 경로가 있지만, 현재 상태에 따른 조기 반환이 가능하고 +362에서 보유 중인지 알 수 없습니다.
* S2 Corner는 양쪽의 MDP vdd-cx에서 참조합니다. mdss_mdp.c에서 선택적으로 가져오며 3.10 GCC·MMSSCC·LPASSCC 등도 vdd_dig를 참조합니다. drivers/clk/qcom/clock.c의 update_vdd는 레벨에 따라 요청을 바꿉니다. 참조와 순간 사용 횟수는 다릅니다.
* S1 AO를 직접 가리키는 활성 supply는 3.4에서 없고 3.10에서는 자기 proxy뿐입니다. 같은 RPM 자원의 S1·S1 AO·S1 SO를 3.4 arch/arm/mach-msm/rpm-regulator-smd.c와 3.10 drivers/regulator/rpm-smd-regulator.c의 rpm_vreg_aggregate_requests가 활성·수면 요청별로 합산합니다. 단일 핸들의 카운트는 공유 자원의 최종 상태를 보여주지 않습니다.
* 3.10은 drivers/regulator/core.c와 proxy-consumer.c에서 등록에 성공한 요청만 목록 맨 앞에 넣습니다. 해제 순서는 최종 DT 순서로 고정되지 않습니다. 3.4와의 차이만으로 필수 요청 누락은 입증되지 않았습니다. 정책 수정, 강제 유지, 전압·클럭·열 보호·워치독 변경은 없습니다.

## 검증 범위

6C c7c25bf442e7b0b59c9eb8df8988701fbd57d27c 이후 검증 도구 커밋 ec8fe4553b669617645fa351f49a667a8ca70cd1 위에 진단 커밋 faaf8056d31d01946c695446f41e8c2a91c05ab2를 적용했습니다. ARM GCC 4.8, jactivelteskt_defconfig, HOSTCC="gcc -fcommon", KCFLAGS=-g0 KAFLAGS=-g0로 zImage, modules, r00·r03 DTB를 빌드했습니다. 작업 공간 제약으로 ELF의 DWARF 디버그 정보를 생략했습니다. 내장 설정, 모듈 버전과 심볼 CRC를 6C와 비교했습니다. 모듈은 해시만 수록했습니다.

check_boot7_image.py는 6A, 6C, 원복본, 후보 boot.img, ARM 빌드 디렉터리 순서로 받아 --entry로 호출합니다. check_boot_ring.py의 --boot5-log 모드에서 check_proxy_release.py를 함께 실행합니다. 실제 ARM 초기화 순회와 해제 코드, use_count 처리, /init 분기와 mount 진입, 예약 경계와 리커버리 읽기를 검사했습니다. 목록과 태스크는 가상으로 만들었고 잠금·printk·장치 제어·전압 요청·put·exec·경로 복사를 대체했습니다. 실제 PMIC, 병렬 실행, 화면, USB, Android 동작을 이 시험으로 검증할 수 없습니다.
