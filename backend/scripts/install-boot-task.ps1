$ErrorActionPreference = 'Stop'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Error 'Administrator privileges are required to register a pre-logon BootTrigger (S4U) scheduled task. Re-run this script from an elevated PowerShell window.'
    exit 1
}

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$ServiceScript = Join-Path $PSScriptRoot 'run-vaultos-service.ps1'

if (-not (Test-Path -LiteralPath $ServiceScript)) {
    Write-Error "Service script not found: $ServiceScript"
    exit 1
}

$TaskName = 'VaultOS'
$ArgList = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$ServiceScript`""
$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $ArgList -WorkingDirectory $RepoRoot
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -MultipleInstances IgnoreNew `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Description 'VaultOS Personal Server OS on 127.0.0.1:8480' `
    -Force | Out-Null

Write-Host "[VaultOS] Scheduled task '$TaskName' updated to BootTrigger (AtStartup, S4U/Limited)."
