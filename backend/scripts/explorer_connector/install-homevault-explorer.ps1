[CmdletBinding()]
param(
  [ValidateSet('Auto', 'Local', 'Remote')]
  [string]$Mode = 'Auto',
  [string]$LocalPath = 'C:\HomeVaultMount',
  [string]$RemoteHost = 'your-host.ts.net',
  [string]$ShareName = 'HomeVault',
  [string]$DriveLetter = 'V',
  [string]$RemoteUser = 'YOUR-PC\HomeVaultSMB',
  [switch]$NoRefresh,
  [switch]$LoadHelpersOnly
)

$ErrorActionPreference = 'Stop'

$VaultClsid = '{7E4B9A2C-3F1D-4A8E-9C51-82D04A1F6B90}'
$DisplayName = 'Home Vault'
$SortOrder = 66
$ShellFolderAttrs = [int]0xF080004D

function Select-VaultDriveLetter {
  param(
    [string]$PreferredLetter = 'V',
    [string]$TargetUnc,
    [hashtable]$ExistingMappings = $null,
    [string[]]$OccupiedLetters = $null
  )

  $pref = ($PreferredLetter -replace '[:\\]', '').ToUpperInvariant()
  if ($pref.Length -ne 1 -or $pref -notmatch '^[D-Z]$') {
    throw "Invalid DriveLetter '$PreferredLetter'. Provide a drive letter between D and Z (default 'V')."
  }

  if ($null -eq $ExistingMappings) {
    $ExistingMappings = @{}
    $smbMaps = Get-SmbMapping -ErrorAction SilentlyContinue
    foreach ($m in $smbMaps) {
      if ($m.LocalPath -match '^([A-Za-z]):') {
        $ExistingMappings[$Matches[1].ToUpperInvariant()] = [string]$m.RemotePath
      }
    }
    $netLines = & net.exe use 2>$null
    foreach ($line in $netLines) {
      if ($line -match '^\S*\s+([A-Za-z]):\s+(\\\\[^\s]+)') {
        $ltr = $Matches[1].ToUpperInvariant()
        if (-not $ExistingMappings.ContainsKey($ltr)) {
          $ExistingMappings[$ltr] = $Matches[2].Trim()
        }
      }
    }
  }

  if ($ExistingMappings.ContainsKey($pref) -and ($ExistingMappings[$pref] -ieq $TargetUnc)) {
    return [PSCustomObject]@{ Letter = $pref; AlreadyMapped = $true }
  }
  foreach ($kv in $ExistingMappings.GetEnumerator()) {
    if ($kv.Value -ieq $TargetUnc) {
      return [PSCustomObject]@{ Letter = $kv.Key.ToUpperInvariant(); AlreadyMapped = $true }
    }
  }

  if ($null -eq $OccupiedLetters) {
    $usedSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($k in $ExistingMappings.Keys) { [void]$usedSet.Add($k) }
    foreach ($d in [System.IO.DriveInfo]::GetDrives()) {
      if ($d.Name -match '^([A-Za-z]):') { [void]$usedSet.Add($Matches[1].ToUpperInvariant()) }
    }
    foreach ($psd in (Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue)) {
      if ($psd.Name.Length -eq 1) { [void]$usedSet.Add($psd.Name.ToUpperInvariant()) }
    }
  } else {
    $usedSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($o in $OccupiedLetters) {
      $clean = ($o -replace '[:\\]', '').ToUpperInvariant()
      if ($clean) { [void]$usedSet.Add($clean) }
    }
    foreach ($k in $ExistingMappings.Keys) { [void]$usedSet.Add($k) }
  }

  $candidates = New-Object 'System.Collections.Generic.List[string]'
  $candidates.Add($pref)
  for ($code = [int][char]$pref + 1; $code -le [int][char]'Z'; $code++) {
    $c = [string][char]$code
    if (-not $candidates.Contains($c)) { $candidates.Add($c) }
  }
  for ($code = [int][char]'Z'; $code -ge [int][char]'D'; $code--) {
    $c = [string][char]$code
    if (-not $candidates.Contains($c)) { $candidates.Add($c) }
  }

  foreach ($cand in $candidates) {
    if (-not $usedSet.Contains($cand)) {
      return [PSCustomObject]@{ Letter = $cand; AlreadyMapped = $false }
    }
  }

  throw 'No free drive letters (D: through Z:) are available to map Home Vault.'
}

if ($LoadHelpersOnly) {
  return
}

function Invoke-ShellRefresh {
  if ($NoRefresh) { return }
  $typeName = 'HomeVaultShellNotify'
  if (-not ([System.Management.Automation.PSTypeName]$typeName).Type) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class HomeVaultShellNotify {
  [DllImport("shell32.dll", CharSet = CharSet.Auto, SetLastError = true)]
  public static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);
}
"@ -ErrorAction SilentlyContinue | Out-Null
  }
  try {
    [HomeVaultShellNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
  } catch {
  }
}

function Set-RegistryValue {
  param(
    [string]$RegistryPath,
    [string]$Name,
    [object]$Value,
    [Microsoft.Win32.RegistryValueKind]$Kind = [Microsoft.Win32.RegistryValueKind]::String
  )
  if (-not (Test-Path -LiteralPath $RegistryPath)) {
    New-Item -Path $RegistryPath -Force | Out-Null
  }
  $win32Path = $RegistryPath -replace '^HKCU:\\', 'HKEY_CURRENT_USER\'
  $regName = if ($Name -eq '(Default)') { '' } else { $Name }
  [Microsoft.Win32.Registry]::SetValue($win32Path, $regName, $Value, $Kind)
}

function Register-VaultClsidTree {
  param(
    [string]$BaseClsidRoot,
    [string]$TargetFolderPath,
    [string]$IconValue
  )

  $clsidKey = Join-Path $BaseClsidRoot $VaultClsid
  $defaultIconKey = Join-Path $clsidKey 'DefaultIcon'
  $inProcKey = Join-Path $clsidKey 'InProcServer32'
  $instanceKey = Join-Path $clsidKey 'Instance'
  $initBagKey = Join-Path $instanceKey 'InitPropertyBag'
  $shellFolderKey = Join-Path $clsidKey 'ShellFolder'

  Set-RegistryValue -RegistryPath $clsidKey -Name '(Default)' -Value $DisplayName -Kind String
  Set-RegistryValue -RegistryPath $clsidKey -Name 'System.IsPinnedToNameSpaceTree' -Value 1 -Kind DWord
  Set-RegistryValue -RegistryPath $clsidKey -Name 'SortOrderIndex' -Value $SortOrder -Kind DWord

  Set-RegistryValue -RegistryPath $defaultIconKey -Name '(Default)' -Value $IconValue -Kind ExpandString

  Set-RegistryValue -RegistryPath $inProcKey -Name '(Default)' -Value '%SystemRoot%\system32\shell32.dll' -Kind ExpandString
  Set-RegistryValue -RegistryPath $inProcKey -Name 'ThreadingModel' -Value 'Apartment' -Kind String

  Set-RegistryValue -RegistryPath $instanceKey -Name 'CLSID' -Value '{0E5AAE11-A475-4c5b-AB00-C66DE400274E}' -Kind String

  Set-RegistryValue -RegistryPath $initBagKey -Name 'Attributes' -Value 17 -Kind DWord
  Set-RegistryValue -RegistryPath $initBagKey -Name 'TargetFolderPath' -Value $TargetFolderPath -Kind String

  Set-RegistryValue -RegistryPath $shellFolderKey -Name 'FolderValueFlags' -Value 40 -Kind DWord
  Set-RegistryValue -RegistryPath $shellFolderKey -Name 'Attributes' -Value $ShellFolderAttrs -Kind DWord
}

Write-Host '=== Home Vault Explorer Connector Installer ===' -ForegroundColor Cyan

$resolvedMode = $Mode
if ($resolvedMode -eq 'Auto') {
  if (Test-Path -LiteralPath $LocalPath) {
    $resolvedMode = 'Local'
  } else {
    $resolvedMode = 'Remote'
  }
}

$TargetPath = $null
if ($resolvedMode -eq 'Local') {
  if (-not (Test-Path -LiteralPath $LocalPath)) {
    throw "Local Home Vault mount folder not found at '$LocalPath'. Verify Home Vault mount junctions exist on this PC."
  }
  $TargetPath = $LocalPath
  Write-Host "[Mode: Local] Using local Home Vault mount path: $TargetPath" -ForegroundColor Green
} else {
  $uncPath = "\\$RemoteHost\$ShareName"

  Write-Host "[Mode: Remote] Checking Tailscale SMB connectivity to ${RemoteHost}:445..." -ForegroundColor Yellow
  $tcpOk = $false
  $resolvedTarget = $RemoteHost
  try {
    $ips = [System.Net.Dns]::GetHostAddresses($RemoteHost)
    $v4 = $ips | Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork } | Select-Object -First 1
    if ($v4) { $resolvedTarget = $v4.IPAddressToString }
  } catch {}

  $tcpClient = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $tcpClient.BeginConnect($resolvedTarget, 445, $null, $null)
    $waited = $iar.AsyncWaitHandle.WaitOne(5000, $false)
    if ($waited -and $tcpClient.Connected) {
      $tcpClient.EndConnect($iar)
      $tcpOk = $true
    }
  } catch {
    $tcpOk = $false
  } finally {
    $tcpClient.Close()
  }

  if (-not $tcpOk) {
    throw "Cannot reach ${RemoteHost} ($resolvedTarget) on TCP port 445 within 5s. Ensure Tailscale is connected and setup-host-smb.ps1 has been run on the host PC."
  }
  Write-Host "  Connected to ${RemoteHost} ($resolvedTarget):445." -ForegroundColor Green

  $selection = Select-VaultDriveLetter -PreferredLetter $DriveLetter -TargetUnc $uncPath
  $chosenLetter = $selection.Letter
  $driveColon = "${chosenLetter}:"

  if ($selection.AlreadyMapped) {
    Write-Host "Drive $driveColon is already mapped to $uncPath." -ForegroundColor Green
  } else {
    Write-Host "Mapping $driveColon persistently to $uncPath..." -ForegroundColor Yellow
    $mappedOk = $false
    try {
      New-SmbMapping -LocalPath $driveColon -RemotePath $uncPath -Persistent $true -ErrorAction Stop | Out-Null
      $mappedOk = $true
    } catch {
      $mappedOk = $false
    }

    if (-not $mappedOk) {
      Write-Host "Authentication required for $RemoteHost. Sign in with username '$RemoteUser'." -ForegroundColor Yellow
      $cred = Get-Credential -UserName $RemoteUser -Message "Sign in to Home Vault SMB share ($uncPath)"
      if (-not $cred) {
        throw 'Credentials prompt was cancelled.'
      }
      $netCred = $cred.GetNetworkCredential()
      $userArg = if ($netCred.Domain) { "$($netCred.Domain)\$($netCred.UserName)" } else { $netCred.UserName }
      $plainPwd = $netCred.Password
      $null = & cmdkey.exe "/add:$RemoteHost" "/user:$userArg" "/pass:$plainPwd" 2>&1
      try {
        New-SmbMapping -LocalPath $driveColon -RemotePath $uncPath -UserName $userArg -Password $plainPwd -Persistent $true -ErrorAction Stop | Out-Null
      } catch {
        $mapOut = & net.exe use $driveColon $uncPath $plainPwd "/user:$userArg" /persistent:yes 2>&1
        if ($LASTEXITCODE -ne 0) {
          throw "Failed to map $driveColon to ${uncPath}: $mapOut"
        }
      }
    }
    Write-Host "Mapped $driveColon -> $uncPath (persistent)." -ForegroundColor Green
  }

  $TargetPath = "${driveColon}\"
}

$sourceIcon = Join-Path $PSScriptRoot 'homevault.ico'
$localIconDir = Join-Path $env:LOCALAPPDATA 'HomeVault'
if (-not (Test-Path -LiteralPath $localIconDir)) {
  New-Item -ItemType Directory -Path $localIconDir -Force | Out-Null
}
$destIcon = Join-Path $localIconDir 'homevault.ico'
if (Test-Path -LiteralPath $sourceIcon) {
  Copy-Item -LiteralPath $sourceIcon -Destination $destIcon -Force
  $iconRegValue = '%LOCALAPPDATA%\HomeVault\homevault.ico,0'
} else {
  $iconRegValue = '%SystemRoot%\system32\imageres.dll,-1023'
}

Register-VaultClsidTree -BaseClsidRoot 'HKCU:\Software\Classes\CLSID' -TargetFolderPath $TargetPath -IconValue $iconRegValue
Register-VaultClsidTree -BaseClsidRoot 'HKCU:\Software\Classes\WOW6432Node\CLSID' -TargetFolderPath $TargetPath -IconValue $iconRegValue

$desktopNsKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Desktop\NameSpace\$VaultClsid"
Set-RegistryValue -RegistryPath $desktopNsKey -Name '(Default)' -Value $DisplayName -Kind String

$hideDesktopKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\HideDesktopIcons\NewStartPanel'
Set-RegistryValue -RegistryPath $hideDesktopKey -Name $VaultClsid -Value 1 -Kind DWord

Invoke-ShellRefresh

Write-Host ''
Write-Host "Success! '$DisplayName' is now registered in Windows File Explorer." -ForegroundColor Green
Write-Host "  Target Path : $TargetPath"
Write-Host "  CLSID       : $VaultClsid"
