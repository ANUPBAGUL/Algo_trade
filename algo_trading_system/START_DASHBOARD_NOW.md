# START DASHBOARD - Quick Guide

## Current Status:
- ✅ Upstox API: Working
- ⏳ Claude API: Payment processing (wait 5-10 min)
- ✅ Dashboard: Ready to start

## Start Now (Without AI):

```bash
cd algo_trading_system
python main.py --paper
```

Then open: http://127.0.0.1:5050

## What You'll See:

The dashboard will show:
- ✅ **Upstox API**: GREEN (working)
- ❌ **Claude AI**: RED (not available yet)
- ✅ **Data Pipeline**: Status
- ✅ **Database**: Status

The system will use **safe fallback mode** (AVOID regime) until Claude activates.

## After 10 Minutes:

Run this to check if Claude is ready:
```bash
python diagnose_claude.py
```

Once it shows SUCCESS, restart the system and Claude will work!

## Cost Reminder:
- Claude 3 Haiku: $0.16/month
- Claude 3.5 Sonnet: $1.90/month

Both are negligible for trading!
