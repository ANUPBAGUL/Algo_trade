# Quick Reference - System Control

## 🚀 Start Trading System

```bash
start_system.bat
```

**What it does:**
- ✅ Validates configuration
- ✅ Asks for Paper/Live mode
- ✅ Starts system in background
- ✅ Opens dashboard automatically
- ✅ Creates PID file for tracking

**Dashboard:** http://127.0.0.1:5050

---

## 🛑 Stop Trading System

```bash
stop_system.bat
```

**What it does:**
- ✅ Graceful shutdown (10 sec)
- ✅ Force kill option if needed
- ✅ Cleans up PID file
- ✅ Warns about positions

---

## 📊 Check System Status

```bash
status_system.bat
```

**Shows:**
- ✅ Running/Not Running
- ✅ Process ID (PID)
- ✅ Dashboard status
- ✅ Recent log files

---

## 🔄 Restart System

```bash
restart_system.bat
```

**What it does:**
- ✅ Stops current system
- ✅ Waits for cleanup
- ✅ Starts fresh

---

## 📁 Files Created

```
.system.pid              ← Process ID (auto-managed)
logs/system_*.log        ← Timestamped logs
```

---

## ⚠️ Troubleshooting

### System won't start
```bash
# Check status first
status_system.bat

# If stale PID, force start
del .system.pid
start_system.bat
```

### System won't stop
```bash
# Force kill when prompted
stop_system.bat
# Choose "Y" for force kill
```

### Dashboard not accessible
```bash
# Wait 10 seconds, then check
status_system.bat

# If still down, restart
restart_system.bat
```

---

## 🎯 Daily Workflow

### Morning (Before Market)
```bash
1. status_system.bat     # Check if running
2. stop_system.bat       # Stop if needed
3. start_system.bat      # Fresh start
4. Open dashboard        # Verify health
```

### During Trading
```bash
status_system.bat        # Periodic checks
# Monitor dashboard continuously
```

### Evening (After Market)
```bash
stop_system.bat          # Graceful shutdown
# Review logs and P&L
```

---

## 🛡️ Safety Features

**Start Script:**
- Validates Python & .env
- Warns if already running
- Double confirm for LIVE mode
- Creates timestamped logs

**Stop Script:**
- Graceful shutdown first
- Force kill as backup
- Cleans up properly
- Reminds to check positions

**Status Script:**
- Detects stale PIDs
- Verifies actual process
- Tests dashboard
- Shows recent logs

---

## 🔑 Key Points

1. **Always start in PAPER mode for testing**
2. **Check dashboard health panel after starting**
3. **Review logs after stopping**
4. **Use status_system.bat for quick checks**
5. **Keep .env file secure (never commit)**

---

## 📞 Quick Commands

| Action | Command |
|--------|---------|
| Start | `start_system.bat` |
| Stop | `stop_system.bat` |
| Status | `status_system.bat` |
| Restart | `restart_system.bat` |
| Dashboard | http://127.0.0.1:5050 |
| Logs | `logs\system_*.log` |

---

**Need help?** Check `BATCH_FILES_GUIDE.md` for detailed documentation.
