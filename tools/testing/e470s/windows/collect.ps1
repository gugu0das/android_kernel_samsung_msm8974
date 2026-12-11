[CmdletBinding()]
param([ValidateSet("baseline","test")][string]$Mode="test",
      [ValidateRange(1,600)][int]$WaitSeconds=120,
      [switch]$Screenshot)
$ErrorActionPreference = "Stop"
$adb = Join-Path $PSScriptRoot 'platform-tools/adb.exe'
if (!(Test-Path -LiteralPath $adb)) {
    $found = Get-Command adb.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$found) { throw "Extract Google platform-tools next to collect.ps1 (platform-tools/adb.exe)." }
    $adb = $found.Source
}
$dir = Join-Path $PSScriptRoot ("logs/{0}-{1}-{2}" -f $Mode,(Get-Date -Format yyyyMMdd-HHmmss),$PID)
$null = New-Item -ItemType Directory -Path $dir -Force
Write-Host "Saving to $dir"
function Call-Adb([string]$Arguments,[int]$Seconds=8,[string]$BinaryPath='') {
    $p = New-Object System.Diagnostics.Process
    $p.StartInfo.FileName = $adb
    $p.StartInfo.Arguments = $Arguments
    $p.StartInfo.UseShellExecute = $false
    $p.StartInfo.CreateNoWindow = $true
    $p.StartInfo.RedirectStandardOutput = $true
    $p.StartInfo.RedirectStandardError = $true
    $stream = $null
    try {
        $null = $p.Start()
        $errorText = $p.StandardError.ReadToEndAsync()
        if ($BinaryPath) {
            $stream = [IO.File]::Create($BinaryPath)
            $output = $p.StandardOutput.BaseStream.CopyToAsync($stream)
        } else { $output = $p.StandardOutput.ReadToEndAsync() }
        if (!$p.WaitForExit($Seconds * 1000)) {
            try { $p.Kill() } catch {}
            return @{Code=-1;Text="TIMEOUT";Error="Command exceeded ${Seconds}s"}
        }
        $output.GetAwaiter().GetResult() | Out-Null
        $body = if ($BinaryPath) { '' } else { $output.Result }
        return @{Code=$p.ExitCode;Text=$body;Error=$errorText.GetAwaiter().GetResult()}
    } finally {
        if ($stream) { $stream.Dispose() }
        $p.Dispose()
    }
}
function Write-Log([string]$Name,[string]$Line) {
    Add-Content -LiteralPath (Join-Path $dir $Name) -Encoding UTF8 -Value $Line
}
function Capture([string]$Name,[string]$Command,[int]$Seconds=10) {
    $r = Call-Adb ('-d shell "' + $Command + '"') $Seconds
    Write-Log $Name ("$ $Command`r`nexit={0} {1}`r`n{2}" -f $r.Code,$r.Error,$r.Text)
    return $r
}
function UsbSnapshot {
    if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
        try {
            $rows = Get-PnpDevice -PresentOnly -ErrorAction Stop |
                Where-Object { $_.InstanceId -match '^USB\\VID_(04E8|05C6|18D1)' -or $_.FriendlyName -match 'Samsung|Android|ADB|Unknown USB' } |
                Select-Object Status,Class,FriendlyName
            Write-Log 'windows-usb.txt' ("$(Get-Date -Format o)`r`n" + ($rows | Out-String))
        } catch { Write-Log 'windows-usb.txt' $_.Exception.Message }
    }
}
UsbSnapshot
$ver = Call-Adb 'version'
Write-Log 'timeline.txt' $ver.Text
$start = Call-Adb 'start-server' 15
Write-Log 'timeline.txt' ("server exit={0} {1}" -f $start.Code,$start.Error)
$deadline = [DateTime]::UtcNow.AddSeconds($WaitSeconds)
$ready = $false
do {
    $r = Call-Adb '-d get-state' 4
    $state = $r.Text.Trim()
    Write-Log 'timeline.txt' ("{0} {1} {2}" -f (Get-Date -Format o),$state,$r.Error.Trim())
    if ($r.Error -match 'more than one') { Write-Host 'Disconnect other USB Android devices.'; break }
    if ($r.Code -eq 0 -and $state -eq 'device') { $ready=$true; break }
    Start-Sleep -Seconds 2
} while ([DateTime]::UtcNow -lt $deadline)
if (!$ready) { UsbSnapshot; Write-Host "No authorized USB ADB shell. Keep timeline.txt and windows-usb.txt."; exit 2 }
$kernel = Capture 'summary.txt' 'uname -r'
if ($kernel.Code -ne 0) { Write-Host "ADB transport opened but shell failed. See summary.txt."; exit 3 }
$null = Capture 'summary.txt' 'getprop ro.product.device; getprop ro.product.model; cat /proc/uptime; getprop sys.boot_completed; getprop init.svc.bootanim'
$null = Capture 'usb.txt' 'getprop sys.usb.config; getprop sys.usb.state; getprop init.svc.adbd; cat /sys/class/android_usb/android0/state; cat /sys/class/android_usb/android0/functions; ls /sys/class/android_usb/android0/f_acm; ls /dev/usb-ffs/adb'
$null = Capture 'mounts.txt' 'cat /proc/mounts; ls -l /dev/block/platform/msm_sdcc.1/by-name'
$null = Capture 'kernel.txt' 'dmesg' 15
$null = Capture 'drivers.txt' 'ls -l /sys/class/graphics /sys/class/backlight /sys/class/power_supply; cat /proc/fb; cat /proc/bus/input/devices; ls -l /sys/bus/i2c/devices/*/driver; cat /proc/modules'
$null = Capture 'graphics.txt' 'dumpsys display; dumpsys SurfaceFlinger --list' 12
$null = Capture 'cpu-thermal.txt' 'cat /sys/devices/system/cpu/online; for p in /sys/devices/system/cpu/cpu*/cpufreq; do echo $p; for f in scaling_governor scaling_available_governors related_cpus scaling_min_freq scaling_max_freq scaling_cur_freq stats/time_in_state; do echo $f; cat $p/$f; done; done; for z in /sys/class/thermal/thermal_zone*; do cat $z/type $z/temp; done'
$null = Capture 'android.txt' 'logcat -b main -b system -d -t 400 -v threadtime' 12
$deadline = [DateTime]::UtcNow.AddSeconds($WaitSeconds)
do {
    $r = Capture 'boot-progress.txt' 'getprop sys.boot_completed' 4
    if ($r.Code -ne 0 -or $r.Text.Trim() -eq '1') { break }
    Start-Sleep -Seconds 3
} while ([DateTime]::UtcNow -lt $deadline)
$null = Capture 'summary.txt' 'cat /proc/uptime; getprop sys.boot_completed; getprop init.svc.surfaceflinger; getprop init.svc.bootanim'
$null = Capture 'kernel-final.txt' 'dmesg' 15
$null = Capture 'voltage-evidence.txt' 'echo -n boot=; getprop sys.boot_completed; echo -n release=; uname -r; echo -n uptime=; cat /proc/uptime; echo -n model=; cat /proc/device-tree/model; echo; echo -n table=; cat /sys/module/clock_krait_8974/parameters/table_name; echo -n available=; cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_frequencies; cat /sys/devices/system/cpu/cpu0/cpufreq/UV_mV_table'
$null = Capture 'clock-policy.txt' 'cat /proc/cpuinfo; cat /sys/module/clock_krait_8974/parameters/pvs_config_ver /sys/module/clock_krait_8974/parameters/boost; for f in resume_max_freq suspend_max_freq scaling_governor; do echo $f; cat /sys/kernel/msm_limiter/$f; done; for d in /sys/devices/system/cpu/cpu*/cpufreq; do echo $d; cat $d/related_cpus $d/scaling_governor $d/scaling_min_freq $d/scaling_max_freq $d/scaling_cur_freq $d/stats/time_in_state; done'
$null = Capture 'stages.txt' 'cat /sys/module/e470s_steps/parameters/profile /sys/module/e470s_steps/parameters/status; cat /dev/cpuset/foreground/cpus /dev/cpuset/foreground/boost/cpus; dumpsys activity activities | grep mResumedActivity | head -1'
$null = Capture 'clock-trace.txt' 'cat /sys/kernel/debug/tracing/events/power/cpu_frequency/enable; grep cpu_frequency /sys/kernel/debug/tracing/trace | tail -100' 8
$null = Capture 'workload.txt' 'cat /proc/stat /proc/diskstats /proc/meminfo; dumpsys battery; cat /sys/class/power_supply/battery/status'
if ($Screenshot) {
    $tmp = Join-Path $dir 'screen.part'
    $r = Call-Adb '-d exec-out screencap -p' 12 $tmp
    if (Test-Path $tmp) {
        $data = [IO.File]::ReadAllBytes($tmp)
        if ($r.Code -eq 0 -and $data.Length -ge 20 -and [BitConverter]::ToString($data,0,8) -eq '89-50-4E-47-0D-0A-1A-0A' -and [BitConverter]::ToString($data,$data.Length-8,4) -eq '49-45-4E-44') {
            Move-Item -LiteralPath $tmp -Destination (Join-Path $dir 'screen.png')
        } else { Remove-Item -LiteralPath $tmp; Write-Log 'timeline.txt' ("Screenshot unavailable " + $r.Error) }
    }
}
UsbSnapshot
Write-Host "Done. Check summary.txt for kernel version and boot completion. Logs: $dir"
