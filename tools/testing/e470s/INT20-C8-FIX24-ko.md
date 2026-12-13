# SHV-E470S · MagMa-NX 3.10.84 · 24차 카메라 제어기 등록 점검

2026년 12월 14일 한국 시간 · `e470s/3.10-magma-jactive`

23차 기준은 `4f140d50f6714fb31294031495b6d26c7a6a39fa`이며 이번 커널 변경은 `25b15fff9bfa3bed302c65778db094aab0032f37`이다. 별도 커밋에 재현 시험과 점검표를 담았다. 이 자료는 소스 패치이고 단말기 설치 파일은 포함하지 않는다.

## 판정

E470S에서 활성화된 카메라 통신 제어기(CCI)의 등록 과정에서 실패가 가려졌다. 23차 ARM 커널에서 조합당 16개 오류 입력 중 13개가 성공으로 반환됐다. 클럭 이름 관련 2개는 원래 오류가 사라지고 `-EFAULT`가 됐다. 최초 할당 실패 1개는 기존에도 정상적으로 `-ENOMEM`이 반환됐다. 24차에서는 r00·r03과 칩 ID `0x7e015201`·`0xb8015201`의 네 조합 모두 오류 반환, 자원 정리 및 즉시 재등록이 통과했다. 같은 보드의 두 칩은 동일 DTB의 선택자다.

| 일반 동작의 오류 입력 | 23차 관측 | 24차 검증 |
|---|---|---|
| 구조체 할당, 클럭 이름 수·항목, 불완전한 속도 배열 | 최초 할당 외에는 오류를 바꾸거나 성공으로 처리했다 | 할당·이름 오류 유지, 불완전한 한 행은 거부했다 |
| 메모리·IRQ 조회, 영역 확보, 매핑, IRQ 요청 | 5곳 모두 성공을 반환했다. IRQ 요청 실패 후 매핑이 남았다 | 조회 실패, 점유, 할당 실패 및 IRQ 원래 오류를 구분하고 매핑을 반납했다 |
| GPIO 수, 테이블 할당, 세 번째 핀 공급자 지연, 플래그 버퍼·속성·라벨 | 6곳 모두 등록이 계속됐다. 음수 개수가 8비트로 변환됐다 | 음수 오류와 공급자 지연을 유지한다. 완성된 테이블만 사용한다 |
| V4L2 등록 | 실패한 항목이 공용 종료 목록에 남고 하위 장치 열거까지 진행됐다 | 해당 항목만 제거하고 IRQ부터 정리한다. 양옆 기존 항목과 재시도 순서를 확인했다 |

정상 등록과 GPIO 속성이 없는 기존 구성도 별도로 검사했다. 23차 음수 GPIO 개수 시험은 잘못 변환된 크기의 할당 요청까지만 확인하고 모의 할당 실패를 돌려줬다. 24차는 해당 할당 없이 즉시 반환한다.

실제 ARM `msm_cci_probe`와 `msm_sd_register`를 실행했다. 플랫폼 자원, 메모리 할당, DT 읽기 API, GPIO·IRQ, V4L2 최종 등록과 자식 장치 열거는 모의 처리했다. 각 실패 뒤 할당·매핑·예약·IRQ와 장치 포인터, 종료 목록을 검사하고, 같은 장치와 목록을 유지한 상태로 다시 등록했다. CCI에는 별도 V4L2 장치 노드 플래그가 없다. 공용 목록의 오류 처리는 다른 카메라 하위 장치에도 적용된다. 개별 장치 노드 생성과 동시 등록·해제의 모든 경우를 검증한 범위는 아니다.

## 센서 연결 및 이식 판단

- 삼성 부팅 확인본 `5cc10ab0f1b1af614dbfa24fba23ec592f95ad78`의 zImage와 3.4 원복 이미지의 커널을 대조했다. 각 QCDT 항목에서 `camera@34`와 `camera@0`은 CCI master 0, MSM GPIO 15와 PM8941 GPIO 25·12·29·30, 네 개의 전원 공급자를 공유한다. `@34`에 전원 시퀀스가 있고 공용 `@0`에는 이 속성이 없다.
- 3.4의 `drivers/media/platform/msm/camera/sensor/Makefile`은 `CONFIG_IMX135=y`에서도 `imx135.o`를 제외한다. 링크된 장치 매칭 표와 심벌에서 `qcom,camera`와 공용 드라이버를 확인했다. `qcom,imx135` 전용 매칭 표와 전용 probe는 없었다. 공용 `msm_sensor_driver.c`는 사용자 공간이 전달하는 슬롯·전원 순서를 사용하고 성공한 슬롯을 재검사하지 않는다. MagMa HAL이 사용한 실제 전원 순서는 미확인이다.
- 3.10의 실제 초기화 순서는 카메라 코어, CCI, 공용 센서 드라이버 순이다. CCI 아래 카메라 이름만 있는 노드에 매칭 정보가 없다. 두 커널의 CCI 주소·길이, IRQ, GPIO 19~22를 대조했다. 3.4는 클럭 네 개를 코드에서 지정한다. 3.10은 같은 이름을 DT에서 읽으며 19.2 MHz와 fast-plus용 37.5 MHz를 구분한다. `clock-8974.c`와 `clock-mmss-8974.c`의 일반 8974용 `0.qcom,camera`는 GP0를 사용한다. 두 3.10 DTB에서 MMSS 공급자는 `qcom,mmsscc-8974v2`다. 클럭 이름이 있어도 센서 연결을 보장할 수 없다.
- 삼성 3.4 `camera/sensor/cci/msm_cci.c`는 IRQ 요청 실패 시 매핑을 반납하고 오류를 반환했다. LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 `drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c`는 23차와 파일 해시가 같다. [Nexus 5의 같은 함수](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c)에도 실패 뒤 0을 반환하는 경로가 있다. 같은 실기기 부팅 증상을 해결한 사례는 확인하지 못했다.

## 전체 대조와 한계

| 범위 | r00 | r03 |
|---|---:|---:|
| 활성 compatible 노드 | 443 | 444 |
| 내장 드라이버 매칭 표 | 404 | 405 |
| 모듈 매칭 표만 존재 | 2 | 2 |
| 커널 문자열만 발견 | 12 | 12 |
| 문자열 일치 미확인 | 25 | 25 |
| 확인 대상 공급자 참조 중 활성 대상 | 219 / 219 | 224 / 224 |

위 네 TSV는 23차와 바이트 단위로 같다. 문자열이나 매칭 표만으로 실제 등록·작동 여부를 판정할 수 없다. ARM 커널·모듈 17개·DTB 2개 빌드와 23차 설정·DTB 일치, QPNP·WLED·삼성 카메라 플래시 경로 대조, DSI·NGD 해제, MMSS·XO·CNOC·RPM·exec·PID 1 관련 회귀를 확인했다. 호스트 도구와 ARM return_address의 기존 경고는 남았다. 변경한 두 C 파일의 빌드 경고는 없었다.

C8 실기기에서 새로 확인한 기록은 없다. 이 결과로 검은 화면, Android 부팅, 센서·플래시 구동 여부를 판정할 수 없다. 전원·클럭 설정, 발열 보호, 워치독, RD1과 기존 이미지를 유지했다. 실제 자식 장치를 등록한 뒤의 부분 실패와 사용 중 드라이버 제거는 이번 수정 범위 밖이다. 다음에는 CCI를 공유하는 두 번째 사용자의 reset 완료 대기가 끝났을 때 첫 사용자의 참조와 다음 요청을 보존하는지 점검한다.

## 재현

ARM GCC 4.8, Python 3, Unicorn을 사용했다. OUT은 비어 있는 출력 디렉터리, PREV와 FIX22는 23차와 22차 출력, SAM과 RB는 3.4 출력과 원복 이미지, C8BUILD는 C8 출력이며 C8과 BOOT10은 이전 이미지다. 시험에는 연결된 단말기가 필요 없다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$PREV" --baseline
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$PREV" "$OUT" --output "$OUT/audit"
python3 -B "$T/check_qpnp_io.py" "$FIX22" "$OUT"
python3 -B "$T/check_wled_off.py" "$FIX22" "$OUT"
python3 -B "$T/check_wled_detach.py" "$FIX22" "$OUT"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_jactive_leds.py" "$OUT" "$C8" "$RB" --before "$C8BUILD"
python3 -B "$T/check_dsi_release.py" "$C8BUILD" "$C8" --comparison "$OUT"
python3 -B "$T/check_ngd_release.py" "$OUT" "$BOOT10" --before "$C8BUILD"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```


## 검사 출력 SHA-256

표는 이번 빌드와 기존 파일을 식별한다. 빌드 시간 등으로 재빌드 시 해시가 달라질 수 있다.

| 대상 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `5b7ec9b83e37d8423b870d66f702c09cd542c8d798903cd8899159d10a6f3a86` |
| zImage | `7302e9fa9f89065c0597e25043b1b791c9d69ea8ad21ff0e7353f5dfc7cf427b` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| C8 | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| BOOT10 | `e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18` |
| 공통 RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
| 3.4 원복본 | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
