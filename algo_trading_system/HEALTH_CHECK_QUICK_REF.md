# Dashboard Health Check - Quick Reference

## 🚦 Data Flow Indicators (Top Priority)

### ✅ All Green = System Healthy

| Indicator | Green Status | Red Status | What It Means |
|-----------|-------------|------------|---------------|
| **Upstox API** | SENDING DATA | NO DATA | WebSocket receiving live market ticks |
| **Grok AI** | RUNNING | STALE | AI regime analysis is current (<15 min) |
| **Data Pipeline** | ACTIVE | INACTIVE | Ticks → Candles → Features flowing |
| **Database** | RECORDING | NO SIGNALS | Trade signals being logged |

## 🎯 Quick Diagnosis

### Scenario 1: All indicators RED
**Problem**: System not started or crashed  
**Action**: Check if `main.py` is running, restart if needed

### Scenario 2: Upstox RED, others GREEN
**Problem**: Market closed OR WebSocket disconnected  
**Action**: 
- If market hours (9:15-15:30 IST): Check Upstox token, restart
- If outside market hours: Expected behavior

### Scenario 3: Grok RED, others GREEN
**Problem**: AI regime stale (>15 min old)  
**Action**: 
- Check GROK_API_KEY in .env
- Review logs for API errors
- System will use fallback AVOID regime (safe)

### Scenario 4: Pipeline RED, Upstox GREEN
**Problem**: Data not being processed  
**Action**: 
- Check DataStitcher logs
- High tick drop rate (>5%)
- Restart may be needed

### Scenario 5: Database YELLOW (NO SIGNALS)
**Problem**: No trades generated yet  
**Action**: 
- Normal if just started
- Check if market is active
- Review strategy conditions

## 📊 Component Status Colors

| Color | Status | Meaning | Action Required |
|-------|--------|---------|-----------------|
| 🟢 GREEN | HEALTHY | Operating normally | None |
| 🟡 YELLOW | DEGRADED/STALE | Reduced performance | Monitor closely |
| 🔴 RED | ERROR/HALTED | Not functioning | Immediate action |
| ⚪ GRAY | NOT_WIRED | Not initialized | Normal during startup |

## 🔥 Critical Alerts

### Kill Switch Active
- **Status**: System shows "HALTED"
- **Meaning**: Trading stopped, positions may be flattened
- **Action**: Review kill reason, restart engine to reset

### State Reconciler SUSPENDED
- **Status**: Component shows "SUSPENDED"
- **Meaning**: Mismatch between system and broker positions
- **Action**: Manual reconciliation required, check broker dashboard

### Data Gap Healer DEGRADED
- **Status**: Component shows "DEGRADED"
- **Meaning**: Missing candle data, using historical backfill
- **Action**: Monitor for recovery, may indicate broker API issues

## 📈 Normal Operating Values

| Metric | Healthy Range | Warning | Critical |
|--------|---------------|---------|----------|
| Tick Drop Rate | 0-2% | 2-5% | >5% |
| Last Data Age | 0-5 sec | 5-10 sec | >10 sec |
| AI Regime Age | 0-15 min | 15-20 min | >20 min |
| Open Positions | 0-5 | 5-10 | >10 |
| Daily PnL % | -2% to +5% | -2% to -5% | <-5% |

## 🎮 Dashboard Controls

### START TRADING
- Enables new trade execution
- Existing positions continue monitoring
- Only available when kill switch is OFF

### STOP TRADING
- Pauses new trade execution
- Existing positions continue monitoring
- Does NOT close positions

### KILL SWITCH
- **⚠️ EMERGENCY ONLY**
- Stops all trading immediately
- May flatten open positions
- Requires engine restart to recover

### WEEKLY REVIEW
- Analyzes losing trades with AI
- Generates improvement recommendations
- Safe to run anytime (read-only)

## 🕐 Market Hours Checklist

### Pre-Market (8:00-9:15 AM)
- [ ] All components initialized (may show NOT_WIRED initially)
- [ ] Upstox WebSocket connecting
- [ ] Grok AI loaded with regime
- [ ] Database accessible
- [ ] Paper mode banner visible (if testing)

### Market Open (9:15 AM)
- [ ] Upstox: SENDING DATA ✅
- [ ] Data Pipeline: ACTIVE ✅
- [ ] First candles closing
- [ ] Features computing
- [ ] Signals generating

### During Trading (9:15-15:30)
- [ ] All 4 data flow indicators GREEN
- [ ] Tick drop rate <5%
- [ ] No critical issues in Issues panel
- [ ] Daily PnL within limits
- [ ] Open positions monitored

### Market Close (15:30)
- [ ] Upstox: NO DATA (expected)
- [ ] All positions closed or monitored
- [ ] Daily stats recorded
- [ ] Review any issues logged

## 🐛 Common Issues

### "WebSocket not wired"
- System starting up, wait 10-30 seconds
- If persists: Check main.py is running

### "High tick drop rate: X%"
- Data quality issues from broker
- Check validation rules in logs
- May need to adjust thresholds

### "AI regime is stale (>15 min)"
- Grok API timeout or quota
- System using fallback AVOID regime
- Check GROK_API_KEY and API status

### "No data from Upstox in Xs"
- Market closed OR connection lost
- Check market hours
- Verify access token validity

## 📞 Emergency Contacts

### System Not Trading
1. Check health indicators (all should be green)
2. Review Issues panel for specific problems
3. Check logs/engine.log for errors
4. Restart engine if needed

### Unexpected Positions
1. Check Position Monitor for open positions
2. Review trade logs for entry signals
3. Use State Reconciler to verify broker sync
4. Manual close via broker if needed

### Performance Issues
1. Check latency metrics in DataStitcher
2. Review tick drop rate
3. Monitor system resources (CPU/RAM)
4. Consider reducing watchlist size

## 🎓 Learning Resources

- **Full Documentation**: `HEALTH_CHECK_SYSTEM.md`
- **System Architecture**: `SYSTEM_FLOW_DIAGRAM.md`
- **Setup Guide**: `DASHBOARD_QUICK_START.md`
- **Grok Integration**: `GROK_SETUP_GUIDE.md`

## 💡 Pro Tips

1. **Always check health indicators first** - They tell you if data is flowing
2. **Green data flow = system working** - Even if no trades yet
3. **Yellow/Red = investigate immediately** - Don't ignore warnings
4. **Kill switch is last resort** - Use STOP TRADING for normal pauses
5. **Monitor during first 30 min** - Most issues appear at market open
6. **Paper mode for testing** - Always test changes in paper mode first

---

**Remember**: The health check system is your first line of defense. If all 4 data flow indicators are GREEN, your system is receiving data and processing it correctly. Any RED indicator requires immediate attention.
