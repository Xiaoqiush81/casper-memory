$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$runtimeDir = Join-Path $PSScriptRoot 'data\runtime'
$pidPath = Join-Path $runtimeDir 'ngrok.pid'
if (-not (Test-Path -LiteralPath $pidPath)) {
    Write-Output 'ngrok is not running.'
    exit 0
}

$ngrokPid = [int](Get-Content -LiteralPath $pidPath -Raw)
$process = Get-Process -Id $ngrokPid -ErrorAction SilentlyContinue
if ($process) {
    Stop-Process -Id $ngrokPid
    $process.WaitForExit()
}
Remove-Item -LiteralPath $pidPath -Force
foreach ($name in @('ngrok.url', 'ngrok.access.url')) {
    $path = Join-Path $runtimeDir $name
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
}
Write-Output 'ngrok stopped.'
