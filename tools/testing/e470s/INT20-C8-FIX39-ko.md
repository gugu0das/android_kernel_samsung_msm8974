# SHV-E470S 39차 · MagMa R5 회전 요청과 레이어 형식

2026년 12월 14일 KST · e470s/3.10-magma-jactive · ARM32

**레이어 준비 요청은 보류했다. 별도로 크기가 지정된 구형 회전 SET만 처리한다.** 이 검증은 부팅 후 그래픽 라이브러리가 호출될 때의 호환성을 다룬다. C8에서 사용자 공간이 실제로 실행됐는지, 화면이 검게 된 이유가 무엇인지는 확인되지 않았다.

| 기준 | 커밋 |
|---|---|
| 부팅 확인 삼성 3.4 | 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 |
| 배포 INT20-C8 | a16e7d375b49339e8d1737045d2549b9e8c1360c |
| 37차 통합 트리 | 75a243750bd8e109a715d62bee9c41452ecba150 |
| 39차 회전 처리 | 7647d6c19c7a659b3fb3865d18f46be1474db763 |
| 39차 ARM 회귀 | 10cdf1baf5309e15acc9c449202cf39036817bc0 |

## PREPARE를 구분할 근거

- 삼성 3.4 include/linux/msm_mdp.h와 3.10 include/uapi/linux/msm_mdp.h 모두 0xc0106da9, 16바이트다. 필드는 개수, 포인터 배열, 확장용 flags, 처리 개수다. 처리 개수는 출력이다. 버전·개별 레이어 길이 필드가 없다. MDSS의 __handle_ioctl_overlay_prepare는 각 포인터에서 해당 커널의 sizeof(struct mdp_overlay)를 요청한다.
- 38차에서 보관한 MagMa-NX PCE의 R5 HWC와 liboverlay를 사용했다. IFBUpdate::prepareAndValidate 0x108a8에서 선행 준비가 성공하고 활성 파이프가 있으면 0x108c6에서 validateAndSet으로 간다. MdpCtrl 0x712e–0x7142에서 16바이트를 비우고 개수와 배열을 넣는다. 0x5858의 DISPLAY_COMMIT은 별도 화면 갱신 경로다. 회전용 fd는 MdssRot::init이 별도로 연다.
- [CAF 계열 HWC의 기본 화면 준비](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/libhwcomposer/hwc.cpp#L288-L334)와 [화면 갱신](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/libhwcomposer/hwc.cpp#L655-L727)은 별도 콜백이다. [FBUpdate](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/libhwcomposer/hwc_fbupdate.cpp#L69-L75)와 [MDPComp](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/libhwcomposer/hwc_mdpcomp.cpp#L1932)는 준비 중 validateAndSet을 부른다. [목록 생성](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/liboverlay/overlayMdp.cpp#L383-L396)에서 0으로 초기화하고 개수와 배열을 설정한다. 선택적 스케일 함수가 없는 정상 경로가 있다. [최종 호출](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/liboverlay/mdpWrapper.h#L183-L212)에 필수 버전 협상은 없다.
- [LG MSM8992 참고 헤더](https://github.com/LineageOS/android_kernel_lge_msm8992/blob/2db935192875dcbe30910b5d32e513cb715bca5e/include/uapi/linux/msm_mdp.h#L648-L668)는 이식 대상과 보드가 다르다. 3.10 공개 헤더의 구조와 일반 호출 순서 대조에만 사용했다. 이 소스로 빌드된 네이티브 HAL이 실기기에 설치됐다고 가정하지 않았다.
- ARM 대조는 3.4, C8, 37차와 위 참고 헤더로 각각 1개·2개 레이어를 표현했다. 포인터와 개수가 같으면 716·724바이트 두 형식 모두 바깥 인수의 모든 바이트와 명령 번호가 같다. 첫 준비 전에 별도 SET이나 COMMIT이 필요하다는 계약도 찾지 못했다. 먼저 온 COMMIT이 있더라도 다른 요청의 형식을 선언한다는 근거가 없다. 38차의 명시적 형식 변환 시험은 입력 형식이 미리 지정된 조건에서만 유효하다. 프로세스명, 필드 값이나 사용자 메모리 접근 여부로 추정하지 않는다.

## 명시적인 회전 SET

R5 liboverlay.so의 MDPVersion 500 조건에서 MdssRot을 선택하는 분기를 확인했다. 0x8478의 init에서 fb0을 열고, 0x86e0의 reset에서 716바이트를 초기화한다. setSource, setCrop, setFlags, setTransform, doTransform과 commit을 ARM에서 실행했다. 640×480 RGBA를 90도 회전하는 시험에서 플래그는 0x84, 목적지는 480×640이다. 0x855c의 첫 ioctl 0xc2cc6d87이 R5 libc까지 전달된다. 참고 [MdssRot](https://github.com/LineageOS/android_hardware_qcom_display/blob/cedd62af6303983c7e61f2f188c25b2d28bd7b5b/liboverlay/overlayMdssRot.cpp#L153-L185)도 ROT_ONLY와 반환된 세션 ID를 사용한다.

- 기존 3.10은 0xc2d46d87을 받는다. 구형 호출은 C8과 37차에서 모두 회전 처리 전에 -38을 돌려줬다. R5 libc errno 38과 회전 함수 실패 반환까지 확인했다. 3.4는 같은 요청을 716바이트로 받아 회전 설정 함수까지 갔다.
- 수정은 jactivelteskt와 S6D6FA0가 일치하는 ARM32 기본 비디오 패널, 단일 화면의 명시적 구형 번호와 MDSS_MDP_ROT_ONLY에 한정했다. 대기 정책은 기존 SET을 따른다. 전달된 요청은 716바이트만 복사한다. 공통 앞부분을 유지하고 user_data부터 scale까지 옮긴다. 구형에 없는 priority와 color_space는 이 회전 경로에서 사용하지 않으며 0으로 초기화한다. 기존 mdss_mdp_overlay_set을 통해 처리한 뒤 결과의 ID와 출력 포맷을 구형 위치로 복원한다. 반환 복사가 실패하면 이번 요청에서 생성한 세션만 해제한다.
- 일반 레이어와 GET, PREPARE, 37차 갱신 처리, 전원·열·워치독 설정과 배포 파일은 유지했다. 실기기에 적용한 이미지는 없다.

## ARM 결과와 재현

| 대상 | 선택자당 시험 | 핵심 관측 |
|---|---:|---|
| 3.4 | 1 | R5 첫 요청이 회전 설정에 도달하고 모의 세션 ID를 받음 |
| C8 및 37차 | 각각 26 | 두 커널의 결과 일치. R5의 구형 SET은 회전 함수 진입 전에 거부됨 |
| 39차 | 48 | 네 선택자에서 총 192건 통과. 네이티브와 구형의 대응 14쌍씩 결과 일치 |
| 기존 갱신 회귀 | 35 | 총 140건 통과. 37차와 결과 파일 일치 |

- 수정 후 실제 3.10 세션 관리 코드에서 첫 ID 0x40000000을 발급했다. R5의 반환과 저장 값이 일치했고, 해제 후 세션과 프로세스 목록이 비었다. 90도 YUV 대조에서 포맷 2가 6으로 돌아왔다. 믹서가 없는 경우 -16, 세션 할당 실패 -12, 대기 실패 -110을 확인했다. 사용 중인 세션의 응답 복사가 실패하면 세션이 보존되고, 새 세션에 같은 실패가 나면 해당 세션을 해제했다.
- 일반 SET, GET, 다른 크기·방향, 다른 기종·패널, 보조 화면·분할·명령 모드는 구형 호환 대상에서 제외했다. 새 명령의 기존 동작은 비교한 범위에서 유지됐다.
- ARM zImage의 압축 해제 결과와 Image가 같았다. zImage SHA-256은 `ae5eae2a2f2c5323e50c8977ea1d1cc775ceb7fbf734d868e9dff64655347ed4`이다. 이는 커널 빌드 산출물의 해시다. 37차 대비 최종 설정·모듈 17개·r00/r03 DTB는 바이트 단위로 같았다. 배포 C8·RD1·BOOT10·3.4 원복본 해시는 기존 값과 같았다.

3.4 대조는 회전 설정 함수 경계의 모의 성공과 사용자 복귀까지다. 3.10의 별도 시험은 실제 mdss_mdp_rotator_setup, 검사, 세션 할당·등록·해제를 실행했다. 메모리 할당, 장치 열기, 잠금·작업 큐, 믹서와 DMA 파이프 등 외부 자원은 모의했다. 이 결과는 동시 실행이나 픽셀 출력에 대한 검증이 아니다. 칩 ID 두 개씩이 동일한 리비전별 DTB를 공유한다.

37차와 같은 도구 체인과 설정으로 별도 출력 디렉터리를 사용한다. ARM GCC 4.8, Python 3, Unicorn 2.1.4가 필요하다. ROM은 36차의 원본 추출 구조이며 테스트 코드는 사용한 라이브러리 해시를 확인한다.

~~~sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
  zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B "$T/check_magma_rotator.py" "$ROM" "$SAM" s34 "$RB" > s34.json
python3 -B "$T/check_magma_rotator.py" "$ROM" "$C8_BUILD" base "$C8" > base.json
python3 -B "$T/check_magma_rotator.py" "$ROM" "$BUILD37" pre - > pre.json
python3 -B "$T/check_magma_rotator.py" "$ROM" "$OUT" post - > post.json
python3 -B "$T/check_magma_display.py" "$ROM" "$OUT" fixed - > display.json
~~~

기능 커밋만 되돌리면 37차 동작으로 복귀한다. 새 C8 부팅 기록은 없었다. 부팅 판정 기준은 동일 첫 세션의 S8_WAIT_OUT 이후 S6_MM_IN이다. 그래픽 쪽 다음 확인은 R5 회전 설정에서 받은 세션 ID가 후속 OVERLAY_PLAY에 같은 값으로 전달되는지다.
