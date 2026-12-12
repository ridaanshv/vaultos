param(
  [int]$Port = 8480,
  [int]$RestartDelaySeconds = 5,
  [int]$MaxLogBytes = 5242880
)

$ErrorActionPreference = 'Stop'

$BackendDir = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $BackendDir
$LogDir = Join-Path $RepoRoot 'vault_data\logs'
if (-not (Test-Path -LiteralPath $LogDir)) {
  New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$LifecycleLog = Join-Path $LogDir 'service.log'
$OutLog = Join-Path $LogDir 'service-out.log'
$ErrLog = Join-Path $LogDir 'service-err.log'
$PidFile = Join-Path $LogDir 'service-vaultos.pid'

function Write-ServiceLog {
  param([string]$Message)
  $ts = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ssK')
  Add-Content -LiteralPath $LifecycleLog -Value "[$ts] $Message" -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Rotate-IfLarge {
  param([string]$Path, [int]$Limit)
  if (Test-Path -LiteralPath $Path) {
    $len = (Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue).Length
    if ($len -ge $Limit) {
      $bak = "$Path.1"
      Move-Item -LiteralPath $Path -Destination $bak -Force -ErrorAction SilentlyContinue
    }
  }
}

# Ensure Git and Tailscale are on PATH for DevBridge and SPINE-01
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitCmd) {
  $gitExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Links\git.exe", "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Git.MinGit*\cmd\git.exe", "C:\Program Files\Git\cmd\git.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
  if ($gitExe) {
    $gitDir = Split-Path -Parent $gitExe
    $env:PATH = "$gitDir;$env:PATH"
  }
}
if (Test-Path -LiteralPath 'C:\Program Files\Tailscale\tailscale.exe') {
  if ($env:PATH -notlike '*C:\Program Files\Tailscale*') {
    $env:PATH = "C:\Program Files\Tailscale;$env:PATH"
  }
}

$VenvPython = Join-Path $BackendDir '.venv\Scripts\python.exe'
$UvExe = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $UvExe) {
  $UvExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe", "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\astral-sh.uv*\uv.exe", "$env:USERPROFILE\.local\bin\uv.exe", "$env:LOCALAPPDATA\Programs\uv\uv.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
}

# Clean up any leftover child python/uvicorn recorded by a previous wrapper run
if (Test-Path -LiteralPath $PidFile) {
  $oldPidRaw = (Get-Content -LiteralPath $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($oldPidRaw -match '^\d+$') {
    $oldProc = Get-Process -Id ([int]$oldPidRaw) -ErrorAction SilentlyContinue
    if ($oldProc -and $oldProc.ProcessName -match 'python|uv') {
      Write-ServiceLog "Stopping leftover $($oldProc.ProcessName) PID $oldPidRaw"
      Stop-Process -Id $oldProc.Id -Force -ErrorAction SilentlyContinue
      Start-Sleep -Seconds 1
    }
  }
  Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}

while ($true) {
  Rotate-IfLarge -Path $LifecycleLog -Limit $MaxLogBytes
  Rotate-IfLarge -Path $OutLog -Limit $MaxLogBytes
  Rotate-IfLarge -Path $ErrLog -Limit $MaxLogBytes

  if (Test-Path -LiteralPath $VenvPython) {
    $Exe = $VenvPython
    $ArgsList = "-m uvicorn main:app --host 127.0.0.1 --port $Port"
  } elseif ($UvExe) {
    $Exe = $UvExe
    $ArgsList = "run --python 3.13 uvicorn main:app --host 127.0.0.1 --port $Port"
  } else {
    Write-ServiceLog "Neither .venv python nor uv.exe found. Retrying in $RestartDelaySeconds s."
    Start-Sleep -Seconds $RestartDelaySeconds
    continue
  }

  Write-ServiceLog "Starting VaultOS: `"$Exe`" $ArgsList"
  $proc = $null
  try {
    $proc = Start-Process -FilePath $Exe `
      -ArgumentList $ArgsList `
      -WorkingDirectory $BackendDir `
      -NoNewWindow `
      -PassThru `
      -RedirectStandardOutput $OutLog `
      -RedirectStandardError $ErrLog

    Set-Content -LiteralPath $PidFile -Value $proc.Id -Encoding ASCII -ErrorAction SilentlyContinue
    $proc.WaitForExit()
    $exitCode = $proc.ExitCode
    Write-ServiceLog "VaultOS exited with code $exitCode"
  } catch {
    Write-ServiceLog "Wrapper error: $($_.Exception.Message)"
  } finally {
    if ($proc -and -not $proc.HasExited) {
      Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
  }

  Start-Sleep -Seconds $RestartDelaySeconds
}
