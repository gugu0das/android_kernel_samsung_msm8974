# SHV-E470S · MagMa-NX PCE · BOOT8 S1 AO 진단

**시험용은 SHV-E470S-MagMa-3.10-BOOT8-S1-c3b9eec6.img 단 한 개입니다.** 별도 제공한 단독 이미지와 ZIP 최상위의 같은 이름 파일은 바이트까지 같습니다. 전원 정책을 수정하지 않았습니다. 실기기에서 아직 부팅을 확인하지 않았습니다.

|용도|크기 또는 위치|SHA-256|
|---|---|---|
|BOOT8 진단본|10,090,512바이트|abc360a099b6b5d8b52780d44223ea662a7d01aa763daeb1e52190f6b69611d3|
|부팅 확인된 3.4 원복 전용|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|내장된 기존 MagMa RD1 사본|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

## 한 번의 시험과 원복

1. SHV-E470S와 해당 MagMa 환경, 기존 Boot 백업 및 TWRP 진입 수단을 확인합니다. 원복본은 미리 확보합니다. Windows에서 단독 파일은 `Get-FileHash .\SHV-E470S-MagMa-3.10-BOOT8-S1-c3b9eec6.img -Algorithm SHA256`로 확인할 수 있습니다. 이름·해시·기종·대상이 맞지 않으면 중단합니다.
2. TWRP **Install → Install Image → BOOT8 이름의 .img → Boot** 순서로 한 번만 시험합니다. ZIP과 RD1은 설치 대상에서 제외합니다. Recovery·System·Data를 선택하지 않습니다. ROM 교체, Wipe, 포맷은 필요 없습니다.
3. 부팅 전에 실제 Boot 내용을 확인하려면 TWRP Advanced → Terminal에서 아래 읽기 명령의 결과를 위 BOOT8 해시와 대조합니다. 파티션 뒷부분의 여유 공간을 제외한 길이입니다. 명령 오류나 불일치가 있으면 시험을 멈추고 설치 대상과 파일을 확인합니다.

```
head -c 10090512 /dev/block/platform/msm_sdcc.1/by-name/boot | sha256sum
```

4. 멈추거나 재시작되면 가능하면 배터리를 빼지 말고 첫 TWRP에서 Advanced → Boot Logs (MTP)로 E470S-logs.tar와 E470S-logs.sha256을 함께 보존합니다. 마지막 화면, 대략적인 시간, 직접 재시작했는지를 기록합니다. 추가 부팅, 배터리 분리, 원복에 앞서 수집합니다. 로그에 기기 정보가 포함될 수 있습니다.
5. 원복이 필요한 경우에만 같은 Install Image에서 rollback 폴더의 3.4 파일을 **Boot**에 사용합니다.

## 이번에 진단만 추가한 근거

BOOT7 faaf8056의 사용자 확인과 회수 로그에서 P7_BUILD, 임시 요청 목록 잠금 및 printk 완료, L12 3→2, S2 Corner 6→5와 두 핸들의 put 완료를 확인했습니다. 2,028행 P7_S1_USERS_PRE=1과 2,030행 P7_S1_DIS_IN 뒤 2,031행에 SBL이 시작됐습니다. 사용자가 검은 화면에서 수십 초 기다린 후 강제 재시작했습니다. 패닉, 자동 리셋, S1 전원 차단, RPM 응답 대기 중 어느 것도 이 기록만으로 확정할 수 없습니다. DIS_IN은 호출 직전 표식입니다.

Qualcomm 커밋 63cb7b5b406은 부트로더가 사용한 클럭의 전원 요구를 드라이버가 인계하기 전까지 vdd_mem에 S1 AO의 초기 요청을 둡니다. 후속 2b975260381은 acpuclk를 clock-krait로 교체하며 네 kraitN_mem-supply 참조를 제거했습니다. 두 트리의 Krait 드라이버는 CPU별 전원과 L2·HFPLL 전원을 가져오지만 이 네 공급자를 직접 요청하지 않습니다. 메모리 대역폭 요청은 레귤레이터의 활성 요청을 증명하지 않습니다. 초기 요청 자체를 빼도 안전하다는 실측 근거가 없어 생성과 해제를 모두 유지했습니다.

**최종 DT의 네 조합**은 r00·r03 각각에 0x7e015201과 0xb8015201을 적용합니다. PM8841 smpb 1의 세 논리 공급자는 양쪽 모두 675,000~1,050,000µV 범위이고 항상 켬 강제 설정은 없습니다.

|공급자|사용 범위|부팅 확인 3.4 5cc10ab0|3.10 BOOT7과 BOOT8|
|---|---|---|---|
|S1|활성 및 절전, set 3|MSS vdd_mx, WCNSS pronto-vddmx|활성 DT에서 MSS vdd_mx만 참조|
|S1 AO|활성, set 1|활성 supply 직접 참조 없음|자기 proxy 하나, 초기 1,050,000µV와 enable|
|S1 SO|절전, set 2|초기 675,000µV|동일|

DT 연결은 시점별 요청을 보장하지 않습니다. 3.10 drivers/soc/qcom/pil-q6v5-mss.c의 핸들 획득과 pil-msa.c의 모뎀 시작·종료 시점 요청은 별개입니다. 비활성 WCNSS 참조를 복원하지 않았습니다. 3.4 arch/arm/mach-msm/rpm-regulator-smd.c와 3.10 drivers/regulator/rpm-smd-regulator.c 모두 rpm_vreg_aggregate_requests에서 같은 자원의 활성과 절전 요청을 분리해 합산합니다. 사용 횟수 1은 S1 AO 한 공급자의 표본입니다. 합산 enable도 하드웨어 실측값과 다릅니다.

## 기록 판독

압축을 푼 폴더에서 Python 3로 `py -3 tools/read_boot8.py E470S-logs.tar`를 실행할 수 있습니다. SHA-256과 수집 길이를 확인합니다. 모듈 호환을 위해 배너는 3.10.84-e470s-dsi-boot6을 유지합니다. **P8_BUILD**가 BOOT8 세션 식별자입니다. 기존 P7_ 표식은 같은 의미로 재사용합니다.

|마지막으로 확인한 구간|의미|
|---|---|
|P7_S1_DIS_IN → P8_CORE_LOCK_IN → P8_CORE_LOCKED|해제 호출 직전, 공급자 mutex 시도, 획득 후 잠금 안의 use_count|
|P8_PROVIDER_IN → P8_RPM_LOCK_IN → P8_RPM_LOCKED|실제 disable 경로 진입, RPM 자원 잠금 시도와 획득. 네 DT 모두 allow-atomic 속성이 없어 기본 mutex 경로입니다.|
|P8_ACTIVE_EN / P8_SLEEP_EN|S1 AO 해제 요청을 반영해 합산한 활성·절전 소프트웨어 enable. 값이 바뀌지 않으면 전송을 생략할 수 있습니다.|
|P8_A_SEND_IN → P8_A_ACK_IN → P8_A_ACK_RET|활성 전송 직전, send가 돌려준 메시지 ID, wait_for_ack 반환값입니다. S 접두사는 절전 요청입니다.|
|P8_AGG_RET → P8_PROVIDER_RET → P8_CORE_RET → P8_CORE_UNLOCKED|합산 처리 결과, 공급자 반환, 코어 내부 처리 반환, mutex 해제 완료입니다.|
|P7_S1_DIS_RET → P7_S1_VOTE_RET → P7_S1_PUT_OUT → P7_DONE|핸들 해제 반환, 임시 전압 요청 철회 결과, put 완료와 전체 정리 완료입니다.|
|-362=0 → +363 → P7_SYNC_DONE → INIT_EXEC rc=0 → PID1_MOUNT|초기화 함수 반환, 다음 함수, 동기화 완료, /init 실행 성공과 PID 1의 mount 호출을 구분합니다.|

drivers/soc/qcom/rpm-smd.c에서 일반 send는 전송 mutex를 사용하고 wait_for_ack는 유효한 대기 항목이 있으면 별도 mutex와 wait_for_completion을 사용합니다. ID 0은 오류이고 1은 대기 생략 경로입니다. ACK_IN 하나로 실제 응답 정지나 하드웨어 전송을 단정할 수 없습니다. 정상 전송의 ACK_RET=0도 물리 전압 측정은 아닙니다. 예외 경로의 반환과 오류를 원래대로 전달하며 대기 시간과 보호 동작은 그대로입니다.

호출 범위는 늦은 초기화 때 S1 AO를 해제하는 같은 태스크와 장치로 한정했습니다. 비차단 로그가 경합하면 표식이 빠질 수 있고 기록 자체가 타이밍에 영향을 줄 수 있습니다. **진행 기준**은 개별 반환값에 오류가 없고 -362=0과 +363 이후가 확인되는 것입니다. Android 부팅 성공은 화면·사용자 공간·실제 부팅 완료를 따로 확인합니다. 첫 프레임 미확인, USB 미감지, 물리 전원 동작은 별도입니다.

## 재현과 검증 한계

기준 374664a59edc047fb6963b33120a2040d11c19d8 위에 커널 변경 c3b9eec6c26039f0beda74bc2c1179003cf55fc5를 적용했습니다. ARM GCC 4.8과 jactivelteskt_defconfig로 zImage, modules, 두 DTB를 빌드했습니다. BOOT7과 같은 HOSTCC="gcc -fcommon", KCFLAGS=-g0, KAFLAGS=-g0를 사용해 ELF DWARF를 생략했습니다. 기존 return_address.c의 unwind 경고가 있습니다. 빌드 설정 및 17개 모듈의 vermagic과 7,698개 심볼 CRC가 같았습니다.

check_boot7_image.py에 6A, 6C, 3.4, 후보, 빌드 디렉터리와 --boot7 기존이미지 --entry를 전달했습니다. check_boot_ring.py의 --boot5-log 시험에서 check_s1.py를 실행했습니다. 각 DT별 11가지 가상 상태에서 실제 ARM 레귤레이터 코드와 합산 경로를 실행했습니다. 잠금과 실제 RPM 전송·응답은 모의로 대체했습니다. 실제 교착, RPM 펌웨어, 물리 전원, 열 상태, 실기기 부팅은 검증하지 못했습니다. 전압표·클럭·열 보호·워치독·RD1·ROM과 리커버리를 바꾸지 않았습니다.
