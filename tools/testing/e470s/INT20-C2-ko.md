# SHV-E470S MagMa-NX 3.10 INT20-C2

## C1 실기기 기록

SHA-256 짝을 확인한 39,424바이트 TAR에서 last_kmsg 36,337바이트, 2,432행과 상태 표를 읽었다. pstore는 마운트되지 않았다. 263행 I20C1_BUILD와 단일 커널 세션으로 C1을 식별했다. 이 표식은 기기에서 파티션 전체의 해시를 읽은 결과와 구별한다.

| 행 | 관측 | 판정 |
|---|---|---|
| 1018–1032 | PANEL_REGISTER, DSI_RET=0, 별도 -19, SPLASH_IMPORT=0 | 로고 인계 성공. 첫 프레임은 미확인 |
| 2074–2171 | 148과 149의 응답 일치, ACK 반환 0, S1 요청 해제 반환 0, -362=0 | 임시 레귤레이터 정리를 통과 |
| 2172–2196 | +363, C20_ENTER, C20_LOCKED, CXO_CLK_SRC, CXO_GCC, CXO_MMSS의 F | 잠금과 앞 세 클럭의 두 호출이 반환 |
| 2198–2200 | C20_D_MMSSNOC_AHB_CLK, C20_U_MMSSNOC_AHB_CLK | 네 번째 clk_disable 반환. 다음 clk_unprepare 완료는 미관측 |
| 2201 이후 | 부트로더와 복구 진입 | 재시작 경위, 패닉, 실측 주파수, Android init은 미확인 |

INT19와 슬롯 진입 844개 및 반환 843개가 일치했다. C20_RPM_FAIL은 관측되지 않았다. C1의 rc=4는 해제 순번이다. 기록기는 경합 시 표식을 생략할 수 있다.

## 원본 대조

| 소스 | 정상 순서와 차이 |
|---|---|
| 삼성 3.4 로컬 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 | arch/arm/mach-msm/clock-8974.c 5924–5925의 활성 전용 40MHz 설정과 prepare_enable. clock.c 834행에서 임시 참조 해제 |
| [LG G2 CAFans 3.10.84](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/mach-msm/clock-rpm-8974.c#L323-L345) | C1의 RPMCC 파일과 바이트 동일. 일반 클럭 등록 후 활성 요청. [일반 참조 반환](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/clk/qcom/clock.c#L1131) |
| [Nexus 5 Hammerhead 3.10.94](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/arch/arm/mach-msm/clock-rpm-8974.c#L323-L345) | 같은 40MHz 순서. 초기 RPM scaling 반환 검사에 차이. [일반 참조 반환](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/clk/qcom/clock.c#L889) |
| [AOSP MSM8974 21d7afe4](https://android.googlesource.com/kernel/msm/+/21d7afe4817a1879e8d7c99b83c26ef3f4f5691b/arch/arm/mach-msm/clock-8974.c#5387) | 활성 전용 40MHz, 절전 0이라는 같은 계약 |

Qualcomm 이력에서 [40MHz 도입](https://github.com/CAFans/android_kernel_lge_msm8974/commit/0b49e5933618ee93c897b18b70b4651d6c2d1ef4), [자원 번호를 4에서 3으로 정정](https://github.com/CAFans/android_kernel_lge_msm8974/commit/6ac25aa152da05a09bd2631cdb22ee6673cd6767), [컨트롤러별 장치 분리](https://github.com/CAFans/android_kernel_lge_msm8974/commit/d9a89d6af69951c6c8885dd5dd8efe17e42e5be7)를 확인했다. 이 트리에는 이미 자원 3이 적용돼 있다. 조사한 이력에서 동일한 부팅 중단 증상을 해결한 커밋은 확인하지 못했다.

## C2 적용 범위

- 4cfba5e38c8에서 samsung,jactivelteskt의 mmssnoc_ahb_a_clk 소유자가 설정과 준비 및 활성화 결과를 확인한다. 활성화 실패 때 해당 준비만 반환한다. 성공한 소유권을 재취득하지 않는다. 일시적 -ENOMEM 또는 -EAGAIN은 기존 late 경계에서 한 번만 재시도한다. 이미 등록한 공급자는 유지하고 남은 소유자 오류는 기존 콜백 오류가 없을 때 슬롯 363에서 반환한다. 다른 클럭이나 일반 인계 목록의 해제는 건너뛰지 않는다.
- 6135dd6882b에서 E470S 부팅 중 버스 형식 0x316b6c63, 자원 3, 주파수 키 0x007a484b인 단일 요청의 대기 항목 할당 실패를 전송 전에 중지한다. 기존 전송 실패 값 0은 대기 API에서 -ENOMEM이 된다. S1, noirq, 다른 자원과 절전 버퍼 경로는 별개다.
- 06115abe837에서 I20C2_BUILD 표식과 임시 해제 경계를 기록한다. 40MHz, 전압, 온도, 워치독, RD1은 그대로다. 정상·실패 시험의 전송값은 요청 단위 kHz이며 실제 동작 주파수가 아니다. 영구 실패 시 0 요청 가능성은 남는다. 무기한 임시 참조를 잡거나 거부 응답을 성공으로 대체하지 않는다.

## 판독 순서

1. I20C2_BUILD로 세션을 구분한다. M2_RATE_RET, M2_PREP_RET, M2_ENABLE_RET는 활성 전용 설정 단계다. M2_RETRY는 한 번의 재시도, M2_OWNER_RET은 늦은 점검 시점의 최종 결과다.
2. 네 번째라는 순번은 달라질 수 있다. C20_U_MMSSNOC_AHB_CLK 뒤의 M2_UNPREP_IN과 M2_REFS는 준비 잠금 전과 획득 후를 구분한다. 참조가 2개 이상이면 아직 마지막 사용자가 아니므로 RPM 전송 없이 반환할 수 있다.
3. 마지막 참조라면 M2_RPM_IN과 M2_PEER_EN으로 공급자 잠금과 반대쪽 활성 상태를 구분한다. 일반 요청 해제 중 정상적인 M2_A_KHZ는 40000, M2_S_KHZ는 0이다. 초기 인계 중 최대값 요청과 혼동하지 않는다.
4. M2_QUEUE는 송신 전 대기 항목 등록이다. M2_SEND_RET이 1이면 절전 버퍼 등 즉시 반환 경로여서 수신 증거로 쓰지 않는다. 실제 메시지 번호가 붙은 경우 M2_MATCH와 M2_WOKE의 번호를 대조한 뒤 M2_WAIT_RET과 M2_A_RET 또는 M2_S_RET을 확인한다. 응답이 매우 빠르면 MATCH가 송신 함수 반환보다 먼저 기록될 수 있다.
5. M2_UNPREP_OUT, C20_F_MMSSNOC_AHB_CLK, C20_DONE, -363=0, +364까지가 이 구간의 통과 기준이다. INIT_EXEC, 마운트와 프레임 표식은 따로 판정한다.

## 검증 기록

- C1과 C2의 링크된 ARM 코드를 같은 입력으로 대조했다. E470S r00/r03과 0x7e015201/0xb8015201 조합별 14조건을 검사했다. DT 활성 상태는 각 이미지에서 읽고 플랫폼 자원, 장치 등록, 주변 장치와 동시성은 모의 처리했다.
- RPM 전송 10조건과 클럭에서 RPM까지 연결한 3조건을 통과했다. 대기 항목 할당 실패 때 C1은 송신 후 0을 반환했다. C2는 송신 전에 -12가 전달되고 후속 재시도가 성공하면 일반 참조 반환 시 40000을 요청했다. 오류 응답 -5를 준 경우 늦은 점검도 -5로 끝났고 활성 유지 요청은 확보되지 않았다. 실기기 원인은 미확인이다.
- 기존 클럭 64조건, 일반 클럭 인계와 경계, S1, RPM, 로그 회수 및 11~20차 회귀를 통과했다. 동일한 jactivelteskt_defconfig로 ARM 커널, 모듈 17개, DTB 두 개를 빌드했다. 기존 호스트 도구와 ARM 경고가 남아 있다. 독립 이미지에 별도 모듈은 설치하지 않는다.
- 최종 이미지의 네 QCDT 항목을 분해해 ARM 진입을 모의 실행했다. Image는 ELF에서 추출한 바이너리와 일치했다. C1과 RD1, QCDT, 명령줄, 주소, 설정과 869개 슬롯 표가 동일하다. C1과 3.4 원복본도 다시 해시로 확인했다.
- SHV-E470S-MagMa-NX-3.10-INT20-C2-BOOT.img, 10,098,704바이트, SHA-256 `16f6a75722a8ba3f79b9dbc3218594cb7b5e4b47511492d4c18b51668bc39253`

```sh
T=tools/testing/e470s
python3 -B "$T/check_mmss_ahb.py" "$C1" "$C1_IMG" --baseline
python3 -B "$T/check_mmss_ahb.py" "$C2" "$C2_IMG"
for out in "$C1" "$C2"; do
    python3 -B "$T/check_mmss_wire.py" "$out"
    python3 -B "$T/check_mmss_chain.py" "$out"
done
python3 -B "$T/read_int20c1.py" --c2 "$CAPTURE"
```
