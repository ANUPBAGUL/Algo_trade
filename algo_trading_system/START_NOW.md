# 🚀 START YOUR DASHBOARD NOW!

## ✅ What's Working:
- **Upstox API**: Fully functional
- **WebSocket**: Ready to connect
- **Dashboard**: Health check system ready
- **Database**: Ready to record
- **All Components**: Initialized

## ⚠️ What's Pending:
- **Claude API**: Payment processing (wait 10-30 min)
- **Gemini API**: Key needs activation

## 🎯 Start Command:

```bash
cd algo_trading_system
python main.py --paper
```

Then open: **http://127.0.0.1:5050**

## 📊 What You'll See:

### API Status Panel (Top of Dashboard):

```
┌─────────────────────────────┐
│ 🟢 UPSTOX API              │
│ ✓ API ONLINE               │
│ Status: 200                │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🔴 GEMINI/CLAUDE AI        │
│ ✗ API UNAVAILABLE          │
│ Using safe fallback        │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🟢 DATA PIPELINE           │
│ Status will update live    │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🟢 DATABASE                │
│ Ready to record            │
└─────────────────────────────┘
```

## 🛡️ Safe Fallback Mode:

The system will use **AVOID regime** until AI is working:
- ✅ All components functional
- ✅ Data flowing and recorded
- ✅ Health check monitoring active
- ⚠️ Conservative trading (AVOID regime)

## 🔄 Once Claude/Gemini Works:

1. Run diagnostic:
   ```bash
   python diagnose_claude.py
   # or
   python test_gemini.py
   ```

2. If SUCCESS, just restart:
   ```bash
   # Press Ctrl+C to stop
   python main.py --paper
   ```

3. Dashboard will show AI as GREEN!

## 💰 Cost Reminder:

Once working:
- **Gemini**: FREE
- **Claude Haiku**: $0.16/month
- **Claude Sonnet**: $1.90/month

All negligible for trading!

## 🎯 Action Items:

### NOW:
```bash
python main.py --paper
```

### In 30 minutes:
Check if Claude is ready:
```bash
python diagnose_claude.py
```

### If Claude works:
Update .env:
```
AI_PROVIDER=anthropic
```
Restart system.

---

**The health check dashboard is READY!**
**Start it now to see Upstox working in real-time!**
