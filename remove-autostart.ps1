$ErrorActionPreference = 'Stop'
if (Get-ScheduledTask -TaskName 'CasperMemory-Recover' -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName 'CasperMemory-Recover'
    Unregister-ScheduledTask -TaskName 'CasperMemory-Recover' -Confirm:$false
}
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Remove-ItemProperty -Path $runKey -Name 'CasperMemory' -ErrorAction SilentlyContinue
Write-Output 'Casper Memory autostart was removed.'
