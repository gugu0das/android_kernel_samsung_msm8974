# E470S · MagMa-NX 3.10.84 · 25차 CCI 다중 사용자 점검

2026년 12월 14일 한국 시간 · `e470s/3.10-magma-jactive`

24차 기준은 `58c5283ce6a73112d99a250ba2353459dd2fe160`이다. 시작할 때 GitHub의 원격 HEAD는 `b45c42943ca3ec4801fd2f17a16df3db7d51bf00`이었다. 새 C8 실기기 기록을 확인하지 못해 24차 점검표의 다음 항목을 진행했다.

## 수정 전 근거

- 24차 ARM 커널의 실제 `msm_sensor_cci_i2c_util`에서 V4L2와 `msm_cci_subdev_ioctl`을 거쳐 초기화를 요청했다. 첫 사용자 정상 등록 후 추가 사용자에게 reset IRQ를 보내지 않아도 성공이 반환되고 참조가 1→2로 증가했다. 뒤늦은 ACK를 한 번 전달한 뒤 새 응답 없이 재시도해도 2→3이 됐다. 읽기 완료 인터럽트만으로도 추가 초기화가 성공했다.
- 별도로 24차 호출자에게 초기화 실패 `-ETIMEDOUT`을 돌려줬다. 초점 구동기와 손떨림 보정 드라이버는 실패를 받았는데도 활성 상태를 기록했다. 그 뒤 각 close를 실행하면 다른 사용자의 참조가 1→0으로 떨어졌다. 같은 장치에서 정상 INIT을 두 번 호출하고 한 번 닫는 경우에도 참조 하나가 남았다.
- 삼성 3.4 `5cc10ab0`의 `drivers/media/platform/msm/camera/sensor/cci/msm_cci.c`는 장치 잠금과 인터럽트 가능한 대기를 사용했다. LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`와 [Nexus 5 2063d180](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c)는 마스터별 잠금을 쓴다. 세 구현 모두 추가 초기화에서 참조를 먼저 올리고 대기 실패를 기록한 뒤 0을 반환했다. 기존 이력 `64247f04a38`과 `056995e951f`은 중복 해제와 전원 종료 후 참조 반납을 다뤘다. 같은 E470S 부팅 증상의 해결 사례는 확인되지 않았다.

## 보드 범위

삼성 3.4 원복 이미지의 네 QCDT 항목에서 후면 `camera@34`와 `camera@0`의 초점 구동기 참조는 모두 `/soc/i2c@f9967000/qcom,actuator@36`을 가리킨다. 별도의 `/soc/qcom,actuator@18`을 이 두 노드가 참조하지 않는다. 3.10은 r00·r03에서 `/soc/qcom,ois@48`에 CCI 0을 선언한다. 센서에서 초점 구동기나 손떨림 보정 노드로 연결되는 참조는 없다. 두 플랫폼 클라이언트는 공용 드라이버 시험용이다. 실제 부품의 유무나 결선을 확정하지 않았고 장치 트리를 변경하지 않았다.

## 변경과 한계

1. `479be57645c21c1a0d44aaebb58f8bd507dff8be`에서 `sensor/actuator/msm_actuator`와 `sensor/ois/msm_ois`의 플랫폼 클라이언트가 획득한 참조를 전원 상태와 별도로 기록한다. 실패는 즉시 반환한다. 같은 클라이언트가 닫히기 전에 INIT을 반복해도 참조는 한 건이다. 모의 전원 종료로 INACTIVE가 되더라도 닫을 때 획득한 참조를 한 번 반납한다.
2. `9b411293f406b75c45c48c19452fc451bfbc4740`에서 `drivers/media/platform/msm/camera_v2/sensor/cci/msm_cci.c`와 헤더를 수정했다. 두 마스터의 INIT·RELEASE가 공통 참조와 마스터 식별자가 없는 reset ACK를 공유하므로 기존 마스터 잠금을 0→1 순서로 얻고 1→0 순서로 반납한다. 전송은 기존대로 해당 마스터 잠금만 사용한다. IRQ는 두 잠금을 획득하지 않는다.
3. 초기화 완료 신호를 읽기·쓰기 완료와 분리했다. 초기화 요청이 있을 때 첫 reset ACK만 완료로 전달한다. 실제 완료 후에만 참조를 늘린다. 추가 사용자의 타임아웃은 `-ETIMEDOUT`으로 전달하고 마스터 설정 여부를 원래 값으로 되돌린다. 기존 대기 시간 500ms는 그대로다.
4. 첫 사용자가 남아 있을 때 이전 ACK가 아직 오지 않으면 다음 INIT은 reset을 보내지 않고 `-EAGAIN`을 반환한다. 이전 응답이 도착하면 이를 소비한 뒤 새 응답을 따로 기다린다. 끝내 응답이 없으면 마지막 사용자가 닫고 IRQ 처리를 완료할 때까지 추가 초기화가 보류될 수 있다. 마지막 종료 또는 최초 초기화 실패에서는 기존 IRQ 정지 후 미처리 상태를 정리한다.

## 검증 범위

실제 ARM 커널의 센서 유틸리티·V4L2 호출·CCI 초기화·IRQ 해석·종료, 초점 구동기와 손떨림 보정기의 설정·종료 함수를 썼다. 인터럽트 전달 시점과 MMIO, 뮤텍스·완료 대기 자체, 선택적 전원과 핀·클럭 API는 모의 처리했다. 잠금 순서와 균형은 확인했다. 진짜 SMP 동시성, 실제 센서·전압·촬영, 전원 차단을 넘긴 하드웨어 지연 응답은 검증하지 않았다. 리셋 IRQ에 요청 번호가 없어 전송 중 복구 리셋과 겹칠 때 응답 소유권은 추가 점검이 필요하다.

| ARM 시험 | 결과 |
|---|---|
| 마스터 조합 0→0, 0→1, 1→0, 1→1 | 정상 참조 0→1→2→1→0, 추가 요청 만료 후 1 유지 |
| 실패 및 재시도 | 최초 GPIO·클럭 실패, 최초 reset 만료 후 정상 재시도, 중복 종료, 지연·중복 ACK, 시간 만료 결정 직후 도착한 ACK, 읽기 완료 단독, ACK 없이 마지막 닫기 통과 |
| 대기 도중 닫기 | 별도 ARM 스택을 쓴 두 실행 흐름을 교차했다. 추가 INIT이 대기할 때 RELEASE가 첫 잠금에서 보류되고 초기화 복귀 후 진행했다. 성공이면 남은 참조 1개, 만료면 0개를 확인했다. |
| 클라이언트 | 두 마스터 각각 실패→닫기, 응답 대기 중 재시도, 늦은 응답 후 정상 등록, 반복 INIT, POWERDOWN→SHUTDOWN→닫기, 직접 닫기, 일반 I²C 분기 통과 |
| 이전 시험 | CCI 등록 오류 16개와 재등록, 기존 센서·플래시 대조, DSI·MMSS·XO·CNOC·RPM·exec·PID 1 회귀 통과 |
| 장치 목록 | r00 443개, r03 444개. 확인 대상 공급자 참조 219개와 224개 모두 활성 대상을 가리켰다. 실제 바인딩은 미확인이다 |

r00·r03 각각 칩 선택자 `0x7e015201`과 `0xb8015201`을 대조했다. 보드별 두 칩은 같은 DTB를 사용한다. 24차 대비 압축 커널에 포함된 설정과 두 DTB, 모듈 17개의 구성 목록, 장치·참조 TSV 4개가 같다. 이번 출력은 ARM 빌드 검증용이며 새 단말기 이미지나 모듈 배포본을 생성하지 않았다. 전압·클럭 설정과 열 보호, 워치독 및 RD1을 유지했다.

## 진단본 이력 확인

`BOOT10`의 `3411a23c853`은 `INT20-C8`의 `a16e7d375b4`보다 앞선 커밋이다. 통합 브랜치는 두 커밋을 포함한다. 확인한 배포·작업 기록에 INT20-C10은 없었다. C7 첫 부팅 4,589행의 SHA-256은 `cabdd2c83237b63450ee374c7a77aeb02085042f48f442c3bac664db9bc32249`다. 263행 I20C7_BUILD, 4,577행 INIT_TRY, 4,583행 E5_OPEN_RET=0과 4,589행 S6_WORK_OUT=2를 재확인했다. /init 열기는 성공했다. CPU 2 배정 관측만으로 PID 1 재개, ELF 적재, Android 사용자 공간 실행을 판단할 수 없다. 이번 카메라 수정과 검은 화면의 인과는 입증되지 않았다.

## 다시 실행

ARM GCC 4.8, Python 3, Unicorn 환경에서 OUT은 25차 Kbuild 출력, PREV는 24차 출력, SAM은 부팅 확인 3.4 출력이다. RB와 C8은 보존한 3.4 원복 이미지 및 C8 진단 이미지다. 비교 시험은 ARM32 설정과 구조체 배치에 의존한다.

```sh
export ARCH=arm CROSS_COMPILE=arm-eabi-
make O="$OUT" HOSTCC="gcc -fcommon" jactivelteskt_defconfig
make -j5 O="$OUT" HOSTCC="gcc -fcommon" KCFLAGS=-g0 KAFLAGS=-g0 \
    zImage modules qcom/msm8974-sec-jactive-r00.dtb qcom/msm8974-sec-jactive-r03.dtb
T=tools/testing/e470s
python3 -B "$T/check_cci_users.py" "$PREV" "$RB" --baseline
python3 -B "$T/check_cci_users.py" "$OUT" "$RB"
python3 -B "$T/check_cci_probe.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_port_inventory.py" "$PREV" "$OUT" --output "$OUT/audit"
python3 -B "$T/check_jactive_camera_path.py" "$SAM" "$RB" "$OUT"
python3 -B "$T/check_source22.py" "$OUT" "$C8" "$RB"
```

## 25차 최종 빌드와 보존 파일 SHA-256

수정 커밋 `9b411293f40`을 기준으로 재빌드했다. CCI·초점 구동기·손떨림 보정 모듈의 내장 오브젝트는 각각 처음 검증한 파일과 해시가 같다. 표의 커널 해시는 최종 빌드에서 측정했다. 빌드 시간과 식별 정보가 바뀌면 커널 해시도 달라질 수 있다.

| 대상 | SHA-256 |
|---|---|
| .config | `dcc8feb47c75b06037d4bb50ba9c7a578fd63a0bbcecee5679bf7a694835963a` |
| vmlinux | `5bebd006d78223d359a806d61831616344bff74a961e823f52ca79cd3c2170a9` |
| zImage | `b10d3c0788157aadf11c10fe0a9fa5f3663485e564591274701f014394911715` |
| msm8974-sec-jactive-r00.dtb | `7d234384c665cade58f9fcd24a136a7544ec0590de59180e1fd9fd88739a4f06` |
| msm8974-sec-jactive-r03.dtb | `8d67c3f13e54070e8b4e3f129b827f2dcdc5ad4489a7fd4d5f982fa9283ad245` |
| msm_cci.o | `cf5cbf8d51ac60bd6d552c107ad1a1ec29142f70d86a88941415d4a241ef0417` |
| msm_actuator.o | `56b3a8910de626d4addcc4cdf490bcbaa9c0bf27bc4ff5b3cdd712ebb1c702e9` |
| msm_ois.o | `a51505c97834d1af1a11a8fc1a257af23828b56dc3c3fce369000ff9a54c2838` |
| SHV-E470S-MagMa-NX-3.10-INT20-C8-PID1-RESUME-BOOT.img | `c056722d241b27aafeb1a94c5f1edcd7b5f47f3b60bd26718f7ceac96fec7cf5` |
| BOOT10 | `e439aa58438c693e81fb5a45d9485c62852b11a5bf87c6b5e46cd7c02eb51f18` |
| SHV-E470S-MagMa-NX-3.4-ROLLBACK-5cc10ab0-BOOT.img | `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f` |
| 공통 RD1 | `29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c` |
