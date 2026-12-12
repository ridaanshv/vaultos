[CmdletBinding()]
param(
  [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'VaultOS-App'),
  [string]$ReleaseZipUrl = 'https://github.com/ridaanshv/vaultos/releases/latest/download/VaultOS-Windows.zip',
  [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

Write-Host '=== VaultOS One-Click Windows Installer ===' -ForegroundColor Cyan

# 1. Download latest pre-built VaultOS-Windows.zip
$tempZip = Join-Path $env:TEMP "VaultOS-Windows-$PID.zip"
$tempExtract = Join-Path $env:TEMP "VaultOS-Extract-$PID"

Write-Host '[1/4] Downloading latest VaultOS release...' -ForegroundColor Yellow
try {
  Invoke-WebRequest -Uri $ReleaseZipUrl -OutFile $tempZip -UseBasicParsing
} catch {
  throw "Failed to download $ReleaseZipUrl. Check your internet connection or download VaultOS-Windows.zip manually from GitHub Releases. Error: $($_.Exception.Message)"
}

# 2. Preserve existing config/vaultos.yaml and vault_data if updating
$backupCfg = $null
$existingCfg = Join-Path $InstallDir 'config\vaultos.yaml'
if (Test-Path -LiteralPath $existingCfg) {
  $backupCfg = Get-Content -LiteralPath $existingCfg -Raw -Encoding UTF8
}

if (Test-Path -LiteralPath $tempExtract) { Remove-Item -LiteralPath $tempExtract -Recurse -Force }
Expand-Archive -Path $tempZip -DestinationPath $tempExtract -Force
Remove-Item -LiteralPath $tempZip -Force -ErrorAction SilentlyContinue

$payloadRoot = $tempExtract
$nested = Join-Path $tempExtract 'VaultOS'
if (Test-Path -LiteralPath $nested) {
  $payloadRoot = $nested
}

Write-Host "[2/4] Installing to $InstallDir..." -ForegroundColor Yellow
if (-not (Test-Path -LiteralPath $InstallDir)) {
  New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

foreach ($item in (Get-ChildItem -LiteralPath $payloadRoot -Force)) {
  $dest = Join-Path $InstallDir $item.Name
  if ($item.Name -ieq 'vault_data' -and (Test-Path -LiteralPath $dest)) {
    continue
  }
  if ($item.PSIsContainer) {
    if (Test-Path -LiteralPath $dest) {
      Copy-Item -Path (Join-Path $item.FullName '*') -Destination $dest -Recurse -Force
    } else {
      Copy-Item -LiteralPath $item.FullName -Destination $dest -Recurse -Force
    }
  } else {
    Copy-Item -LiteralPath $item.FullName -Destination $dest -Force
  }
}
Remove-Item -LiteralPath $tempExtract -Recurse -Force -ErrorAction SilentlyContinue

if ($null -ne $backupCfg) {
  Set-Content -LiteralPath $existingCfg -Value $backupCfg -Encoding UTF8 -NoNewline
} elseif (-not (Test-Path -LiteralPath $existingCfg)) {
  $ex = Join-Path $InstallDir 'config\vaultos.example.yaml'
  if (Test-Path -LiteralPath $ex) {
    Copy-Item -LiteralPath $ex -Destination $existingCfg
  }
}

# 3. Create Desktop shortcut
Write-Host '[3/4] Creating Desktop shortcut (VaultOS)...' -ForegroundColor Yellow
$desktopDir = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktopDir 'VaultOS.lnk'
$batPath = Join-Path $InstallDir 'Start-VaultOS.bat'
try {
  $wsh = New-Object -ComObject WScript.Shell
  $sc = $wsh.CreateShortcut($shortcutPath)
  $sc.TargetPath = $batPath
  $sc.WorkingDirectory = $InstallDir
  $sc.Description = 'Start VaultOS Personal Server'
  $sc.Save()
} catch {
  Write-Warning "Could not create Desktop shortcut: $($_.Exception.Message)"
}

Write-Host '[4/4] VaultOS installed!' -ForegroundColor Green
Write-Host "  Folder   : $InstallDir"
Write-Host "  Shortcut : $shortcutPath"

if (-not $NoLaunch) {
  Write-Host 'Launching VaultOS now...' -ForegroundColor Cyan
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $InstallDir 'start-vaultos.ps1')
}
