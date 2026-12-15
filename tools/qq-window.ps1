# Only change visibility of an already running, manually launched console.
param([switch]$Show)
$ErrorActionPreference = 'Stop'
$launchers = @(Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
    Where-Object { $_.CommandLine -match 'SnowLuma[^"]*\\launcher\.bat' })
if ($launchers.Count -ne 1) { throw 'Expected one running SnowLuma console' }
$process = Get-Process -Id $launchers[0].ProcessId
$state = Join-Path $PSScriptRoot '..\data\runtime\qq-console.json'
if (-not ('Casper.ConsoleWindow' -as [type])) {
    Add-Type -Namespace Casper -Name ConsoleWindow -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int cmd);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
'@
}
$handle = $process.MainWindowHandle
if ($handle -ne 0) {
    [uint32]$owner = 0
    [void][Casper.ConsoleWindow]::GetWindowThreadProcessId($handle,[ref]$owner)
    if (!$owner) { throw 'No window owner' }
    @{ launcher=$process.Id; started=$process.StartTime.Ticks; handle=$handle.ToInt64(); owner=$owner } |
        ConvertTo-Json | Set-Content -LiteralPath $state
}
$record = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
$handle = [IntPtr][long]$record.handle
[uint32]$owner = 0
[void][Casper.ConsoleWindow]::GetWindowThreadProcessId($handle,[ref]$owner)
if (!$owner -or $owner -ne $record.owner -or $record.launcher -ne $process.Id -or $record.started -ne $process.StartTime.Ticks) {
    throw 'Console changed, leaving the window alone'
}
$action = if ($Show) { 9 } else { 0 }
[void][Casper.ConsoleWindow]::ShowWindowAsync($handle,$action)
Start-Sleep -Milliseconds 300
if ([Casper.ConsoleWindow]::IsWindowVisible($handle) -ne [bool]$Show) { throw 'Visibility change failed' }
Write-Output "QQ console visible = $([bool]$Show)"
