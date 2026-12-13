# SHV-E470S MagMa-NX 3.10 INT20-C3

## C2 첫 부팅에서 확인된 범위

LogKit TAR의 SHA-256과 status.tsv의 크기를 확인했다. TAR 해시는 b583b5ab0fab654c34db4d2483fe7cdd568185a382af9640a5a737584e0e7e54다.
다음 로더 직전인 1~2320행, 31,188바이트만 사용했다. 첫 구간의 SHA-256은 84f2876914cb5279acc0dc740e7600d9f5d967d27cfa4564de918f2083741643이다.
263행 I20C2_BUILD가 06115abe837에 대응한다. 기기 파티션 전체 해시는 읽지 않았다. TWRP 진입용 추가 부팅은 재현 횟수에 포함하지 않았다.

| 행 | 실기기 관측 | 한계 |
|---|---|---|
| 1068~1082 | 패널 등록, DSI_RET 0과 별도 -19, SPLASH_IMPORT 0 | 첫 프레임 미확인 |
| 2080~2221 | S1 AO 해제, 전압 요청 반환. 148·149 각각 MATCH와 ACK 반환 0. -362=0 | 레일의 물리 전압은 측정하지 않았다 |
| 2222~2248 | +363 clock_late_init, M2_OWNER_RET=0, 앞 세 클럭 F | 활성 참조와 임시 참조는 별개다 |
| 2250~2292 | MMSSNOC_AHB_CLK 4번. 참조 1, peer 활성, 40,000 kHz 요청 150. MATCH가 ACK 잠금보다 먼저 기록되고 WOKE·반환 0. 절전 요청 0은 ID 1로 버퍼 처리. F 확인 | 주파수 측정과 절전 패킷 수신은 확인되지 않았다 |
| 2294~2316 | OTG, PIL LPASS, PIL MSS, WLAN 순번 5~8 F | 별도 소비자 사용 여부는 알 수 없다 |
| 2318~2320 | D_CXO_A2와 U_CXO_A2, 순번 9 | clk_disable은 반환했다. clk_unprepare 진입, 실제 요청, F, -363, /init, 패닉은 확인되지 않았다 |

C1은 4번 MMSSNOC_AHB_CLK의 U까지였다. 표식 기록은 경합 시 생략될 수 있고 계측이 시간에 영향을 줄 수도 있다. 공통 호출 구간을 좁히며 특정 클럭을 해제 대상에서 빼지 않는다.

## 소스와 이력

세 구형 소스 모두 clock_late_init에서 임시 참조를 반환한다. 마지막 prepare 참조일 때 rpm_clk_unprepare가 활성인 peer를 반영하고 branch 값을 불리언으로 변환한다. 활성 요청이 성공해야 절전 요청을 처리하며, 절전 버퍼 적중은 별도 ACK 없이 ID 1을 돌려준다.

| 기준 | 참조와 잠금, 응답 전달 |
|---|---|
| 삼성 3.4 로컬 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 | arch/arm/mach-msm/clock-8974.c 712·721·5148·5157, clock-rpm.c 119·187~210. 일반 mutex. rpm-smd.c 853~861의 수신 스레드가 data_ready 후 ACK 처리와 completion을 수행 |
| [LG CAFans 251c5495](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/mach-msm/clock-rpm-8974.c#L93-L102) | 166·295 lookup, drivers/clk/qcom/clock-rpm.c 142~165. [rpm-smd.c](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/soc/qcom/rpm-smd.c#L1203-L1226) 703·906·1187·1224. 현 E470S와 같이 클럭·전송·ACK 대기 RT mutex, 태스크릿에서 ACK 처리 |
| [Nexus 5 2063d180](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/arch/arm/mach-msm/clock-rpm-8974.c#L93-L102) | 165·297 lookup. drivers/clk/qcom/clock-rpm.c 71·139~162. 일반 mutex. [rpm-smd.c](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/arch/arm/mach-msm/rpm-smd.c#L868-L876) 수신 스레드가 완료 처리 |
| [Android common c5d6c45e](https://android.googlesource.com/kernel/common/+/c5d6c45e90c49150670346967971e14576afd7f1/drivers/clk/qcom/clk-rpm.c#277) | 일반 RPM peer 집계와 별도 XO 버퍼 xo_lock을 구분한다. 이 보드의 SMD 구현에 이식할 근거는 없다 |

로컬 이력 75e9e0b79f0은 XO buffer, 3255c5b0100은 WCNSS rf_clk, 7800c01de9d는 NFC lookup이다. 51d69f550ee·e55f6868eaa·81dbe1ffdf3은 각각 클럭·전송·ACK의 우선순위 상속, cdff4645fd8은 수신 태스크릿 경로에 해당한다. Hammerhead [16ad520f](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/16ad520f48d6a144e007977e94c3bdb244fbcddc)의 ID 0·1 처리와 [a71c9396](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/a71c9396a14a42d49658abddaa0977aa5044bd31)의 noirq 경로를 구분했다. 동일 증상을 해결했다고 확인된 변경은 찾지 못했다.

현 트리 arch/arm/mach-msm/clock-rpm-8974.c 96·105·169·298에서 같은 ID 6의 SWEN과 PINCTRL은 키와 peer가 다르다. 네 DT 모두 fb000000 WCNSS는 disabled다. 3-000e의 ref_clk_rf는 cxo_a2_a_pin을 조회하며, 실제 DT의 nfc@77은 brcm,bcm2079x-jactive다. 링크된 A2의 직접 parent·depends·VDD 참조는 비어 있다. 기기에서 다른 요청이 없다고 가정하지 않았다.

## 적용 범위

- a1bc0147875b79f8e40e12490607f5cbe6ed1324. E470S 부팅 중 동기식 단일 키 A2 SWEN은 응답 대기 항목 할당 실패 시 송신 전에 ID 0을 반환한다. A2 SWEN과 기존 MMSS 요청은 음수 SMD 반환을 명시적으로 판별하여 대기 항목을 정리한다. 기존 send API의 ID 0은 wait_for_ack에서 -ENOMEM으로 변환되며 실제 쓰기 오류는 별도 표식에 남는다.
- C2 ARM 격리 시험에서 대기 항목이 없어도 쓰기가 일어나고 ACK 없이 성공했다. 음수 -5는 unsigned msg_size 비교를 통과해 ID 4294967291로 처리되고 대기 항목 하나가 남았다. 두 경우 모두 F까지 진행했다. 현장 기록 중단 원인으로 확정할 수 없다. rpm_clk_unprepare의 void 반환도 그대로라 F만으로 전송 성공을 판단할 수 없다.
- 빌드 470c4333563462714e9e5e45a828132b549fe3ab. 처음 48개 안의 RPM 클럭 정리 스레드에 한정해 X3 표식을 추가했다. 기존 MMSS M2 및 S1 표식은 유지했다. 40 MHz, 전압·열·워치독, ACK 대기 방식, RD1과 DT는 그대로다.

## 판독 기준

1. LogKit TAR와 동명 sha256을 두고 아래 판독기를 실행한다. 첫 기록이 다른 빌드이면 다음 부팅으로 넘어가지 않는다.
2. I20C3_BUILD 후 C20_U_CXO_A2, X3_PRE_LOCK, X3_REFS, X3_RPM_LOCK, X3_PEER_EN을 본다. 참조가 여럿이면 공급자 호출 없이 하나만 감소할 수 있다.
3. 실제 요청이 있으면 X3_A_REQ, X3_TX_LOCK과 LOCKED, QUEUE, WRITTEN, SEND_RET를 구분한다. X3_DATA와 TASK는 채널 활동이다. 같은 요청 번호의 RX와 MATCH, ACK_WAIT, WOKE, WAIT_RET와 A_RET를 본다. MATCH가 전송 반환이나 대기보다 앞설 수 있다. S_REQ와 BUFFER_IN 뒤 ID 1에는 별도 RPM 응답을 기대하지 않는다.
4. X3_RPM_OUT은 enabled 값이다. REFS_LEFT와 UNPREP_OUT, C20_F_CXO_A2 이후 C20_DONE, -363=0, +364는 클럭 정리 구간 통과를 보여 준다. Android /init과 첫 화면은 각각 따로 확인한다.

## 검증과 재실행

- jactivelteskt_defconfig, GCC 4.8, ARM zImage와 모듈 17개를 빌드했다. 기존 경고 4건은 host 도구와 return_address에서 나왔다. 단독 boot.img에는 모듈을 별도 추가하지 않았다.
- C2와 C3의 각 QCDT 조합에 동일 ARM 11개 사례를 실행했다. 정상·선행 응답·다른 ID·늦은 응답, peer·공유 참조, 대기 할당·짧은 쓰기·음수 쓰기·NACK와 재시도, PINCTRL·다른 ID·보드 가드를 확인했다. 활성 패킷은 메모리 기반이며 SMD 하드웨어·절전 버퍼·스케줄러와 잠금은 모의 처리했다. 실제 커널의 링 기록과 판독기도 대조했다.
- MMSS 기존 소유권 14개씩, 클럭 64개, clock_late·MMSS 연쇄, BOOT10 RPM 12개와 S1 6개씩, 로그 회수, NGD와 framebuffer 확인. 869개 initcall 표는 C2와 동일하다.
- r00·r03 및 0x7e015201·0xb8015201 네 조합에서 zImage 해제와 start_kernel까지 ARM 모의 진입을 확인했다. 별도 경로별 시험이다. 실제 SoC 부팅과 RPM 응답, 화면·USB·Android는 미검증이다.

~~~sh
python3 -B tools/testing/e470s/read_int20c1.py --first --c2 E470S-logs.tar
python3 -B tools/testing/e470s/read_int20c1.py --first --c3 E470S-logs.tar
python3 -B tools/testing/e470s/check_xo_handoff.py "$C2_BUILD" "$C2_IMG" --baseline
python3 -B tools/testing/e470s/check_xo_handoff.py "$BUILD" "$IMG"
arm-eabi-objcopy -O binary -R .comment -S "$BUILD/vmlinux" "$BUILD/../from-c3.elf.bin"
python3 -B tools/testing/e470s/check_integrated20c3.py "$BUILD" "$IMG" "$ROLLBACK" "$BOOT10_KIT" "$C2_IMG" "$RD1" --enter
~~~

| 파일 | SHA-256 |
|---|---|
| SHV-E470S-MagMa-NX-3.10-INT20-C3-BOOT.img, 10,098,704바이트. Library에서 재수신 및 비교 | adc7d82bc30ce07dc7cdb4c4d16465c7d06f4a58465a0e085782838a55b68fb0 |
| zImage | cc97916c2b2779644a8f3a7290d088a50aa58995430be1aba51eebd68f8232c6 |
| RD1 | 29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c |
| QCDT | 566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd |
| C2 보존 | 16f6a75722a8ba3f79b9dbc3218594cb7b5e4b47511492d4c18b51668bc39253 |
| 3.4 5cc10ab0 원복본 | c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f |
