# SHV-E470S · MagMa-NX 3.10.84 · 29차 SPI EEPROM 식별과 초기화 오류 처리

2026년 12월 14일 KST · `e470s/3.10-magma-jactive` · 기준 `43a5a799e9322d77143c4f5110ba566d93c8c8af` · ARM 빌드 `9cf1350ef28ec1a090022787f8ef47663191c915`

## 결과와 적용 범위

삼성 3.4는 같은 카메라 EEPROM에 대해 두 가지 응답을 허용한다. 3.10에도 별도로 저장할 필드가 있었지만 파서와 비교 함수가 첫 번째 쌍만 사용했다. 수정본은 E470S에서 두 속성이 명시되면 조회 한 번으로 어느 쪽이든 완전한 한 쌍이 일치할 때만 보정 읽기를 시작한다. 전역으로 ID를 추가하거나 실물 칩을 보드 리비전으로 추정하지 않았다.

3.10 r00·r03 DTB의 루트에 `samsung,jactivelteskt`가 있다. 각 보드가 칩 선택자 `0x7e015201`, `0xb8015201`을 모두 포함한다. 현재 DT에는 해당 후면 카메라와 EEPROM 노드가 없다. 시험기에서 3.4의 속성을 가져와 3.10 형식으로 명령과 맵을 변환한 뒤 드라이버를 직접 호출했다. 실제 보드에서 자동 등록되거나 카메라가 작동한다는 판정은 보류한다.

## 소스와 변경 근거

- 삼성 `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78`의 `drivers/media/platform/msm/camera/sensor/eeprom/msm_eeprom.c`에서 JACTIVESKT 분기는 `qcom,eeprom-id0`과 `qcom,eeprom-id1`을 읽는다. 부팅 확인 3.4 원복본의 네 선택자 모두 제조사와 기기 쌍이 `f8 14`, `ef 14`이다.
- 28차 `drivers/media/platform/msm/camera_v2/sensor/eeprom/msm_eeprom.c`는 LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 같은 파일과 바이트 단위로 일치한다. 해당 코드는 `qcom,eeprom-id` 한 쌍을 비교한다. 번호가 붙은 두 속성만 넣으면 -22로 끝난다.
- 원래 삼성 명령 속성을 그대로 넣으면 모의 전원 설정 자료 조회를 통과시킨 3.10 probe에서 `qcom,spiop,read`가 없어 -14가 나온다. 28차에서 따로 호출한 보정 맵 파서의 -22와 위치가 다르다. 이번 수정 뒤에도 명령과 맵은 3.10 형식으로 제공해야 한다.

| 로컬 커밋 | 바꾼 동작 | 수정 전후 ARM 관측 |
|---|---|---|
| `33fc8a4598e` | spi_setup 실패 즉시 반환 | -5·-22 이후 모의 등록까지 가던 경로가 첫 오류로 종료한다. 할당·전원·전송 0회 |
| `1a1eaa78e20` | 초기 할당과 cell-index 실패 처리 | 보드 정보 할당 실패가 0에서 -12로 바뀐다. cell-index 누락 시 -22를 유지하고 남았던 두 할당을 회수한다. |
| `077f4d38dc6` | E470S 전용 두 ID 쌍 처리 | 기존 단일 ID가 우선한다. 단일 속성이 없을 때만 두 번호 속성을 검사한다. 다른 보드는 단일 ID 경로를 유지한다. |
| `9cf1350ef28` | 보정 맵 할당 실패 전달 | 4·5번째 모의 할당 실패 시 보정 데이터 없이 등록되던 경로가 -12로 끝난다. SPI 명령과 맵을 먼저 해석한다. 이후 보드 정보 조회가 실패하면 준비한 맵을 반환한다. 맵 자체가 없는 기존 구성의 등록은 유지한다. |

## 재현과 한계

두 ARM vmlinux의 `msm_eeprom_spi_probe`에서 시작한다. 실제 OF 속성 크기·바이트 순서 해석, 명령 파싱, ID 조회 전송 생성, 비교, 보정 맵 파싱, 순차 읽기와 CRC, 제거 경로를 실행한다. 속성 원본 공급, 머신 일치 응답, 보드 자원 조회와 전원, 메모리 할당, SPI 컨트롤러 응답, V4L2와 로그는 모의한다. 번호 속성의 두 셀 길이와 1바이트 범위를 확인하고 기존 단일 ID에는 종전 규칙을 적용한다. 모의 할당 순번에는 보드 자원 조회 내부 할당이 포함되지 않는다.

| 격리 시험 | 확인 결과 |
|---|---|
| 조회 형식 | opcode 0x90, 주소 0x000000, 응답 2바이트. 일치 시 8개 읽기 주소와 길이, 합성 4,304바이트, 지원 마스크 0x1f 확인 |
| 오인 방지 | 불일치 응답 5건과 서로 다른 기기 바이트로 구성한 가상 쌍의 교차 응답 2건에서 -19. 보정 읽기·등록 0회 |
| 하위 호환 | 다른 머신, 단일 설정 우선, 번호 속성 누락·길이·범위 오류 10건, 불완전한 단일 ID의 대체 경로 미사용 확인 |
| 전송과 재시도 | ID 조회 -5·-110, 8개 보정 전송별 -5를 전달하고 모의 전원 종료 후 등록을 건너뛴다. 각 오류 뒤 시험기가 명시적으로 다시 호출한 probe와 remove 통과 |
| 할당과 해제 | 첫 3개 준비 할당, 맵과 데이터 2개, 조회 TX와 RX 2개에 실패를 하나씩 주입했다. 수정본에서 -12가 전달되고 모의 할당이 남지 않았다. 맵을 생략한 대조군은 0x01로 등록된다. |

`SAM`은 3.4 기준 빌드, `RB`는 부팅 확인 3.4 원복본, `BASE`는 28차가 사용한 27차 빌드, `OUT`은 별도 출력 폴더, `C8`은 배포된 C8 이미지다. INVENTORY는 장치·참조 목록 출력 폴더다. ARM GCC 4.8, Python 3, Unicorn 2.1.4를 사용했다. 저장소 루트에서 다음 명령으로 확인한다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_spi_id.py" "$SAM" "$RB" "$BASE" --baseline
python3 -B "$T/check_spi_id.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_spi_cal.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_cci_seq.py" "$OUT" "$RB"
python3 -B "$T/check_cci_recovery.py" "$OUT"
python3 -B "$T/check_cci_users.py" "$OUT" "$RB"
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$BASE" "$OUT" --output "$INVENTORY"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

## 빌드와 보존

실제 C8의 부팅을 확인할 새 로그가 없었다. 작업 폴더의 C8 로그 링크는 C7 TAR를 가리킨다. 이 변경과 PID 1 또는 화면 증상을 연결할 근거는 없다. 부팅 회귀에는 실행 가능한 단말 이미지를 만들지 않는 기존 호스트 검증기를 사용했다.

ARM zImage와 모듈 17개를 빌드했다. 모듈 17개의 SHA-256, 두 보드 DTB, 최종 .config와 장치·참조 목록 4개는 27차와 같다. CCI 등록·사용·복구·연속 읽기와 SPI 보정, 기존 카메라 경로, DSI·MMSS·XO·CNOC·RPM·exec·PID 1 검증을 다시 실행했다. 기존 빌드 도구와 return_address 경고가 있다. 로컬 Perl에서 예전 checkpatch의 정규식을 읽을 수 없어 검사기 임시 사본에서 리터럴 중괄호를 이스케이프했다. 서명 검사를 제외한 C 변경 검사에서 오류와 경고는 없었다. 저장소의 검사기는 유지했다.

배포한 C8·BOOT10·공통 RD1과 3.4 원복본의 SHA-256은 이전과 같다. ROM·전원 공급·클럭·전압·열·워치독은 변경하지 않았다. 시험용 휴대폰 이미지도 만들지 않았다.

## 빌드 SHA-256

| 파일 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| zImage | `9ba02132d6ea5169dcb35306b8cad17e059c6aa0fc8d5a7a20f5288111dde777` |
| msm_eeprom.o | `c674f2e6850897e67eed847d87cfad4945133e1d64d26c30c84f2618509130f1` |
| msm_camera_spi.o | `6934644d19d85887c66480d4f4f806874fcf3778c8fd4a9ce9f9418fadeb309b` |
| vmlinux | `4303f45fd8c67872d34860c8380a35b3305b8caa6de952fe9ca3337fb13b6792` |

## 다음 한 가지

SPI EEPROM의 보드 데이터 조회 함수인 `msm_eeprom_get_dt_data`를 검증한다. 이번 회차에서 모의한 전원·GPIO 설정 자료의 할당과 실패·해제 순서를 실제 삼성 DT에 맞춰 확인한다. 전기적 구동과 실물 칩 식별은 미확인 상태로 둔다. 새 부팅 기록이 있으면 빌드와 첫 세션 일치 여부를 우선한다.
