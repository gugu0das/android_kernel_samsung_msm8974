# SHV-E470S MagMa-NX 3.10.84 · Nexus 5 포팅 대조

| 파일 | 비교 목적 | 런타임 식별자 |
|---|---|---|
| E-overlay-modules-boot.img | D의 화면 코드 + 실제 링크 가능한 Bluetooth 모듈만 선택. 기능 커밋 f93ce9f6 | 3.10.84-e470s-overlay2 |
| C-link-boot.img | B에 DSI 링크 준비 오류 처리만 추가. 기능 커밋 2beaf5b5 | 3.10.84-e470s-link1 |
| D-overlay-boot.img | C에 MDP5 overlay의 IOMMU 참조 정리 추가. 기능 커밋 45e6edea | 3.10.84-e470s-overlay1 |
| prior/B-display-handoff-boot.img | 이전 3.10 대조본 6c5f53e0 | 3.10.84-e470s-display1 |
| rollback/3.4-boot-confirmed-5cc10ab0.img | 사용자가 부팅을 확인한 LeeG 3.4 원복본 | 5cc10ab0 기준 |

ZIP은 일반 압축 파일이다. 내부 boot.img는 SHV-E470S의 MagMa-NX 램디스크와 기존 QCDT 선택표를 사용한다. C·D·E는 Cloud 시험본이며 하드웨어 부팅 여부는 미확인이다. 빌드 대상은 모두 jactivelteskt_defconfig다. 구분 가능한 비교 순서는 B→C→D다. E는 D에서 확인한 모듈 빌드 오류까지 바로잡은 최종 시험본이다. 3.10에서 관측한 삼성 로고, 파란 깨짐, 검은 화면, 자동 재부팅이 어느 함수에서 발생했는지는 알 수 없다. 현장에 내려받은 703a65b9의 실행 SHA도 확인되지 않았다.

## 동작 경로

- **C**. Nexus 5 비디오 드라이버는 UNBLANK 오류 때 VSYNC 대기를 해제하고 원래 오류를 반환한다. E470S의 3.10은 링크 준비를 별도 LINK_READY 이벤트로 나눈다. B에서는 클럭 재계산이 실패해도 다음 호출이 오류를 덮고, 패널 전원 요청이 실패해도 모드 설정 함수가 컨트롤러 레지스터에 접근한다. C는 S6D6FA0에서 두 실패를 그대로 전파해 모드 설정 전에 복귀한다. UNBLANK 오류에서도 같은 프레임의 VSYNC 참조를 반납한다. 실제 두 보드의 패널 초기 명령은 HS이며 PANEL_ON 시점에 전송된다. C가 HS 명령 전송 실패까지 복구한다고 해석할 수 없다. [Nexus 5 비디오 구현](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/video/msm/mdss/mdss_mdp_intf_video.c)
- **D**. Nexus 5의 pan 경로는 부트로더의 물리 화면 버퍼가 인계될 때까지 overlay 시작을 IOMMU 연결보다 앞에 둔다. B에도 이 순서가 있다. 다만 시작 실패나 잘못된 offset에서 아직 얻지 않은 참조를 반납한다. 반대로 첫 하드웨어 초기화 또는 kickoff에서 연결 실패 시 이미 과금된 참조가 남는다. D는 기존 success-only 콜백을 MDP5의 세 획득 경로에 사용하고, pan의 획득 전 오류는 클럭과 잠금만 정리한다. D는 이 트리의 공유 MDP5 코드 수정이다. 시험 구성은 E470S 전용이다. [Nexus 5의 인계 순서 변경](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/a0a598c95c16)
- **VSYNC 종료**. S6D6FA0의 최종 DT는 video mode, 고정 모드다. 이 트리는 command mode 또는 동적 모드 전환에서만 retire 타임라인과 작업을 생성한다. Nexus 5의 retire work flush와 cmd 상태검사 락 순서 변경은 이 패널의 첫 화면 경로에서 실행될 조건이 없다. 일반 VSYNC 대기·IRQ는 비디오 경로에서도 쓰이므로 따로 검사했다. [retire work 수정](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/e25f1628233a) · [명령 모드 락 수정](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/85191ff5a4e6)

- **E**. D의 전체 모듈 링크에서 brcm_hci_ldisc가 bluetooth_pm_sleep_start, bluetooth_pm_sleep_stop, bluetooth_pm_outgoing_data를 찾지 못했다. 공급자는 E470S에서 꺼진 LG Bluetooth PM이고, BT와 FM 모듈은 다시 이 line discipline의 등록 함수를 필요로 한다. E는 이 의존성을 Kconfig에 명시해 E470S에서 해당 세 모듈을 제외한다. LG 공급자가 내장·모듈일 때의 선택 상한도 검증한다. D에서는 20개 모듈 대상 중 이 의존성이 전체 modpost를 막았다. E의 모듈 빌드 결과와 ELF 해시는 evidence/modules-summary.txt에 실었다. boot.img는 정상 MagMa 램디스크를 그대로 쓰고 별도 모듈을 설치하지 않는다. E470S BCM4335의 Bluetooth 동작은 실기기 미확인이다.

## 보드 전체 대조

evidence/board-nodes.tsv에는 각 리비전의 모든 노드, 상위 노드까지 반영한 status, compatible, ARM vmlinux에서 찾은 일치 테이블 심볼을 실었다. 두 칩 ID의 DTB가 같은 리비전에서 바이트 단위로 일치할 때만 한 행으로 합쳤다. 활성 노드 458개에 대한 분모는 compatible이 있는 노드다. 리비전당 1,085개 전체 노드 중 420개는 활성이고 일치 레코드가 있다. 나머지 활성 compatible 노드 38개에는 정확한 문자열을 참조하는 C/헤더 파일도 대조했다. 빌드된 오브젝트와 실제 probe·하드웨어 응답은 서로 다른 증거다. 별도 모듈, 상위 드라이버나 platform_data에 의한 초기화는 이 표 단독으로 판정할 수 없다. evidence/config-delta.tsv는 정상 3.4와 E의 최종 Kconfig 전체 합집합이다.

| 영역 | E470S에서 확인한 차이와 판정 |
|---|---|
| DSI·패널 | r00/r03 모두 삼성 S6D6FA0, 24bpp 비디오, DCS 백라이트, HS ON, continuous splash. 패널 노드는 DSI가 phandle로 찾아 직접 판별한다. Nexus의 LG 패널 명령표와 LM3630 밝기표는 해당하지 않는다. [Nexus 패널 DT 되돌림](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/7822fd758aee) |
| USB | Nexus의 탐지 수정은 USB3 노드에서 qcom,otg-capability 한 속성을 지운 것이다. E470S 3.10의 두 DT에는 이미 그 속성이 없다. 정상 삼성 3.4에는 있다. DWC3·MSM glue·Android gadget과 MAX77803 MUIC 연결은 별도 실기기 열거 확인이 필요하다. [Nexus USB 수정](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/3d00f66e52c9) |
| Wi-Fi·SDIO | 정상 3.4는 BCM4335와 board-8974-wifi.c의 ICE4 WLAN_EN을 사용한다. 3.10은 BCMDHD 비선택이며 SD 카드 검출과 Wi-Fi 가상 카드 검출은 별개다. 삼성 ICE4 공급자와 SDIO 상태 통지의 등록·해제를 함께 이식해야 한다. Nexus의 PM 플래그 한 줄로 이 배선을 대신할 수 없다. [Nexus Wi-Fi와 MMC 변경](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/55d6a317af0f) |
| 오디오·잭·LED | WCD9320 및 MSM8974 사운드 카드가 선택되고 오디오 라우팅은 정상 이미지와 일치한다. r03의 sec_jack 노드와 3.4 드라이버가 3.10 경로에 빠져 있다. r00의 FSA8038 배선은 r03과 다르다. r00에 AN30259A DT가 있으나 정상 3.4도 LEDS_AN30259A를 선택하지 않았다. DT 존재만으로 LED 회귀라고 판단할 수 없다. |
| 터치·NFC·전원 | 터치 IRQ, 1.8V 공급 지연, NFC 주소와 GPIO, 충전기와 게이지의 I²C 연결을 정상 이미지와 대조했다. MAX17048·MAX77803 monitor, Synaptics, BCM2079X의 선택과 호스트 시험은 패널 발광·터치 입력 또는 충방전 실측을 대신할 수 없다. |
| 센서·카메라 | 정상 3.4의 ATUC128 센서허브와 Samsung 배선, LG 공통 카메라 노드는 별개다. 센서허브 공급자·IRQ, 카메라 센서·액추에이터의 실제 I²C 주소와 전원 순서를 기종별로 검증해야 한다. |
| 모뎀·스토리지 | SMD 분류 규칙은 280개 ARMv7 입력을 검사했다. PIL의 실제 펌웨어 인증, eMMC 마운트와 MagMa 사용자 공간의 부팅 완료는 실측 항목이다. 자원 공급과 전압·열 설정은 이 시험에서 변경되지 않았다. |

## 검증과 기록 회수

GCC 4.8로 ARM zImage 및 r00/r03 DTB를 빌드했다. 정상 3.4, 원래 703a65b9, 공급된 TWRP와 대조해 패키지의 로드 주소·명령행·램디스크·해시·파티션 크기·네 선택 항목과 버전 표식을 확인한다. SHA256SUMS.txt는 ZIP 내부 파일별 SHA-256이다. source/ 안의 번들은 CAFans 기반 251c5495f8380c0d8d6c21282a83cb394fcbc41f가 있는 Git 저장소에서 복원할 수 있다.

호스트 회귀는 실제 드라이버 C 함수를 컴파일한다. E470S_ARM_DISPLAY=1과 Android ARM GCC 및 Python unicorn을 지정하면 동일한 입력 중 화면 인계, DSI 준비, fb pan 세 묶음을 ARMv7 명령어로 실행한다. 버스·IRQ·전원은 모의 입력이다. 기존 소스에서 실패한 단언은 evidence/regression-before.txt에 기록했다. 시험기에서 다시 플래시할 필요는 없다. 이미 TWRP에 들어와 있고 이전 부팅 기록이 남았다면 터미널에서 다음 읽기 명령으로 버전과 마지막 단계를 확인할 수 있다.

~~~sh
grep 'E470D1' /proc/last_kmsg | tail -40
~~~

마커가 없으면 Linux 도달 단계와 리셋 원인은 미확인으로 둔다. 이전 A/B 기록기의 예약 영역과 회수 조건은 LOGDIAG-ko.md에 있다.
