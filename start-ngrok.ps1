$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$ngrokCandidates = @(
    (Join-Path $PSScriptRoot 'tools\ngrok\ngrok.exe'),
    (Get-Command ngrok -ErrorAction SilentlyContinue).Source,
    (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\ngrok.exe'),
    (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\Ngrok.Ngrok_Microsoft.Winget.Source_8wekyb3d8bbwe\ngrok.exe')
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
$ngrok = $ngrokCandidates | Select-Object -First 1
if (-not $ngrok) { throw 'ngrok is not installed.' }

$runtimeDir = Join-Path $PSScriptRoot 'data\runtime'
New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
$pidPath = Join-Path $runtimeDir 'ngrok.pid'
$urlPath = Join-Path $runtimeDir 'ngrok.url'
$accessUrlPath = Join-Path $runtimeDir 'ngrok.access.url'
$outLog = Join-Path $runtimeDir 'ngrok.out.log'
$errLog = Join-Path $runtimeDir 'ngrok.err.log'

if (Test-Path -LiteralPath $pidPath) {
    $existingPid = [int](Get-Content -LiteralPath $pidPath -Raw)
    $existingProcess = Get-Process -Id $existingPid -ErrorAction SilentlyContinue
    if ($existingProcess -and $existingProcess.Path -eq $ngrok) {
        Write-Output "ngrok is already running (PID $existingPid)."
        exit 0
    }
    Remove-Item -LiteralPath $pidPath -Force
}

$appToken = (Get-Content -LiteralPath '.env' | Where-Object { $_ -like 'CASPER_APP_TOKEN=*' }).Split('=', 2)[1]
$healthHeaders = @{}
if ($appToken) { $healthHeaders.Authorization = "Bearer $appToken" }
$health = Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -Headers $healthHeaders -TimeoutSec 3
if (-not $health.ok) { throw 'Local Casper Memory service is not ready.' }

& $ngrok config check | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw 'ngrok is not authorized. Run ngrok config add-authtoken with your dashboard token first.'
}
# Keep the previous run's evidence before Start-Process truncates its logs.
foreach ($logPath in @($outLog, $errLog)) {
    if (Test-Path -LiteralPath $logPath) {
        Copy-Item -LiteralPath $logPath -Destination "$logPath.previous" -Force
    }
}
$process = Start-Process `
    -FilePath $ngrok `
    -ArgumentList @('http', '8787', '--log', 'stdout', '--log-format', 'json') `
    -WorkingDirectory $PSScriptRoot `
    -RedirectStandardOutput $outLog `
    -RedirectStandardError $errLog `
    -WindowStyle Hidden `
    -PassThru
Set-Content -LiteralPath $pidPath -Value $process.Id -NoNewline

for ($attempt = 0; $attempt -lt 60; $attempt++) {
    Start-Sleep -Milliseconds 500
    if ($process.HasExited) { break }
    try {
        $tunnels = Invoke-RestMethod -Uri 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 1
        $publicUrl = $tunnels.tunnels | Where-Object { $_.proto -eq 'https' } | Select-Object -First 1 -ExpandProperty public_url
        if ($publicUrl) {
            $accessUrl = if ($appToken) { "$publicUrl/#app_token=$appToken" } else { $publicUrl }
            Set-Content -LiteralPath $urlPath -Value $publicUrl -NoNewline
            Set-Content -LiteralPath $accessUrlPath -Value $accessUrl -NoNewline
            Write-Output "ngrok connected (PID $($process.Id))."
            Write-Output $publicUrl
            exit 0
        }
    } catch {
        if ($process.HasExited) { break }
    }
}

if (Test-Path -LiteralPath $pidPath) { Remove-Item -LiteralPath $pidPath -Force }
throw "ngrok did not become ready. Read $errLog"
