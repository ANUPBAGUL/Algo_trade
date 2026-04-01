@echo off
REM ============================================================================
REM AlgoGT Trading System - STOP
REM ============================================================================
REM This script stops the trading engine gracefully by sending CTRL+C
REM to the process and cleaning up PID files.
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
echo %BLUE%   AlgoGT Trading System - STOPPING%RESET%
echo %BLUE%============================================================================%RESET%
echo.

REM Check if PID file exists
if not exist ".system.pid" (
    echo %YELLOW%No PID file found. Checking for running processes...%RESET%
    echo.
    
    REM Look for Python processes running main.py
    tasklist /FI "IMAGENAME eq python.exe" /FO CSV | find /I "python.exe" >nul
    if errorlevel 1 (
        echo %RED%No Python processes found.%RESET%
        echo System is not running.
        echo.
        pause
        exit /b 0
    )
    
    echo %YELLOW%Found Python processes. Attempting to stop all AlgoGT instances...%RESET%
    goto :FORCE_STOP
)

REM Read PID from file
set /p PID=<.system.pid

echo %BLUE%Found system PID: %PID%%RESET%
echo.

REM Check if process is actually running
tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if errorlevel 1 (
    echo %YELLOW%Process %PID% is not running.%RESET%
    echo Cleaning up stale PID file...
    del .system.pid
    echo %GREEN%Done.%RESET%
    echo.
    pause
    exit /b 0
)

REM Graceful shutdown attempt
echo %BLUE%Attempting graceful shutdown...%RESET%
echo Sending CTRL+C signal to process %PID%...
echo.

REM Try to close the window gracefully first
taskkill /PID %PID% >nul 2>&1

REM Wait for process to exit
set WAIT_COUNT=0
:WAIT_LOOP
timeout /t 1 >nul
set /a WAIT_COUNT+=1

tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if errorlevel 1 (
    echo %GREEN%Process stopped gracefully.%RESET%
    goto :CLEANUP
)

if %WAIT_COUNT% LSS 10 (
    echo Waiting for shutdown... (%WAIT_COUNT%/10^)
    goto :WAIT_LOOP
)

echo.
echo %YELLOW%Process did not stop gracefully within 10 seconds.%RESET%
echo.
choice /C YN /M "Force kill the process"
if errorlevel 2 (
    echo %YELLOW%Shutdown cancelled. Process is still running.%RESET%
    pause
    exit /b 1
)

:FORCE_STOP
echo.
echo %RED%Force stopping all AlgoGT processes...%RESET%

REM Kill all Python processes running main.py
for /f "tokens=2" %%i in ('tasklist /FI "IMAGENAME eq python.exe" /FO LIST ^| find "PID:"') do (
    wmic process where "ProcessId=%%i" get CommandLine 2>nul | find "main.py" >nul
    if not errorlevel 1 (
        echo Killing process %%i...
        taskkill /F /PID %%i >nul 2>&1
    )
)

REM Also kill any Python processes with "AlgoGT" in window title
taskkill /FI "WINDOWTITLE eq AlgoGT*" /F >nul 2>&1

echo %GREEN%Force stop complete.%RESET%

:CLEANUP
echo.
echo %BLUE%Cleaning up...%RESET%

REM Remove PID file
if exist ".system.pid" (
    del .system.pid
    echo   - Removed PID file
)

REM Check for any orphaned processes
tasklist /FI "IMAGENAME eq python.exe" /FO CSV | find /I "main.py" >nul
if not errorlevel 1 (
    echo %YELLOW%   - Warning: Some Python processes may still be running%RESET%
)

echo.
echo %BLUE%============================================================================%RESET%
echo %GREEN%   SYSTEM STOPPED%RESET%
echo %BLUE%============================================================================%RESET%
echo.
echo The trading system has been stopped.
echo All positions should have been closed (if kill switch was triggered).
echo.
echo %YELLOW%IMPORTANT:%RESET%
echo   - Check the dashboard to verify all positions are closed
echo   - Review logs in the logs/ directory
echo   - If you were in LIVE mode, verify your broker account
echo.
pause
