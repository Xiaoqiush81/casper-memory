[CmdletBinding()]
param(
    [ValidateSet('demo', 'openai-responses', 'openai-compatible')]
    [string]$Provider,
    [string]$Model,
    [string]$ApiBase = 'https://api.openai.com/v1'
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not $Provider) {
    $Provider = Read-Host 'Provider (demo / openai-responses / openai-compatible)'
}
if ($Provider -notin @('demo', 'openai-responses', 'openai-compatible')) {
    throw "Unknown provider: $Provider"
}

if ($Provider -ne 'demo' -and -not $Model) {
    $Model = Read-Host 'Model ID'
}

$apiKey = ''
if ($Provider -ne 'demo') {
    $secureKey = Read-Host 'API key (input is hidden)' -AsSecureString
    $keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    try {
        $apiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer)
    }
    if (-not $apiKey) { throw 'API key cannot be empty.' }
}

$envPath = Join-Path $PSScriptRoot '.env'
if (-not (Test-Path -LiteralPath $envPath)) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot '.env.example') -Destination $envPath
}

$updates = [ordered]@{
    CASPER_PROVIDER = $Provider
    CASPER_MODEL = $Model
    CASPER_API_BASE = $ApiBase.TrimEnd('/')
    CASPER_API_KEY = $apiKey
}
$seen = @{}
$lines = foreach ($line in Get-Content -LiteralPath $envPath) {
    if ($line -match '^([A-Z0-9_]+)=') {
        $key = $Matches[1]
        if ($updates.Contains($key)) {
            $seen[$key] = $true
            "$key=$($updates[$key])"
            continue
        }
    }
    $line
}
foreach ($key in $updates.Keys) {
    if (-not $seen.ContainsKey($key)) { "$key=$($updates[$key])" }
}

$temporaryPath = "$envPath.tmp"
try {
    Set-Content -LiteralPath $temporaryPath -Value $lines -Encoding utf8
    Move-Item -LiteralPath $temporaryPath -Destination $envPath -Force
}
finally {
    if (Test-Path -LiteralPath $temporaryPath) {
        Remove-Item -LiteralPath $temporaryPath -Force
    }
}

Write-Host 'Provider configuration saved. Restart Casper Memory to apply it.'
