# Builds dist\AIDebateCoach.exe (single file). Run from this folder:
#   powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -q -r requirements.txt
if (-not (Test-Path assets\icon.ico)) { .\.venv\Scripts\python.exe tools\make_icon.py }

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --console `
  --name AIDebateCoach `
  --icon assets\icon.ico `
  --add-data "frontend;frontend" `
  --collect-submodules uvicorn `
  --collect-submodules google.genai `
  --collect-submodules markdown `
  --collect-data edge_tts `
  --collect-data certifi `
  run.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (is AIDebateCoach.exe still running? Close it and retry)." }

Write-Host "`nBuilt: $PSScriptRoot\dist\AIDebateCoach.exe"
