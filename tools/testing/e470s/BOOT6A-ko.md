# SHV-E470S MagMa-NX PCE · BOOT6A MPP1

PM8941의 MPP1 한 개만 Linux의 초기화 대상에서 제외한 비교용 부팅 이미지다. 실기기 부팅과 정지 원인은 미확인이다. 자동 설치 ZIP이 아니다. ROM과 리커버리 변경은 포함하지 않는다.

|용도|파일|SHA-256|
|---|---|---|
|시험 후보|candidate/3.10-453878a6-BOOT6A-MPP1-boot.img|78afd548d3dffd5b321721898dc8c4c0c5a482f6bf9d148a5d471396f46229d7|
|부팅 보고가 있는 LeeG 3.4 원복본|rollback/3.4-5cc10ab0-boot.img|c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f|
|후보에 이미 포함된 MagMa-NX VX PCE E470 R5 기반 RD1|ramdisk/MagMa-PCE-E470-RD1.cpio.gz|29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c|

## 실기기에서 확인한 범위

BOOT6 직전 로그 22,208바이트 1,195행 중 일반 부팅 1회와 리커버리 부팅 1회가 보인다. 203행 PANIC_REG는 알림 등록 성공이다. 267~277행 CPU1~3의 기동 요청, 291행 플랫폼 버스 등록, 416~462행 장치 열거와 보드 전원 초기화에서 정상 반환했다. 018부터 17a까지 355개가 모두 반환했다. 07c와 07d의 JTAG 등록에서 -1이 두 번 있었고 이후 초기화가 이어졌다. 3.10 drivers/soc/qcom/jtag.c에는 접근이 허용되지 않는 경우 -EPERM을 반환하는 경로가 있다.

997행 -17a=0 뒤 998행 +17b만 있고 999행에서 다음 SBL이 시작된다. 배포 BOOT6의 0xc1159298 항목은 qpnp_pin_init 0xc1027800을 가리킨다. debugfs_create_dir 호출 후 spmi_driver_register로 이어진다. 내부 어느 호출까지 실행했는지, 자동 재부팅인지 수동 리셋인지 알 수 없다. 17c smp2p, 17d MDP, 17e DSI 및 /init·마운트·PANIC_ENTER·PANIC_NOTIFY 표식은 없다. pstore는 수집 시 미마운트였다.

## 근거와 변경 한계

부팅 확인 3.4와 BOOT6의 네 QCDT 조합 모두 패널 리셋 GPIO19와 백라이트 GPIO26의 관련 핀 속성은 일치했다. 3.4 r00과 r03에서는 PM8941 MPP1이 disabled였다. BOOT6은 상위 DT의 기본 상태가 남아 활성화됐다. 이 트리의 MSM8974 원본 커밋 315ed003973d 및 37dbcc6051f1은 Linux가 PM8941 MPP1을 변경하면 안 된다고 명시한다.

drivers/of/of_spmi.c의 컨테이너 열거는 비활성 자식을 건너뛴다. drivers/gpio/qpnp-pin.c의 probe는 핀 레지스터 캐시를 읽고 기본 설정을 적용한다. 별도 속성이 없는 핀도 설정 검사를 통과하면 쓰기가 일어날 수 있다. BOOT6의 실제 MPP1 접근은 로그에 보이지 않는다. 453878a6에서는 E470S 공통 DT에 해당 제외만 복원했다. PM8841 MPP1은 건드리지 않았다. 다른 핀의 기본 설정 차이, 패널·전압·보호·워치독은 변경하지 않았다.

## 확인 방법

커널 실행 코드, 모듈 ABI, RD1과 진단 번호표는 BOOT6과 같다. 커널 버전 3.10.84-e470s-dsi-boot6 및 로딩 크기만으로 두 이미지를 구분할 수 없다. 파일은 SHA-256으로 식별한다. 다음 비교 지점은 -17b 반환 및 +17c 진입이다. 그 뒤 MDP와 DSI 등록, 패널 첫 프레임과 사용자 공간은 각각 별도로 확인한다. 같은 로그 수집본을 읽는 명령은 아래와 같다.

```text
python tools/read_boot6.py E470S-logs.tar
```

같은 폴더에 E470S-logs.sha256이 필요하다. 원본 로그는 ZIP에 넣지 않았다. 실제 ARM 코드를 이용한 모의 시험에서는 네 QCDT 조합에서 SPMI 자식 선별이 MPP1~8에서 MPP2~8로 바뀌었다. 순회 대상과 상태는 DT에서 가져왔고 메모리 할당·잠금·자식 전달·자원 변환을 대체했다. SoC, PMIC 버스 동작과 실기기 리셋은 모의하지 않았다.

## 재현

소스 번들과 mbox는 BOOT6 검증 커밋 7c744dda 이후 같은 변경이다. 한 방식만 사용한다. ARM EABI 4.8, Python 3, Unicorn 2.1.4를 사용했다. 별도 출력 디렉터리에 BOOT6의 원본 빌드 결과를 복제하고 DTB 두 개만 다시 생성한다. build.config, 모듈 해시와 번호표는 BOOT6 원본이다. BOOT6A의 장치 트리와 초기화 회귀 결과는 evidence에 있다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/pack_magma.py" "$BOOT6" "$OUT" "$TRIAL"
python3 -B "$T/check_mpp1.py" "$BOOT6" "$LEEG" "$TRIAL" "$OUT"
```
