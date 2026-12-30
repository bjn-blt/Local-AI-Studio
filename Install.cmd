@echo off
setlocal DisableDelayedExpansion
powershell.exe -NoProfile -File "%~dp0scripts\native\install.ps1" %*
if errorlevel 1 pause
