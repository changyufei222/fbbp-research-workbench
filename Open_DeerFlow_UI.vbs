Option Explicit

Dim fso, shell, repoRoot, scriptPath, command, pwshPath, fallbackPwshPath
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

repoRoot = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = repoRoot & "\scripts\start_deerflow_ui_silent.ps1"

pwshPath = "C:\Program Files\PowerShell\7\pwsh.exe"
fallbackPwshPath = "powershell"
If fso.FileExists(pwshPath) Then
    command = """" & pwshPath & """ -NoProfile -ExecutionPolicy Bypass -File """ & scriptPath & """"
Else
    command = fallbackPwshPath & " -NoProfile -ExecutionPolicy Bypass -File """ & scriptPath & """"
End If

shell.Run command, 0, False
shell.Popup "DeerFlow UI is starting in the background. Your browser will open automatically when ready.", 4, "DeerFlow UI", 64
