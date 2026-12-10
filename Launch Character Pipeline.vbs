Option Explicit

Dim shell, files, root, python, command, result, code
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
python = files.BuildPath(root, ".venv\Scripts\pythonw.exe")

If Not files.FileExists(python) Then
    MsgBox "Run Setup Windows.cmd once, then double-click this launcher again.", vbExclamation, "Character Asset Pipeline"
    WScript.Quit 1
End If

shell.CurrentDirectory = root
command = """" & python & """ """ & files.BuildPath(root, "main.py") & """"
On Error Resume Next
result = shell.Run(command, 0, True)
code = Err.Number
On Error GoTo 0
If code <> 0 Or result <> 0 Then
    MsgBox "The app could not start. Run Setup Windows.cmd to check its dependencies.", vbExclamation, "Character Asset Pipeline"
End If
