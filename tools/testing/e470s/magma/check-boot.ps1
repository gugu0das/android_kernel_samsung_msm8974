# Read one snapshot from the already connected Samsung USB handset.
param(
    [ValidateSet('0','2')][string]$Profile = '2',
    [ValidateSet('interactive','leegactive')][string]$Governor = 'leegactive',
    [string]$Adb = (Join-Path $PSScriptRoot 'platform-tools/adb.exe')
)
$ErrorActionPreference = 'Stop'
$remote = @'
echo boot=$(getprop sys.boot_completed)
echo service=$(getprop init.svc.qcom-post-boot)
echo kernel=$(uname -a)
echo profile=$(cat /sys/module/e470s_steps/parameters/profile)
cat /sys/module/e470s_steps/parameters/status
for n in 0 1 2 3; do
    d=/sys/devices/system/cpu/cpu$n/cpufreq
    if [ -r "$d/scaling_governor" ]; then
        gov=$(cat "$d/scaling_governor")
        related=$(cat "$d/related_cpus")
        cap=$(cat "$d/scaling_max_freq")
        peak=$(grep '^2803200 ' "$d/stats/time_in_state")
        echo "cpu=$n governor=$gov related=$related max=$cap peak=$peak"
    else
        echo "cpu=$n unavailable"
    fi
done
echo limiter=$(cat /sys/kernel/msm_limiter/scaling_governor)
'@
# Android shell input must have Unix line endings even in Windows PowerShell.
$inputScript = $remote.Replace("`r",'') + "`nexit`n"
$lines = @($inputScript | & $Adb -d shell sh)
if ($LASTEXITCODE -ne 0) { throw 'USB ADB shell unavailable.' }
$lines = @($lines | ForEach-Object { $_.TrimEnd() })
$lines | Write-Output
$ok = ($lines -contains 'boot=1') -and ($lines -contains 'service=stopped') -and
      ($lines -contains "profile=$Profile")
foreach ($cpu in 0..3) {
    $row = @($lines | Where-Object { $_ -match "^cpu=$cpu governor=$Governor related=$cpu\s+max=\d+ peak=2803200\s+(\d+)$" })
    if ($row.Count -ne 1) { $ok = $false; continue }
    if ($Profile -eq '0' -and $row[0] -notmatch 'peak=2803200\s+0$') { $ok = $false }
}
if ($Profile -eq '0' -and -not ($lines -match 'peak_requests=0 reserved_ms=0$')) { $ok = $false }
& $Adb -d shell 'logcat -d -s E470S-postboot:I'
if (-not $ok) { throw 'Snapshot incomplete or unexpected. Inspect service, online CPUs, governor and profile above.' }
Write-Output 'Four live policies match this snapshot. Compare again after screen-off and wake.'
