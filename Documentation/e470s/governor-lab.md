# E470S Magma-NX 3.4 실험 순서

| 단계 | 변경과 비교 | 합격·보류 | 원복 |
|---|---|---|---|
| A 기준 | 같은 r00/r03, ROM, ramdisk, 앱과 데이터에서 5cc10ab0을 기록한다. 전원/밝기/충전/주위온도를 고정한다. | 커널 기본 performance. LeeG 설치 ZIP의 system/etc/init.d/03governor는 네 CPU에 leegactive를 지정한다. 실제 Magma 시스템과 튜너의 post_boot 결과는 ADB로 확인한다. | 사용자 부팅 확인 5cc10ab0 boot.img, SHA256 c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f |
| B 일상 | 같은 상한에서 기본 leegactive. 기존 choose_freq, target_loads, hispeed 지연과 최소 체류를 사용한다. 입력·migration으로 다중 코어 하한을 올리지 않는다. | 화면 잠금/복귀, 사용자 상한, hotplug, governor 전환, 1/다중 코어, touch 연타, idle과 I/O 확인. 각 시나리오 5회, 중앙값과 범위, 앱 전환 끊김·온도·시간·배터리 % 추세 기록. 부하 하락 뒤 min으로 복귀하는지 확인한다. | 같은 조건에서 A로 복귀. performance는 계속 선택 가능. |
| C 지속 부하 | B와 별도 비교. CPU 실행 수요가 연속 표본에서 기존 상한을 넘으면 해당 PVS에서 다음 한 칸만 후보로 허용한다. 하한은 그대로 둔다. | 일반 구간에서 이득 없거나 발열/끊김/배터리 추세가 악화하면 B 채택. 실측 전에는 합성 진입·이탈 횟수를 튜닝값으로 확정하지 않는다. 기존 사용자·열·절전 리밋 우선. | B |
| D 피크 | C에서 단일 전경 스레드 병목, 독립 정책/레일, 유효한 PVS/OPP, 신선한 센서, 열·배터리·충전·화면/절전 조건이 확인된 뒤만 2803200 kHz 후보. | 현재 차단. 향후 단조 시계로 고정 창 누적 체류, 1회 만료, 재사용 대기를 별도 관리한다. 입력·hotplug·전환으로 예산 초기화 금지. 만료/센서 유실 시 즉시 재평가. D가 C를 독립적으로 개선해야 채택. | C 또는 B |
| 전압 | speed/PVS/version과 실제 테이블, 레귤레이터 단계, 공유 레일을 확인하고 한 주파수에서 한 단계만 오프라인 후보화. | 실기기 로그·부팅 완료·테이블 일치가 선행. 동일 클럭/부하에서 결과 체크섬, 콜드부트, 지속부하, 절전복귀, 오류, 온도, 체류시간 기록. 통과 최저점과 운용 여유를 구분한다. | 실패 시 직전 통과값, 재부팅 후 기본표 확인. 물리 검증 후 별도 커밋. |
| 보안 | 기존 Binder/epoll, ext4 xattr, FAT BPB/구간 변경을 기준선에 유지. 다음 후보는 실제 사용 ext4·Binder의 공식 stable 수정과 적용 전제 대조. | 영향 코드·선행 커밋·호스트 회귀·ARM 빌드·기기 기능검사 충족 시 독립 커밋. Android 보안 패치 레벨 유지. | 해당 커밋 revert |
| 기타 | 같은 작업에서 CPU 실행시간, I/O 대기, 메모리 압박을 분리해 한 영역만 변경. | 병목이 재현되고 처리시간/화면 복귀/앱 전환/발열이 개선될 때 채택. | 해당 변경 revert |

MAX17048 경유 CURRENT_NOW는 MAX77803 충전 입력 제한값이다. 방전량·소비전력이나 피크 안전 여유 계산에 쓰지 않는다. time_in_state는 누적 통계, cpu_frequency trace는 개별 전환이다. 센서 측정·부팅 로그·추적이 없으면 결과를 미확인으로 기록한다.

## 확인한 경로와 측정 순서

A의 최종 config는 performance, B는 leegactive와 복귀용 performance를 함께 빌드한다. 기본 타이머 20 ms, target load 80, hispeed 1728000 kHz와 40 ms 기본 하강 체류는 기준 코드에서 가져왔다. B는 최상단의 별도 100 ms 체류와 CPU 간 sync, I/O 대기의 부하 산입, 터치 최저 클럭, migration 및 명시적 전 코어 pulse를 사용하지 않는다. interactive.c 자체에서 MODE_AUTO_CHANGE가 정의되어 interactive의 SINGLE/MULTI 코드는 들어간다. leegactive는 별도 오브젝트라 그 모드 전환을 호출하지 않는다. 램디스크의 init.qcom.rc는 system의 init.qcom.post_boot.sh를 실행한다. 배포 ZIP의 init.d/03governor가 leegactive를 요청한다. 설치된 Magma의 /system, 서드파티 튜너, 실제 실행 순서는 기기 로그가 필요하다.

B의 드라이버 상한 2572800 kHz는 소스의 msm_limiter 기본 resume 값이다. 사용자 일상 상한 실측은 별개다. suspend 기본값은 1958400 kHz이고 실제 정책의 더 낮은 상한이 우선한다. 선택된 PVS와 정책이 허용하는 점만 쓴다. C는 별도 CONFIG_E470S_HEAVY_TRIAL 빌드에서만 동작한다. 부팅 인수 cpufreq_leegactive.trial_normal_khz의 초기값은 0이다. 실측한 정상 상한과 그 바로 위 항목 확인 전에는 C도 B 상한에 머문다. 2265600→2342400 또는 2572800→2649600만 실험 후보이며, 두 항목이 연속이고 사용자·열·기존 리미터가 허용할 때만 후보가 된다. 계산 수요가 3회 연속 높고, 2회 낮으면 이탈하는 값은 합성 비교용이다. 상한을 내리거나 governor 전환/오프라인/절전이면 자격을 재평가한다. 드라이버가 반올림한 클럭도 검사한다. D는 커널에 활성 경로가 없다. 고주파는 정책 격리뿐 아니라 foreground 판정·열센서 최신성·시간 예산 확인이 필요하다.

update_l2_bw()는 온라인 CPU 중 가장 높은 요청 인덱스로 공유 L2 및 메모리 대역폭을 투표한다. r00/r03 원본 DT에서 2265600·2342400·2419200 kHz는 L2 1728000 kHz/버스 7102, 2803200은 L2 2112000 kHz/버스 7674이다. CPU 한 개의 설정값만으로 칩 전체 전력을 추정할 수 없다. 점유 시간은 네 CPU 모두 기록한다. E470S 리미터는 cpufreq_set_freq()로 user_policy를 덮지 않고 CPUFREQ_INCOMPATIBLE에서 상한·절전 하한을 합친다.

## 전압

clock-krait-8974.c가 eFuse의 speed/PVS/version을 읽어 DT 계획을 고른다. 누락 시 speed0-pvs0-bin-v0으로 대체할 수 있어 table_name만으로 칩을 확정하지 않는다. 특정 CPUID에는 1150000 µV 하한이 있고 boost가 켜진 일부 경로는 전압을 가산한다. r00/r03 모두 speed0·1·2 각각 PVS 0~6이다. speed1에만 2803200 kHz가 있다. 표의 µV는 원본 설정 요청값이다. CPU0~3 각각의 krait 공급, 공통 PMIC, L2/HFPLL 공용 디지털 공급, 별도 HFPLL 아날로그 공급과 L2/버스 투표를 확인했다. 보드 krait 범위는 500000~1300000 µV, 드라이버 PMIC 인코딩은 350000~1355000 µV/5000 µV, 코어 LDO도 5000 µV 단위다. 실제 공급 전압은 레일 모드와 다른 코어의 투표에도 의존한다.

UV_mV_table은 CPU0 설정표를 mV로 내보내고 쓰기는 여러 코어 전 주파수 항목에 전파된다. 이번 실험은 이 파일을 읽기만 한다. 배포 ZIP init.d 및 조사한 boot init rc에 직접 전압 쓰기는 발견되지 않았다. ROM이나 앱이 이후에 바꾸는지는 미확인이다. 기기 안정화 후 PC 수집기를 실행해 cold boot, 같은 부하 시작·종료, 화면 복귀 때마다 별도 로그를 남긴다. 5분은 부팅 직후 증거 제외용으로 설정한 실험 대기값이다. ADB 셸에서 읽기 권한이 없거나 기존 trace가 꺼져 있으면 개별 전환은 미확인이다. macOS/Linux 호스트에서 다음 명령으로 DT 전체 인벤토리와 선택한 한 항목의 오프라인 가설을 만들 수 있다.

    python3 -B tools/testing/e470s/voltage_plan.py r00.dtb > inventory.csv
    python3 -B tools/testing/e470s/voltage_plan.py r00.dtb --evidence-dir logs/DIRECTORY --khz MEASURED_KHZ --confirmed-step-uv 5000

dtc가 필요하다. 두 번째 명령은 보드·부팅·eFuse·설정 전압표·가용 주파수를 대조한다. 결과는 하드웨어 쓰기 명령을 포함하지 않는다. 활성 전압 후보를 시험하기 전에는 배터리·충전 상태, 코어별 부하, 열 보호, 실제 레일 모드와 계측 단계를 별도로 확인한다. 동일 부하 체크섬, 장시간 처리시간, 온도, 콜드부트와 화면 복귀, 오류와 체류시간이 반복 일치해야 운용 여유를 설정할 수 있다. 기준표와 불일치하는 기기는 별도 조사한다.
