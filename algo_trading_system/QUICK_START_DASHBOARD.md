# Quick Start - View Health Check Dashboard

## Current Status

✅ **Upstox API** - Working perfectly  
⚠️ **Grok AI** - API key issue (can use Gemini instead)  
✅ **Dashboard** - Ready to view  

## Start the Dashboard Now

### Option 1: With Gemini AI (Recommended)

1. Update `.env`:
   ```
   AI_PROVIDER=gemini
   ```

2. Start the system:
   ```bash
   cd algo_trading_system
   python main.py --paper
   ```

3. Open browser:
   ```
   http://127.0.0.1:5050
   ```

### Option 2: Without AI (Safe Mode)

Just start the system - it will use fallback AVOID regime:

```bash
cd algo_trading_system
python main.py --paper
```

## What You'll See

### Top of Dashboard - API Status Boxes

```
┌─────────────────────────────┐
│ 🟢 UPSTOX API              │
│ ✓ API ONLINE & SENDING DATA│
│ Last data: 0.5s ago        │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🔴 GROK AI                 │
│ ✗ API UNAVAILABLE          │
│ Invalid API key            │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🟢 DATA PIPELINE           │
│ ✓ ACTIVE                   │
│ Ticks: 0 | Candles: 0      │
└─────────────────────────────┘

┌─────────────────────────────┐
│ 🟡 DATABASE                │
│ ⚠ CONNECTED, NO SIGNALS    │
│ Waiting for first signal   │
└─────────────────────────────┘
```

### During Market Hours (9:15-15:30 IST)

When market is open, you'll see:
- Upstox: "SENDING DATA" with tick counts
- Data Pipeline: "ACTIVE" with increasing tick/candle counts
- Database: "RECORDING" with signal counts

### Outside Market Hours

- Upstox: "NO DATA" (expected - market closed)
- Everything else should be initialized

## Health Check Features

### Real-Time Updates
- Updates every 2 seconds
- Shows actual API connectivity
- Displays error messages
- Color-coded status

### What Each Box Shows

**UPSTOX API**:
- ✅ Green = API online, WebSocket connected, data flowing
- 🟡 Yellow = API online but WebSocket not connected
- 🔴 Red = API unavailable or error

**GROK AI**:
- ✅ Green = API online, regime fresh (<15 min)
- 🟡 Yellow = API online but regime stale
- 🔴 Red = API unavailable or error

**DATA PIPELINE**:
- ✅ Green = Ticks flowing, candles closing
- 🔴 Red = No data being processed

**DATABASE**:
- ✅ Green = Recording signals
- 🟡 Yellow = Connected but no signals yet
- 🔴 Red = Connection error

## Troubleshooting

### Grok API Not Working?

**Solution 1: Use Gemini**
```bash
# In .env file:
AI_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_key
```

**Solution 2: Get New Grok Key**
1. Visit: https://console.x.ai
2. Create new API key
3. Update `.env`

**Solution 3: Continue Without AI**
System will use safe fallback (AVOID regime)

### Dashboard Not Loading?

```bash
# Check if Flask is running
# You should see: "Running on http://127.0.0.1:5050"

# If not, check logs:
tail -f logs/dashboard.log
```

### No Data Showing?

- Check if market is open (9:15-15:30 IST)
- Verify Upstox token is valid
- Check WebSocket connection in health panel

## Next Steps

1. **Start the dashboard**:
   ```bash
   python main.py --paper
   ```

2. **Open in browser**:
   ```
   http://127.0.0.1:5050
   ```

3. **Check the 4 API boxes** at the top

4. **Monitor during market hours** to see live data flow

## Success Criteria

✅ Upstox box shows green (during market hours)  
✅ Data Pipeline shows tick/candle counts increasing  
✅ Database shows signals being recorded  
⚠️ Grok can be red (use Gemini instead)  

---

**The health check is working!** You can now see exactly which APIs are sending data in real-time.
