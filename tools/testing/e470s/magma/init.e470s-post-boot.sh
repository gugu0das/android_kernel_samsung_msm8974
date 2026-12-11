#!/system/bin/sh
# Run the installed MagMa script under its original interpreter and service.
rom=/system/etc/init.qcom.post_boot.sh
shell=/system/bin/sh
cpu_root=/sys/devices/system/cpu
limiter=/sys/kernel/msm_limiter/scaling_governor

governor() {
    if [ -r "$cpu_root/cpu$1/cpufreq/scaling_governor" ]; then
        cat "$cpu_root/cpu$1/cpufreq/scaling_governor"
        return
    fi
    # A hotplugged CPU has a saved policy even when cpufreq sysfs is absent.
    for saved in $(cat "$limiter"); do
        case "$saved" in "$1:"*) printf '%s\n' "${saved#*:}"; return 0 ;; esac
    done
    return 1
}

matches_magma() {
    [ "$(getprop ro.board.platform)" = msm8974 ] &&
        [ "$(cat /sys/devices/soc0/soc_id)" = 126 ] &&
        [ -r /sys/module/e470s_steps/parameters/profile ] || return 1
    # Fingerprint the four selectors observed in the installed ROM. Leave an
    # updated or different post-boot script in control until it is audited.
    selectors=$(sed -n '301,306p' "$rom") || return 1
    case "$selectors" in
        *'$soc_id'*interactive*'/cpu0/cpufreq/scaling_governor'*interactive*'/cpu1/cpufreq/scaling_governor'*interactive*'/cpu2/cpufreq/scaling_governor'*interactive*'/cpu3/cpufreq/scaling_governor'*) ;;
        *) return 1 ;;
    esac
    available=$(cat "$cpu_root/cpu0/cpufreq/scaling_available_governors") || return 1
    case " $available " in *' leegactive '*) return 0 ;; *) return 1 ;; esac
}

if ! matches_magma; then
    log -t E470S-postboot "MagMa selector or target did not match; using vendor policy"
    exec "$shell" "$rom" "$@"
fi

restore=
for cpu in 0 1 2 3; do
    previous=$(governor "$cpu") || continue
    if [ -z "$previous" ] && [ "$(cat "$cpu_root/cpu$cpu/online")" = 0 ]; then
        previous=leegactive  # offline since boot, without a saved governor
    fi
    case "$previous" in interactive|'') continue ;; esac
    case " $available " in *" $previous "*) restore="$restore $cpu:$previous" ;; esac
done

# Let all of the ROM's interactive tuners run while their governor is active.
"$shell" "$rom" "$@"
rc=$?
if [ "$rc" -ne 0 ]; then
    log -t E470S-postboot "vendor exit=$rc; leaving resulting policy in place"
    exit "$rc"
fi
log -t E470S-postboot "vendor finished; previous non-interactive policies:$restore"

for item in $restore; do
    cpu=${item%%:*}
    previous=${item#*:}
    [ "$(governor "$cpu")" = interactive ] || continue
    node="$cpu_root/cpu$cpu/cpufreq/scaling_governor"
    if [ -e "$node" ]; then
        printf '%s\n' "$previous" > "$node"
    elif [ "$(cat "$cpu_root/cpu$cpu/online")" = 0 ]; then
        printf '%s\n' "$item" > "$limiter"
    fi
    actual=$(governor "$cpu")
    if [ "$actual" != "$previous" ]; then
        log -t E470S-postboot "cpu$cpu requested=$previous readback=$actual"
    fi
done
exit "$rc"
