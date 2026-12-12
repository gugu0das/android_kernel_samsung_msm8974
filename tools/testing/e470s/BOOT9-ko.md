# SHV-E470S · MagMa-NX PCE · BOOT9 RPM 응답 진단

**시험용은 SHV-E470S-MagMa-3.10-BOOT9-RPM-40aa367b.img 단 한 개입니다.** 별도 제공한 단독 이미지와 ZIP 최상위의 같은 이름 파일은 바이트까지 같습니다. 전원 정책을 수정하지 않았습니다. 실기기에서 아직 부팅을 확인하지 않았습니다.

|용도|크기 또는 위치|SHA-256|
|---|---|---|
|BOOT9 진단본|10,092,560바이트|0b7a31a8e3e89c5269ded1bf75c7788bd5cf6901164c80ab7bcdbd510c4a7bde|
|부팅 확인된 3.4 원복 전용|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|내장된 기존 MagMa RD1 사본|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

## 한 번의 시험과 원복

1. SHV-E470S와 해당 MagMa 환경, 기존 Boot 백업 및 TWRP 진입 수단을 확인합니다. 원복본은 미리 확보합니다. Windows에서 단독 파일은 `Get-FileHash .\SHV-E470S-MagMa-3.10-BOOT9-RPM-40aa367b.img -Algorithm SHA256`로 확인할 수 있습니다. 이름·해시·기종·대상이 맞지 않으면 중단합니다.
2. TWRP **Install → Install Image → BOOT9 이름의 .img → Boot** 순서로 한 번만 시험합니다. ZIP과 RD1은 설치 대상에서 제외합니다. Recovery·System·Data를 선택하지 않습니다. ROM 교체, Wipe, 포맷은 필요 없습니다.
3. 부팅 전에 실제 Boot 내용을 확인하려면 TWRP Advanced → Terminal에서 아래 읽기 명령의 결과를 위 BOOT9 해시와 대조합니다. 파티션 뒷부분의 여유 공간을 제외한 길이입니다. 명령 오류나 불일치가 있으면 시험을 멈추고 설치 대상과 파일을 확인합니다.

```
head -c 10092560 /dev/block/platform/msm_sdcc.1/by-name/boot | sha256sum
```

4. 멈추거나 재시작되면 가능하면 배터리를 빼지 말고 첫 TWRP에서 Advanced → Boot Logs (MTP)로 E470S-logs.tar와 E470S-logs.sha256을 함께 보존합니다. 마지막 화면, 대략적인 시간, 직접 재시작했는지를 기록합니다. 추가 부팅, 배터리 분리, 원복에 앞서 수집합니다. 로그에 기기 정보가 포함될 수 있습니다.
5. 원복할 때만 같은 Install Image에서 rollback 폴더의 부팅 확인된 3.4 파일을 Boot에 사용합니다. BOOT8을 다시 시험할 필요는 없습니다.

## BOOT8에서 확인한 범위

33,792바이트 TAR의 SHA-256은 89869573dbfa63a733465f7e2323d9564e1ceeed74fa86d4de2beb60d2a4aa03입니다. last_kmsg는 30,434바이트입니다. 00001d4e 세션에서 BOOT7과 같은 초기화 호출 표식 1,685개와 +362를 확인했습니다. L12와 S2는 해제 후 반환했습니다. S1 AO는 단일 사용 상태에서 코어와 공급자 잠금을 획득했습니다. 두 집계값은 0이고 2,048행 P8_A_ACK_IN의 값은 148입니다. 다음 줄은 부트로더입니다.

배포본 ARM의 비원자 경로에서 c0428038은 msm_rpm_send_request 호출, c042805c는 ID 기록, c0428078은 msm_rpm_wait_for_ack 호출, c042809c는 반환 기록입니다. 148은 전송 함수가 돌려준 ID입니다. 실제 대기 진입, ACK 수신, 전원 차단, 패닉, 자동 리셋은 확인되지 않았습니다. 모듈 호환을 위해 커널 버전 문자열의 boot6을 유지했습니다. 시험 구분에는 P9_BUILD를 사용합니다.

## 잠금과 전원 요청

3.10 drivers/soc/qcom/rpm-smd.c에서 송신자는 send_mtx를 잡고 ID를 배정하고 응답 대기 목록에 추가한 다음 SMD에 씁니다. 전송 함수가 이 잠금을 놓은 뒤에야 응답 대기 함수가 호출됩니다. 대기 함수는 목록 잠금을 놓고 별도 RT mutex인 msm_rpm_smd_lock을 잡습니다. 대기 중에는 다른 송신자의 ACK 대기가 이 잠금에서 지연될 수 있습니다. 81dbe1ffdf3에서 대기 스레드의 우선순위 상속을 위해 추가한 잠금입니다.

3.4 arch/arm/mach-msm/rpm-smd.c는 data_ready로 작업 스레드를 깨웁니다. 3.10의 cdff4645fd8은 이를 tasklet으로 바꿨습니다. drivers/soc/qcom/smd.c의 smd_rpm_irq_handler와 소프트웨어 재검사 경로는 handle_smd_irq로 합쳐집니다. SMD_EVENT_DATA는 송수신 포인터 변경에도 발생할 수 있습니다. msm_rpm_notify가 예약하는 data_fn_tasklet과 noirq 폴링 경로 모두 smd_lock_read 아래에서 메시지를 읽습니다. msm_rpm_process_ack는 목록 잠금 안에서 ID를 대조해 오류값과 완료 신호를 전달합니다. 이 수신 경로는 대기자의 RT mutex를 요구하지 않습니다. 같은 잠금의 재귀 진입은 두 경로에서 발견하지 못했습니다.

**최종 DT의 네 조합**은 r00·r03 각각에 0x7e015201과 0xb8015201을 적용합니다. PM8841 smpb 1의 세 논리 공급자는 양쪽 모두 675,000~1,050,000µV 범위이고 항상 켬 강제 설정은 없습니다.

|공급자|사용 범위|부팅 확인 3.4 5cc10ab0|3.10 BOOT8과 BOOT9|
|---|---|---|---|
|S1|활성 및 절전, set 3|MSS vdd_mx, WCNSS pronto-vddmx|활성 DT에서 MSS vdd_mx만 참조|
|S1 AO|활성, set 1|활성 supply 직접 참조 없음|자기 proxy 하나, 초기 1,050,000µV와 enable|
|S1 SO|절전, set 2|초기 675,000µV|동일|

DT 연결은 시점별 요청을 보장하지 않습니다. 3.10 drivers/soc/qcom/pil-q6v5-mss.c의 핸들 획득과 pil-msa.c의 모뎀 시작·종료 시점 요청은 별개입니다. 비활성 WCNSS 참조를 복원하지 않았습니다. 3.4 arch/arm/mach-msm/rpm-regulator-smd.c와 3.10 drivers/regulator/rpm-smd-regulator.c 모두 rpm_vreg_aggregate_requests에서 같은 자원의 활성과 절전 요청을 분리해 합산합니다. 사용 횟수 1은 S1 AO 한 공급자의 표본입니다. 합산 enable도 하드웨어 실측값과 다릅니다.

일반 S1과 AO의 활성 요청 중 enable 최댓값이 0이었습니다. AP 외 다른 주체의 투표, 공유 레일의 물리 상태와 전압은 확인되지 않았습니다. 활성 상태의 명령 전송과 절전 상태의 명령 전송은 구분해야 합니다. BOOT8에서 절전 명령까지 보냈다는 근거는 없습니다.

## BOOT9 판독

TAR와 sha256을 같은 폴더에 원래 이름으로 두고 압축 해제한 키트에서 아래 명령을 실행할 수 있습니다. Python 3 표준 라이브러리만 사용합니다. 별도 분석 없이 두 파일을 함께 전달해도 됩니다.

```
py -3 tools/read_boot9.py E470S-logs.tar
```

|같은 세션의 표식|확인되는 단계|
|---|---|
|P9_BUILD|이번 진단본의 커널 실행|
|P9_QUEUE / P9_QUEUE_FAIL|대기 목록 등록 성공 / 실패. 아직 전송 전입니다.|
|P8_A_ACK_IN|전송 함수가 반환한 ID. 0은 전송 실패, 1은 변경 없는 요청 등의 특수값입니다. 일반 ID는 부팅마다 달라질 수 있습니다.|
|P9_LOOKUP → P9_LOCK_IN → P9_LOCKED|대기자 검색 시작, 검색 성공 후 RT mutex 획득 직전, 획득 직후|
|P9_DATA / P9_TASK|추적 중 첫 채널 통지 / 수신 tasklet 진입. 이 값은 관찰 중인 ID이며 해당 ACK의 수신 증거로 쓸 수 없습니다.|
|P9_RX → P9_MATCH 또는 P9_ORPHAN|같은 ID가 수신 처리에 도달했습니다. MATCH는 목록 일치와 complete 호출 후, ORPHAN은 대응 항목이 없을 때 기록됩니다. 오류 응답도 MATCH가 가능합니다.|
|P9_WOKE → P8_A_ACK_RET|완료 대기와 잠금 해제 통과, 이어서 대기 함수 반환값. 음수는 오류입니다.|
|P9_NO_ENTRY|기존 드라이버의 검색 실패 경로입니다. 이 경로에서는 반환값 0만으로 ACK 성공을 판정할 수 없습니다.|

RX는 송신 함수 반환 전에도 올 수 있습니다. MATCH는 목록 잠금을 놓은 뒤 기록하므로 WOKE보다 늦게 찍힐 수도 있습니다. 다른 요청의 응답은 RX로 기록하지 않습니다. 통지와 tasklet은 부팅 중 각각 한 번으로 제한했습니다. 비차단 기록은 경합 시 누락될 수 있고 계측은 타이밍에 영향을 줄 수 있습니다.

응답 확인 기준은 정상 등록한 같은 ID의 MATCH, WOKE 및 P8_A_ACK_RET=0입니다. S1 해제 진행은 P7_S1_DIS_RET=0과 P7_S1_PUT_OUT, -362=0과 +363을 별도로 확인합니다. 이후 INIT_TRY, INIT_EXEC=0, PID1_MOUNT는 각각 /init 시도, 실행 성공과 마운트 호출입니다. 실제 첫 프레임과 Android 부팅 완료는 별도 확인이 필요합니다.

## 검증 범위

커널 40aa367b964543f3aed24f1f7566e497a7730475, 기준 c6201cd4790547390d6d341ae7c7df6d80da95af. ARM GCC 4.8 jactivelteskt_defconfig, HOSTCC="gcc -fcommon", KCFLAGS=-g0 KAFLAGS=-g0를 사용했습니다. 기존 return_address.c 경고가 있습니다. BOOT8과 설정, 17개 모듈의 버전 정보, 7,698개 심볼 CRC 및 RD1과 QCDT가 같습니다.

check_boot7_image.py의 --boot7, --boot8, --entry로 네 변형의 실제 이미지에서 ARM zImage부터 start_kernel 진입까지 검증했습니다. check_boot_ring.py는 삼성 로그 경계와 복구본의 ARM 복사 경로, S1 공급자와 합산, PID 1 기록을 검사합니다. check_rpm_ack.py는 BOOT8 및 BOOT9의 실제 ARM 송수신, 콜백, tasklet, 목록과 응답 대기 코드를 실행합니다. 조기 응답, 지연, 서로 다른 두 요청의 순서 역전과 잠금 경합, 오류 응답, 폴링 수신, 짧은 전송, 등록 실패, 늦은 중복 응답, 상위 비트와 ID 순환을 포함합니다. 실제 IRQ 전달, 전원 펌웨어, 전송 하드웨어와 스케줄러의 잠금·완료 처리는 모의 환경입니다. 기기의 정지나 복구 성공을 재현하지 못했습니다.

메모리 할당 실패를 주입하면 기존 코드에서 대기 항목이 없어도 대기 함수가 즉시 0을 반환하는 경우가 있었습니다. 이 경우는 BOOT8의 반환 미관측을 설명하지 못합니다. 이번에는 식별 표식만 추가했습니다. 전압·클럭·열 보호·워치독, 잠금 순서와 응답 대기 정책, ROM과 리커버리를 변경하지 않았습니다.
