# SHV-E470S 3.10 · 34차 카메라 전원 이름 목록

2026년 12월 14일 KST · 통합 브랜치 e470s/3.10-magma-jactive · 시작 021af4ccf0cb7bc83f8e34282ff4299f461cd243

## 재현한 경고

정상적인 별칭 목록도 파서에서 커널 경고를 한 번 발생시켰다. 수정 4f9cd8c897d5db39e30b07207501480b4ba6e4eb에서 목록 존재 여부를 of_find_property()로 확인한다. 공통 카메라 파서의 한 호출에만 적용했다. OF 자체의 경고 정책, 드라이버의 이름 선택·오류 반환, 보드 설정은 유지했다. 시험 커밋은 ea165d287c9c911c7cc4f4d610e410e9c6f6ef7f다.

- 3.10의 drivers/media/platform/msm/camera_v2/sensor/io/msm_camera_dt_util.c, msm_camera_get_dt_vreg_data()는 기본 이름 개수만큼 별칭을 모두 읽고 나서 타입 배열을 읽는다. 기존 1129행 부근의 of_property_read_bool()은 값이 있는 속성에 대해 include/linux/of.h 616행에서 WARN_ON을 호출한다. 값이 있는 문자열 목록은 정상 입력이다.
- 4ecd31a0c6a에서 불리언 속성의 값 길이 경고가 생겼고 d4c80c4f080에서 비표준 전원 이름을 지원했다. CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f의 해당 파서와 수정 전 통합본의 동작은 같다. include/linux/of.h의 Git blob도 18a9b2ef262d6a287d882f149a19566ffe39160b로 같다.
- 같은 디렉터리의 msm_camera_io_util.c, msm_camera_config_single_vreg()는 1이면 별칭, 0이면 기본 이름을 선택한다. 삼성 3.4 5cc10ab0의 include/media/msm_cam_sensor.h에서 1은 REG_VS이고 drivers/media/platform/msm/camera/sensor/io/msm_camera_io_util.c 484행은 기본 이름을 사용한다. 타입 1에 별칭이 없는 삼성 조건의 결과는 [33차 기록](INT20-C8-FIX33-ko.md)에 있다.
- 정상 대조군은 위 CAFans 커밋의 arch/arm/boot/dts/qcom/msm8909-camera-sensor-skuc.dtsi 29–31, 71–73, 109–111행이다. Git blob 95897da49ea06f183da7851e61e3aa6d0270cfcf를 확인하고 세 곳의 이름 두 목록과 타입만 추출했다. MSM8909의 전압이나 결선은 사용하지 않았다.

## ARM 판정표

기본 이름 순서는 cam_vio, cam_vana다. 표의 반환은 파서가 돌려준 값이다. 이름 선택은 각 위치를 독립 호출해 관측했다. 세 CAF 노드의 입력 형식은 서로 같다.

| 모의 입력 | 타입 | 파서 반환 | 위치 0 / 위치 1 조회 이름 | 경고 호출 합계 전 → 후 |
|---|---|---|---|---|
| CAF camera@42, @0, @1 | 1 0 | 0 | cam_vio / cam_vana | 3 → 0 |
| 값이 없는 별칭 속성 | 1 0 | -61 | 첫 이름에서 중단 | 0 → 0 |
| cam_vio 한 개 | 1 0 | -61 | 두 번째 이름에서 중단 | 1 → 0 |
| 실패 후 정상 목록 재시도 | 1 0 | 0 | cam_vio / cam_vana | 1 → 0 |
| 별칭 순서만 뒤집음 | 1 0 | 0 | cam_vana / cam_vana | 1 → 0 |
| aliasA, aliasB | 1 0 | 0 | aliasA / cam_vana | 1 → 0 |
| aliasA, aliasB | 0 1 | 0 | cam_vio / aliasB | 1 → 0 |
| 별칭 속성 생략 | 0 0 | 0 | cam_vio / cam_vana | 0 → 0 |

- 짧은 목록은 타입 0 위치라도 해당 이름 읽기가 실패한다. drivers/of/base.c의 of_property_read_string_helper()가 -ENODATA를 반환했다. 파서의 반환 개수와 남은 모의 할당은 모두 0이고 공급자 조회도 없었다.
- 길이가 맞으면 뒤집힌 목록도 문법상 통과한다. 정상 예시와 다른 조회 결과를 확인했다. 실제 보드에서 허용되는 별칭이나 공유 관계를 확인하기 전에는 순서를 강제하거나 중복을 일괄 거부할 수 없다.
- 33차 ARM 빌드 0d9ef0aa2ea와 수정본의 vmlinux에서 실제 카메라 파서, OF 문자열·정수 읽기, 공급자 이름 선택을 실행했다. 속성 조회, 할당, 출력, 경고 처리, 공급자는 모의 처리했다. warn_slowpath_null 진입 시 파일과 행을 기록했다. regulator_get은 이름 기록 뒤 -EPROBE_DEFER를 반환하며 다음 전원 조작에 도달하면 시험이 실패한다. 실제 레일 활성화 또는 연속 전원 시퀀스는 검증하지 않았다.
- 수정 전 커널은 수정 후 기대값으로 실행하면 첫 정상 노드에서 경고 1회로 실패했다. 같은 10개 입력의 수정 후 경고는 0회이며 파싱 순서·반환·조회 이름이 모두 보존됐다.

## 적용 범위와 부팅

r00과 r03의 0x7e015201 및 0xb8015201 선택자에서 카메라 전원 이름·별칭·타입 속성은 없고 두 DTB는 33차와 바이트가 같다. 설정과 ARM 모듈 17개도 동일하며 zImage의 압축을 풀어 Image와 대조했다. 기존 arch/arm/kernel/return_address.c의 unwind 관련 컴파일 경고는 남았다. 전압·열 보호·워치독, BOOT10, C8과 내장 RD1, 3.4 원복본을 유지했다. 새 휴대폰 이미지를 만들지 않았다.

새 C8 부팅 기록이 없어 기존 PID 1 시험과 30–32차 검사는 반복하지 않았다. 이번 경고와 C8의 부팅 중단을 연결할 증거는 없다. 다음 확인은 C8의 첫 부팅에서 CPU 이동 대기 경로를 탔을 때 S8_WAIT_OUT 뒤 S6_MM_IN이 기록되는지다. 두 표식은 대기 복귀와 메모리 준비 진입만 보여 준다.

## 재현

통합 트리 루트에서 Python 3.12, Unicorn 2.1.4 및 arm-eabi GCC 4.8을 사용한다. BASE는 33차 ARM 출력, OUT은 수정본 출력이다. CAFans 고정 커밋이 로컬 Git에 있어야 한다. 33차와 같은 설정에서 별도 출력 경로로 빌드했다.

~~~sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
set -o pipefail
mkdir -p "$LOGS"
python3 -B "$T/check_camera_vreg_names.py" "$BASE" --baseline | tee "$LOGS/before.log"
python3 -B "$T/check_camera_vreg_names.py" "$OUT" | tee "$LOGS/after.log"
PYTHONPATH="$T:$PYTHONPATH" python3 -B "$PACKAGE/check_build.py" "$BASE" "$OUT" "$C8" "$RB" "$BOOT10" "$LOGS"
~~~

마지막 줄은 별도 소스 패키지의 파일과 이전 배포본 세 개를 이용한 무결성 검사다. 빌드 시각과 호스트 표기에 따라 커널 해시는 달라질 수 있다.
