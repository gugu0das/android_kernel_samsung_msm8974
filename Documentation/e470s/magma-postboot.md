# SHV-E470S · MagMa-NX 3.4.113 가버너 시험

실기기에서 0930aec1 D 커널이 부팅됐고 네 CPU 정책 모두 interactive였다. MagMa의 init.qcom.rc가 부팅 완료 시 실행하는 /system/etc/init.qcom.post_boot.sh 301–306행이 soc_id가 0이 아닐 때 네 코어의 scaling_governor에 interactive를 쓴다. 사용자 측정값은 msm8974, soc_id 126이었다.

## 패키지

| 파일 | 커널 기본값과 용도 |
|---|---|
| trial/SHV-E470S-MagMa-leegactive-profile2-boot.img | 주 시험본. 실기기에서 부팅된 D zImage 그대로이며 profile 2다. 지속 수요와 기존 센서·전원·시간 조건을 모두 만족하면 2.8032 GHz까지 한 단계씩 요청할 수 있다. |
| control/SHV-E470S-MagMa-leegactive-profile0-boot.img | 대조본. 동일 램디스크·DT와 동일 가버너를 사용한다. 유일한 빌드 설정 차이는 E470S_NORMAL_PROFILE_DEFAULT=y다. 커널 시작부터 profile 0이라 일상 상한 위의 단계를 허가하지 않는다. 실험 도중 프로필 값을 바꾸면 비교가 무효다. |
| rollback/SHV-E470S-MagMa-original-D-boot.img | 변경 전 D 이미지. SHA-256은 64e35c38616b5377cedc661c62ae44397cf1a76f4090df838c37c6d5e0eaeae7이며 실측에서 MagMa의 interactive 기본 선택을 확인한 이미지다. |

일반 압축 파일 안에 boot.img가 따로 들어 있다. 대상은 확인한 SHV-E470S와 MagMa-NX 조합이다. 이 작업에서 휴대폰이나 Windows PC를 수정하지 않았다.

## 부팅 때 무엇이 달라지는가

시험·대조 이미지의 MagMa qcom-post-boot 서비스는 기존 /system/bin/sh와 서비스 옵션을 사용한다. 램디스크의 얇은 셸 스크립트가 설치된 원본 post-boot 스크립트를 같은 인자와 경로로 한 번 실행한다. 원본이 interactive를 선택하고 해당 튜너를 설정할 때는 그 가버너가 활성 상태다. 스크립트가 성공한 직후, ROM이 interactive로 바꾼 정책에만 직전 선택을 한 번 복원한다. 실험 커널의 부팅 기본 선택은 leegactive다. 이미 interactive를 선택했던 코어는 유지하며, ROM 종료 시 다른 가버너로 바뀐 코어도 건너뛴다. 오프라인 코어의 정책은 필요할 때 msm_limiter의 코어별 저장 경로를 사용한다. 화면 복귀나 Power HAL 호출 때 반복 적용하는 작업은 없다.

패키저는 검증된 D 이미지 해시를 요구한다. 휴대폰에서는 플랫폼·SoC, E470S 프로필 인터페이스, 사용 가능한 가버너, 설치된 ROM 스크립트의 관찰된 네 줄 형태를 확인한다. 조건이 달라지면 원본 서비스만 실행한다. 서비스가 실패하면 그 종료 코드를 보존한다. 성공·건너뜀·실패 기록은 E470S-postboot 로그 태그로 확인한다. 원본 스크립트가 실행되기 전부터 네 코어가 이미 interactive이면 그것도 이전 선택으로 보존되므로, 이 경우 로그에서 당시 선택을 확인한다.

전압표, 클럭 표, 주파수 상한, 열·배터리 보호 조건과 MagMa의 SELinux 정책을 보존했다. 주 시험본과 원래 D의 uname은 같으므로 램디스크의 /init.e470s-post-boot.sh와 로그로 구별한다. interactive로 복귀하면 그 가버너의 튜너가 다시 노출된다. 설치된 Power HAL이 다른 가버너 선택을 지원하는지, 화면 복귀 때 다시 가버너를 쓰는지, 캐시된 튜너 핸들을 쓰는지는 실기기 확인 대상이다.

## Windows에서 읽기 전용 확인

승인된 Windows ADB 환경의 PowerShell에서 패키지의 windows 디렉터리로 이동한다. 한 번의 실행은 휴대폰 상태를 읽고 콘솔에 출력한다. -Adb로 기존 adb.exe 경로를 주거나 스크립트 옆 platform-tools 폴더를 사용한다.

~~~powershell
.\check-boot.ps1 -Adb C:\Android\platform-tools\adb.exe -Profile 2
.\check-boot.ps1 -Adb C:\Android\platform-tools\adb.exe -Profile 0
~~~

각 이미지를 이미 사용 중일 때 **해당되는 한 줄만** 실행한다. 첫 측정은 boot_completed=1이고 qcom-post-boot가 종료한 뒤, 두 번째는 화면 잠금과 복귀 뒤, 세 번째는 평소 사용하는 앱 전환 뒤에 실행한다. 각 코어의 related CPU, 가버너, 실효 상한, 2803200 체류와 전체 profile·peak_requests를 비교한다. CPU가 오프라인이거나 읽기 권한이 없으면 판정을 보류하고, 자연스럽게 온라인이 됐을 때 다시 읽는다. 프로필 0의 합격 기준은 네 정책의 leegactive 유지 및 피크 요청·체류 0이다. 프로필 2는 USB 연결 상태에서 피크 0일 수 있고 피크 허용도 실제 도달을 보장하지 않는다. 같은 ROM에서 앱 전환·유휴·화면 복귀와 dmesg/logcat의 Power HAL 오류를 비교한다.

원래 D 이미지로 복귀한 뒤 같은 명령에 -Governor interactive -Profile 2를 주면 원래 정책을 읽어 비교할 수 있다. 사용자 공간 가버너 선택을 추적할 때는 서비스 태그와 네 코어를 함께 확인한다. 온도·전력은 이번 호스트 검증으로 실측되지 않았다.

## 소스와 재검증

tools/testing/e470s/magma/pack.py는 원본 D와 출력 경로를 받고, 대조본에는 --control-build로 E470S_NORMAL_PROFILE_DEFAULT=y인 ARM 빌드 디렉터리를 추가한다. 기존 출력 파일에는 쓰지 않는다. check_postboot.py에 원본 D, 주 시험본, 대조본 순으로 전달해 실제 압축된 서비스와 헤더·정책·DT·원복 경로를 검사한다. check_steps.py, check_governor.py, check_boost.py는 기존 커널 경계 조건을 검사한다. 호스트 회귀의 ROM 본문은 기기에서 확인된 선택 분기를 모델링한 셸 fixture다. 실제 기기의 전체 /system 스크립트와 vendor HAL은 패키지에 재배포하지 않는다. source/의 증분 Git 번들은 0930aec1을 선행 커밋으로 사용한다.
