$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$runtimeDir = Join-Path $PSScriptRoot 'data\runtime'
$pidPath = Join-Path $runtimeDir 'ngrok.pid'
$urlPath = Join-Path $runtimeDir 'ngrok.url'
if (-not (Test-Path -LiteralPath $pidPath)) {
    Write-Output 'ngrok is not running.'
    exit 1
}

$ngrokPid = [int](Get-Content -LiteralPath $pidPath -Raw)
$process = Get-Process -Id $ngrokPid -ErrorAction SilentlyContinue
if (-not $process) {
    Write-Output 'ngrok is not running (stale PID file).'
    exit 1
}

$url = if (Test-Path -LiteralPath $urlPath) { Get-Content -LiteralPath $urlPath -Raw } else { 'waiting for URL' }
Write-Output "ngrok is running (PID $ngrokPid)."
Write-Output $url
try {
    $tunnels = Invoke-RestMethod -Uri 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 2
    Write-Output "Active tunnels: $($tunnels.tunnels.Count)"
} catch {
    Write-Output 'Local ngrok inspector is not ready.'
}
