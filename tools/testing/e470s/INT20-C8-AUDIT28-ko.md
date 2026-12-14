# SHV-E470S · MagMa-NX 3.10.84 · 28차 SPI 카메라 보정 맵 대조

2026년 12월 14일 KST · `e470s/3.10-magma-jactive` · 기준 `2754e6e8d5721bdd4281c8e237b9248fc6846b1b` · 검증 코드 `a119d2fd5890e7b498cfaf9d2c0a3894bdea213d`

## 결론

삼성 3.4의 후면 카메라가 사용하는 보정 데이터 4개와 각각의 CRC 4개를 3.10의 기존 SPI 읽기 코드로 표현할 수 있다. 삼성 속성 이름을 그대로 주면 3.10의 보정 맵 파서는 첫 조회에서 -22를 반환했다. 호스트 시험에서 속성 형식만 맞추면 두 ARM 커널은 같은 순서로 8번 읽고 동일한 4,304바이트와 CRC 마스크 0x0f를 얻었다.

3.10의 최종 r00/r03 DTB에는 `camera@34`와 해당 SPI EEPROM 장치가 없다. 양쪽 커널 모두 CONFIG_MSM_CAMERA_SENSOR, CONFIG_MSM_EEPROM, CONFIG_SPI_QUP가 내장이다. 장치 등록과 실물 칩 식별은 아직 확인할 수 없어 커널·DT·배포본을 변경하지 않았다. 이 결과로 검은 화면이나 PID 1의 정지 원인을 설명할 수 없다.

## 원본과 비교

삼성 `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78`의 3.4 원복 이미지에서 zImage와 기존 빌드의 바이트 일치를 확인했다. r00/r03 × 칩 선택자 `0x7e015201`·`0xb8015201` 네 항목에서 활성 `camera@34`의 `qcom,eeprom-src`를 추적했다. 모두 `/soc/spi@f9923000/qcom,eeprom@0`의 `fidelix`를 참조한다. 각 보드의 두 칩 선택자는 3.10에서도 같은 보드 DTB를 쓴다.

| 데이터 주소 | 길이(바이트) | CRC 주소 | 길이(바이트) |
|---|---:|---|---:|
| 0x0000 | 128 | 0x0ffc | 4 |
| 0x1000 | 2,304 | 0x1ffc | 4 |
| 0x2000 | 64 | 0x2ffc | 4 |
| 0x3000 | 1,792 | 0x3ffc | 4 |

네 맵 모두 page·poll 동작이 0이다. 모의 SPI 교환에서는 명령 0x03과 3바이트 주소, 각 전송 길이를 대조했다. 중간 주소의 빈 공간은 읽지 않았다.

- 삼성 3.4 `drivers/media/platform/msm/camera/sensor/eeprom/msm_eeprom.c`의 42·116·205·830·861·1047행을 확인했다. 보정 맵은 `qcom,cal-num-blocks`와 `qcom,cal-pageN/pollN/memN` 형식이다. SPI 순차 읽기는 `qcom,spiop-readseq` 5셀이다. E470S 설정에서 ID 후보는 `f8 14`, `ef 14` 두 쌍이다. 보드 리비전별 실물 ID는 미확인이다.
- 3.10 `drivers/media/platform/msm/camera_v2/sensor/eeprom/msm_eeprom.c`의 269·361·470·490·699행 부근을 확인했다. 파일 전체가 LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 같은 경로와 동일하다. SHA-256은 `61506e2e91f2433e072a11f23bff7552ae9cf550572c6b070875c750328b7188`이다. 이 비교는 두 기기의 보드 배선까지 같다는 근거가 되지 않는다.
- 3.10의 보정 맵은 `qcom,num-blocks`와 `qcom,pageN/pollN/memN`을 요구한다. 호스트에서 25개 이름을 맞추고 `qcom,spiop,readseq`에 대응하는 앞 3셀만 모의 클라이언트에 주었다. 삼성 원본과 배포 DT는 그대로다.
- 소스상 3.10의 `msm_eeprom_spi_setup`은 맵보다 명령 속성을 먼저 읽는다. 해당 단계에 삼성 속성만 주면 `qcom,spiop,read`가 없어 명령 파서가 -EFAULT를 반환하는 조건이다. ID는 `qcom,eeprom-id` 한 쌍을 비교한다. 명령 해석을 통과해도 맵만 실패하면 디버그 기록 후 보정 읽기를 건너뛸 수 있다. 이번에 실행한 -22는 맵 파서를 따로 호출한 결과다. 전체 probe 또는 기기에서 어떤 오류가 발생했는지는 측정하지 않았다.

## 검증과 재현

Python 3, Unicorn 2.1.4, arm-eabi-4.8 도구를 사용한다. SAM은 삼성 원복본과 일치하는 3.4 빌드 폴더, RB는 원복 boot.img, OLD와 OUT은 각각 26차와 27차의 ARM Kbuild 출력이다. 각 vmlinux와 System.map, 설정·모듈·DTB, 플래시 시험용 오브젝트를 유지한다. 아래 명령은 통합 소스 루트에서 실행한다.

```sh
export CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
python3 -B "$T/check_spi_cal.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_cci_seq.py" "$OUT" "$RB"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$OLD" "$OUT" --output "$INVENTORY"
```

두 vmlinux에서 맵 파서·read_eeprom_memory·SPI 순차 읽기·CRC 판정을 실행했다. DT 속성 조회, 할당·해제, 로그, spi_sync는 모의 처리했다. 네 가지 DT 조합의 공통 맵을 확인하고 커널별로 한 세트씩 실행했다. 실제 보정 내용은 사용하지 않았다.

| 각 커널의 시험 | 결과 |
|---|---|
| 필수 mem7 누락과 두 할당 지점 실패 | -22, -12, -12 반환. 남은 모의 할당 0개. 이후 정상 초기화 |
| 정상 데이터 | 4,288바이트와 CRC 16바이트 모두 일치. 합성 데이터 SHA-256 `c23686b98f347879aa213ab63cffda99268e175391fb04c34edc131c46db21f3` |
| 각 데이터·CRC를 따로 1바이트씩 바꾼 8건 | 해당 쌍의 비트만 해제. 복원하면 0x0f |
| 8개 전송 위치별 -EIO와 재시도 | 각각 -5에서 중단. 이미 읽은 구간만 남고 실패한 구간부터 목적 버퍼의 기존 값 유지. 임시 할당 회수. 같은 버퍼를 지우지 않고 시험기가 함수를 다시 호출하면 첫 주소부터 정상 완료. 자동 재시도는 가정하지 않음 |

기존 27차 CCI 정상 80건과 실패 후 재시도 96쌍, 플래시 경로 대조를 통과했다. r00·r03 장치와 참조 목록 4개도 27차와 일치했다. 27차의 기존 빌드 파일 26개를 해시로 재확인했다. 커널이나 모듈 재빌드, 하드웨어 전송, 카메라 구동, 플래시는 하지 않았다.

## 보존과 다음 항목

- 삼성 3.4 vmlinux SHA-256은 `14852da838bc5f1ab579f93018686d84c7a6cc96946cf41d1984af0fa8ad7caf`, 3.10은 `3a1fb0d132e35468be2e8febdd156fc0a30ef68f3b0a3c4ecdb035d94a8fae24`이다. C8·BOOT10·공통 RD1·3.4 원복본 해시도 27차와 일치했다.
- 기존 빌드 17곳의 중간 파일 50,969개를 회차별로 압축했다. 원본 대조와 보관 후 SHA-256 재검사를 통과했다. 정리 직후 약 2.88GiB를 확보해 5.10GiB가 남았다.
- 다음은 삼성의 두 ID 후보와 3.10 단일 ID 처리 차이를 SPI 명령 파싱부터 읽기 전용 ID 조회·일치 판정까지 격리 확인한다. 새 C8 실기기 기록은 빌드와 첫 부팅 일치 여부를 우선 확인한다.
