@echo off
REM ============================================================================
REM AlgoGT Trading System - STATUS CHECK
REM ============================================================================
REM This script checks if the trading system is running and shows its status.
REM ============================================================================

setlocal enabledelayedexpansion

REM Change to script directory
cd /d "%~dp0"

REM Colors for output
set "GREEN=[92m"
set "RED=[91m"
set "YELLOW=[93m"
set "BLUE=[94m"
set "RESET=[0m"

echo.
echo %BLUE%============================================================================%RESET%
echo %BLUE%   AlgoGT Trading System - STATUS CHECK%RESET%
echo %BLUE%============================================================================%RESET%
echo.

REM Check if PID file exists
if exist ".system.pid" (
    set /p PID=<.system.pid
    echo %BLUE%PID File Found:%RESET% !PID!
    
    REM Check if process is actually running
    tasklist /FI "PID eq !PID!" 2>nul | find "!PID!" >nul
    if errorlevel 1 (
        echo %RED%Status: NOT RUNNING (stale PID file)%RESET%
        echo.
        echo The PID file exists but the process is not running.
        echo Run stop_system.bat to clean up.
    ) else (
        echo %GREEN%Status: RUNNING%RESET%
        echo.
        
        REM Get process details
        for /f "tokens=*" %%i in ('wmic process where "ProcessId=!PID!" get CommandLine 2^>nul') do (
            echo %%i | find "main.py" >nul
            if not errorlevel 1 (
                echo %BLUE%Command:%RESET% %%i
            )
        )
        
        REM Check if dashboard is accessible
        echo.
        echo %BLUE%Checking dashboard...%RESET%
        curl -s http://127.0.0.1:5050/api/system_status >nul 2>&1
        if errorlevel 1 (
            echo %YELLOW%Dashboard: NOT ACCESSIBLE%RESET%
            echo   URL: http://127.0.0.1:5050
            echo   The system may still be starting up...
        ) else (
            echo %GREEN%Dashboard: ONLINE%RESET%
            echo   URL: %BLUE%http://127.0.0.1:5050%RESET%
        )
    )
) else (
    echo %YELLOW%PID File: NOT FOUND%RESET%
    echo.
    
    REM Check for any Python processes running main.py
    set FOUND=0
    for /f "tokens=2" %%i in ('tasklist /FI "IMAGENAME eq python.exe" /FO LIST 2^>nul ^| find "PID:"') do (
        wmic process where "ProcessId=%%i" get CommandLine 2>nul | find "main.py" >nul
        if not errorlevel 1 (
            echo %YELLOW%Found AlgoGT process without PID file:%RESET%
            echo   PID: %%i
            set FOUND=1
        )
    )
    
    if !FOUND!==0 (
        echo %RED%Status: NOT RUNNING%RESET%
        echo.
        echo No AlgoGT processes found.
        echo Run start_system.bat to start the system.
    ) else (
        echo.
        echo %YELLOW%Warning: System is running but PID file is missing.%RESET%
        echo Use Task Manager to manage the process.
    )
)

echo.
echo %BLUE%============================================================================%RESET%

REM Show recent log files
if exist "logs\" (
    echo.
    echo %BLUE%Recent Log Files:%RESET%
    dir /B /O-D logs\system_*.log 2>nul | findstr /R "system_.*\.log" >nul
    if not errorlevel 1 (
        for /f "tokens=*" %%f in ('dir /B /O-D logs\system_*.log 2^>nul') do (
            echo   - logs\%%f
            goto :SHOW_ONE_LOG
        )
        :SHOW_ONE_LOG
    ) else (
        echo   %YELLOW%No log files found%RESET%
    )
)

echo.
echo %BLUE%Quick Actions:%RESET%
echo   - Start system:  start_system.bat
echo   - Stop system:   stop_system.bat
echo   - View dashboard: http://127.0.0.1:5050
echo.
pause
