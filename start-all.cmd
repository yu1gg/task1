@echo off
setlocal
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    echo The project virtual environment is missing. Follow the setup in README.md.
    pause
    popd
    exit /b 1
)

set "TASK1_START_PORT=8000"
if exist "data\demo\preview.db" (
    set "DATABASE_URL=sqlite:///./data/demo/preview.db"
    set "DATA_DIR=./data/demo"
    set "SESSION_COOKIE_SECURE=false"
    set "TASK1_START_PORT=8011"
)

".venv\Scripts\python.exe" -B -m scripts.start_local_ai --port %TASK1_START_PORT%
set "TASK1_START_RESULT=%ERRORLEVEL%"
if not "%TASK1_START_RESULT%"=="0" pause
popd
exit /b %TASK1_START_RESULT%
