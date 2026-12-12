Option Explicit

Dim shell, files, folder, launcher, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
launcher = files.BuildPath(folder, "start-all-background.ps1")
command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & launcher & """"

' Window style 0 keeps the minute check completely in the background.
shell.Run command, 0, True
