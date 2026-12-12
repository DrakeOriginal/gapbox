' Starts the Gapbox guest script hidden: powershell.exe alone would flash a console, wscript has none.
' Extra arguments (such as -Launch) are passed on.
Dim sh, i, extra
Set sh = CreateObject("WScript.Shell")
extra = ""
For i = 0 To WScript.Arguments.Count - 1
    extra = extra & " " & WScript.Arguments(i)
Next
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""C:\Gapbox\gapbox-guest.ps1""" & extra, 0, False
