# AlgoGT Trading System - Control Scripts

## Overview

Four batch files to manage your trading system on Windows:

1. **start_system.bat** - Start the trading engine
2. **stop_system.bat** - Stop the trading engine gracefully
3. **status_system.bat** - Check if system is running
4. **restart_system.bat** - Quick restart

## Quick Start

### First Time Setup

1. Make sure `.env` file is configured:
   ```
   UPSTOX_ACCESS_TOKEN=your_token_here
   ANTHROPIC_API_KEY=your_key_here
   AI_PROVIDER=anthropic
   ```

2. Double-click **start_system.bat**

3. Choose trading mode:
   - **Option 1**: Paper Trading (Recommended for testing)
   - **Option 2**: Live Trading (Real money)

4. Dashboard opens automatically at http://127.0.0.1:5050

### Daily Usage

```
start_system.bat   → Start trading
status_system.bat  → Check if running
stop_system.bat    → Stop trading
restart_system.bat → Quick restart
```

## Detailed Guide

### 1. start_system.bat

**What it does:**
- Validates Python installation
- Checks .env configuration
- Verifies API keys are set
- Asks for trading mode (Paper/Live)
- Starts the system in background
- Opens dashboard in browser
- Creates PID file for tracking

**Safety Features:**
- Warns if system is already running
- Double confirmation for LIVE trading mode
- Validates all requirements before starting
- Creates timestamped log files

**Output:**
```
============================================================================
   AlgoGT Trading System - STARTING
============================================================================

Checking configuration...
Configuration OK

Select Trading Mode:
  1. Paper Trading (Recommended for testing)
  2. Live Trading (Real money - BE CAREFUL!)

Enter your choice (1 or 2): 1

Starting in PAPER TRADING mode (safe)

Starting system...
  Mode: PAPER TRADING
  Log file: logs\system_20250129_143022.log
  Dashboard: http://127.0.0.1:5050

System started successfully!
  PID: 12345
  PID saved to: .system.pid

============================================================================
   SYSTEM IS NOW RUNNING
============================================================================

  Dashboard URL: http://127.0.0.1:5050
  Log file:      logs\system_20250129_143022.log
  Mode:          PAPER TRADING

To stop the system, run: stop_system.bat

Opening dashboard in 3 seconds...
```

### 2. stop_system.bat

**What it does:**
- Reads PID from .system.pid file
- Attempts graceful shutdown (10 seconds)
- Offers force kill if needed
- Cleans up PID file
- Warns about orphaned processes

**Shutdown Process:**
1. Sends CTRL+C to main process
2. Waits up to 10 seconds for graceful exit
3. If timeout, asks for force kill confirmation
4. Kills all AlgoGT Python processes
5. Removes PID file

**Output:**
```
============================================================================
   AlgoGT Trading System - STOPPING
============================================================================

Found system PID: 12345

Attempting graceful shutdown...
Sending CTRL+C signal to process 12345...

Waiting for shutdown... (1/10)
Waiting for shutdown... (2/10)
Process stopped gracefully.

Cleaning up...
  - Removed PID file

============================================================================
   SYSTEM STOPPED
============================================================================

The trading system has been stopped.
All positions should have been closed (if kill switch was triggered).

IMPORTANT:
  - Check the dashboard to verify all positions are closed
  - Review logs in the logs/ directory
  - If you were in LIVE mode, verify your broker account
```

### 3. status_system.bat

**What it does:**
- Checks if PID file exists
- Verifies process is actually running
- Tests dashboard accessibility
- Shows recent log files
- Detects orphaned processes

**Output (Running):**
```
============================================================================
   AlgoGT Trading System - STATUS CHECK
============================================================================

PID File Found: 12345
Status: RUNNING

Command: python main.py --paper

Checking dashboard...
Dashboard: ONLINE
  URL: http://127.0.0.1:5050

============================================================================

Recent Log Files:
  - logs\system_20250129_143022.log

Quick Actions:
  - Start system:  start_system.bat
  - Stop system:   stop_system.bat
  - View dashboard: http://127.0.0.1:5050
```

**Output (Not Running):**
```
============================================================================
   AlgoGT Trading System - STATUS CHECK
============================================================================

PID File: NOT FOUND

Status: NOT RUNNING

No AlgoGT processes found.
Run start_system.bat to start the system.

============================================================================

Recent Log Files:
  - logs\system_20250129_143022.log

Quick Actions:
  - Start system:  start_system.bat
  - Stop system:   stop_system.bat
  - View dashboard: http://127.0.0.1:5050
```

### 4. restart_system.bat

**What it does:**
- Stops current system (if running)
- Waits for cleanup (3 seconds)
- Starts fresh system
- Preserves your trading mode choice

**Use Cases:**
- After updating code
- After changing .env configuration
- When system becomes unresponsive
- Daily restart for fresh start

## File Structure

```
algo_trading_system/
├── start_system.bat      ← Start trading
├── stop_system.bat       ← Stop trading
├── status_system.bat     ← Check status
├── restart_system.bat    ← Quick restart
├── .system.pid           ← Process ID (auto-created)
├── .env                  ← Your configuration
├── main.py               ← Main engine
└── logs/
    └── system_*.log      ← Timestamped logs
```

## PID File (.system.pid)

**Purpose:** Tracks the running process ID for clean shutdown.

**Location:** `algo_trading_system/.system.pid`

**Content:** Single line with process ID
```
12345
```

**Auto-managed:**
- Created by start_system.bat
- Read by stop_system.bat and status_system.bat
- Deleted by stop_system.bat
- Ignored by Git (.gitignore)

## Troubleshooting

### Problem: "System appears to be already running"

**Cause:** Stale PID file from previous crash

**Solution:**
```bash
# Option 1: Force start
start_system.bat
# Choose "Y" when asked to force start

# Option 2: Clean up manually
del .system.pid
start_system.bat
```

### Problem: "Process did not stop gracefully"

**Cause:** System is stuck or unresponsive

**Solution:**
```bash
stop_system.bat
# Choose "Y" when asked to force kill
```

### Problem: Dashboard not accessible

**Cause:** System still starting up or port conflict

**Solution:**
```bash
# Wait 10 seconds and check again
status_system.bat

# If still not working, restart
restart_system.bat
```

### Problem: Multiple Python processes running

**Cause:** Previous instances not cleaned up

**Solution:**
```bash
# Force stop all
stop_system.bat
# Choose "Y" for force kill

# Or manually in Task Manager:
# 1. Open Task Manager (Ctrl+Shift+Esc)
# 2. Find "python.exe" processes
# 3. End processes with "main.py" in command line
```

### Problem: Can't find Python

**Cause:** Python not in PATH

**Solution:**
1. Reinstall Python with "Add to PATH" checked
2. Or add Python to PATH manually:
   - System Properties → Environment Variables
   - Add Python installation folder to PATH
   - Example: `C:\Users\YourName\AppData\Local\Programs\Python\Python312`

## Best Practices

### Daily Routine

**Morning (Before Market Open):**
```bash
1. status_system.bat          # Check if running from yesterday
2. stop_system.bat            # Stop if running
3. start_system.bat           # Fresh start
4. Open http://127.0.0.1:5050 # Verify dashboard
```

**During Trading:**
```bash
status_system.bat             # Periodic checks
# Monitor dashboard for health status
```

**Evening (After Market Close):**
```bash
stop_system.bat               # Graceful shutdown
# Review logs in logs/ directory
# Check dashboard for final P&L
```

### Testing New Code

```bash
1. stop_system.bat            # Stop current system
2. # Make your code changes
3. start_system.bat           # Start with --paper mode
4. # Test thoroughly
5. stop_system.bat            # Stop when done
```

### Emergency Stop

**If system is misbehaving:**
```bash
stop_system.bat               # Try graceful first
# If that fails, force kill when prompted
```

**If stop_system.bat doesn't work:**
1. Open Task Manager (Ctrl+Shift+Esc)
2. Find "python.exe" processes
3. Right-click → End Task
4. Delete .system.pid file manually

## Log Files

**Location:** `logs/system_YYYYMMDD_HHMMSS.log`

**Format:**
```
2025-01-29 14:30:22 [INFO] main — AlgoGT Trading Engine starting
2025-01-29 14:30:22 [INFO] main — Mode: PAPER
2025-01-29 14:30:23 [INFO] main — Database ready: database/trading.db
2025-01-29 14:30:24 [INFO] main — AI engine: GameTheoryEngineV2
...
```

**Retention:** Keep last 7 days, delete older logs manually

## Safety Features

### Start Script
- ✅ Validates Python installation
- ✅ Checks .env file exists
- ✅ Verifies API keys are set
- ✅ Warns if already running
- ✅ Double confirmation for LIVE mode
- ✅ Creates timestamped logs

### Stop Script
- ✅ Graceful shutdown (10 sec timeout)
- ✅ Force kill option if needed
- ✅ Cleans up PID file
- ✅ Warns about orphaned processes
- ✅ Reminds to check positions

### Status Script
- ✅ Detects stale PID files
- ✅ Verifies process is running
- ✅ Tests dashboard connectivity
- ✅ Shows recent logs

## Advanced Usage

### Run without dashboard

Edit start_system.bat and add `--no-dash` flag:
```batch
start "AlgoGT Trading System" python main.py %MODE_FLAG% --no-dash
```

### Custom log location

Edit main.py logging configuration:
```python
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[
        logging.FileHandler("custom_logs/my_log.log"),
        logging.StreamHandler()
    ]
)
```

### Run as Windows Service

For production, consider using NSSM (Non-Sucking Service Manager):
```bash
nssm install AlgoGT "C:\Python312\python.exe" "E:\Algo_trading\algo_trading_system\main.py --paper"
nssm start AlgoGT
```

## Support

If you encounter issues:

1. Check status: `status_system.bat`
2. Review logs in `logs/` directory
3. Check dashboard health panel
4. Verify .env configuration
5. Test APIs: `python test_dashboard_health.py`

---

**Remember:** Always start in PAPER mode when testing! 🛡️
