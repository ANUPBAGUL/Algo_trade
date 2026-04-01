@echo off
REM ============================================================================
REM AlgoGT Trading System - RESTART
REM ============================================================================
REM This script stops and restarts the trading system.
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
echo %BLUE%   AlgoGT Trading System - RESTART%RESET%
echo %BLUE%============================================================================%RESET%
echo.

REM Check if system is running
if not exist ".system.pid" (
    echo %YELLOW%System is not running. Starting fresh...%RESET%
    echo.
    timeout /t 2 >nul
    call start_system.bat
    exit /b 0
)

echo %BLUE%Step 1: Stopping current system...%RESET%
echo.

REM Stop the system (suppress pause)
call stop_system.bat

REM Wait a moment for cleanup
echo.
echo %BLUE%Waiting for cleanup...%RESET%
timeout /t 3 >nul

echo.
echo %BLUE%Step 2: Starting system...%RESET%
echo.

REM Start the system
call start_system.bat

echo.
echo %GREEN%Restart complete!%RESET%
echo.
