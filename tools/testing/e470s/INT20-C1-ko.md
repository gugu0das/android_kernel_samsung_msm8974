# SHV-E470S MagMa-NX INT20-C1

## 사용자 보고 INT19에서 확인한 범위

- SHA-256 짝이 일치하는 LogKit TAR 37,376바이트에서 last_kmsg 34,167바이트를 읽었다. pstore는 미마운트였다. 원문에는 공통 P10_BUILD만 있고 실행 SHA는 없다. 로더 크기와 ABI는 INT19와 INT20 모두 같아 사용자의 빌드 구분을 따른다.
- MDP_RET=0, DSI_HOST=0, PANEL_REGISTER=1, DSI_RET=0과 별도 DSI_RET=-19, SPLASH_IMPORT=0 순서다. 후자의 컨트롤러 번호는 기록에 없다. 로고 인계 뒤 첫 프레임, USB 연결, init 실행과 마운트 완료는 미관측이다. PANIC_REG=0은 알림 등록 결과다. 다음 웜 리셋과 복구 진입 기록만으로 리셋 원인을 알 수 없다.
- 요청 149에서 MATCH, WOKE, ACK_RET=0, V_RPM_RET=0, S1_VOTE_RET=0, S1_PUT_OUT, P7_DONE=0을 지나 -362=0으로 반환했다. 실제 전압을 측정한 기록은 없다.
- 0x018부터 0x362까지 843개 반환이 빠짐없이 있고 2170행의 +363 뒤에는 다음 로더가 나온다. INT19와 INT20의 ARM Image에서 __initcall_start + (0x363 - 1) * 4의 값은 clock_late_init이다. +363은 호출 직전 표식이다. 함수 진입과 어느 클럭에서 멈췄는지까지는 확인되지 않았다. 기존 기록기는 잠금 경합 시 표식을 버릴 수 있다.

## 수정과 판별

기준은 0db9e46393c이며 20차 NGD 수정 1a2eb1f0803을 포함한다. f4489a05be5에서 rpm_clk_prepare의 절전 요청 실패가 활성 요청 복원 성공으로 덮이는 오류를 수정했다. 분기 클럭은 복원 때도 0 또는 1을 보내고, 복원 자체도 실패하면 그 오류를 별도로 출력한다. 일반 성공 경로와 잠금, ACK, 전원 및 클럭 상한은 그대로다. 3.4 5cc10ab0의 clock-rpm.c에도 원래의 오류 처리 패턴이 있다. 이 오류가 이번 실기기에서 발생했다는 기록은 없다.

8a5ee57bf95에서 기존 보호 조건을 따르는 기록기로 다음을 구분한다.

- I20C1_BUILD가 있어야 새 후보로 구분한다. C20_RPM_FAIL이 있으면 RPM 클럭 인계 준비가 실패했다. 코드 하나로 실패한 활성 또는 절전 요청을 구분할 수는 없다.
- C20_ENTER, LOCK_IN, LOCKED, 해당하는 경우 CB_IN과 CB_RET가 함수 진입, 잠금, 선택적인 콜백 경계다.
- C20_D_이름은 disable 직전, U는 disable 반환 후 unprepare 직전, F는 두 호출이 모두 반환한 시점이다. 숫자는 같은 부팅의 처리 순번이다. 두 호출은 void이므로 반환만 판정한다.
- C20_V_이름은 VDD 요청 해제 직전이며 R의 숫자는 반환값이다. 클럭은 512개, 전원 클래스는 64개까지만 이름을 기록한다. 한도를 지나도 해제 호출은 계속한다. 이름은 대문자와 숫자 및 밑줄로 정리해 25자에서 자르므로 순번과 함께 본다.
- C20_DONE, -363=0과 +364는 해당 초기화를 통과한 증거다. 그 이후의 INIT_EXEC, MOUNT_SYSTEM, FRAME_WAIT, USB 기록은 별도로 읽어야 한다. 특정 표식의 부재로 정지 원인을 확정하지 않는다.

## 재검증 방법

아래 변수는 각 Kbuild 출력 폴더, INT20 원본 이미지, 새 출력 경로와 LogKit 수집본을 가리킨다. 원본에는 쓰지 않는다.

```sh
T=tools/testing/e470s
python3 -B "$T/check_clock_handoff.py" "$INT20" --baseline
python3 -B "$T/check_clock_late.py" "$INT20" --baseline
python3 -B "$T/check_clock_handoff.py" "$C1"
python3 -B "$T/check_clock_late.py" "$C1"
python3 -B "$T/pack_magma.py" "$BASE_IMG" "$C1" "$NEW_IMG"
python3 -B "$T/read_int20c1.py" "$CAPTURE"
```

시험은 링크된 ARM 코드를 실행하되 통신, 잠금과 주변 장치는 모의 처리한다. 가상의 인계 목록을 쓰는 시험과 실제 BIMC 및 CXO 객체를 쓰는 시험을 구분한다. 정해진 응답에 따른 상태와 호출 순서를 검증하며 실기기 응답, 전원, 동시성이나 Android 부팅을 보증하지 않는다.

## 검증 결과

- INT19와 INT20은 각각 64조건 중 26건의 반환값, 활성 상태 또는 복원 요청 불일치가 있었다. 그중 절전 요청 실패 후 복원 성공을 잘못 성공으로 보고한 조건은 16건이다. INT20-C1은 64건이 모두 일치했다.
- 실제 ARM의 __handoff_clk에서 clock_late_init까지 BIMC 및 CXO 정상·실패 4건을 확인했다. 기존 두 버전에서는 실패한 요청도 목록에 올라갔다. 수정 후에는 정상 건만 해제하고 실패 후 별도의 prepare와 enable도 재시도할 수 있었다.
- 가상 목록 7건에서 빈 목록, 콜백과 VDD 오류, 기록 경합 및 비활성, 최대 기록 경계를 확인했다. 클럭 513개와 전원 클래스 65개를 준 경계 시험은 1,671개 표식 135,668바이트를 기록하고 모든 항목을 해제했다.
- jactivelteskt_defconfig, ARM zImage, 모듈 17개와 r00/r03 빌드 통과. 11~20차 회귀, BOOT10 RPM과 S1, 로그 회수 시험을 통과했다. INT20과 최종 설정, RD1, QCDT 및 869개 슬롯 표가 같다. 두 보드와 두 칩의 조합별로 최종 파일을 재분해해 DT와 압축 해제한 Image를 대조하고 ARM 진입을 모의 실행했다. 모듈은 따로 배포하지 않는다. NGD는 내장, BCMDHD는 비활성이다.
- SHV-E470S-MagMa-NX-3.10-INT20-C1-BOOT.img, 10,096,656바이트, SHA-256 `c8dfbca8647bc7091e3d9eafeb37b291839da4e785591d4251683847ad8ef706`
- 원복용 3.4 5cc10ab0의 SHA-256은 `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f`이다.
