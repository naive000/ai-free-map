' AI intel dashboard launcher (ASCII only). Copy to Desktop and double-click.
' Starts the WSL server (if not running), waits until it answers, then opens the page.
Set sh = CreateObject("WScript.Shell")
cmd = "wsl.exe -d Ubuntu -- bash -lc ""cd \""$(dirname \""$(ls ~/AI_*/.aiintel | head -1)\"")\"" && ./run.sh"""
rc = sh.Run(cmd, 0, True)
If rc <> 0 Then
  MsgBox "AI intel dashboard failed to start. See .cache/server.log in the project folder.", 48, "AI intel"
Else
  sh.Run "http://127.0.0.1:7808/", 1, False
End If
