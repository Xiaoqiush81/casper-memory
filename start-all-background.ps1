$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

& (Join-Path $PSScriptRoot 'start-background.ps1')
& (Join-Path $PSScriptRoot 'start-ngrok.ps1')
