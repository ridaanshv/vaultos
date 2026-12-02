# VaultOS ClipDrop 30-Day Clipboard Time Machine Daemon (Windows 11)
# Watches the local clipboard every 2 seconds, deduplicates via SHA-256, and pushes to VaultOS.
# Secrets matching API token heuristics are automatically rejected server-side.

param(
    [string]$VaultOSUrl = "http://127.0.0.1:8080",
    [int]$PollSeconds = 2
)

$lastHash = ""
$sha = [System.Security.Cryptography.SHA256]::Create()

Write-Host "VaultOS Clipboard Time Machine watching clipboard -> $VaultOSUrl/api/clipdrop/clipboard-history"

while ($true) {
    try {
        $text = Get-Clipboard -Format Text -ErrorAction SilentlyContinue
        if ($text -and $text.Trim().Length -gt 0 -and $text.Length -le 50000) {
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
            $hash = ([System.BitConverter]::ToString($sha.ComputeHash($bytes))).Replace("-", "")
            if ($hash -ne $lastHash) {
                $lastHash = $hash
                $payload = @{ text_content = $text } | ConvertTo-Json -Compress
                Invoke-RestMethod -Uri "$VaultOSUrl/api/clipdrop/clipboard-history" -Method Post -ContentType "application/json" -Body $payload -TimeoutSec 3 | Out-Null
            }
        }
    } catch {
        # Ignore transient clipboard lock or server downtime
    }
    Start-Sleep -Seconds $PollSeconds
}
