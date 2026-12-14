# SHV-E470S · MagMa-NX 3.10.84 · 27차 CCI 연속 읽기

2026년 12월 14일 한국 시간 · `e470s/3.10-magma-jactive` · 기준 `7d7159d855c38f4ec31e7297662dd53dd8d36297` · 수정 `59b7d9eff8667e990c0ad3d6635324bdf015a8b9`

## 무엇이 바뀌었나

26차 커널에서 25바이트를 요청하면 CCI가 12, 12, 1바이트로 나눠 읽는다. 첫 12바이트를 받은 뒤 두 번째 전송이 시간 초과되면 함수는 -110을 반환하면서 호출자의 기존 데이터 25바이트를 덮어썼다. 첫 조각은 수신한 데이터, 나머지 13바이트는 임시 버퍼의 0이었다. 재시도 주소와 분할 길이는 이미 정상이었다.

`drivers/media/platform/msm/camera_v2/sensor/io/msm_camera_cci_i2c.c`의 `msm_camera_cci_i2c_read_seq` 한 함수에서 V4L2 호출과 CCI 상태를 순서대로 확인한다. 둘 중 하나라도 실패하면 임시 버퍼를 해제하고 오류를 반환한다. 전체 요청이 성공한 경우에만 데이터를 복사한다. 여러 개의 독립적인 요청을 한꺼번에 되돌리는 기능은 없다. 시간 제한·리셋·재시도 정책과 26차 컨트롤러 코드는 유지했다.

삼성 3.4 `5cc10ab0`의 `drivers/media/platform/msm/camera/sensor/io/msm_camera_cci_i2c.c`와 LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 같은 camera_v2 경로도 상태를 받아 실패 여부와 무관하게 복사한다. 이 트리의 단일 CCI 읽기와 `msm_camera_qup_i2c_read_seq`는 전송 오류가 나면 복사 전에 반환한다.

## ARM 검증

빌드한 vmlinux의 `msm_camera_cci_i2c_read_seq`와 `read_eeprom_memory`에서 시작해 실제 V4L2, CCI 큐, 인터럽트 처리, 오류 복귀를 실행했다. 후자는 CCI 함수표를 선택한 가상의 EEPROM 읽기 한 구간이다. 메모리 할당과 해제, 레지스터, FIFO, 대기·잠금과 이벤트 시점은 모의했다. IRQ 전달 대기 시간을 실측하지 않았다.

| 범위 | 판정 |
|---|---|
| 정상 읽기 80건 | r00·r03 × 마스터 0·1 × 주소 1·2바이트 × 길이 10종. 각 큐의 주소, 요청 크기, FIFO 바이트 순서와 최종 결과 일치 |
| 오류와 재시도 96쌍 | 네 보드·마스터 조합 × 두 주소 폭 × 직접·EEPROM 진입 × 첫·중간·마지막 조각 × 시간 초과·오류 IRQ. 26차는 실패 시 출력을 덮어썼고 27차는 원래 값을 보존했다. -110 및 -22 반환, 후속 조각 중단, 복구 리셋 1회, 새 요청 정상 완료를 확인했다. |
| 주소 증가 | 16비트 주소 0x12fc에서 0x1308과 0x1314 순으로 진행했다. 재시도는 매번 0x12fc에서 시작했다. |
| 별도 오류 | 할당 실패 -12, 리셋이 끝나기 전 -11, 늦은 ACK 뒤 전송 응답이 없는 경우 -110. 할당에 성공한 임시 버퍼는 한 번씩 해제했다. |
| 두 반환 경로 | 별도 모의 응답에서 호출 -5와 상태 0, 호출 0과 상태 -22를 각각 확인했다. 이 드라이버가 평소 서로 다른 값을 반환한다는 실기기 증거는 없다. |

두 칩 ID `0x7e015201`, `0xb8015201`은 각 보드의 동일한 DTB를 선택한다. 전송 시험 횟수에 칩 수를 중복 합산하지 않았다.

## 보드별 실제 연결

부팅 확인된 3.4 원복본의 네 선택자 모두 `camera@34`의 `qcom,eeprom-src`가 `/soc/spi@f9923000/qcom,eeprom@0`을 가리킨다. 이름은 fidelix이고 보정 맵은 8개다. SPI 함수표는 `msm_camera_spi_read_seq`를 사용한다. 현재 3.10의 두 DTB에는 활성 `qcom,eeprom` 노드가 없다. 이번 CCI 수정이 E470S 카메라 보정 데이터를 복구했다는 근거는 없다.

| 속성 | 삼성 3.4 | 현재 3.10 파서 |
|---|---|---|
| 연속 읽기 명령 | `qcom,spiop-readseq` 5셀 | `qcom,spiop,readseq` 3셀 |
| 맵 개수 | `qcom,cal-num-blocks` | `qcom,num-blocks` |

각 트리의 `sensor/eeprom/msm_eeprom.c`를 대조했다. 기존 노드를 그대로 붙이면 속성명이 맞지 않는다. 다음 점검은 두 파서가 같은 읽기 구간을 산출할 수 있는지에 한정한다. 이번에는 SPI 동작, 전원, 장치 트리 및 ROM을 변경하지 않았다.

## 카메라와 기존 기능 재검증

ARM GCC 4.8, Python 3, Unicorn을 사용했다. PREV는 26차, OUT은 27차, SAM은 3.4 출력이다. RB는 3.4 원복본이다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_cci_seq.py" "$PREV" "$RB" --baseline
python3 -B "$T/check_cci_seq.py" "$OUT" "$RB"
python3 -B "$T/check_cci_recovery.py" "$OUT"
python3 -B "$T/check_cci_users.py" "$OUT" "$RB"
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$PREV" "$OUT" --output "$OUT/audit"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

ARM 커널·모듈 17개와 두 DTB를 빌드했다. 26차와 .config, DTB 두 개, CCI 컨트롤러 오브젝트 및 장치·참조 목록 4개가 같고 CCI I/O 오브젝트는 달라졌다. 기존 초기화·복구·등록 및 DSI·MMSS·XO·CNOC·RPM·exec·PID 1 회귀가 통과했다. 호스트 빌드 도구와 ARM return_address의 기존 경고가 남았다. 새 C8 실기기 로그는 찾지 못했다. C7에서 PID 1 대기 반환 이후는 미확인이다. 부팅 원인을 이 수정과 연결할 근거는 없다. 새 단말기 이미지는 만들지 않았다.

## SHA-256

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `3a1fb0d132e35468be2e8febdd156fc0a30ef68f3b0a3c4ecdb035d94a8fae24` |
| zImage | `ce6e49e0687b577291b6b68d8a1959c1b407702a6a2dc2c2f43db9479955ed86` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| msm_cci.o | `6ce615c0eeac3d5d25fd9857f3dc2c34fc98b2e10c99f2e4f15214e8746e7d00` |
| msm_camera_cci_i2c.o | `b80a61156ffce31f0667e6268bd9095f8d91d3a44dbb352b50b1a2211a969f06` |
| SHV-E470S-MagMa-NX-3.10-INT20-C8-PID1-RESUME-BOOT.img | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| BOOT10 | `e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18` |
| SHV-E470S-MagMa-NX-3.4-ROLLBACK-5cc10ab0-BOOT.img | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| 공통 RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
