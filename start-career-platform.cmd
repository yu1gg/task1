@echo off
setlocal
if /i "%~1"=="stop" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_windows_deployment.ps1" -StopMonitor
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_windows_deployment.ps1" -OfferBrowser
)
set "startup_status=%ERRORLEVEL%"
if not "%startup_status%"=="0" pause
exit /b %startup_status%
