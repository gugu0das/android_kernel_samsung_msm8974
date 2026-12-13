# SHV-E470S MagMa-NX 3.10 INT20-C4

## 기준과 판정

C3 빌드 470c4333563462714e9e5e45a828132b549fe3ab. SHA-256이 일치한 TAR에서 status.tsv와 last_kmsg 크기 42,897바이트를 확인했다. pstore는 미마운트다. 다음 sbl1_ddr_init 직전까지 35,198바이트, 2,446행 한 구간만 사용했다. 263행 I20C3_BUILD로 실행 계열을 확인했다. 기기 파티션 전체를 해시한 것은 아니다.

| C3 원문 행 | 확인한 내용 |
|---|---|
| 2,124~2,221 | S1 AO 148·149 응답 일치, 해제·전압 요청 반환 0, -362=0 |
| 2,222~2,300 | +363 clock_late_init, MMSSNOC 40,000 kHz 요청 150과 응답 일치, 해제 완료 |
| 2,326~2,390 | CXO_A2 요청 151, 쓰기 40바이트, RX·MATCH·WOKE, 활성 및 절전 반환 0, F 9 |
| 2,392~2,442 | 10~15번 F. CNOC_CLK의 prepare 참조 2에서 1로 감소 |
| 2,444~2,446 | 16번 CNOC_MSMBUS_CLK의 D와 U. clk_disable은 반환했고 clk_unprepare 완료 표식은 없다 |

이후 재부팅은 분석에서 제외했다. C1의 4번, C2의 9번과 달리 이번에는 16번에서 기록이 끝났다. C3가 RPM 클럭 본체에만 연결한 상세 표식은 voter에서 시작한 재귀 호출에서 활성화되지 않는다. C3 ARM 시험에서 정상 응답을 대기하는 동안에도 U가 마지막 표식이었다. 모의 요청 번호 152와 속도 0은 시험 설정에 의존한다. 실기기에서 전송, 대기, 주파수, 패닉, 사용자 공간 진입은 확인되지 않았다.

## 실제 참조와 비교 자료

| 소스 | 관측한 경로 |
|---|---|
| 삼성 3.4 5cc10ab0f1b1af614dbfa24fba23ec592f95ad78 | arch/arm/mach-msm/clock-8974.c 694·836·839의 CNOC와 두 MSMBus voter. 855·858에 별도 buspm voter도 존재한다. clock-voter.c 108~130과 clock-rpm.c 240~245는 일반 mutex와 활성·절전 요청을 사용한다. rpm-smd.c 853~861에서 수신 스레드가 ACK를 전달한다. 해당 clock-voter.c의 로컬 이력은 54ec8a5e까지 확인된다. |
| [LG G2 251c5495](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/arch/arm/mach-msm/clock-rpm-8974.c#L106) | [clock-voter.c 111~136](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/clk/qcom/clock-voter.c#L111-L136)의 파일은 C3와 동일한 Git blob 0d609743ffc72deae625183214d3a66d4c436b5b다. drivers/clk/qcom/clock-rpm.c 174~200과 drivers/soc/qcom/rpm-smd.c 906·1159·1172·1224에서 RT mutex, 수신 태스크릿, ACK 대기를 확인했다. |
| [Nexus 5 2063d180](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/arch/arm/mach-msm/clock-rpm-8974.c#L106) | [clock-voter.c 108~130](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/clk/qcom/clock-voter.c#L108-L130), drivers/clk/qcom/clock-rpm.c 171~197은 삼성과 마찬가지로 일반 mutex를 사용한다. arch/arm/mach-msm/rpm-smd.c 868~876·1127·1140에서 수신 스레드와 전송 처리를 확인했다. |
| [AOSP MSM 9c8919d1](https://android.googlesource.com/kernel/msm/+/9c8919d1ee9958c5e6d4953427b58b01f6a315ac/drivers/clk/msm/clock-voter.c#112) | drivers/clk/msm/clock-voter.c 112~134에서 해제한 voter를 제외하고 남은 최고 요청으로 부모를 갱신하는 순서만 대조했다. |

[cd5605b543f](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/cd5605b543f5e68400f39e88e512ecd5eb0c3662)는 부모 먼저 인계하고 자식의 부모 참조를 잡는다. [51d69f550ee](https://github.com/CAFans/android_kernel_lge_msm8974/commit/51d69f550eedced3b51762183b1b409bc9a87d85)는 우선순위 역전을 줄이는 잠금 변경이다. bd03e00ef0f와 a029b2ca6bc는 branch voter 관련 변경이다. CNOC MSMBus는 일반 rate voter다. 61035cbea9a와 9b731bdea72는 MDSS 동작 중 속도 변경과 그 정책의 환원 이력으로 분류했다. 같은 실기기 증상을 고친 검증 사례를 찾지 못했다.

E470S 양쪽 보드의 msm-config-noc@fc480000은 cell-id 5120, msm_config_noc, bus_clk와 bus_a_clk를 사용한다. drivers/platform/msm/msm_bus/msm_bus_of.c 625·633과 msm_bus_fabric.c 867~879의 조회를 arch/arm/mach-msm/clock-rpm-8974.c 78·109·113·176~177과 대조했다. cnoc_msmbus_clk의 부모는 cnoc_clk이고 활성 전용 cnoc_msmbus_a_clk의 부모는 cnoc_a_clk다. 두 부모의 RPM 리소스는 bus ID 2다. 활성 전용 peer가 남으면 해당 값이 활성 집계에 반영된다. 일반 voter의 새 요청이 0이어도 물리 클럭이 꺼졌다고 판정하지 않는다.

## C4 변경 범위

- 62c12eb6090b7ad59a6a7ae3057b5d70b279b4f3. C3 CNOC 모의 시험에서 응답 항목 할당 실패 뒤에도 패킷 전송 및 성공 처리가 생겼다. 음수 쓰기 -5는 unsigned 비교에서 누락되어 번호 4294967291로 대기하고 한 항목이 남았다. 둘 다 F까지 도달했으므로 현장 중단 원인으로 특정할 수 없다. 기존 E470S 동기 전송 검사를 부팅 중 CNOC 단일 속도 키에 확장했다. 전송 전 할당 실패 시 보내지 않고, 음수 쓰기는 대기 항목을 회수한다. 반환 ID 0은 기존 규약에서 -ENOMEM으로 변환된다. 실제 전송 오류와 구별한다.
- 7eba9fdefcaf33955d94ce342c0eb31b9441155d. 기존 48개 구간의 직접 RPM 추적을 RPM 부모가 있는 voter까지 확장했다. 개별 해제 생략, 물리 속도 강제, 응답 대기·타임아웃 변경은 없다. 전압·열·워치독·40 MHz·RD1도 유지했다.
- clk_unprepare는 void다. 해제된 자식은 요청 집계에서 빠지며 실패 시 clk_set_rate가 부모의 소프트웨어 속도 캐시를 성공 값으로 바꾸지 않는다. 그 뒤의 마지막 부모 참조 반환에서 별도 RPM 전송이 가능하다. 활성 성공 뒤 절전 실패 시 물리 상태가 원복됐다고 가정하지 않는다.

## 판독

1. I20C4_BUILD를 확인한다. C20_U_CNOC_MSMBUS_CLK의 숫자는 해제 순번이다. X3_PRE_LOCK → X3_REFS는 자식 prepare_lock 획득 전후다. 다른 사용자가 있으면 공급자 호출을 건너뛰고 참조만 줄인다.
2. V4_LOCK_IN과 LOCKED는 voter_clk_lock 경계다. V4_OLD_HZ와 NEW_HZ는 해제 전후 자식 요청 최댓값이다. 낮아질 때만 V4_SET_HZ → CACHE_HZ가 부모 prepare_lock 전후를 나타낸다. V4_RPM_ID와 RPM_LOCKED는 RPM 클럭 잠금 경계이며 V4_PEER_EN은 활성 전용 상대의 상태다.
3. X3_A_REQ와 S_REQ는 CNOC에서 kHz 단위다. TX_LOCK과 TX_LOCKED, QUEUE·WRITTEN, 실제 같은 번호의 RX·MATCH·WOKE, WAIT_RET를 구별한다. DATA·TASK는 채널 활동이다. MATCH가 대기보다 먼저 기록될 수 있다. 버퍼에 저장된 절전 요청의 ID 1에는 ACK가 없다.
4. V4_A_RET와 S_RET, V4_PARENT_RET, V4_OUT 다음에 재귀적인 부모 참조 해제와 C20_F_CNOC_MSMBUS_CLK를 확인한다. C20_DONE과 -363=0, +364는 커널의 이 구간만 통과했다는 근거다. 첫 프레임·마운트·/init은 별도 근거가 필요하다.

## 재검증

- jactivelteskt_defconfig, GCC 4.8, ARM zImage, 모듈 17개, r00·r03 DTB를 별도 디렉터리에서 빌드했다. 기존 경고 4건은 host 도구와 return_address에 있었다. 모듈 파일은 부트 이미지에 별도로 넣지 않았다.
- C3 및 C4에서 칩 0x7e015201·0xb8015201과 두 보드의 네 QCDT 조합에 각각 CNOC 13개 사례를 적용했다. 정상, 선행·불일치·늦은 응답, 다른 사용자의 참조, 활성 peer, 항목 할당 실패, 짧은 쓰기, 음수 전송, 활성·절전 NACK, 절전 버퍼의 전송 전환, 보드 한정, 가상 형제 요청의 유지와 실패 후 재시도를 확인했다. 추가 자식 12 MHz와 활성 전용 peer 24 MHz는 RAM 모의 입력이다.
- 실제 ARM clock_late_init → clk_unprepare → voter_clk_unprepare → clk_set_rate → rpm_clk_set_rate, ACK 목록 및 수신 태스크릿, 기록기와 리더를 실행했다. 대기 중 다른 번호는 깨우지 못했고 일치한 번호만 진행했다. C4의 최초 할당 실패와 음수 쓰기에서 V4_PARENT_RET=-12를 관측했다. 별도 부모 해제의 후속 요청은 자체 번호로 응답을 받았다. NACK는 -19였다. 잠금·스케줄링·SMD 전송·절전 버퍼는 모의 처리했다.
- 기존 MMSS 소유권 14개, CXO_A2 11개, S1 6개, RPM 응답 12개를 각 조합별로 확인했다. 클럭 64개, NGD, framebuffer, 영속 로그 회수와 C3와 같은 initcall 표도 확인했다. Library 재수신 파일에서 헤더·명령행·RD1·QCDT·커널 설정·링크 이미지 일치, 네 조합의 ARM 압축 해제와 start_kernel 진입을 재검증했다. 개별 모의 검증만 완료했다. 실기기의 클럭, RPM 응답 지연, 검은 화면과 최종 부팅은 미확인이다.

~~~sh
python3 -B tools/testing/e470s/read_int20c1.py --first --c3 E470S-logs.tar
python3 -B tools/testing/e470s/read_int20c1.py --first --c4 E470S-logs.tar
python3 -B tools/testing/e470s/check_cnoc_handoff.py "$C3_BUILD" "$C3_IMG" --baseline
python3 -B tools/testing/e470s/check_cnoc_handoff.py "$BUILD" "$IMG"
arm-eabi-objcopy -O binary -R .comment -S "$BUILD/vmlinux" "$BUILD/../from-c4.elf.bin"
python3 -B tools/testing/e470s/check_integrated20c3.py "$BUILD" "$IMG" "$ROLLBACK" "$BOOT10_KIT" "$C3_IMG" "$RD1" --c4 --enter
~~~

| 파일 | SHA-256 |
|---|---|
| SHV-E470S-MagMa-NX-3.10-INT20-C4-BOOT.img, 10,098,704바이트 | 17cbbd81c6b1005d35dfa1f0b1dbbcb02573478f9873aadc054467843915b86e |
| zImage | 52dbcc435c63cd6c122bb2998d3b9eb8fc8644797d59a166d5e18fcab998818c |
| RD1 | 29f452723f2a6406c866a5993b069052d59ee9a8cb80ee04448709d666174e2c |
| QCDT | 566aca512033ccbc8d351f69179fbf7410c73195c5bdda627bb4683b7f858afd |
| C3 보존 | adc7d82bc30ce07dc7cdb4c4d16465c7d06f4a58465a0e085782838a55b68fb0 |
| 3.4 원복본 | c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f |
