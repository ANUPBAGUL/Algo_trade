# Integration & Concurrency Audit Report
## Deep-Dive Analysis of Asyncio Event Loop, Data Contracts, and Error Propagation

**Audit Date**: 2025-01-15  
**Auditor**: Senior QA Automation Engineer & Staff Python Architect  
**System**: AI-Driven Intraday Trading Bot (Python 3.11+, asyncio, Polars, Upstox V3)

---

## Executive Summary

**Overall Assessment**: **[PASS with 3 CRITICAL RISKS]**

The system demonstrates solid async architecture with proper task concurrency. However, **3 critical integration bugs** were identified that could cause race conditions, database deadlocks, and event loop blocking under production load.

**Critical Risks Found**:
1. **[CRITICAL]** VirtualPortfolio threading.Lock in asyncio context (race condition risk)
2. **[CRITICAL]** Flask dashboard synchronous SQLite access (database lock risk)
3. **[RISK]** Missing in-flight order cleanup on WebSocket confirmation

---

## Vector 1: asyncio Event Loop & Concurrency Safety

### 1.1 Task Concurrency Architecture

**Status**: **[PASS]**

**Analysis**:
```python
# main.py lines 340-350
tasks = [
    asyncio.create_task(ws_client.start(),          name="websocket"),
    asyncio.create_task(_monitor.run(),              name="position_monitor"),
    asyncio.create_task(_reconciler.run(),           name="state_reconciler"),
    asyncio.create_task(_healer.run(),               name="data_gap_healer"),
    asyncio.create_task(tick_pipeline(...),          name="tick_pipeline"),
]
await asyncio.gather(*tasks)
```

✅ **Correct**: All tasks run concurrently via `asyncio.gather()`.  
✅ **Correct**: Each task is properly named for debugging.  
✅ **Correct**: No blocking dependencies between tasks.

---

### 1.2 Thread/Task Safety: in_flight_orders Dictionary

**Status**: **[RISK]** - Missing cleanup mechanism

**Analysis**:
```python
# core/state_reconciler.py lines 67-69
self._in_flight: Dict[str, int] = {}  # No lock needed (single event loop)
```

✅ **Correct**: Dict access is safe within single asyncio event loop (no lock needed).  
✅ **Correct**: `register_in_flight()` called immediately after order placement.

❌ **RISK**: **No cleanup mechanism when WebSocket confirms fill**.

**Problem**:
```python
# execution/order_executor.py lines 234-241
# Step 10: Register with StateReconciler
if self._reconciler is not None:
    self._reconciler.register_in_flight(
        instrument_key=technicals.get("instrument_key", ""),
        side=signal.action,
        quantity=signal.quantity,
    )
# ❌ MISSING: No call to clear_in_flight() after WebSocket confirms fill
```

**Impact**: In-flight orders accumulate indefinitely, causing false positives in 3-way match reconciliation.

**Fix Required**:
```python
# Add to core/websocket_client.py or position_monitor.py
# When WebSocket confirms order fill:

async def on_order_update(self, order_update: dict):
    """Called when WebSocket receives order confirmation."""
    instrument_key = order_update.get("instrument_token")
    status = order_update.get("status")
    
    if status in ("COMPLETE", "FILLED"):
        # Clear in-flight tracking
        if self._reconciler:
            self._reconciler.clear_in_flight(instrument_key)
        
        logger.info("[WS] Order filled: %s — cleared from in-flight", instrument_key)
```

---

### 1.3 Hidden Synchronous Code Hunt

**Status**: **[PASS with 1 CRITICAL ISSUE]**

#### ✅ PASS: AI Engine (google-genai)
```python
# ai_engine/game_theorist_v2.py lines 195-206
response = await asyncio.wait_for(
    asyncio.to_thread(  # ✅ Correct: Wraps sync SDK call
        self._client.models.generate_content,
        model=GEMINI_MODEL,
        contents=prompt,
        config=...,
    ),
    timeout=API_TIMEOUT_S,  # ✅ Correct: 15s timeout
)
```

#### ✅ PASS: Upstox REST API Calls
```python
# core/state_reconciler.py lines 186-195
async with aiohttp.ClientSession() as session:  # ✅ Correct: async HTTP
    async with session.get(
        url, headers=headers, 
        timeout=aiohttp.ClientTimeout(total=API_TIMEOUT_S)  # ✅ Correct: 10s timeout
    ) as resp:
```

#### ✅ PASS: Upstox Order Placement
```python
# execution/order_executor.py lines 327-328
resp = await asyncio.to_thread(self._order_api.place_order, body, "2.0")
# ✅ Correct: Wraps sync SDK call in thread
```

#### ❌ **[CRITICAL]**: VirtualPortfolio Uses threading.Lock in Async Context

**Problem**:
```python
# execution/virtual_portfolio.py lines 127-129
class VirtualPortfolio:
    def __init__(self, starting_balance: float = PAPER_STARTING_BALANCE):
        self._lock = threading.Lock()  # ❌ WRONG: threading.Lock in asyncio
```

**Why This is Critical**:
- `threading.Lock()` is **synchronous** and **blocks the entire event loop** when acquired.
- Called from async context in `OrderExecutor.evaluate_and_execute()`:
  ```python
  # execution/order_executor.py line 203
  paper_result = await self._place_paper_order(...)
      └─► vp.open_position(...)  # ❌ Acquires threading.Lock
              └─► with self._lock:  # ❌ BLOCKS EVENT LOOP
  ```

**Impact**: 
- WebSocket stream freezes during paper trade execution.
- All 5 concurrent tasks blocked until lock released.
- Latency spikes > 500ms trigger kill switch.

**Fix Required**:
```python
# execution/virtual_portfolio.py
import asyncio

class VirtualPortfolio:
    def __init__(self, starting_balance: float = PAPER_STARTING_BALANCE):
        self._lock = asyncio.Lock()  # ✅ FIX: Use asyncio.Lock
    
    async def open_position(  # ✅ FIX: Make async
        self,
        instrument_key: str,
        side: str,
        quantity: int,
        market_price: float,
    ) -> Optional[VirtualPosition]:
        required_margin = market_price * quantity

        async with self._lock:  # ✅ FIX: async with
            if instrument_key in self._positions:
                logger.warning("Position already open for %s", instrument_key)
                return None
            # ... rest of method
    
    async def close_position(self, instrument_key: str, market_price: float):
        async with self._lock:  # ✅ FIX: async with
            # ... method body
    
    async def update_tick(self, instrument_key: str, ltp: float):
        async with self._lock:  # ✅ FIX: async with
            # ... method body
```

**Cascade Changes Required**:
```python
# execution/order_executor.py line 203
paper_result = await self._place_paper_order(...)  # Already awaited ✅

# execution/order_executor.py line 283
async def _place_paper_order(...):
    pos = await self._vp.open_position(...)  # ✅ FIX: Add await
```

---

## Vector 2: Data Contract Tracing (The Tick Pipeline)

### 2.1 Polars → Circuit Breaker → AI → Executor Flow

**Status**: **[PASS]**

**Trace**:
```
WebSocket Tick
  ↓
CandleAggregator.ingest() → candle dict
  ↓
FeatureEngine.ingest(candle) → technicals dict
  ↓
DataStitcher.ingest_tick() → StitchedData
  ↓
OrderExecutor.evaluate_and_execute(technicals, ai_context)
  ↓
CircuitBreaker.evaluate_trade(signal, technicals, time)
  ↓
OrderExecutor._place_protected_order()
```

### 2.2 Key-Mismatch Hunt

**Status**: **[PASS]** - All keys match

**FeatureEngine Output** (`features/feature_engine.py` lines 329-342):
```python
features = {
    "instrument_key": key,
    "open_time":      ts,
    "open":           o,
    "high":           h,
    "low":            l,
    "close":          c,      # ✅ Used by circuit breaker
    "volume":         vol,    # ✅ Used by circuit breaker
    "obi":            obi,
    "vwap":           vwap,   # ✅ Used by circuit breaker
    "rsi_14":         rsi,
    "atr_14":         atr,    # ✅ Used by circuit breaker
    "poc_price":      poc,
    "buy_pressure":   buy_pressure,
}
```

**CircuitBreaker Consumption** (`execution/circuit_breaker.py`):
```python
# Line 186: Time of Day Rule
# ✅ No technicals keys used

# Line 213: Low Liquidity Rule
current_volume = technicals.get("volume", 0)  # ✅ Matches

# Line 244: Trend Contradiction Rule
close = technicals.get("close", 0.0)   # ✅ Matches
vwap = technicals.get("vwap", 0.0)     # ✅ Matches
ema_20 = technicals.get("ema_20", 0.0) # ⚠️ NOT IN FEATURE ENGINE (gracefully skipped)

# Line 283: Extreme Volatility Rule
high = technicals.get("high", 0.0)     # ✅ Matches
low = technicals.get("low", 0.0)       # ✅ Matches
atr_14 = technicals.get("atr_14", 0.0) # ✅ Matches
```

✅ **Correct**: All keys use `.get(key, default)` — no KeyError risk.  
⚠️ **Note**: `ema_20` not in FeatureEngine, but circuit breaker gracefully skips check (lines 247-248).

### 2.3 AI API Timeout Graceful Degradation

**Status**: **[PASS]**

**Analysis**:
```python
# ai_engine/game_theorist_v2.py lines 195-220
try:
    response = await asyncio.wait_for(
        asyncio.to_thread(...),
        timeout=API_TIMEOUT_S,  # 15 seconds
    )
    regime = response.parsed
    return regime

except asyncio.TimeoutError:
    logger.error("Gemini regime call timed out after %.1fs", API_TIMEOUT_S)
except Exception as exc:
    logger.error("Gemini regime call failed: %s", exc)

return MarketRegime(**REGIME_FALLBACK.model_dump())  # ✅ Returns AVOID regime
```

✅ **Correct**: Timeout caught and returns `REGIME_FALLBACK` (AVOID regime).  
✅ **Correct**: AVOID regime forces `trap_prob=100` → all trades vetoed (safe fallback).  
✅ **Correct**: Event loop never crashes on AI failure.

---

## Vector 3: Database I/O Bottlenecks (aiosqlite)

### 3.1 SQLite Concurrent Access Configuration

**Status**: **[PASS]** - WAL mode enabled

**Analysis**:
```python
# database/db_manager.py lines 103-105
self._conn = await aiosqlite.connect(self._db_path)
self._conn.row_factory = aiosqlite.Row
await self._conn.execute("PRAGMA journal_mode=WAL;")  # ✅ Correct
```

✅ **Correct**: WAL (Write-Ahead Logging) mode enabled.  
✅ **Correct**: Allows concurrent reads while writes are in progress.  
✅ **Correct**: Single `aiosqlite.Connection` shared across all async tasks.

### 3.2 Flask Dashboard Database Access

**Status**: **[CRITICAL]** - Synchronous SQLite in separate thread

**Problem**:
```python
# dashboard/app.py lines 48-54
def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5)  # ❌ WRONG: Sync sqlite3
    conn.row_factory = sqlite3.Row
    return conn

def _query(sql: str, params: tuple = ()) -> list[dict]:
    with _get_db() as conn:  # ❌ Opens NEW connection every query
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
```

**Why This is Critical**:
1. **Flask runs in separate thread** (line 289: `daemon=True`).
2. **Uses synchronous `sqlite3`** instead of `aiosqlite`.
3. **Opens new connection per query** instead of connection pooling.
4. **WAL mode not enabled** on Flask connections.

**Impact**:
- Flask queries can **block async writes** from trading loop.
- Under high dashboard load (F5 spam), database locks for 5 seconds (timeout).
- Trading loop DB writes fail → signals not logged → audit trail broken.

**Fix Required**:
```python
# dashboard/app.py

import aiosqlite
import asyncio

# ✅ FIX: Use aiosqlite with connection pool
_db_pool: Optional[aiosqlite.Connection] = None

async def _init_db_pool():
    """Initialize shared aiosqlite connection for Flask."""
    global _db_pool
    _db_pool = await aiosqlite.connect(DB_PATH, timeout=5)
    _db_pool.row_factory = aiosqlite.Row
    await _db_pool.execute("PRAGMA journal_mode=WAL;")  # ✅ Enable WAL

async def _query_async(sql: str, params: tuple = ()) -> list[dict]:
    """Async query helper."""
    if not _db_pool:
        await _init_db_pool()
    async with _db_pool.execute(sql, params) as cursor:
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]

def _query(sql: str, params: tuple = ()) -> list[dict]:
    """Sync wrapper for Flask routes."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_query_async(sql, params))
    finally:
        loop.close()

# ✅ FIX: Initialize pool on dashboard startup
def init_dashboard(...):
    global _risk_manager, _executor, _monitor, _ai_engine
    # ... existing code ...
    
    # Initialize DB pool
    loop = asyncio.new_event_loop()
    loop.run_until_complete(_init_db_pool())
    loop.close()
```

**Alternative Fix** (Simpler):
```python
# dashboard/app.py

def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")  # ✅ FIX: Enable WAL
    return conn

# ✅ FIX: Use connection pooling
_db_conn_pool = None

def _get_pooled_db():
    global _db_conn_pool
    if _db_conn_pool is None:
        _db_conn_pool = _get_db()
    return _db_conn_pool
```

---

## Vector 4: Error Propagation & The Kill Chain

### 4.1 Upstox API 502 Bad Gateway Error Trace

**Status**: **[PASS]** - Errors caught gracefully

**Scenario**: Live order placement fails with `502 Bad Gateway`

**Trace**:
```python
# execution/order_executor.py lines 323-342
try:
    body = upstox_client.PlaceOrderRequest(...)
    resp = await asyncio.to_thread(self._order_api.place_order, body, "2.0")
    order_id = resp.data.order_id if resp.data else None
    logger.info("Order placed: %s", order_id)
    
    if self._db:
        await self._db.log_order(..., status="PLACED")

except Exception as exc:  # ✅ Catches 502, TimeoutError, etc.
    logger.error("Order placement failed for %s: %s", instrument_key, exc)
    
    if self._db:
        await self._db.log_order(
            ...,
            status="REJECTED",
            error_msg=str(exc)  # ✅ Logs "502 Bad Gateway"
        )
    # ✅ Does NOT re-raise — execution continues
```

✅ **Correct**: Exception caught and logged.  
✅ **Correct**: Order logged with `status="REJECTED"` and full error message.  
✅ **Correct**: Does not crash Python process.

**State Reconciler Verification**:
```python
# core/state_reconciler.py lines 148-160
async def _reconcile_cycle(self):
    # Step 1: Fetch broker positions
    broker_positions = await self._fetch_broker_positions()
    
    # Step 2: Build expected state (local + in-flight)
    expected_positions = self._build_expected_state()
    
    # Step 3: Compare
    mismatches = self._find_mismatches(broker_positions, expected_positions)
    
    if mismatches:
        # ✅ Detects if order actually went through despite 502 error
        await self._handle_mismatch(mismatches)
```

✅ **Correct**: State reconciler runs every 60 seconds.  
✅ **Correct**: If order actually filled (despite 502), reconciler detects mismatch.  
✅ **Correct**: 3-second debounce prevents false positives.

### 4.2 Kill Chain Propagation

**Status**: **[PASS]**

**Trigger**: WebSocket latency > 500ms

**Chain**:
```
core/websocket_client.py:_latency_watchdog()
  ↓ (line 147)
await self._kill("Latency breach: 523ms > 500ms")
  ↓ (line 158)
if self.on_kill:
    await self.on_kill(reason)  # ✅ Calls main.py:on_kill()
  ↓
main.py:on_kill(reason)
  ↓ (line 95)
await _executor.flatten_all_and_halt(reason)
  ↓
execution/order_executor.py:flatten_all_and_halt()
  ↓ (line 397)
self._risk.trigger_kill_switch(reason)  # ✅ Sets kill switch flag
  ↓ (line 410)
await asyncio.gather(*[self._close_position(p) for p in open_pos])
  ↓ (line 417)
self._shutdown_loop()  # ✅ Cancels all tasks, stops event loop
  ↓
main.py:on_kill() line 97
_monitor.stop()  # ✅ Stops position monitor
```

✅ **Correct**: Kill chain propagates through all layers.  
✅ **Correct**: All positions flattened before shutdown.  
✅ **Correct**: Event loop stopped gracefully.  
✅ **Correct**: No exceptions bubble up to crash process.

---

## Summary of Findings

### Critical Issues (Must Fix Before Production)

| # | Issue | Severity | Impact | File |
|---|-------|----------|--------|------|
| 1 | VirtualPortfolio uses `threading.Lock` in async context | **CRITICAL** | Blocks event loop, freezes WebSocket | `execution/virtual_portfolio.py` |
| 2 | Flask dashboard uses sync `sqlite3` without WAL | **CRITICAL** | Database locks, trading loop writes fail | `dashboard/app.py` |
| 3 | Missing `clear_in_flight()` on WebSocket order confirmation | **RISK** | False positives in state reconciliation | `core/websocket_client.py` |

### Recommendations

1. **Immediate** (Before Production):
   - Fix VirtualPortfolio to use `asyncio.Lock`
   - Enable WAL mode in Flask dashboard SQLite connections
   - Implement WebSocket order confirmation handler

2. **Short-Term** (Next Sprint):
   - Add `ema_20` to FeatureEngine (currently missing)
   - Add connection pooling to Flask dashboard
   - Add integration test for kill chain propagation

3. **Long-Term** (Post-Launch):
   - Consider PostgreSQL for production (better concurrent writes)
   - Add distributed tracing (OpenTelemetry) for latency debugging
   - Implement circuit breaker for Upstox API (prevent cascade failures)

---

## Conclusion

**Overall Grade**: **B+ (Pass with Critical Fixes Required)**

The system demonstrates **solid async architecture** with proper task concurrency, comprehensive error handling, and graceful degradation. However, the **3 critical bugs** identified could cause production incidents under load.

**Estimated Fix Time**: 4-6 hours  
**Risk if Deployed As-Is**: **HIGH** (event loop blocking, database deadlocks)

**Recommendation**: **DO NOT deploy to production until Critical Issues #1 and #2 are fixed.**

---

**Audit Completed**: 2025-01-15  
**Next Review**: After critical fixes implemented
