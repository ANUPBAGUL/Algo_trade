# Dashboard Quick Start Guide

## ✅ What Was Added

### 1. Health Check System
- **9 Components Monitored**: Risk Manager, Order Executor, Position Monitor, AI Engine, WebSocket, DataStitcher, StateReconciler, DataGapHealer, Database
- **Real-time Status**: Green (healthy), Yellow (degraded), Red (critical/error)
- **Issues Detection**: Automatic problem identification with detailed descriptions
- **Auto-refresh**: Updates every 2 seconds

### 2. Trading Controls
- **START TRADING** button - Resume trading after manual stop
- **STOP TRADING** button - Pause new trades (keeps existing positions)
- **Trading Status Card** - Shows ENABLED/PAUSED/HALTED state
- **Smart Button Visibility** - Shows only relevant button based on state

### 3. Enhanced System Status
- **Trading Enabled/Disabled** state tracking
- **Healing Active** indicator (data gap recovery)
- **Reconciling Active** indicator (broker sync)
- **Kill Switch Active** indicator

## 🚀 How to Use

### Access Dashboard
1. Start the trading engine: `python main.py`
2. Open browser: http://127.0.0.1:5050
3. Dashboard auto-refreshes every 2 seconds

### Monitor System Health
- Check **SYSTEM HEALTH CHECK** panel
- Green badges = All good
- Yellow badges = Warning (check issues list)
- Red badges = Critical (immediate attention needed)

### Control Trading
- **To Pause Trading**: Click "STOP TRADING" button
  - No new trades will be taken
  - Existing positions continue to be monitored
  - SL/Target tracking remains active

- **To Resume Trading**: Click "START TRADING" button
  - System resumes taking new trades
  - All safety mechanisms remain active

- **Emergency Stop**: Click "KILL SWITCH" button
  - Closes ALL positions immediately
  - Halts all trading
  - Requires engine restart to reset

### Review Trades
- Scroll to **Live Signal Feed** table
- Click any row to see full AI reasoning
- Check **Open Positions** for active trades
- Monitor unrealized P&L in real-time

## 📊 Dashboard Layout

```
┌─────────────────────────────────────────────────────────────┐
│ HEADER: Status Dot | START/STOP | WEEKLY REVIEW | KILL     │
├─────────────────────────────────────────────────────────────┤
│ METRIC CARDS (8):                                           │
│ - System Status    - Trading Status   - Daily P&L          │
│ - Account Balance  - Trades Taken     - Total Signals      │
│ - Pass Rate        - Market Regime                          │
├─────────────────────────────────────────────────────────────┤
│ HEALTH CHECK PANEL:                                         │
│ - Overall Status Badge                                      │
│ - Component Grid (9 components)                             │
│ - Issues List (when problems detected)                      │
├─────────────────────────────────────────────────────────────┤
│ OPEN POSITIONS TABLE:                                       │
│ - Symbol | Side | Qty | Entry | Current | P&L | SL | Target│
├─────────────────────────────────────────────────────────────┤
│ LIVE SIGNAL FEED TABLE:                                     │
│ - Time | Symbol | Price | VWAP | RSI | ATR | AI | Action   │
└─────────────────────────────────────────────────────────────┘
```

## 🔧 Integration with Main Engine

### Update main.py
```python
from dashboard.app import app, init_dashboard

# After all components are constructed
init_dashboard(
    risk_manager=risk_manager,
    executor=_executor,
    monitor=_monitor,
    ai_engine=effective_ai,
    ws_client=ws_client,          # NEW
    data_stitcher=data_stitcher,  # NEW
    reconciler=_reconciler,        # NEW
    healer=_healer,                # NEW
)

# Start dashboard thread
dash_thread = threading.Thread(
    target=lambda: app.run(host="127.0.0.1", port=5050, debug=False),
    daemon=True,
)
dash_thread.start()
```

### Update OrderExecutor (Optional)
```python
from dashboard.app import is_trading_enabled

async def evaluate_and_execute(...):
    # Check if trading is manually disabled
    if not is_trading_enabled():
        logger.info("Trading disabled via dashboard")
        return TradeSignal(action="PASS", reason="Trading manually disabled")
    
    # ... rest of execution logic
```

## 🐛 Troubleshooting

### Health Check Shows "not_wired"
**Problem**: Component not connected to dashboard  
**Solution**: Update `init_dashboard()` call in main.py to pass all components

### Trading Controls Don't Work
**Problem**: OrderExecutor not checking trading status  
**Solution**: Add `is_trading_enabled()` check in `evaluate_and_execute()`

### Dashboard Not Loading
**Problem**: Flask not started or port conflict  
**Solution**: 
- Check if port 5050 is available
- Check Flask logs for errors
- Restart the engine

### WebSocket Error
**Problem**: `extra_headers` parameter error  
**Solution**: Already fixed - use `additional_headers` instead

## 📝 API Endpoints

### Health Check
```
GET /api/health_check
Returns: Component status, overall health, issues list
```

### Trading Controls
```
POST /api/trading/start   - Enable trading
POST /api/trading/stop    - Disable trading
GET  /api/trading/status  - Get current state
```

### System Status
```
GET /api/system_status      - Overall system metrics
GET /api/open_positions     - Live positions
GET /api/latest_trades      - Recent signals
GET /api/regime             - Current AI regime
```

## ✅ Testing Checklist

- [ ] Dashboard loads at http://127.0.0.1:5050
- [ ] Health check panel shows all 9 components
- [ ] START/STOP buttons appear correctly
- [ ] Trading status card updates when buttons clicked
- [ ] Health check auto-refreshes every 2 seconds
- [ ] No errors in browser console
- [ ] No errors in Flask logs

## 🎯 Next Steps

1. **Test with Live Engine**: Run `python main.py` and verify all features
2. **Monitor Health**: Watch health check panel during trading session
3. **Test Controls**: Try START/STOP buttons to verify behavior
4. **Review Trades**: Click on signal feed rows to see AI reasoning
5. **24-Hour Test**: Run paper trading for full session

## 📚 Documentation

- Full details: `DASHBOARD_ENHANCEMENTS.md`
- System review: `SYSTEM_REVIEW_2026-04-01.md`
- Project context: `PROJECT_CONTEXT.md`

---

**Status**: ✅ Ready for Testing  
**Version**: 2.0  
**Date**: April 1, 2026
