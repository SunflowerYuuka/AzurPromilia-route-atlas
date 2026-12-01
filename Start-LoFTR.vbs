Option Explicit
Dim shell, fs, folder, runtime, entry
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
runtime = shell.ExpandEnvironmentStrings("%USERPROFILE%\miniconda3\pythonw.exe")
If Not fs.FileExists(runtime) Then runtime = "pythonw.exe"
entry = fs.BuildPath(folder,"loftr_launcher.pyw")
On Error Resume Next
shell.Run Chr(34) & runtime & Chr(34) & " " & Chr(34) & entry & Chr(34), 1, False
If Err.Number <> 0 Then MsgBox "Cannot start Python for Windows: " & Err.Description, vbCritical, "Azur Promilia"
