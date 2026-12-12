# SHV-E470S MagMa-NX PCE 3.10 부팅 점검 · DSI-BOOT1

삼성 로고 뒤 잠깐 파란 깨짐, 검은 화면과 조작 없는 재부팅이 보고됐다. 당시 Windows에 있던 703a65b9 ZIP과 단말에서 실제 실행된 커밋의 일치는 확인되지 않았다. 이전 last.txt가 보여 주는 것은 부트로더의 warm reset과 리커버리로의 인계까지다. 3.10의 Linux 로그나 패닉 호출 추적은 아직 없다.

## 이번 시험에서 바뀐 경로

직전 9d12db0a에서 DSI 컨트롤러는 자신의 인터럽트 핸들러를 먼저 등록하고 TX·RX·상태 명령용 DMA 할당 세 건과 이벤트 스레드 생성 결과를 확인하지 않았다. 스레드가 실행돼야 대기열과 잠금이 초기화됐다. 초기 오류 인터럽트와 스레드의 실행 순서에 따라 아직 준비되지 않은 대기열을 사용할 수 있었다.

DSI-BOOT1은 대기열과 잠금을 정적으로 초기화하고 컨트롤러별 완료 객체와 버퍼를 준비한 뒤 공용 작업 스레드를 한 번만 생성한다. 이 준비가 성공하면 IRQ를 등록한다. 준비 중 실패하면 해당 호출에서 확보한 DMA 버퍼를 반환하고 probe에 오류를 돌려준다. 삼성 E470S 패널에서는 DSI_HOST에 결과를 기록한다. rc=0은 호스트 준비 성공, 음수는 오류다. 실제 첫 화면은 FRAME_WAIT와 PANEL_COMMAND의 결과 및 패널 발광을 따로 확인해야 한다.

새 시험은 실제 mdss_dsi_ctrl_init과 DMA 버퍼 할당 함수에 제어된 DMA·스케줄러·IRQ를 연결한다. 세 위치의 개별 할당 실패, 스레드 생성 실패 후 재시도, 등록 콜백의 오류 반환, 스레드가 아직 실행되지 않았을 때의 이벤트, 두 컨트롤러의 작업자 공유를 검사한다. 등록 오류는 콜백을 대체해 검사한 경우다. 양산 플랫폼에서 같은 시점에 같은 오류가 발생했다고 볼 증거는 없다.

## 타 기기 코드에서 대조한 부분

| 기기·기준 | 확인한 이식 방식과 E470S 검토 |
|---|---|
| Nexus 5, Hammerhead 3.10 | 패널 DT를 구형 3.4에 맞춘 변경을 되돌린 커밋이 있다. 해당 3.10의 DSI 호스트도 작업 스레드 안에서 대기열을 초기화했다. E470S는 부팅된 삼성 이미지에서 S6D6FA0 명령·레일·PHY·GPIO를 추출해 네 QCDT 선택 항목과 비교한다. [DT 변경 이력](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/commit/7822fd758aee) · [호스트 소스](https://github.com/Hammerhead-3-10-Project/Kernel-hammerhead/blob/2063d180f1aab4f86d14f3ed53e7bdaead705e2a/drivers/video/msm/mdss/mdss_dsi_host.c) |
| LG G2/G3, CAFans 및 Pantech MSM8974 3.10 | LG의 핀 설정 이식은 보드 GPIO에 맞춰 이뤄졌다. LG와 Pantech의 호스트, 부팅 확인된 삼성 3.4에도 같은 비동기 초기화 순서가 있다. 이 비교로 E470S 재부팅과의 인과관계는 판별할 수 없다. [LG 핀 변경](https://github.com/CAFans/android_kernel_lge_msm8974/commit/b7edce48544e7c6bcba32ea4b34c0384de800ed4) · [LG 호스트](https://github.com/CAFans/android_kernel_lge_msm8974/blob/251c5495f8380c0d8d6c21282a83cb394fcbc41f/drivers/video/msm/mdss/mdss_dsi_host.c) · [Pantech 호스트](https://github.com/rlawoehd187/android_kernel_pantech_msm8974_3.10CAF/blob/87445eaef0bdbef1b42b0360c8a58f86a40b1b56/drivers/video/msm/mdss/mdss_dsi_host.c) |
| Nexus 5 메인라인 | 별도 메인라인 이식에서는 SDHC 레귤레이터 부하 설정을 수정했다. E470S의 실제 eMMC 노드를 Samsung 3.4와 대조한 결과 L20의 2.95 V·부하 800/500000 µA와 S3의 1.8 V·250/154000 µA가 일치한다. 이는 요청값이며 소비전류 실측값은 없다. [Nexus 수정](https://github.com/torvalds/linux/commit/03864e57770a) |
| Sony Xperia Z3, Shinano | Sony의 배포 커널·DT와 기기 fstab은 한 쌍이다. Sony는 bootdevice/by-name을 쓴다. E470S에서는 board-8974.c가 0xf9824900 SDHCI를 msm_sdcc.1로 등록하며 RD1의 system·userdata·cache가 이 경로를 쓴다. [Sony 배포 커널](https://github.com/sonyxperiadev/vendor-sony-kernel/blob/781b19f5b33ed195ba9d89d6df7aab9d74a76323/kernel-dtb-leo) · [Sony fstab](https://github.com/sonyxperiadev/device-sony-shinano/blob/83b1ac07f80c96a1c4448f8e91db700c1c1ea6ac/rootdir/fstab.shinano) |

## 부팅 단계별 판정과 남은 경로

| 구간 | 이미지와 소스에서 확인한 내용 | 현장 증거가 필요한 지점 |
|---|---|---|
| 부트로더 → Linux | 3.4와 3.10 헤더의 커널·램디스크·태그 주소 및 페이지 크기가 일치한다. 두 칩 ID 각각에 r00/r03가 있다. | 해당 시도에서 선택된 DT, 부트로더가 기록한 실제 메모리 뱅크, BEGIN 도달 여부. |
| 메모리 예약 | framebuffer는 두 커널 모두 0x03200000부터 0x01f00000바이트다. 3.4의 고정 제외 구간은 [0x06c00000, 0x10200000), 3.10의 두 구간은 [0x05d00000, 0x0da00000), [0x0fa00000, 0x0ff00000)다. | 3.10에는 추가 동적 예약이 있고 /memory/reg는 부트로더가 채운다. 펌웨어의 실제 사용 영역과 런타임 예약을 얻어야 충돌 여부를 판단할 수 있다. |
| DSI → 첫 프레임 | S6D6FA0·splash·MDP 연결은 직전 3.10과 같다. DSI_HOST 다음 PANEL_REGISTER, SPLASH_IMPORT, FRAME_WAIT, PANEL_COMMAND를 따로 본다. | 패널 명령 전송 실패가 mdss_dsi_panel_on까지 전달되지 않는 경로가 있다. MDP는 PANEL_ON 실패를 경고하고도 timegen_en을 세우고 성공을 반환한다. 패널 명령과 상속 스캔아웃의 실제 결과를 확인해야 한다. |
| DSI 오류 처리 | IRQ 큐의 읽기·쓰기 인덱스가 모두 4로 나눈 나머지를 쓴다. 소비 전에 네 번 게시되면 가득 찬 큐와 빈 큐의 인덱스가 같다. 또 현재 외부 probe의 후속 실패는 ctrl_pdata를 해제하므로 호스트 등록 이후 IRQ와 대기 이벤트의 수명도 별도 감사 대상이다. | 대기 이벤트 유실, 실제 큐 적재량, 늦은 probe 실패는 미관측이다. 완료 통지·복구 동작 보존까지 시험해야 두 번째 동작 변경을 분리해 비교할 수 있다. |
| MagMa /init → mount | RD1의 ARM ELF init, gzip initrd, GPT, ext4와 SELinux 정책 형식 버전 30을 대조한다. | INIT_EXEC, MOUNT_SYSTEM, MOUNT_DATA는 각각 독립이다. fstab의 errors=panic은 파일시스템 오류 발생 시 정책이다. 실제 ext4 오류 기록은 없다. |
| USB → ADB | DWC3_PROBE, USB_SETUP, USB_CONFIGURED가 별도로 기록된다. | Windows에서 열거되지 않았다는 관찰만으로 USB probe 성공이나 실패, Android 부팅 완료를 판정할 수 없다. |

TWRP에 이미 진입한 상태에서는 터미널에서 `grep E470D1 /proc/last_kmsg | tail -40`으로 이전 커널의 마커를 읽을 수 있다. 같은 BEGIN의 릴리스가 3.10.84-e470s-dsi-boot1인지 먼저 확인한다. 기존 Samsung sec_log 인자·매직·주소 검사를 통과하고 재부팅 중 DRAM이 보존돼야 한다. 현장 재현 없이도 패키지의 recovery.log에서 제공된 TWRP의 실제 ARM 읽기 루프와 새 마커 형식의 호환 시험을 확인할 수 있다.
