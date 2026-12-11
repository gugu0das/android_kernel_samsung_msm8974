# SHV-E470S MagMa-NX 3.10.84 화면 인계 시험

| ZIP 안의 이미지 | 용도 | 확인할 식별자 |
|---|---|---|
| B-display-handoff-boot.img | 삼성 로고에서 커널 화면으로 넘기는 순서를 바꾼 수정 후보 | 3.10.84-e470s-display1 |
| A-log-only-boot.img | 기존 703a65b9의 화면 동작을 유지하고 같은 계측만 넣은 대조본 | 3.10.84-e470s-logdiag1 |
| rollback/3.4-boot-confirmed-5cc10ab0.img | 부팅 확인된 MagMa-NX 3.4.113 원복 이미지 | 원본 SHA-256 c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f |
| prior/3.10-703a65b9.img | 직전 3.10 시험 이미지 | 원본 SHA-256 2e506d664d14ab20d38050eaa933a527582a70c46159f53595d241ffe92199a2 |

일반 ZIP을 풀어 개별 이미지를 구분한다. 두 3.10 후보는 부팅 확인된 3.4의 MagMa-NX 램디스크와 기존 3.10의 DT를 사용한다. 3.10은 기존 /data·/cache가 ext4인 구성용이다. 소스와 실제 빌드 결과, 이미지 전체의 해시는 source/와 evidence/, SHA256SUMS.txt에 있다.

## 관측과 이번 가설

이번에는 삼성 로고 뒤 파란 깨짐, 사용자 조작 없는 재부팅 및 검은 화면이 보고됐다. 04:38–04:40 KST 35초 동안 ADB가 보이지 않았고 04:43:17에도 Windows에서 ADB·Samsung USB 장치를 확인하지 못했다. 703a65b9 ZIP의 다운로드는 확인됐으나 실행한 SHA는 확인되지 않았다. 이전 85608a58 시험에서도 자동 재부팅 보고가 있었다. 두 시험을 한 부팅으로 합칠 수 없다. 캡처된 화면과 재부팅 이유를 직접 연결하는 Linux 로그는 없다.

부팅한 3.4의 mdss_mdp_video_display는 VSYNC 대기를 준비한 뒤 cont_splash_enabled이면 반환한다. 이어서 커널이 자기 화면을 올릴 때 패널·타이밍·IOMMU를 설정한다. 703a65b9는 같은 구간에서 LINK_READY, UNBLANK, IOMMU 및 타이밍 엔진 시작까지 진행할 수 있다. handoff_pending 동안 mdss_iommu_ctrl은 실제 attach를 미루면서 참조를 올린다. VIDEO_IOMMU의 반환값만으로 하드웨어 매핑 완료를 판단할 수 없다. 소프트웨어의 timegen_en이 꺼져 있어도 하드웨어가 부트로더의 버퍼를 읽고 있을 수 있다. 또한 3.10의 splash_cleanup은 기본 화면색으로 바꾸는 커밋이 끝나기를 기다린 결과를 무시한다.

B는 삼성 jactivelteskt와 S6D6FA0 조합에서, 부트 화면 인계가 진행 중이고 화면 파이프를 성공적으로 인계했으며 실제 타이밍 엔진이 켜져 있을 때만 VSYNC 대기를 유지하고 Linux의 시작을 미룬다. 인계 버퍼의 사용 종료를 확인한 뒤 일반 Linux 프레임 경로로 진입한다. 경계에서 프레임 대기가 실패하면 타이밍을 멈추는 기존 경로를 사용한다. 이 경로가 실패하면 기존 버퍼를 예약 상태로 남긴다. Linux의 첫 IOMMU 연결이 실패한 경우 소모된 IOMMU 참조와 해당 프레임 대기를 정리해 다음 시도를 허용한다. 실기기에서 어떤 분기를 탔는지는 아직 모른다.

| 대조 항목 | 3.4와 3.10에서 확인한 값 또는 차이 |
|---|---|
| 프레임버퍼 | 네 QCDT 선택 항목 모두 시작 0x03200000, 크기 0x01f00000. 이 주소는 예약 시작점이다. 부트로더가 그 순간 읽는 물리 주소와 레지스터 내용은 미측정이다. |
| 픽셀·stride | 두 소스 모두 fb0 기본 RGBA8888, 폭 1080, 32픽셀 정렬. 기본 stride는 1088×4 = 4352바이트다. DSI 출력은 24bpp, 1080×1920, 60Hz다. 두 트리 모두 underflow color가 0xff다. 파란 깨짐만으로 underflow를 확정할 수 없다. |
| Display On | r00/r03의 HS 초기 명령표와 PHY·GPIO를 비교했다. 삼성 3.4는 FRAME_UPDATE 후 DCS 0x29를 추가 전송한다. 3.10은 유효한 프레임 대기 후 JACTIVE 콜백으로 보낸다. B는 명령값·기본 밝기·주파수·전압·패널 타이밍을 변경하지 않는다. |
| IOMMU | 부트로더의 물리 스캔아웃에서 Linux 매핑으로 넘어가는 시점을 시험한다. Android 사용자 공간의 실제 픽셀 포맷·IOVA·USB 열거·부팅 완료는 미확인이다. |

## USB 없이 이전 부팅 기록을 읽는 절차

기기가 이미 제공한 버전의 TWRP에 있을 때 **Advanced → Terminal**에서 아래 명령을 실행한다. 단말에 파일을 만들지 않는다. 결과가 길면 화면을 촬영해 보관할 수 있다.

~~~sh
ls -l /proc/last_kmsg
grep 'E470D1' /proc/last_kmsg | tail -40
cat /proc/cmdline
dmesg | grep -iE 'sec_log_save_old|saved old log|failed saving old log'
~~~

해당 부팅 직후 처음 들어온 리커버리의 자료가 가장 유용하다. 전원 차단·배터리 분리로 DRAM이 소실되거나 중간에 다른 커널·리커버리가 실행되어 이전 로그가 바뀔 수 있다. 이 자료를 얻기 위해 추가 재현을 할 필요는 없다. TWRP에서 USB ADB가 이미 승인된 경우 Windows 명령 프롬프트(cmd.exe)에서 다음 두 줄로 같은 내용을 PC에 보관할 수 있다. 첫 줄은 현재 ADB 대상이 USB 기기 한 대인지 확인하는 용도다.

~~~bat
adb devices
adb -d exec-out cat /proc/last_kmsg > E470S-last-kmsg.txt
~~~

같은 릴리스와 id의 BEGIN부터 줄 순서대로 본다. id는 기존 링의 최초 위치를 표시하고 임의 고유 부팅번호를 보장하지 않는다. 마지막 회수본 전체와 이전 시도 여부도 함께 기록한다. SBL/aboot 문구, Booting Linux만 보이면 해당 3.10의 실행 단계를 확정할 수 없다.

| 표식 | 실제로 확인되는 단계 |
|---|---|
| BEGIN | Linux 초기 initcall에서 메모리·로그 검사를 통과함. CPU의 최초 커널 명령보다 늦다. |
| PANEL_REGISTER, SPLASH_IMPORT | 해당 패널 등록, MDP가 상속 상태를 가져오려 한 결과. PANEL_REGISTER의 rc 필드는 boolean으로 1이면 continuous splash다. |
| SPLASH_WAIT, VIDEO_IOMMU | 상속 화면에서 프레임 대기 결과, 새 영상 경로의 IOMMU 요청 결과. 음수는 오류다. |
| FRAME_WAIT, PANEL_COMMAND | 패널 첫 명령을 기다리는 프레임의 VSYNC 또는 폴링 결과, 이후 DCS 전송 결과. 실제 발광 확인은 별도다. |
| DWC3_PROBE, USB_SETUP, USB_CONFIGURED | DWC3 드라이버 probe 완료, gadget 제어 요청 수신, Android gadget이 configuration을 관측한 시점. Windows ADB 인증은 별도다. |
| INIT_TRY, INIT_EXEC | 램디스크 /init의 exec 시도와 커널 반환값. 0이면 exec 성공이다. Android 부팅 완료는 별도다. |
| MOUNT_SYSTEM, MOUNT_DATA, MOUNT_CACHE | 정확한 해당 경로의 일반 mount 시스템 호출 결과. bind·remount·move와 다른 경로는 제외한다. |
| PANIC_NOTIFY | Linux panic notifier가 실행되어 기록에 성공했다. 기록이 없어도 워치독, TrustZone, 전원, 패닉 가능성은 남는다. 재부팅 뒤 /proc/cmdline의 sec_debug.reset_reason은 부트로더가 전달한 별도 자료다. |

## 메모리 소유권과 호스트 검증

제공된 recovery.img의 SHA-256은 38b1a2cb86ead00b307fe8a364ce0dd6e91a7ba0a39a031cff4d363fc9585f4a다. 이전 last.txt에 찍힌 리커버리의 추가 부팅 인자는 sec_log=0x100000@0x10000008 및 sec_dbg=0x80000@0x10100008이다. 일반 부팅에서도 같은 인자가 들어왔는지는 미확인이다.

3.4와 TWRP의 두 칩 ID 0x7e015201·0xb8015201, 각각 r00/r03 모두 [0x06c00000, 0x10200000)을 일반 RAM에서 제외한다. 703a65b9의 고정 제외는 [0x05d00000, 0x0da00000)와 [0x0fa00000, 0x0ff00000)이다. 보드 DT의 /memory/reg는 부트로더가 채우는 자리라서 이미지 자체만으로 런타임 소유권을 증명할 수 없다.

커널은 실제 E470S 호환 문자열·보드 ID·정확한 두 부팅 인자를 확인한다. FDT와 CMA가 모두 예약을 끝낸 뒤 일반 RAM에 완전히 포함되고 기존 예약이 하나도 없는 경우에만 [0x10000000, 0x10101000)을 예약하고 일반 메모리 매핑에서 제거한다. 등록된 다른 사용자나 메모리 홀이 있으면 기록하지 않는다. 비캐시 매핑 성공과 기존 LOGM 매직까지 확인한 다음 기존 커서를 이어 쓴다. 링 끝 [0x10100000, 0x10100008) 뒤의 sec_dbg는 마지막 페이지를 공유한다. 그 부분은 지우거나 쓰지 않는다. 매직, 커서 앞의 IRQ 플래그, 전용 파티션, pstore에는 쓰지 않는다. 각 단계의 첫 정상·첫 오류만 기록하며 완료된 줄을 쓴 뒤에만 커서를 갱신한다.

호스트 검사는 실제 C 기록기에 잘못된 보드·인자, 예약 충돌·실패, 잘못된 매직·매핑 실패, 링 끝과 커서 포화, 패닉 시 잠금 경합을 넣었다. 제공된 TWRP에서 추출한 ARMv7 매직 검사·512KiB 제한·바이트 복사 루프를 에뮬레이터에서 실행해 결과를 비교했다. 시뮬레이션은 리커버리의 메모리 할당 함수만 대체한다. 부트로더가 실제 웜 리셋에서 내용을 보존하는지와 3.10이 초기 initcall에 도달하는지는 현장에서 확인할 항목이다. 512KiB보다 오래된 줄은 밀릴 수 있고, 마커 부재는 커널 미진입의 증거가 아니다.
