$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$pidPath = Join-Path $PSScriptRoot 'data\runtime\casper-memory.pid'
if (-not (Test-Path -LiteralPath $pidPath)) {
    Write-Output 'Casper Memory is not running.'
    exit 0
}

$serverPid = [int](Get-Content -LiteralPath $pidPath -Raw)
$process = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
if ($process) {
    Stop-Process -Id $serverPid
    $process.WaitForExit()
}
Remove-Item -LiteralPath $pidPath -Force
Write-Output 'Casper Memory stopped.'

