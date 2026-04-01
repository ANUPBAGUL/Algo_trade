# Dashboard Integration Fix - April 1, 2026

## Issues Fixed

### 1. WebSocket Connection Error ✅
**Problem**: `TypeError: BaseEventLoop.create_connection() got an unexpected keyword argument 'extra_headers'`

**Fix**: Changed `extra_headers` to `additional_headers` in `core/websocket_client.py`

```python
# Before
async with websockets.connect(UPSTOX_WS_URL, extra_headers=headers) as ws:

# After
async with websockets.connect(UPSTOX_WS_URL, additional_headers=headers) as ws:
```

### 2. Dashboard Components Not Wired ✅
**Problem**: All components showing "NOT_WIRED" in health check

**Fix**: Updated `main.py` to pass all components to dashboard after they're created

**Changes Made**:

1. **Updated `start_dashboard()` function signature**:
```python
def start_dashboard(
    risk_manager,
    executor=None,
    monitor=None,
    ai_engine=None,
    ws_client=None,          # NEW
    data_stitcher=None,      # NEW
    reconciler=None,         # NEW
    healer=None,             # NEW
):
```

2. **Moved dashboard initialization to Step 7a** (after all components created):
```python
# Step 7a: Start Dashboard with all components
if run_dashboard:
    dash_thread = threading.Thread(
        target=start_dashboard,
        args=(risk_manager,),
        kwargs={
            "executor": _executor,
            "monitor": _monitor,
            "ai_engine": effective_ai,
            "ws_client": ws_client,           # NEW
            "data_stitcher": data_stitcher,   # NEW
            "reconciler": _reconciler,        # NEW
            "healer": _healer,                # NEW
        },
        daemon=True,
        name="dashboard",
    )
    dash_thread.start()
    logger.info("Dashboard wired with all components")
```

3. **Updated `init_dashboard()` call**:
```python
init_dashboard(
    risk_manager,
    executor=executor,
    monitor=monitor,
    ai_engine=ai_engine,
    ws_client=ws_client,
    data_stitcher=data_stitcher,
    reconciler=reconciler,
    healer=healer,
)
```

### 3. Database Path Error ✅
**Problem**: `Database error: unable to open database file`

**Cause**: Dashboard trying to access database before it's created

**Fix**: Dashboard now accesses database through the wired DBManager component, and database is created in Step 1 before dashboard starts

---

## Files Modified

1. ✅ `core/websocket_client.py` - Fixed WebSocket connection parameter
2. ✅ `main.py` - Updated dashboard initialization to wire all components
3. ✅ `dashboard/app.py` - Already updated to accept all components
4. ✅ `dashboard/templates/index.html` - Already updated with health check UI

---

## Expected Health Check Status After Fix

All components should now show **HEALTHY** (green):

```
✅ Risk Manager       - HEALTHY
✅ Order Executor     - HEALTHY
✅ Position Monitor   - HEALTHY
✅ AI Engine          - HEALTHY (or STALE if >15min)
✅ WebSocket          - HEALTHY
✅ DataStitcher       - HEALTHY
✅ StateReconciler    - HEALTHY
✅ DataGapHealer      - HEALTHY
✅ Database           - HEALTHY
```

---

## How to Test

1. **Stop the current engine** (if running)
2. **Restart the engine**:
   ```bash
   python main.py
   ```
3. **Open dashboard**: http://127.0.0.1:5050
4. **Check health panel**: All components should be green
5. **Test trading controls**: Click START/STOP buttons
6. **Verify functionality**: Check that all metrics update

---

## Startup Sequence (Updated)

```
1. Database initialization
2. RiskManager, VirtualPortfolio, FeatureEngine creation
3. AI Engine initialization (Grok)
4. OrderExecutor + PositionMonitor creation
5. StateReconciler creation
6. DataGapHealer creation
7. WebSocket client creation
8. DataStitcher creation
9. Dashboard initialization ← ALL COMPONENTS WIRED HERE
10. Launch all async tasks
```

---

## Troubleshooting

### If components still show NOT_WIRED:
- Check Flask logs for errors
- Verify `init_dashboard()` is being called
- Verify all components are passed as kwargs

### If database error persists:
- Check DB_PATH in .env
- Verify directory exists: `algo_trading_system/database/`
- Check file permissions

### If WebSocket still fails:
- Verify Upstox token is valid
- Check network connectivity
- Review WebSocket logs

---

**Status**: ✅ FIXED  
**Date**: April 1, 2026  
**Next Step**: Restart engine and verify all components show HEALTHY
