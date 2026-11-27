@echo off
title LTC Player
cd /d "%~dp0"
set "LOG=%~dp0last_run.log"

if exist ".venv\Scripts\python.exe" goto check_env
echo [1/2] Creating virtual environment...
python -m venv .venv
if %ERRORLEVEL% neq 0 goto install_fail
echo [2/2] Installing dependencies, please wait...
".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if %ERRORLEVEL% neq 0 goto install_fail

:check_env
".venv\Scripts\python.exe" -c "import PySide6, numpy, sounddevice, soundfile, pythonosc" 2>"%LOG%"
if %ERRORLEVEL% neq 0 goto env_fail

".venv\Scripts\python.exe" main.py 2>"%LOG%"
if %ERRORLEVEL% neq 0 goto run_fail
exit /b 0

:env_fail
echo.
echo [ERROR] Python environment is incomplete.
echo ------------------------------------------------------------
type "%LOG%"
echo ------------------------------------------------------------
echo If you see "DLL load failed", install Microsoft Visual C++ Redistributable.
echo.
pause
exit /b 1

:run_fail
echo.
echo [ERROR] Program exited abnormally. Details below:
echo ------------------------------------------------------------
type "%LOG%"
echo ------------------------------------------------------------
if exist "crash.log" type "crash.log"
echo.
pause
exit /b 1

:install_fail
echo.
echo [ERROR] Failed to install dependencies. Check your network / pip mirror.
echo.
pause
exit /b 1
