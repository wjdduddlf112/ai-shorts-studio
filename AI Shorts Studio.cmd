@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop.ps1"
set "studio_exit=%ERRORLEVEL%"
if not "%studio_exit%"=="0" pause
exit /b %studio_exit%
