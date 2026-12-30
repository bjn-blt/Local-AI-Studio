@echo off
setlocal
if not exist "%~dp0Local-AI-Studio-offline.zip" (
  echo Keep this installer beside Local-AI-Studio-offline.zip.
  pause
  exit /b 1
)
if not exist "%~dp0Local-AI-Studio-Setup.exe" (
  echo Keep this launcher beside Local-AI-Studio-Setup.exe.
  pause
  exit /b 1
)
"%~dp0Local-AI-Studio-Setup.exe" "%~dp0Local-AI-Studio-offline.zip"
if errorlevel 1 (
  echo Installation did not complete. Read the message above; existing files were not overwritten.
  pause
  exit /b 1
)
echo Installation verified. Start the application with C:\AI\Start Local AI Studio.cmd.
pause
