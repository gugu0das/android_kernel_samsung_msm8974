# SHV-E470S · 35차 카메라 초기화 요청과 반환값

2026년 12월 14일 KST · e470s/3.10-magma-jactive

기준 9392268550706dc5743ce06f3f0242dfd31272b4 · 수정 ac7d25386453a53617fb2d85d9327e1144317a87 · 회귀 4e1593a175a10a35c84bd415a45a0ec6a4ea9ff9

## 확인한 결함

3.10의 카메라 초기화 드라이버가 지원하지 않는 요청과 지원하는 요청의 등록 실패를 모두 성공으로 전달했다. 실제 등록을 요청한 적이 있는지, 센서 등록 함수가 무엇을 돌려줬는지, 최종 V4L2 호출자가 무엇을 받았는지를 구분했다.

| 입력 | 등록 함수 관측 | 수정 전 V4L2 | 수정 후 V4L2 |
|---|---|---:|---:|
| 삼성 3.4 형식으로 3.10에 요청 | 호출 0회 | 0 | -25 ENOTTY |
| 3.10 형식, 해당 슬롯 미등록 | 실제 ARM 코드가 -22 반환 | 0 | -22 EINVAL |
| 3.10 형식, 센서 정보 메모리 할당 실패 | 실제 ARM 코드가 -12 반환 | 0 | -12 ENOMEM |
| 정상 응답 및 실패 후 정상 재시도 | 성공 응답 모의 | 0 | 0 |
| 완료 알림 및 완료 뒤 대기 | 등록 함수 미호출 | 0 | 0 |

수정 범위는 drivers/media/platform/msm/camera_v2/sensor/msm_sensor_init.c의 msm_sensor_init_subdev_ioctl()이다. 명령 처리 결과를 그대로 반환한다. 이 함수가 지원하지 않는 명령은 -ENOIOCTLCMD로 반환하며 drivers/media/v4l2-core/v4l2-ioctl.c의 video_usercopy()가 이를 -ENOTTY로 바꾼다. 수정 후 실패한 요청은 결과를 복사하지 않았다. 서브장치의 알려진 명령 안에 있는 하위 작업과 대기 정책은 유지했다.

이 변경은 공통 3.10 카메라 초기화 드라이버에 적용된다. 기존에 처리하지 않던 다른 명령도 이제 미지원으로 보고된다. 내부의 MSM_SD_SHUTDOWN 통지도 이 함수에서 처리하지 않는다. msm.c의 __msm_sd_close_subdevs()는 그 반환을 사용하지 않고 이어서 s_power를 호출한다. 실제 세션 종료와 다른 보드에서의 앱 호환성은 미확인이다.

## 요청 형식과 공급자

삼성 3.4 5cc10ab0과 3.10의 실제 Kbuild 설정과 ARM 컴파일러로 요청 번호, 크기, 필드 위치를 추출했다. 비교 파일은 include/media/msm_cam_sensor.h와 3.10의 include/media/msm_camsensor_sdk.h다. 해당 3.10 초기화 드라이버와 SDK 헤더는 CAFans 251c5495f8380c0d8d6c21282a83cb394fcbc41f에서 34차까지 같다. 28cddf17d27은 3.10에서 확인된 센서 정보를 호출자에게 전달하도록 바꾼 커밋이다.

| 항목 | 삼성 3.4 | 3.10 |
|---|---:|---:|
| VIDIOC_MSM_SENSOR_INIT_CFG | 0xc00856c9 | 0xc0b456ca |
| sensor_init_cfg_data 크기 / 설정 포인터 위치 | 8 / 4 | 180 / 176 |
| msm_camera_sensor_slave_info 크기 / 전원 배열 위치 | 188 / 52 | 1564 / 184 |
| 전원 배열 크기 / 전원 요청 포인터 위치 | 16 / 0 | 1360 / 672 |
| 개별 전원 단계 크기 / seq_val 위치 | 56 / 4 | 56 / 4 |
| CAM_VAF / CAM_VANA 열거값 | 2 / 3 | 3 / 2 |

크기·위치는 바이트 단위다. 개별 전원 단계 크기만 같다고 상위 요청까지 호환되는 것은 아니다. 형식이 다른 요청을 자동 변환하지 않았다. MagMa에서 사용하는 카메라 라이브러리의 실제 요청 및 응답 형식, 전원 순서는 확보되지 않았다.

아래는 부팅 확인된 3.4 원복 이미지의 공용 qcom,camera 두 슬롯에서 가져왔다. 각 노드의 기본 이름 위치와 해당 이름의 공급자 참조를 같은 DT 안에서 해석했다. 확인한 네 선택자는 r00·r03과 0x7e015201·0xb8015201의 조합이다.

| 슬롯 | 배열 위치 | 기본 이름 | 3.4 공급자 | 3.4 요청 번호 | 3.10 요청 번호 |
|---|---:|---|---|---:|---:|
| 후면 0 | 0 | cam_vdig | 8941_l3 | 0 | 0 |
| 후면 0 | 1 | cam_vio | 8941_lvs2 | 1 | 1 |
| 후면 0 | 2 | cam_vaf | 8941_l23 | 2 | 3 |
| 후면 0 | 3 | cam_vana | 8941_l17 | 3 | 2 |
| 전면 2 | 0 | cam_vdig | 8941_lvs3 | 0 | 0 |
| 전면 2 | 1 | cam_vana | 8941_lvs3 | 3 | 2 |
| 전면 2 | 2 | cam_vio | 8941_lvs3 | 1 | 1 |

- 양쪽의 msm_camera_fill_vreg_params()를 ARM에서 별도 실행했다. 각 커널 고유의 열거값을 입력하고 삼성 이름 표에서 어느 위치를 찾는지 56건 확인했다. 과거 DRIVERS.md가 적은 열거 순서 차이를 슬롯별로 확인한 결과다. 3.4 요청 자체는 3.10에서 등록 함수에 도달하지 않았다. 이 표로 실물에서 전원 두 개가 뒤바뀌었다고 판단할 수 없다.
- 3.4에 있는 28개 공급자 참조의 대상 경로와 이름은 C8과 새 3.10 DT에도 존재한다. 3.10에는 대응하는 공용 카메라 소비자 슬롯이 없다. 3.4의 공급자가 실제 3.10 센서에 연결됐다는 의미로 해석할 수 없다. 별칭 목록·GPIO·레귤레이터·전압·장치 트리는 수정하지 않았다.

## 검증 경계

- ARM 실행 구간은 subdev_ioctl → video_usercopy → subdev_do_ioctl → msm_sensor_init_subdev_ioctl → 해당 시 msm_sensor_driver_probe다. 원복본과 일치하는 삼성 요청 두 건을 대조군으로 썼다. 3.10의 C8 빌드와 34차에서 각각 16건을 실행해 같은 결과를 얻었고, 35차도 16건을 확인했다. 슬롯 번호 0과 2는 3.4 기준이다. 3.10에 빈 슬롯을 등록한 적은 없다.
- 정상 등록은 모의 응답과 이름 복사를 썼다. 실제 ARM 등록 함수는 메모리 할당 실패와 빈 슬롯에서 실행했다. 파일·장치 조회, 메모리 복사, 할당, 뮤텍스, 알림과 출력은 격리 모형을 사용했다. 시험 후 모의 할당 및 잠금 잔여는 모두 0이다. 대기는 이미 완료 알림을 받은 순서만 시험했다. 센서 전원이나 물리 장치에는 접근하지 않았다.
- 기존 C8과 34차의 msm_sensor_init.o SHA-256은 e121fa743730da2a7ed0fb32cebc01f340c57e74cacc409af3c6ef5bc182f991로 같다. 수정 전 커널을 수정 후 기준으로 검사하면 첫 3.4 요청에서 -25를 기대했지만 0을 받아 실패했다.
- jactivelteskt_defconfig로 별도 빌드한 zImage를 풀어 Image와 대조했다. 설정, 두 DTB, ARM 모듈 17개와 센서 등록·전원 관련 세 오브젝트는 34차와 같다. 빌드 도구의 symbol.c, sortextable.c, gen_init_cpio.c와 ARM return_address.c에서 경고가 남았다. 카메라 관련 빌드 경고는 없었다. 기존 C8, BOOT10, RD1과 3.4 원복본의 해시를 확인했다. 새 휴대폰 이미지는 만들지 않았다.

## 부팅 보류

새 C8 실기기 로그가 없고 작업 폴더의 로그는 C7을 가리킨다. 카메라 초기화 요청은 사용자 공간에서 호출하는 경로이고 C7의 기록은 PID 1 실행 재개 전후를 가르지 못한다. 이 변경으로 부팅 원인을 좁힐 수 없어 기존 부팅 시험은 반복하지 않았다. 다음 확인은 C8의 첫 부팅에서 CPU 이동 대기를 거쳤을 때 S8_WAIT_OUT 후 S6_MM_IN이 이어지는지다. 각각 대기 복귀와 초기 메모리 준비 진입까지만 나타낸다.

## 다음 읽기 전용 검토

새 C8 근거가 우선이다. 그 외에는 실제 MagMa R5 배포 파일 중 확보된 HWC·gralloc·관련 Adreno 라이브러리의 의존성과 그래픽 장치 요청을 삼성 3.4 및 배포 C8에 대조한다. 문자열, 호출이 확인된 장치 노드·명령 번호, ARM32 구조체 배치와 커널 처리 여부를 구분한다. 판정은 정적 일치, 정적 불일치, 자료 부족, 실기기 확인 필요로 나눈다. 이후 순위는 카메라, 오디오, RIL이다.

## 재현

Python 3.12, Unicorn 2.1.4와 arm-eabi GCC 4.8을 사용했다. SAM, BASE, OUT은 삼성 3.4, 34차, 35차의 빌드 폴더다. 각 소스와 대응하는 .config, 생성 헤더, .msm_sensor_init.o.cmd, vmlinux가 필요하다. RB, C8, BOOT10은 기존 이미지 경로다. PACKAGE는 별도 소스 패키지의 압축 해제 위치다.

~~~sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B "$T/check_camera_init_layout.py" "$SAM" "$OUT" > "$OUT/layout.json"
python3 -B "$T/check_camera_init_dispatch.py" "$SAM" "$OUT/layout.json" s34
python3 -B "$T/check_camera_init_dispatch.py" "$BASE" "$OUT/layout.json" baseline
python3 -B "$T/check_camera_init_dispatch.py" "$OUT" "$OUT/layout.json" fixed
python3 -B "$T/check_camera_slots.py" "$SAM" "$RB" "$OUT" "$C8" "$OUT/layout.json"
PYTHONPATH="$T:$PYTHONPATH" python3 -B "$PACKAGE/check_build.py" "$BASE" "$OUT" "$C8" "$RB" "$BOOT10"
~~~
