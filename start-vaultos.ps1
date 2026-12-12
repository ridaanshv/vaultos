[CmdletBinding()]
param(
  [int]$Port = 8480,
  [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$RepoRoot = $PSScriptRoot
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'
$DistIndex = Join-Path $FrontendDir 'dist\index.html'
$ConfigFile = Join-Path $RepoRoot 'config\vaultos.yaml'
$ExampleConfig = Join-Path $RepoRoot 'config\vaultos.example.yaml'

Write-Host '=== VaultOS Launcher ===' -ForegroundColor Cyan

# 1. Ensure config/vaultos.yaml exists
if (-not (Test-Path -LiteralPath $ConfigFile)) {
  if (Test-Path -LiteralPath $ExampleConfig) {
    Copy-Item -LiteralPath $ExampleConfig -Destination $ConfigFile
    Write-Host '[1/4] Created config\vaultos.yaml from default template.' -ForegroundColor Green
  } else {
    throw 'Missing config\vaultos.example.yaml.'
  }
} else {
  Write-Host '[1/4] Using existing config\vaultos.yaml.' -ForegroundColor DarkGray
}

# 2. Locate or auto-install uv
function Find-UvExe {
  $cmd = Get-Command uv -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $candidates = @(
    "$env:USERPROFILE\.local\bin\uv.exe",
    "$env:LOCALAPPDATA\Programs\uv\uv.exe",
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe"
  )
  foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) { return $c }
  }
  $wingetPkg = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\astral-sh.uv*\uv.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
  if ($wingetPkg) { return $wingetPkg }
  return $null
}

$UvExe = Find-UvExe
if (-not $UvExe) {
  Write-Host '[2/4] Installing uv (Python runtime manager)...' -ForegroundColor Yellow
  irm https://astral.sh/uv/install.ps1 | iex
  $env:PATH = "$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\Programs\uv;$env:PATH"
  $UvExe = Find-UvExe
  if (-not $UvExe) {
    throw 'uv installation finished but uv.exe was not found. Close and reopen this window, then run Start-VaultOS.bat again.'
  }
}
Write-Host "[2/4] uv ready: $UvExe" -ForegroundColor Green

# 3. Ensure frontend/dist exists (already included in Release ZIP)
if (-not (Test-Path -LiteralPath $DistIndex)) {
  Write-Host '[3/4] Frontend build not found; building from frontend/...' -ForegroundColor Yellow
  $npm = Get-Command npm -ErrorAction SilentlyContinue
  if (-not $npm) {
    throw 'frontend\dist is missing and Node.js (npm) is not installed. Either download the pre-built VaultOS-Windows.zip from GitHub Releases or install Node.js LTS.'
  }
  Push-Location $FrontendDir
  try {
    & npm install
    if ($LASTEXITCODE -ne 0) { throw 'npm install failed.' }
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw 'npm run build failed.' }
  } finally {
    Pop-Location
  }
} else {
  Write-Host '[3/4] Frontend bundle ready.' -ForegroundColor Green
}

# 4. Sync Python environment and start server
Write-Host '[4/4] Syncing Python dependencies & starting VaultOS...' -ForegroundColor Yellow
Push-Location $BackendDir
try {
  & $UvExe sync --python 3.13
  if ($LASTEXITCODE -ne 0) { throw 'uv sync failed.' }

  if (-not $NoBrowser) {
    $url = "http://127.0.0.1:$Port"
    Start-Job -ScriptBlock {
      param($targetUrl, $targetPort)
      for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        try {
          $tcp = New-Object System.Net.Sockets.TcpClient
          $iar = $tcp.BeginConnect('127.0.0.1', $targetPort, $null, $null)
          if ($iar.AsyncWaitHandle.WaitOne(300, $false) -and $tcp.Connected) {
            $tcp.Close()
            Start-Process $targetUrl
            break
          }
          $tcp.Close()
        } catch {}
      }
    } -ArgumentList $url, $Port | Out-Null
  }

  Write-Host ''
  Write-Host "VaultOS is running:" -ForegroundColor Green
  Write-Host "  Main App          : http://127.0.0.1:$Port" -ForegroundColor Cyan
  Write-Host "  Share Admin (PC)  : http://127.0.0.1:8481" -ForegroundColor Cyan
  Write-Host 'Press Ctrl+C to stop.' -ForegroundColor DarkGray
  Write-Host ''

  & $UvExe run --python 3.13 uvicorn main:app --host 127.0.0.1 --port $Port
} finally {
  Pop-Location
}
