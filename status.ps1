$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$pidPath = Join-Path $PSScriptRoot 'data\runtime\casper-memory.pid'
if (-not (Test-Path -LiteralPath $pidPath)) {
    Write-Output 'Casper Memory is not running.'
    exit 1
}

$serverPid = [int](Get-Content -LiteralPath $pidPath -Raw)
$process = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
if (-not $process) {
    Write-Output 'Casper Memory is not running (stale PID file).'
    exit 1
}

$appToken = (Get-Content -LiteralPath '.env' | Where-Object { $_ -like 'CASPER_APP_TOKEN=*' }).Split('=', 2)[1]
$healthHeaders = @{}
if ($appToken) { $healthHeaders.Authorization = "Bearer $appToken" }
$health = Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -Headers $healthHeaders -TimeoutSec 3
Write-Output "Casper Memory is running (PID $serverPid)."
$health | ConvertTo-Json -Depth 4
