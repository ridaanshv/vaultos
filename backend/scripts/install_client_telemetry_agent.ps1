param(
    [string]$VaultOSUrl = "https://your-vaultos-host.ts.net:8480",
    [int]$IntervalSeconds = 5
)

$ErrorActionPreference = "Stop"

$InstallDir = Join-Path $env:LOCALAPPDATA "VaultOS"
if (-not (Test-Path -LiteralPath $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

$AgentDest = Join-Path $InstallDir "device_telemetry_agent.ps1"
$LocalSource = Join-Path $PSScriptRoot "device_telemetry_agent.ps1"

if (Test-Path -LiteralPath $LocalSource) {
    Copy-Item -LiteralPath $LocalSource -Destination $AgentDest -Force
} else {
    $scriptUrl = $VaultOSUrl.TrimEnd("/") + "/api/watchdog/agent-script"
    Invoke-WebRequest -Uri $scriptUrl -OutFile $AgentDest -UseBasicParsing -TimeoutSec 10
}

$TaskName = "VaultOS-DeviceTelemetry"
$ActionArgs = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AgentDest`" -VaultOSUrl `"$($VaultOSUrl.TrimEnd('/'))`" -IntervalSeconds $IntervalSeconds"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $ActionArgs
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "Installed and started '$TaskName' pointing to $VaultOSUrl"
