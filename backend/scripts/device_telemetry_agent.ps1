param(
    [string]$VaultOSUrl = "https://your-vaultos-host.ts.net:8480",
    [int]$IntervalSeconds = 5,
    [switch]$Once
)

$ErrorActionPreference = "SilentlyContinue"
$BaseUrl = $VaultOSUrl.TrimEnd("/")

function Measure-TcpPingMs {
    param([string]$TargetHost, [int]$Port, [int]$TimeoutMs = 600)
    if ([string]::IsNullOrWhiteSpace($TargetHost)) { return $null }
    $client = $null
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect($TargetHost, $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            $client.EndConnect($iar)
            $sw.Stop()
            return [Math]::Round($sw.Elapsed.TotalMilliseconds, 2)
        }
        return $null
    } catch {
        return $null
    } finally {
        if ($client) { $client.Dispose() }
    }
}

$script:LastSmartCheck = [datetime]::MinValue
$script:SmartHealthy = $null
$script:SmartStatus = "UNKNOWN"
$script:SmartSummary = "Unknown (pending check)"
$script:PrevProcCpu = @{}
$script:PrevSampleTime = [datetime]::UtcNow

function Get-CachedSmartSummary {
    $now = [datetime]::UtcNow
    if (($now - $script:LastSmartCheck).TotalSeconds -lt 300) {
        return
    }
    $script:LastSmartCheck = $now
    try {
        $disks = @(Get-PhysicalDisk -ErrorAction Stop | Select-Object FriendlyName, HealthStatus)
        if ($disks.Count -gt 0) {
            $degraded = @($disks | Where-Object { $_.HealthStatus -match 'Unhealthy|Warning|Degraded|Failed' }).Count
            if ($degraded -gt 0) {
                $script:SmartHealthy = $false
                $script:SmartStatus = "UNHEALTHY"
                $script:SmartSummary = "DEGRADED ($degraded disk(s))"
            } else {
                $script:SmartHealthy = $true
                $script:SmartStatus = "HEALTHY"
                $script:SmartSummary = "Healthy ($($disks.Count) physical disk(s))"
            }
            return
        }
    } catch {
        # Ignore when Get-PhysicalDisk is unavailable
    }
    $script:SmartHealthy = $null
    $script:SmartStatus = "UNKNOWN"
    $script:SmartSummary = "Client disk telemetry"
}

function Get-DeviceTelemetryPayload {
    Get-CachedSmartSummary

    $osInfo = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction SilentlyContinue
    $osCaption = if ($osInfo -and $osInfo.Caption) { [string]$osInfo.Caption } else { [System.Environment]::OSVersion.VersionString }
    $osCaption = $osCaption.Replace("Microsoft ", "").Trim()

    $totalMemKb = if ($osInfo -and $osInfo.TotalVisibleMemorySize) { [double]$osInfo.TotalVisibleMemorySize } else { 0.0 }
    $freeMemKb = if ($osInfo -and $osInfo.FreePhysicalMemory) { [double]$osInfo.FreePhysicalMemory } else { 0.0 }
    $ramTotalGb = if ($totalMemKb -gt 0) { [Math]::Round($totalMemKb / 1048576.0, 1) } else { 0.0 }
    $ramUsedPct = if ($totalMemKb -gt 0) { [Math]::Round((($totalMemKb - $freeMemKb) / $totalMemKb) * 100.0, 1) } else { 0.0 }

    $swapPct = 0.0
    try {
        $pf = Get-CimInstance -ClassName Win32_PageFileUsage -ErrorAction SilentlyContinue
        if ($pf) {
            $alloc = ($pf | Measure-Object -Property AllocatedBaseSize -Sum).Sum
            $cur = ($pf | Measure-Object -Property CurrentUsage -Sum).Sum
            if ($alloc -gt 0) {
                $swapPct = [Math]::Round(($cur / $alloc) * 100.0, 1)
            }
        }
    } catch {}

    $cpuTotal = 0.0
    $perCore = @()
    try {
        $perfProcs = @(Get-CimInstance -ClassName Win32_PerfFormattedData_PerfOS_Processor -ErrorAction SilentlyContinue)
        $totObj = $perfProcs | Where-Object { $_.Name -eq "_Total" } | Select-Object -First 1
        if ($totObj) {
            $cpuTotal = [Math]::Round([Math]::Min(100.0, [Math]::Max(0.0, [double]$totObj.PercentProcessorTime)), 1)
        }
        $perCore = @(
            $perfProcs |
            Where-Object { $_.Name -ne "_Total" -and $_.Name -match '^\d+$' } |
            Sort-Object { [int]$_.Name } |
            ForEach-Object { [Math]::Round([Math]::Min(100.0, [Math]::Max(0.0, [double]$_.PercentProcessorTime)), 1) }
        )
    } catch {}

    $sysDrive = if ($env:SystemDrive) { $env:SystemDrive } else { "C:" }
    $diskFreeGb = 0.0
    $diskTotalGb = 0.0
    try {
        $ld = Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='$sysDrive'" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($ld -and $ld.Size -gt 0) {
            $diskFreeGb = [Math]::Round([double]$ld.FreeSpace / 1GB, 1)
            $diskTotalGb = [Math]::Round([double]$ld.Size / 1GB, 1)
        }
    } catch {}

    $powerSource = "AC_MAINS"
    $batteryPct = $null
    try {
        $bat = Get-CimInstance -ClassName Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($bat) {
            if ($null -ne $bat.EstimatedChargeRemaining) {
                $batteryPct = [Math]::Round([double]$bat.EstimatedChargeRemaining, 1)
            }
            # BatteryStatus 2/6/7/8/9 indicate AC/charging on Windows Win32_Battery
            if ($bat.BatteryStatus -in @(2, 6, 7, 8, 9)) {
                $powerSource = "AC_MAINS"
            } else {
                $powerSource = "BATTERY_UPS"
            }
        }
    } catch {}

    $gwIp = $null
    try {
        $gwIp = (Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1).NextHop
        if ($gwIp -eq "0.0.0.0") { $gwIp = $null }
    } catch {}
    $lanPing = Measure-TcpPingMs -TargetHost $gwIp -Port 80 -TimeoutMs 500
    $wanPing = Measure-TcpPingMs -TargetHost "1.1.1.1" -Port 53 -TimeoutMs 600

    $nowUtc = [datetime]::UtcNow
    $elapsedSec = [Math]::Max(0.5, ($nowUtc - $script:PrevSampleTime).TotalSeconds)
    $logicalCores = [Math]::Max(1, [Environment]::ProcessorCount)
    $totalRamBytes = if ($totalMemKb -gt 0) { $totalMemKb * 1024.0 } else { 1.0 }

    $nextProcCpu = @{}
    $topProcs = @()
    try {
        $allProcs = Get-Process -ErrorAction SilentlyContinue
        $candidates = foreach ($p in $allProcs) {
            $cpuSec = 0.0
            try { $cpuSec = [double]$p.TotalProcessorTime.TotalSeconds } catch {}
            $nextProcCpu[$p.Id] = $cpuSec
            $cpuPct = 0.0
            if ($script:PrevProcCpu.ContainsKey($p.Id)) {
                $delta = [Math]::Max(0.0, $cpuSec - [double]$script:PrevProcCpu[$p.Id])
                $cpuPct = [Math]::Round([Math]::Min(100.0, ($delta / ($elapsedSec * $logicalCores)) * 100.0), 1)
            }
            $memPct = [Math]::Round(([double]$p.WorkingSet64 / $totalRamBytes) * 100.0, 1)
            [PSCustomObject]@{
                pid            = [int]$p.Id
                name           = [string]$p.ProcessName
                cpu_percent    = $cpuPct
                memory_percent = $memPct
            }
        }
        $topProcs = @($candidates | Sort-Object -Property memory_percent, cpu_percent -Descending | Select-Object -First 8)
    } catch {}
    $script:PrevProcCpu = $nextProcCpu
    $script:PrevSampleTime = $nowUtc

    return @{
        device_name         = $env:COMPUTERNAME
        os                  = $osCaption
        cpu_percent         = $cpuTotal
        cpu_per_core        = $perCore
        cpu_temp_celsius    = $null
        ram_used_percent    = $ramUsedPct
        ram_total_gb        = $ramTotalGb
        swap_used_percent   = $swapPct
        disk_vault_free_gb  = $diskFreeGb
        disk_vault_total_gb = $diskTotalGb
        disk_label          = $sysDrive
        disk_smart_healthy  = $script:SmartHealthy
        disk_smart_status   = $script:SmartStatus
        disk_smart_summary  = $script:SmartSummary
        power_source        = $powerSource
        battery_percent     = $batteryPct
        lan_gateway_ping_ms = $lanPing
        isp_wan_ping_ms     = $wanPing
        top_processes       = $topProcs
    }
}

$endpoint = "$BaseUrl/api/watchdog/device-telemetry"

if ($Once) {
    $null = Get-DeviceTelemetryPayload
    Start-Sleep -Milliseconds 600
    $payload = Get-DeviceTelemetryPayload | ConvertTo-Json -Depth 5 -Compress
    $resp = Invoke-RestMethod -Uri $endpoint -Method Post -ContentType "application/json" -Body $payload -TimeoutSec 5
    Write-Output ($resp | ConvertTo-Json -Compress)
    exit 0
}

while ($true) {
    try {
        $payload = Get-DeviceTelemetryPayload | ConvertTo-Json -Depth 5 -Compress
        Invoke-RestMethod -Uri $endpoint -Method Post -ContentType "application/json" -Body $payload -TimeoutSec 4 | Out-Null
    } catch {
        # Ignore transient network or server downtime
    }
    Start-Sleep -Seconds ([Math]::Max(2, $IntervalSeconds))
}
