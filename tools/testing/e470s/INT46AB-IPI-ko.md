# E470S INT46AB CPU2 재스케줄과 절전 진입 점검

기준은 `e470s/int46ab`의 `11fa75a7a9a4fbad53a7eba016b1ef2262c91e2b`다.
후보 브랜치는 `e470s/int46ab-ipi-pending`이다. 변경 대상은 서로 다른 종류의
코어 간 인터럽트(IPI)가 겹칠 때 클러스터 절전 검사에 전달되는 대기 표시다.
실기기 정체 원인은 미확정이다.

## 첫 부팅에서 확인한 경계

- 배포 INT46AB의 SHA-256은 `7e9d85f65af8289f85ae21658f1136b54b5b6658ba11fcf9372a6420e681c69a`다.
  삼성 3.4 부팅 대조군 `5cc10ab0`은 `c033d6cfdcf75597ec8f4be83e49949d3116012af12fd7aacd200c175821115f`다.
- `I46AB_0E9FA1` 첫 세션에서 CPU0의 PID 1 이동과 CPU2 등록(E2), 재스케줄 요청 경로(T2),
  S8_CREDIT과 S8_SIG_OUT이 기록됐다. T2는 실제 GIC 송신 완료를 입증하지 않는다.
  완료가 대기보다 앞서면 CREDIT은 정상이다. 수신(H2), 선택, PID 1 재개는 확인되지 않았다.
  관측 종료만으로 IPI 유실, 패닉, 전원 차단, 워치독이 최초 원인인지 판단할 수 없다.
- 배포 커널 심벌로 계산한 initcall 번호(16진수) 056 cpuidle_init, 080 msm_spm_device_init,
  35a lpm_levels_module_init 모두 INIT_TRY 전에 0으로 반환했다.
  드라이버 등록 성공만으로 장치별 probe, 당시의 허용 모드와 진입 여부까지 입증되지는 않는다.

## 실제 선택 조건

INT46AB는 SMP, CPU_IDLE, CPU_PM, NO_HZ_IDLE, MSM_PM, ARM_GIC가 켜져 있다.
명령줄에서 cpuidle.off, idle=poll, lpm_levels.sleep_disabled 강제 설정은 발견되지 않았다.
`drivers/cpuidle/lpm-levels-of.c`에서 CPU별 등록을 마치면 네 모드를 기본 허용한다.
`drivers/cpuidle/lpm-levels.c`는 고정 target_residency 대신 예상 시간, 다음 이벤트,
허용 지연, 전환 비용으로 고른다. cpuidle 본체와 진입 직전 need_resched 검사도 적용된다.
선택기에서 sleep_disabled를 켜면 WFI, 허용 목록 미등록 시 선택 없음, PC 두 종류 차단 시
아래 10 ms 모의 조건에서 retention이었다.

| 모드 | INT46AB DT 지연 / 전환 시간(µs) | 첫 선택 시점(모의 µs) |
|---|---|---|
| WFI | 1 / 2 | 3 |
| retention | 35 / 40 | 41 |
| standalone_pc | 300 / 350 | 679 |
| pc | 500 / 1000 | 1136 |

모의에서는 CPU 네 개 온라인, QoS 허용 지연 2000 µs, 앞선 이벤트 없음으로 고정하고
두 소스의 선택 코드를 ARM에서 1~10000 µs로 비교했다. 686 µs에서는 retention, 687 µs에서
다시 standalone_pc였다. 위 수치는 그 입력에서만 유효하다. 10 ms에서 허용 지연을
299 µs로 제한하면 두 PC 모드 모두 선택되지 않았다. 삼성 3.4의
`arch/arm/mach-msm/pm-data.c`와 배포 바이너리의 기본 CPU2 허용표는 WFI만 허용했다.
이 결과로 당시 CPU2의 QoS, 타이머, 실제 체류 시간, GIC 상태는 알 수 없다.

삼성 3.4는 CPU_PM 알림으로 GIC 상태를 보존·복원한다. INT46AB 네 DT 모두 msm-qgic2로,
`drivers/irqchip/irq-gic.c`의 해당 분기에서 PM 알림 등록을 건너뛴다.
LG G2 CAFans `251c5495f8380c0d8d6c21282a83cb394fcbc41f`의 관련 GIC와 절전 선택 코드도
같지만 G2 ATT의 저전력 DT 구조가 다르다. 상태 보존을 전제한 변경 `27382680035`는
E470S 하드웨어에서의 보존 여부를 입증하지 않는다. WFI와 상태 유지 모의는 정상이며,
강제로 뱅크를 지운 모의, 전달 지연, 수신 표식 기록 종료 모두 T2만 남길 수 있다.
GIC 강제 복원은 보류했다.

## 재현된 표시 오류와 변경 범위

`arch/arm/kernel/smp.c`의 smp_cross_call_common은 대상별 bool을 설정하고
handle_IPI는 어느 종류든 하나가 끝나면 그 값을 지웠다. 예컨대 CPU2에 재스케줄(2)과
단일 함수 호출(4)이 대기 중일 때 4의 완료가 아직 처리되지 않은 2의 대기 표시까지 지웠다.
`drivers/cpuidle/lpm-levels.h`의 is_IPI_pending을 읽는 cluster_configure는
모든 하위 CPU의 동기화도 요구한다. CPU0에서 이동 작업을 실행하는 바로 그 순간에는
이 조건을 충족할 수 없다. 개별 CPU2의 절전은 별도다. 이번 로그에는 두 IPI가 겹친 증거도 없다.

E470S defconfig에서만 CONFIG_E470S_IPI_PENDING을 선택한다. 대상별 원자적 비트 연산으로
처리한 종류만 해제한다. 보조 CPU 시작 때 펌웨어가 먼저 소비할 수 있는 WAKEUP 비트만 지운다.
ARM 오브젝트에서 smp_store_cpu_info 이후, notify_cpu_starting 이전의 0번 비트 해제를 확인했다.
동일 종류의 신호는 합쳐질 수 있어 비트는 개별 요청 수를 나타내지 않는다.
같은 종류의 재전송을 각각 추적하거나 실제 하드웨어의 동시 전달을 보증하지 않는다.
송수신 함수 호출 순서, GIC, 스케줄러, 정책, 시간 제한, 전압, 클럭, 열 보호,
워치독과 진단 표식은 바꾸지 않았다.

## 회귀 재현

ARM EABI GCC 4.8, jactivelteskt_defconfig, Python 3과 Unicorn 2.1.4를 사용했다.
각 소스에서 별도 OUT으로 vmlinux와 System.map을 만든 뒤 다음을 실행한다.
수정 전의 경우에만 마지막 명령에 `--baseline`을 붙인다. 도구는 후보 브랜치의 것을 쓴다.

```sh
arm-eabi-objcopy -O binary -R .comment -S "$OUT/vmlinux" "$OUT/raw-linux"
python3 -B tools/testing/e470s/check_ipi_pending.py "$OUT/raw-linux" "$OUT/System.map"
```

실제 ARM 송신 함수, gic_raise_softirq, gic_handle_irq와 handle_IPI의 코드를 실행했다.
CPU 번호, CPU별 메모리, 온라인 상태, GIC 레지스터와 수신 순서를 모의하고
콜백은 진입 횟수를 셌다. CPU1·2·3 대상, 송신 및 처리 순서 각각 두 가지, 네 번 반복했다.

| 시험 | INT46AB | 후보 |
|---|---|---|
| 다른 종류가 남았는데 대기 표시가 사라짐 | 48/48 | 0/48 |
| 첫 콜백 중 다른 종류를 보낸 뒤 대기 표시가 사라짐 | 2/2 | 0/2 |
| 기본 묶음 송신 / EOI / 콜백 횟수 | 116 / 116 / 116 | 116 / 116 / 116 |
| 동일 종류 합침, 독립 CPU, 마지막 처리 후 해제 | 통과 | 통과 |

ARM vmlinux와 모듈 17개 빌드 통과. 후보 raw-linux SHA-256은
`663cffa424a9238499c9f1babda64d7b9f4f57f5941cb0ee63704d85a6ece03c`다.
기준 재빌드와 설정 차이 한 개, irq-gic.o 동일. r00/r03 DTB를 빌드하고
기존 QCDT 0x7e015201 및 0xb8015201 네 항목과 각각 바이트 일치를 확인했다.
주입한 절전 복귀, 반복 송수신, 이미 대기, 동일 CPU, 전달 지연과 표식 유실 대조 결과를 유지했다.
새 휴대폰 이미지와 기기 시험은 없다.

다음 확인은 같은 부팅의 T2 시점과 CPU2의 마지막 need_resched 검사 및 실제 선택 모드를
대조하는 것이다. 현재 기록에는 그 시점의 CPU2 전환 정보가 없다.
