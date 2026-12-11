﻿SHV-E470S · Magma-NX / Windows 부팅 진단

1. ZIP을 우클릭 → 속성에서 ‘차단 해제’가 보이면 선택한 뒤 새 폴더에 압축을 푸세요. 개인 PC에서 파일을 저장할 수 있는 위치를 사용하세요.
2. Google 공식 Windows Platform-Tools ZIP을 받아 풀고 platform-tools 폴더를 collect.ps1 옆에 놓으세요. platform-tools 안에 adb.exe와 함께 받은 DLL이 있어야 합니다. 설치된 PATH의 adb.exe도 사용할 수 있습니다.
   https://developer.android.com/tools/releases/platform-tools
   장치 관리자에서 ADB 인터페이스 드라이버가 잡히지 않으면 Samsung Android USB Driver for Windows를 설치하세요.
   https://developer.samsung.com/android-usb-driver
3. E470S 한 대만 데이터 USB 케이블로 연결합니다. 우선 부팅이 확인된 3.4에서 개발자 옵션 → USB 디버깅을 켜고 PC 허용 창이 뜨면 승인합니다. 이 램디스크는 인증 창이 생략될 수 있으므로 실제 셸 응답으로 확인하세요. 일반 사용자 권한으로 01-baseline.cmd를 실행합니다. summary.txt에서 3.4.113, boot-progress.txt에서 1을 확인하세요.
4. 다음 3.10 부팅 시험에서 02-test.cmd를 실행하세요. 부팅 전부터 실행할 수 있습니다. 120초 동안 ADB를 기다리고 연결되면 초기 dmesg, 화면·USB·마운트·입력·CPU·온도와 Android 로그를 읽습니다. 부팅 완료도 최대 120초 추가 관찰합니다. 정상 부팅과 실험의 로그는 각각 새 logs 폴더에 저장됩니다. 03-test-with-screen.cmd는 같은 수집에 화면 캡처를 추가합니다.
5. ADB가 끝까지 안 뜨면 timeline.txt와 windows-usb.txt를 먼저 보세요. unauthorized면 기기에서 PC 승인, offline이면 연결 상태를 확인하세요. 장치 관리자에서 알 수 없는 장치가 보이면 이름과 연결·해제 시간을 남겨 주세요. 3.4에서도 안 잡히면 케이블·드라이버부터 확인하세요. 3.4만 잡히면 3.10 USB 초기화/램디스크도 조사 대상입니다. 다운로드 모드는 Android ADB 상태와 별개입니다.
6. 셸은 열리지만 부팅 완료 값이 비어 있으면 mounts.txt와 kernel.txt를 먼저, 1인데 화면만 검으면 graphics.txt와 선택한 screen.png를 먼저 확인합니다. 스크린샷이 정상인데 LCD가 검다면 실제 패널/백라이트 경로를 좁혀 봅니다. dmesg 권한 오류는 그대로 기록됩니다. 루팅·재부팅·설정 변경 명령은 수집기에 없습니다.
7. 공유할 때는 각 폴더의 summary.txt, boot-progress.txt, timeline.txt와 화면 증상을 먼저 보내 주세요. ADB 미연결이면 windows-usb.txt도 포함하세요. 원본 logcat, 화면, 커널 로그는 앱 이름·알림·식별자가 포함될 수 있으므로 필요한 부분만 확인 후 공유하세요.

이 후보의 uname -r에는 e470s-panel2이 들어갑니다. summary.txt에서 확인하세요.
기존 3.4의 storage-format.txt에서 /data와 /cache가 모두 ext4인지 확인하세요. f2fs이거나 형식을 확인할 수 없으면 3.10 후보 시험은 보류하세요. 이 시험을 위해 포맷할 필요는 없습니다.
driver-nodes.txt에는 NFC 노드, 사운드 카드, 프레임버퍼, 배터리 원시 잔량·전압, 충전 입력 상태와 microSD 호스트가 기록됩니다. 읽기 권한과 probe 상태에 따라 값이 비어 있을 수 있습니다.
상세한 설정 및 드라이버 비교 CSV는 패키지의 evidence/audit에 있습니다.

muic.txt에 MAX77803의 STATUS1, STATUS2, CTRL1 값이 16진수 순서대로 기록됩니다. STATUS1/2는 함께 읽고 CTRL1은 따로 읽습니다. USB 연결 알림 성공 여부는 Windows PnP 및 DWC3 로그와 별도로 확인합니다.
