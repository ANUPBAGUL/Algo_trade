@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo.
echo ============================================================================
echo    AlgoGT Trading System - STARTING
echo ============================================================================
echo.

REM Check if already running
if exist ".system.pid" (
    set /p OLD_PID=<.system.pid
    tasklist /FI "PID eq !OLD_PID!" 2>nul | find "!OLD_PID!" >nul
    if not errorlevel 1 (
        echo WARNING: Already running! PID: !OLD_PID!
        echo Run stop_system.bat first.
        pause
        exit /b 1
    )
    del .system.pid
)

REM Check basics
python --version >nul 2>&1 || (echo ERROR: Python not found & pause & exit /b 1)
if not exist ".env" (echo ERROR: .env not found & pause & exit /b 1)

echo Select Trading Mode:
echo   1. Paper Trading (Recommended)
echo   2. Live Trading (Real money)
echo.
choice /C 12 /N /M "Enter choice (1 or 2): "
if %errorlevel%==1 (
    set "MODE=--paper"
    echo.
    echo Mode: PAPER TRADING
) else (
    set "MODE="
    echo.
    echo WARNING: LIVE TRADING MODE!
    choice /C YN /M "Are you SURE"
    if errorlevel 2 (
        set "MODE=--paper"
        echo Switched to Paper Trading.
    )
)

if not exist "logs" mkdir logs

echo.
echo Starting system...

REM Simple approach: start in a minimized window
start "AlgoGT" /MIN cmd /c "python main.py %MODE%"

echo Waiting for dashboard...
echo.

REM Poll until dashboard responds
set N=0
:WAIT
set /a N+=1
timeout /t 1 >nul

REM Check if dashboard is up
curl -s -o nul http://127.0.0.1:5050/ 2>nul
if not errorlevel 1 goto :READY

if !N! GEQ 30 (
    echo.
    echo Dashboard not responding after 30 seconds.
    echo Check the AlgoGT window in taskbar for errors.
    pause
    exit /b 1
)

echo   Waiting... [!N!/30]
goto :WAIT

:READY

REM Save PID
for /f "tokens=2" %%i in ('tasklist /FI "IMAGENAME eq python.exe" /FO LIST 2^>nul ^| find "PID:"') do (
    wmic process where "ProcessId=%%i" get CommandLine 2>nul | find "main.py" >nul
    if not errorlevel 1 (
        echo %%i > .system.pid
        set PID=%%i
    )
)

echo.
echo ============================================================================
echo    SYSTEM STARTED SUCCESSFULLY!
echo ============================================================================
echo.
echo   Dashboard: http://127.0.0.1:5050
echo   PID:       !PID!
echo   Stop with: stop_system.bat
echo.

start "" http://127.0.0.1:5050

echo Dashboard opened. This window closes in 5 seconds...
timeout /t 5 >nul
