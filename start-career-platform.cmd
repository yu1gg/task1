@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_windows_deployment.ps1"
set "startup_status=%ERRORLEVEL%"
echo.
pause
exit /b %startup_status%
