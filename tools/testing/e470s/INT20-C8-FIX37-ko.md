# SHV-E470S 37차 · MagMa 단일 영역 화면 갱신 호환성

2026년 12월 14일 KST · e470s/3.10-magma-jactive

**R5의 184바이트 화면 갱신 요청이 3.10 ARM 모의시험에서 대기열에 들어갔다.** 배포 C8과 수정 전 통합 커널은 같은 요청에 -ENOSYS를 반환했다. 수정 후에는 3.4와 같은 단일 영역 정보를 유지하고 실제 화면 갱신 범위를 1080×1920으로 계산했다. 실기기에서 이 경로까지 도달했는지와 화면 표시는 미확인이다.

## 근거와 적용 범위

| 구분 | 기준 |
|---|---|
| 삼성 부팅 확인 3.4 | 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 |
| 배포 INT20-C8 | a16e7d375b49339e8d1737045d2549b9e8c1360c |
| 직전 통합 트리 | ef65fd15e9235f13a0dedd76772bf61baf2f897c |
| 기능 수정 | 49ff9f130fb69dbffa350c2b0717799271f5d4ac |
| ARM 회귀 | 2f4cc9187fe349d959fc7ddea108477e36791dc9 |

36차에서 대조한 [MagMa-NX PCE 공개 배포본](https://drive.google.com/file/d/1RVbfVSueIMUH7tGZi8JG84uLyrLseabn/view)의 E470용 hwcomposer.msm8974.so 및 공통 liboverlay.so, libc.so의 SHA-256을 재확인했다. E470 설치 메뉴의 커널 표기가 gugu0das R5다. 원본 ZIP의 SHA-256은 0ea536caebafc4d7665adaa25410f129c4a1a03bed18cd89c251f0cb2de3f8c3이다. 원본 바이너리는 테스트 코드에 포함하지 않았다.

- mdss_dsi_panel_init에서 samsung,jactivelteskt와 samsung,e470s-s6d6fa0가 모두 일치할 때 전용 플래그를 둔다. 스플래시 처리 플래그와 별도로 사용한다. mdss_fb_do_ioctl에서 인덱스 0, MIPI 비디오, 분할 없음 조건까지 확인한다.
- 정확한 구형 명령 0x40b86da4만 기존 0x40c86da4 처리로 넘긴다. 종료·모드 전환 검사와 기존 커밋의 대기 순서를 유지한다. flags, wait_for_finish, var, 단일 roi를 184바이트만 복사한다. roi와 l_roi의 시작은 168이고 r_roi의 시작은 184다. r_roi는 0으로 초기화한다. 별도 전압·클럭·디스플레이 모드 변경은 없다.
- 삼성 3.4의 mdss_mdp_ctl.c 내 mdss_mdp_set_roi는 비디오 모드에서 전체 갱신한다. C8과 통합 트리의 두 보드에 qcom,partial-update-enabled가 없고 패널은 1080×1920 비디오, 최대 단일 믹서 폭은 2048이다. mdss_mdp_overlay.c 내 __validate_and_set_roi와 mdss_mdp_set_roi가 기존 전면 갱신 조건을 적용한다. 부분 요청은 대기열까지 원좌표를 유지한다. 실제 패널의 부분 갱신 기능을 켜지 않았다.
- C8과 통합 트리의 전체 DT는 과거 LED 이식 등으로 다르다. 양쪽의 해당 패널 설정을 각각 검사했다. 이번 수정 전후 통합 r00/r03 DTB와 .config는 동일하다.

## ARM 결과

각 행은 두 보드 리비전과 칩 ID 0x7e015201·0xb8015201의 네 선택자에서 확인했다. 같은 리비전의 칩 두 개는 같은 DTB와 커널 코드를 사용한다. 수치는 시험 시나리오 수이며 독립 실기기 부팅 횟수로 환산할 수 없다.

| 기준 | 선택자당 건수 | 구형 전체·부분·빈 요청 | 현행 200바이트 |
|---|---:|---|---|
| 3.4 | 9 | 각 1회 저장 | 지원하지 않음 |
| 배포 C8 | 26 | -38, 미저장 | 처리 |
| 수정 전 통합 | 26 | -38, 미저장 | 처리 |
| 수정 후 통합 | 35 | 각 1회 저장 | 기존 동작 유지 |

R5 HWC의 0번 화면 호출에 전체 영역과 (24, 64, 256, 96)을 넣었고 liboverlay의 fd 단독 호출로 빈 영역을 확인했다. 구형과 현행 요청 모두 pan 입구와 대기열의 구조체 전체를 대조했다. 저장된 요청을 별도 ARM 오버레이 진입점에 넣어 mdss_mdp_set_roi 반환 직후까지 확인했다. 새 요청의 서로 다른 좌우 영역도 보존했다.

- 수정본 140건 통과. 각 선택자에서 현행 요청 13건과 범위 밖 요청 7건은 수정 전후 분기·반환·저장 결과가 같다. 다른 보드·패널·보조 화면·명령 모드·분할·다른 크기 또는 방향의 요청은 호환 대상으로 받지 않는다.
- 준비 실패 -5는 대기열에 넣지 않고 R5 libc에서 errno 5로 전달됐다. 꺼진 화면과 전환 중 -1, 종료 중 -108, 대기 실패 -110을 확인했다. 저장 전 대기 실패는 0건, 저장 후 완료 대기 실패는 1건이 남았다. 모든 경우 ioctl 참조 수는 0으로 돌아왔다.
- 복사 모형이 4바이트 미복사를 반환한 경우 기존 200바이트 경로는 원래의 양수 4를 그대로 반환한다. 이는 기존 경로의 한계로 남겼다. 새 184바이트 경로는 -EFAULT를 반환한다. 둘 다 커밋을 등록하지 않는다.
- 장치 트리 조회와 초기화는 보드 판별 뒤 타이밍 파싱 입구에서 멈췄다. 프레임버퍼와 전원 상태, 메모리 복사, 동기화, 시스템 호출 연결, 주변 장치 동작은 모형이다. HWC는 준비된 단일 레이어를 가정했다. 커널 작업 스레드의 실제 실행 순서와 하드웨어 전송·표시 결과는 확인하지 않았다.

## 빌드와 보존

ARM GCC 4.8로 별도 출력 폴더에 zImage·모듈·두 보드 DTB를 빌드했다. 변경 소스의 해시와 컴파일을 확인했다. zImage 압축을 풀어 Image와 비교했다. 기존 arch/arm/kernel/return_address.c의 unwind 경고가 남았다. 변경한 MDSS 코드에서 빌드 경고는 없었다. 17개 모듈과 두 DTB는 직전 통합 빌드와 동일하다. 핸드셋용 boot.img는 생성하지 않았다.

| 파일 | SHA-256 |
|---|---|
| 로컬 시험 zImage | f65342046e6ddf37f9f1cd3bc0a8f0f676c20cb798534aab7d652a327270fc2c |
| 배포 C8 | c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5 |
| C8 압축 RD1 | 29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c |
| 3.4 원복 | c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f |

## 재현과 원복

Python 3.12와 Unicorn 2.1.4를 사용했다. ROM은 원본 배포 디렉터리 구조다. SAM·C8_BUILD·BASE·OUT에는 각 소스의 vmlinux, .config, 생성 헤더, .mdss_fb.o.cmd가 필요하다. C8과 원복본은 36차에 검증한 해당 빌드와 이미지의 쌍을 쓴다. C8의 DT는 배포 파일에서, 통합 트리의 DT는 Kbuild 산출물에서 읽는다.

~~~sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
T=tools/testing/e470s
mkdir -p "$OUT"
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
  zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
python3 -B "$T/check_magma_display.py" "$ROM" "$SAM" s34 "$RB" > "$OUT/rb-test.json"
python3 -B "$T/check_magma_display.py" "$ROM" "$C8_BUILD" base "$C8" > "$OUT/c8-test.json"
python3 -B "$T/check_magma_display.py" "$ROM" "$BASE" base - > "$OUT/base-test.json"
python3 -B "$T/check_magma_display.py" "$ROM" "$OUT" fixed - > "$OUT/fixed-test.json"
cmp "$OUT/c8-test.json" "$OUT/base-test.json"
~~~

기능만 원복할 때는 49ff9f130fb를 revert한다. ROM, C8, RD1, 3.4 원복본은 변경하지 않았다.

**다음 확인 한 가지**는 C8 첫 부팅 로그의 PID 1 대기 반환 S8_WAIT_OUT 이후 초기 메모리 준비 진입 S6_MM_IN이 이어지는지다. C8 폴더에 남은 tar는 C7을 가리킨다. 사용자 공간의 화면 커밋 결과로 초기 부팅 경계를 판정할 수 없다.
