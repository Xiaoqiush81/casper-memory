$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    python -m venv .venv
    & $python -m pip install --upgrade pip
    & $python -m pip install -e '.[dev]'
}

if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}

$runtimeDir = Join-Path $PSScriptRoot 'data\runtime'
New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
$pidPath = Join-Path $runtimeDir 'casper-memory.pid'
$outLog = Join-Path $runtimeDir 'server.out.log'
$errLog = Join-Path $runtimeDir 'server.err.log'
$appToken = (Get-Content -LiteralPath '.env' | Where-Object { $_ -like 'CASPER_APP_TOKEN=*' }).Split('=', 2)[1]
$healthHeaders = @{}
if ($appToken) { $healthHeaders.Authorization = "Bearer $appToken" }

if (Test-Path -LiteralPath $pidPath) {
    $existingPid = [int](Get-Content -LiteralPath $pidPath -Raw)
    $existingProcess = Get-Process -Id $existingPid -ErrorAction SilentlyContinue
    if ($existingProcess -and $existingProcess.Path -eq $python) {
        Write-Output "Casper Memory is already running (PID $existingPid)."
        Write-Output 'http://127.0.0.1:8787'
        exit 0
    }
}

$process = Start-Process `
    -FilePath $python `
    -ArgumentList @('-m', 'app') `
    -WorkingDirectory $PSScriptRoot `
    -RedirectStandardOutput $outLog `
    -RedirectStandardError $errLog `
    -WindowStyle Hidden `
    -PassThru

Set-Content -LiteralPath $pidPath -Value $process.Id -NoNewline

for ($attempt = 0; $attempt -lt 20; $attempt++) {
    Start-Sleep -Milliseconds 250
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8787/api/health' -Headers $healthHeaders -TimeoutSec 1
        if ($health.ok) {
            Write-Output "Casper Memory started (PID $($process.Id))."
            Write-Output 'http://127.0.0.1:8787'
            exit 0
        }
    } catch {
        if ($process.HasExited) { break }
    }
}

throw "Casper Memory did not become ready. Read $errLog"
