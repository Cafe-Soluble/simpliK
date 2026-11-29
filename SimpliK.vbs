Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = base & "\.venv\Scripts\pythonw.exe"
script = base & "\hdv_price.py"
If Not fso.FileExists(pythonw) Then
    MsgBox "Le venv est introuvable. Lance setup.bat d'abord.", 16, "simpliK"
    WScript.Quit 1
End If
shell.CurrentDirectory = base
shell.Run """" & pythonw & """ -u """ & script & """", 0, False
