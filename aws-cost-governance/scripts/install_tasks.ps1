# Registers the two monitoring jobs in Windows Task Scheduler (current user, runs while logged on).
#   6h  : run_monitor.bat alerts   - at 00:05, 06:05, 12:05, 18:05
#   12h : run_monitor.bat report   - at 06:30 and 18:30 (reuses the 06:05/18:05 fetch, so no extra AWS calls)
$ErrorActionPreference = "Stop"
$root   = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$runner = Join-Path $root "run_monitor.bat"
if (-not (Test-Path $runner)) { throw "run_monitor.bat not found in $root" }

function Register-CostJob($name, $argument, $everyHours, $startHour, $startMinute, $description) {
    $now = Get-Date
    $first = $now.Date.AddHours($startHour).AddMinutes($startMinute)
    while ($first -le $now) { $first = $first.AddHours($everyHours) }
    $action   = New-ScheduledTaskAction -Execute $runner -Argument $argument -WorkingDirectory $root
    $trigger  = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Hours $everyHours)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
                  -ExecutionTimeLimit (New-TimeSpan -Hours 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
                  -Description $description -Force | Out-Null
    Write-Host ("Registered '{0}' - every {1}h, first run {2}" -f $name, $everyHours, $first)
}

Register-CostJob "AWS Cost Governance - 6h Alerts"  "alerts" 6  0 5  "Fetch AWS cost data, detect unusual increases, e-mail new alerts."
Register-CostJob "AWS Cost Governance - 12h Report" "report" 12 6 30 "Consolidated AWS cost management report e-mail."
