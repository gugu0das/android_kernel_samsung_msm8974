# SHV-E470S · MagMa-NX 3.10.84 · 30차 eMMC 경로와 카메라 보드 정보

2026년 12월 14일 KST · 기준 `6fcca9475989016666fabade59cac82c8938d547` · ARM 빌드 `193608d945ee2e48bfcd98a8df6d73a04ae95e1a`

## C8 배포본의 마운트 경로

기존 `BOOT-DSI-ko.md` 20행과 `check_pce_ramdisk.py` 54·76~89행은 SDHCI 주소와 RD1의 fstab 경로를 설명한다. 이번에는 배포본 C8과 3.4 원복본에서 커널을 직접 풀어 각각의 ARM Image와 대조하고, System.map으로 찾은 `msm8974_auxdata_lookup`의 주소·문자열을 실제 압축 해제된 커널에서 읽었다. 두 이미지의 크기나 파일명만으로 빌드를 추정하지 않았다.

| 항목 | C8 | 부팅 확인 3.4 |
|---|---|---|
| 커밋 | `a16e7d375b49339e8d1737045d2549b9e8c1360c` | `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78` |
| boot.img SHA-256 | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| 커널 | gzip, 내장 설정 확인 | XZ, 일치하는 빌드 설정 확인 |
| /system | system · ext4 | system · ext4 |
| /data | userdata · ext4 | userdata · F2FS와 ext4 |
| /cache | cache · ext4 | cache · F2FS와 ext4 |

두 이미지 모두 r00/r03 × 칩 0x7e015201·0xb8015201에서 활성 `/soc/sdhci@f9824900`의 compatible은 `qcom,sdhci-msm`이다. sdhc1 별칭과 nonremovable 속성이 있으며 첫 reg 주소 0xf9824900이 보드 등록표의 `msm_sdcc.1`에 대응한다. 삼성의 보조 항목 `qcom,msm-sdcc` 0xf9824000은 DT에서 비활성이고 C8에는 해당 별도 노드가 없다. 0xf9824000은 활성 SDHCI의 두 번째 reg에도 있다.

C8 작업 폴더의 로그는 C7 TAR를 참조하는 링크다. 이번 점검에서 C8이 실행된 새 실기기 기록은 확인되지 않았다.

두 커널의 `arch/arm/mach-msm/board-8974.c`에서 msm8974_init이 등록표를 board_dt_populate에 넘긴다. `drivers/of/platform.c`가 compatible과 첫 리소스를 확인해 장치 이름을 넘긴다. `drivers/mmc/host/sdhci-msm.c`가 같은 compatible을 사용한다. `block/partition-generic.c`는 파티션 이름 정보가 있을 때 PARTNAME을 전달한다. 이 정적 대조에서 경로 불일치는 발견하지 못했다.

양쪽 부트 헤더 모두 androidboot.hardware=qcom, androidboot.bootdevice=msm_sdcc.1이다. /init 바이트는 같고 sbin/ueventd는 ../init을 가리킨다. init.rc에서 init.qcom.rc와 init.target.rc를 거쳐 on fs의 `mount_all fstab.qcom`으로 이어진다. 세 경로의 공통 접두사는 `/dev/block/platform/msm_sdcc.1/by-name/`이다. C8은 F2FS가 꺼져 있고 실제 파일시스템 종류는 이 설정에서 판정할 수 없다.

SHA-256 `4f7491a822d7c40c5a3110b46fc160d194ca43f14144348b82b592c2eb2a8a3b`의 과거 TAR에서 157·196·229행은 3.4 복구 모드이고, 1511·1517·1619행은 mmcblk0p25·p24·p23의 ext4 마운트 기록이다. C8이 그 블록 장치를 등록했거나 해당 이름으로 연결했다는 근거는 없다. 실제 C8 GPT 레이블, ueventd 링크, 마운트 결과는 모두 미확인이다. U5_MOUNT_OUT은 명령 다음 문구까지 진행했다는 뜻이다.

## EEPROM 초기화와 해제

LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 같은 EEPROM 파일에서도 개수와 핀 번호를 바로 부호 없는 16비트 값에 저장한다. 이번에 대조한 보드 속성은 삼성 E470S 원복본의 것이다. 삼성 3.4의 모의 제거 뒤에도 24·56바이트 할당 두 개가 남았으며 3.4 소스는 유지했다.

29차는 msm_eeprom_get_dt_data의 응답을 모의했다. 30차는 연결된 ARM 코드에서 해당 함수와 전원 정보·GPIO 파서를 실행했다. 삼성 네 DT 조합의 Fidelix는 cam_vio를 regulator-lvs2에 연결하고 sensor_vreg 설정 하나를 쓰며 전용 gpios 목록이 없다. 실제 레귤레이터·GPIO를 구동하지 않았다. 두 ID 조회와 보정 맵은 29차처럼 메모리에서 3.10 명령 형식에 맞췄다.

- `9698a53ad2a`에서 GPIO 개수와 조회 결과를 부호 있는 값으로 확인한다. 3.4의 of_gpio_named_count는 속성이 없을 때 0을 반환한다. 3.10의 of_count_phandle_with_args는 -ENOENT를 반환한다. 수정 전에는 이를 16비트 양수로 바꿔 131,068바이트의 임시 배열을 요청했다. 시험기는 그 시점에 멈췄다. 수정 후에는 전용 GPIO 목록을 생략할 수 있고, 그 외 개수·조회 오류는 전원 요청 전에 전달한다. 배열 할당 실패도 -ENOMEM으로 전달한다.
- `193608d945e`에서 공통 EEPROM 보드 정보 파싱 실패 시 완료된 단계의 자료만 정리한다. SPI 등록 실패·제거 시에는 성공적으로 파싱한 전압 조정기 목록, 전원 켜기·끄기 표와 GPIO 관련 자료를 회수한다. 클럭 표와 전기적 동작은 유지했다. 공통 파서는 다른 EEPROM 경로도 공유하며 플랫폼·I²C 장치 전체 수명주기는 이번 시험 범위 밖이다.

| 시험 | 관측 |
|---|---|
| 이전 3.10 대조 | 개수를 별도로 0으로 둔 대조군에서 정상 제거 후 3개, ID 불일치 후 4개, GPIO 설정 구조체 할당 실패 후 1개의 모의 할당이 남았다. 가상 핀 공급자의 -517도 등록 성공으로 돌아왔다. |
| 수정 후 원본 속성 | GPIO 조회 없이 두 ID 각각 보정 8구간을 읽고 제거했다. 보드 정보 할당 실패 6개 지점에서 -12가 전달되고 재등록됐다. |
| 모의 GPIO 하나 | 개수·조회 오류 -22와 -517을 각각 전달했다. 4개 할당 지점 실패 후 재시도와 제거를 통과했다. 실제 보드의 전용 핀으로 해석하지 않는다. |
| 모의 전원·식별·읽기 | 전원 콜백 실패 2건, ID 불일치·전송 오류 2건, 보정 전송 오류 8건 뒤 각각 다시 등록했다. 수정본의 추적 범위에서 남은 할당은 0개다. |

속성 원본 공급, 머신 판정, 할당자, 물리 전원·GPIO·SPI 응답, V4L2 등록은 모의했다. 모의 장치 제거 결과는 실기기 동작이나 발열·전류 실측을 입증하지 않는다. 현재 3.10 DT에는 해당 EEPROM과 후면 카메라 노드가 없다. 이 수정은 C8 검은 화면의 원인으로 판정하지 않았다.

## 재현

소스 루트에서 ARM GCC 4.8과 Python 3, Unicorn 2.1.4를 사용한다. BASE는 29차 ARM 출력, SAM은 삼성 3.4의 기존 빌드, RB는 3.4 원복 이미지, C8과 C8OUT은 C8 배포 파일과 대응 빌드다. OUT은 새 빌드 폴더다. mount_check.py는 소스 ZIP에 동봉했다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
PYTHONPATH="$T:$PYTHONPATH" python3 -B "$PACKAGE/mount_check.py" "$C8" "$C8OUT" "$RB" "$SAM"
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B "$T/check_spi_board.py" "$SAM" "$RB" "$BASE" --baseline
python3 -B "$T/check_spi_board.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_spi_id.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_spi_cal.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

빌드 설정과 두 DTB, 모듈 17개의 SHA-256은 29차와 일치한다. 커널과 모듈 17개, 기존 SPI·CCI·카메라 회귀 및 7개 부팅 진단 회귀를 확인했다. 기존 호스트 도구와 ARM return_address 경고가 남았다. C8·BOOT10·RD1·3.4 원복본은 보존했다. 새 단말 이미지를 만들거나 원격에 푸시하지 않았다.

## 빌드 SHA-256

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| zImage | `f90817d7d71d90cbabccb1f0803f22433139e1e94c7aabaea9942da3ea4d7eb8` |
| msm_eeprom.o | `18d8c70e9516fcd1b8cc507db63b1a1ae0b7849c0f5f48b23e81a1cff30d6bb1` |
| msm_camera_dt_util.o | `1b294e311c4afdf226d250cb46ae503e711f76e3f399b11563e207939a5111fa` |
| vmlinux | `f6369ed3e231b6e454303166473045e32f76b03904098a2b7f7d6118b5e304c9` |

## 다음 한 가지

C8 첫 부팅 기록에서 `S8_WAIT_OUT` 후 `S6_MM_IN`이 이어지는지 확인한다. 전자는 PID 1 대기 반환, 후자는 초기 메모리 준비 진입까지만 의미한다. 기록이 잘린 경우 원인은 미확정으로 둔다.
