Option Explicit

Dim shell, project, python, main
Set shell = CreateObject("WScript.Shell")
project = "C:\Users\Administrator\Documents\Codex\2026-09-23\plugin-computer-use-openai-bundled-play-7\le28_predictor"
python = project & "\.venv\Scripts\python.exe"
main = project & "\main.py"
shell.CurrentDirectory = project
shell.Run """" & python & """ """ & main & """", 0, False
