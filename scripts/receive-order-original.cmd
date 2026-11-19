@echo off
setlocal DisableDelayedExpansion
if "%~1"=="" (
  echo Usage: supply the path to one original PDF, PNG or JPEG file. 1>&2
  exit /b 2
)
if not "%~2"=="" (
  echo Supply one attachment per call. 1>&2
  exit /b 2
)
"%~dp0app\runtime\mcp\python.exe" -I -B -X utf8 "%~dp0app\scripts\launch-mcp.py" --data-root "%~dp0data" --intake --receive "%~f1"
exit /b %errorlevel%
