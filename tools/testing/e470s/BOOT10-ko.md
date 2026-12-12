# SHV-E470S · MagMa-NX PCE · BOOT10 S1 전원 인계 진단

**시험용은 SHV-E470S-MagMa-3.10-BOOT10-S1-VOTE-3411a23c.img 단 한 개입니다.** 별도 제공한 단독 이미지와 ZIP 최상위의 같은 이름 파일은 바이트까지 같습니다. 전원 정책을 수정하지 않았습니다. 실기기에서 아직 부팅을 확인하지 않았습니다.

|용도|크기 또는 위치|SHA-256|
|---|---|---|
|BOOT10 진단본|10,092,560바이트|e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18|
|부팅 확인된 3.4 원복 전용|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|내장된 기존 MagMa RD1 사본|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

## 한 번의 시험과 원복

1. SHV-E470S와 해당 MagMa 환경, 기존 Boot 백업 및 TWRP 진입 수단을 확인합니다. 원복본은 미리 확보합니다. Windows에서 단독 파일은 `Get-FileHash .\SHV-E470S-MagMa-3.10-BOOT10-S1-VOTE-3411a23c.img -Algorithm SHA256`로 확인할 수 있습니다. 이름·해시·기종·대상이 맞지 않으면 중단합니다.
2. TWRP **Install → Install Image → BOOT10 이름의 .img → Boot** 순서로 한 번만 시험합니다. ZIP과 RD1은 설치 대상에서 제외합니다. Recovery·System·Data를 선택하지 않습니다. ROM 교체, Wipe, 포맷은 필요 없습니다.
3. 부팅 전에 실제 Boot 내용을 확인하려면 TWRP Advanced → Terminal에서 아래 읽기 명령의 결과를 위 BOOT10 해시와 대조합니다. 파티션 뒷부분의 여유 공간을 제외한 길이입니다. 명령 오류나 불일치가 있으면 시험을 멈추고 설치 대상과 파일을 확인합니다.

```
head -c 10092560 /dev/block/platform/msm_sdcc.1/by-name/boot | sha256sum
```

4. 멈추거나 재시작되면 가능하면 배터리를 빼지 말고 첫 TWRP에서 Advanced → Boot Logs (MTP)로 E470S-logs.tar와 E470S-logs.sha256을 함께 보존합니다. 마지막 화면, 대략적인 시간, 직접 재시작했는지를 기록합니다. 추가 부팅, 배터리 분리, 원복에 앞서 수집합니다. 로그에 기기 정보가 포함될 수 있습니다.
5. 원복할 때만 같은 Install Image에서 rollback 폴더의 부팅 확인된 3.4 파일을 Boot에 사용합니다. BOOT9를 다시 시험할 필요는 없습니다.

## BOOT9에서 확인한 범위

로그 쌍의 SHA-256을 확인했습니다. 81,408바이트 TAR의 last_kmsg는 78,015바이트입니다. 세 기록 모두 P9_BUILD와 같은 부팅 안에서 발급된 요청 148의 P9_LOCKED가 있습니다. 2,056행 및 6,210행 뒤에 응답 처리가 기록되지 않았습니다. 다른 한 기록에서는 수신과 대조가 대기 목록 검색보다 앞섰고, WOKE와 활성 응답 반환 0, 절전 ID 1 반환 0, S1 해제 반환 0과 사용 횟수 0을 거쳐 4,149행 VOTE_IN에서 끝났습니다. ID 1은 전송 생략이나 절전 요청 보관에 쓰이는 특수값입니다.

추가 두 번은 TWRP 진입 과정입니다. 관찰 시간이 다르므로 어느 기록을 길게 기다렸다고 배정하거나 재현율을 계산하지 않았습니다. 자동 재시작이나 패닉을 입증하지 않습니다. VOTE_IN은 regulator_set_voltage(reg, 0, INT_MAX) 호출 직전입니다. 기존 하한 요청을 놓는 동작입니다. 물리 전압 0V를 지시하지 않습니다.

## 소비자와 호출 순서

**최종 DT의 네 조합**은 r00·r03 각각에 0x7e015201과 0xb8015201을 적용합니다. PM8841 smpb 1의 세 논리 공급자는 양쪽 모두 675,000~1,050,000µV 범위이고 항상 켬 강제 설정은 없습니다.

|공급자|사용 범위|부팅 확인 3.4 5cc10ab0|3.10 BOOT9와 BOOT10|
|---|---|---|---|
|S1|활성 및 절전, set 3|MSS vdd_mx, WCNSS pronto-vddmx|활성 DT에서 MSS vdd_mx만 참조|
|S1 AO|활성, set 1|활성 supply 직접 참조 없음|자기 proxy 하나, 초기 1,050,000µV와 enable|
|S1 SO|절전, set 2|초기 675,000µV|동일|

DT 연결은 시점별 요청을 보장하지 않습니다. 3.10 drivers/soc/qcom/pil-q6v5-mss.c의 핸들 획득과 pil-msa.c의 모뎀 시작·종료 시점 요청은 별개입니다. 비활성 WCNSS 참조를 복원하지 않았습니다. 3.4 arch/arm/mach-msm/rpm-regulator-smd.c와 3.10 drivers/regulator/rpm-smd-regulator.c 모두 rpm_vreg_aggregate_requests에서 같은 자원의 활성과 절전 요청을 분리해 합산합니다. 사용 횟수 1은 S1 AO 한 공급자의 표본입니다. 합산 enable도 하드웨어 실측값과 다릅니다.

Qualcomm 63cb7b5b406은 부트로더에서 활성화한 클럭을 드라이버가 인수할 때까지 vdd_mem 초기 요청을 둡니다. 2b975260381에서 acpuclk를 clock-krait로 바꾸며 krait0~3_mem-supply를 제거했습니다. 부팅 확인된 3.4 arch/arm/mach-msm/clock-krait-8974.c와 3.10 drivers/clk/qcom/clock-krait-8974.c는 모두 CPU별 전원 네 개, L2·HFPLL 디지털 S2와 아날로그 L12를 사용합니다. 각 DT의 실제 phandle도 일치합니다. 3.10 GCC, MMSS, LPASS의 디지털 공급자는 S2입니다. clock-rpm-8974.c의 BIMC 메모리 클럭은 RPM_MEM_CLK_TYPE 요청입니다. PM8841 smpb 1 레귤레이터 투표와 구분합니다.

BOARD에서 SMD와 RPM 공급자를 초기화합니다. BOOT9 세 기록 모두 074~076 클럭 등록, 082 RPM 레귤레이터 등록, 08a Krait, 0b4 CPU 주파수, 0b9 버스, 196 MSS, 1cc WCNSS 초기화 함수는 0으로 반환했습니다. 이 값만으로 장치 probe 완료나 활성 요청을 추론할 수 없습니다. 34f regulator_init_complete는 사용 중인 공급자를 건너뜁니다. 362가 부팅용 요청을 거두고 363 clock_late_init은 인계 중 잡아 둔 클럭과 전원 요청을 정리합니다. 363 진입 표식은 없습니다. 정리 순서의 변경이나 WCNSS 활성화를 정당화할 근거는 없습니다.

## BOOT10 판독

TAR와 sha256을 원래 이름으로 같은 폴더에 두고 키트를 푼 위치에서 Python 3으로 판독할 수 있습니다.

```
py -3 tools/read_boot10.py E470S-logs.tar
```

커널 문자열의 boot6은 모듈 호환용입니다. 이번 기록은 P10_BUILD로 판별합니다. P7_S1_DIS_IN과 P7_S1_VOTE_IN에서 시작하는 구간을 나눕니다. 각 구간의 P8_A 또는 P8_S와 P9 표식은 해당 구간에서 발급된 같은 메시지 ID끼리만 비교합니다. ID를 148로 고정하지 않았습니다.

|표식|의미와 판단|
|---|---|
|P10_PEERS|동일한 물리 자원에 등록된 다른 논리 공급자와 그 요청을 A 활성, S 절전 순서로 표시합니다. 등록 자체는 사용 중이라는 뜻이 아닙니다. 하위 비트부터 등록 A·S, enable A·S입니다.|
|P10_OTHER_A_UV, P10_OTHER_S_UV|S1 AO 이외의 AP 논리 공급자가 보유한 전압 요청의 최댓값입니다. enable이 0이어도 전압 요청이 남아 있을 수 있습니다.|
|P10_A_UV, P10_S_UV와 P8_ACTIVE_EN, P8_SLEEP_EN|이번 합산 결과입니다. 다른 프로세서의 요청과 물리 레일 상태는 확인할 수 없습니다.|
|P10_A_KEYS, P10_S_KEYS|전송 계층에 넘길 변경 키입니다. 비트 0은 swen, 비트 1은 uv입니다. 0이면 그 집합에서 신규 요청을 만들지 않습니다. 전송 계층이 다시 걸러낼 수 있습니다.|
|P10_V_LOCK_IN → P10_V_LOCKED → P10_V_MIN|전압 요청 정리 중 코어 잠금 시도와 획득, 제약과 소비자 범위를 적용한 최소 요청값입니다.|
|P10_V_RPM_IN → P10_V_OLD|전압 공급자 진입 값과 자원 잠금 획득 뒤 이전 AO 요청값입니다.|
|P9_QUEUE, P8_A_ACK_IN 또는 P8_S_ACK_IN|대기 목록 등록 ID와 전송 함수의 반환 ID입니다. 0은 실패, 1은 특수값입니다. QUEUE_FAIL 또는 NO_ENTRY 뒤 0 반환은 수신 성공으로 판정하지 않습니다.|
|P9_DATA, P9_TASK, P9_RX, P9_MATCH|앞의 두 표식은 채널 활동입니다. RX는 해당 ID 수신 처리, MATCH는 목록 일치와 완료 신호 전달입니다. 에러 응답도 일치할 수 있습니다.|
|P9_LOCKED, P9_WOKE, P8_A_ACK_RET 또는 P8_S_ACK_RET|잠금 획득과 대기 통과, 반환 코드입니다. RX가 전송 함수 반환보다 앞서거나 MATCH가 WOKE보다 늦게 기록될 수 있습니다.|
|P10_V_RPM_RET, P10_V_SET_RET, P7_S1_VOTE_RET|각각 공급자, 코어 내부 전압 처리, 호출 전체의 반환값입니다.|

**판단 기준**으로 DIS 구간에서 끝나면 후속 전압 요청에 도달했다고 판단하지 않습니다. VOTE 구간에서 전압 키가 없으면 그 단계의 후속 활성 전압 ACK 대기를 원인으로 보기 어렵습니다. 전압 키와 새 ID가 있으면 그 ID의 응답과 처리 반환을 확인합니다. VOTE_RET=0과 PUT_OUT, -362=0과 +363 이후가 기록돼야 정리 단계 통과입니다. INIT_EXEC=0, PID1_MOUNT와 화면·Android 부팅 완료는 별도로 확인합니다. 비차단 기록이 누락될 수 있고 계측도 실행 시간에 영향을 줍니다.

## 검증과 한계

기준 10f2da9b044fea470e971caf91f6044e8e94d1c5, 진단 커널 3411a23c8538ec410c8677b7e0fc03a802b42371. ARM GCC 4.8, jactivelteskt_defconfig, HOSTCC="gcc -fcommon", KCFLAGS=-g0 KAFLAGS=-g0로 빌드했습니다. 기존 호스트 도구와 return_address.c의 경고는 evidence/warnings.txt에 담았습니다. BOOT9와 빌드 설정, 모듈 17개 버전 정보, 심볼 CRC 7,698개와 RD1, QCDT를 대조했습니다.

check_boot7_image.py의 --boot7, --boot8, --boot9, --entry에서 네 선택 조합의 초기 ARM 경로를 검사했습니다. check_boot_ring.py에서 BOOT9와 BOOT10에 같은 합성 사례를 적용했습니다. check_vote.py는 실제 ARM 정리 함수, 코어 제약, 공급자 합산과 키 선택을 거칩니다. 다른 활성 전압 요청이 없을 때 swen=0 뒤 uv=675000 요청이 생기고, 다른 쪽에 1050000 요청이 남으면 뒤의 uv 명령이 생기지 않았습니다. 모두 가정에 따른 소프트웨어 요청값입니다. 물리 전압 측정이나 권장 전압이 아닙니다.

각 시험에서 해당 경계의 잠금, 할당, IRQ·SMD 하드웨어, 응답과 스케줄러 일부는 모의 처리했습니다. 실기기 부팅과 전원 이상은 검증하지 못했습니다. RPM 잠금과 ACK 정책, 클럭, 전압표, 보호 장치, 저장장치와 ROM을 변경하지 않았습니다.
