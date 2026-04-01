# AlgoGT Trading System — Architecture Diagram
### Verified against source code on 2026-04-01

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                                    ENTRY POINT                                          │
│                                     main.py                                             │
│                                                                                         │
│  python main.py [--paper] [--no-dash]                                                   │
│  Startup: DB → RiskMgr → AI Engine → Executor → Monitor → Reconciler → Healer          │
│           → WS Client → DataStitcher → Dashboard → Launch all asyncio tasks             │
└──────────────────────────────────────┬──────────────────────────────────────────────────┘
                                       │
                    ┌──────────────────┼──────────────────────┐
                    │                  │                      │
                    ▼                  ▼                      ▼
┌──────────────────────────┐ ┌─────────────────┐ ┌──────────────────────────┐
│   ASYNC EVENT LOOP       │ │ REGIME SCHEDULER │ │   FLASK DASHBOARD        │
│   (6 concurrent tasks)   │ │ (asyncio.Task)   │ │   (daemon thread)        │
│                          │ │                  │ │   port 5050              │
│  • websocket             │ │ Checks every 60s │ │                          │
│  • tick_pipeline         │ │ Calls AI only    │ │  GET /api/health_check   │
│  • position_monitor      │ │ when stale (>15m)│ │  POST /api/health_check  │
│  • state_reconciler      │ │                  │ │       /deep              │
│  • data_gap_healer       │ │ Builds session   │ │  GET /api/system_status  │
│  • regime_scheduler      │ │ stats from       │ │  GET /api/latest_trades  │
│                          │ │ FeatureEngine    │ │  GET /api/regime         │
└──────────────────────────┘ │ .get_latest()    │ │  GET /api/open_positions │
                             │ for all WATCHLIST │ │  GET /api/paper_summary  │
                             └────────┬──────────┘ │  POST /api/kill_switch   │
                                      │            │  POST /api/trading/start │
                                      ▼            │  POST /api/trading/stop  │
                             ┌─────────────────┐   └──────────────────────────┘
                             │ ComponentRegistry│
                             │ (thread-safe     │
                             │  singleton)      │
                             │ Shares all engine│
                             │ objects with     │
                             │ Flask thread     │
                             └─────────────────┘
```

---

## DATA PIPELINE (Tick → Signal → Order)

```
 UPSTOX V3 WEBSOCKET                                                    
 wss://api.upstox.com/v3/feed/market-data-feed                          
 ┌─────────────────────────────────────────────────────────────────────┐ 
 │  UpstoxWSClient  (core/websocket_client.py)                         │ 
 │                                                                     │ 
 │  • Connects with Bearer token in header                             │ 
 │  • Sends subscription as BINARY frame (V3 requirement)              │ 
 │  • Receives protobuf binary → MarketDataFeedV3_pb2.FeedResponse     │ 
 │  • Decodes via json_format.MessageToDict() → decode_json_tick()     │ 
 │  • Handles both equity (marketFF) and index (indexFF) instruments    │ 
 │  • Multiple instruments per message → list of tick dicts            │ 
 │  • Pushes each tick dict to asyncio.Queue (candle_queue)            │ 
 │  • Latency watchdog: kills system if no data > MAX_API_LATENCY_MS   │ 
 │  • Reconnect with exponential backoff on WS errors                  │ 
 │  • Order update handler: clears StateReconciler in-flight orders    │ 
 │                                                                     │ 
 │  Contains: CandleAggregator (shared with DataStitcher)              │ 
 │    • Per-(instrument, interval) tick buffers                        │ 
 │    • Emits closed 1-min and 5-min OHLCV candles on boundary cross   │ 
 │    • OBI computed per candle: mean((bid-ask)/(bid+ask))             │ 
 └───────────────────────────────┬─────────────────────────────────────┘ 
                                 │ tick dicts via asyncio.Queue
                                 ▼
 ┌─────────────────────────────────────────────────────────────────────┐
 │  tick_pipeline() → DataStitcher.ingest_tick()                       │
 │  (core/data_stitcher.py)                                            │
 │                                                                     │
 │  The Central Nervous System — coordinates all data flow:            │
 │                                                                     │
 │  Stage 1: VALIDATE TICK                                             │
 │    • Required fields: instrument_key, timestamp, ltp, volume        │
 │    • Price sanity: MIN_PRICE(₹1) < ltp < MAX_PRICE(₹1L)           │
 │    • NaN check, monotonic timestamp check                           │
 │    • Price spike detection (>10% in 1 candle → flag, don't drop)    │
 │    • Tracks: ticks_received, ticks_dropped per instrument           │
 │                                                                     │
 │  Stage 2: AGGREGATE INTO CANDLE                                     │
 │    • CandleAggregator.ingest(tick) → list of closed candles         │
 │    • Only 1-min candles enter the main pipeline                     │
 │    • Duplicate detection via candle_id (instrument + open_time)      │
 │                                                                     │
 │  Stage 3: COMPUTE FEATURES                                          │
 │    │  FeatureEngine.ingest(candle) → feature dict                   │
 │    │  (features/feature_engine.py)                                  │
 │    │                                                                │
 │    │  Per-instrument stateful computation:                          │
 │    │    • VWAP: cumulative (typical_price × vol) / cum_vol          │
 │    │           resets daily at 9:15 IST                             │
 │    │    • RSI_14: Wilder EWM (α=1/14) on gain/loss                 │
 │    │    • ATR_14: Wilder EWM (α=1/14) on True Range                │
 │    │    • POC: price bucket with max session volume (₹0.50 buckets) │
 │    │    • Buy Pressure: rolling(14) buy_vol / total_vol ∈ [0,1]    │
 │    │    • OBI: passed through from candle                           │
 │    │                                                                │
 │    │  Validates features: NaN check on close/vwap/rsi/atr           │
 │    │  Volume spike detection (>5x recent average)                   │
 │    │                                                                │
 │  Stage 4: GET AI REGIME (cached, zero latency)                      │
 │    │  ai_engine.get_current_regime() → MarketRegime                 │
 │    │  Just reads cached Pydantic object — no API call               │
 │    │                                                                │
 │  Stage 5: UPDATE POSITION MONITOR                                   │
 │    │  position_monitor.update_price(key, ltp)                       │
 │    │                                                                │
 │  Stage 6: EVALUATE & EXECUTE                                        │
 │    │  order_executor.evaluate_and_execute(features, regime)         │
 │    │  (see Execution Pipeline below)                                │
 │    │                                                                │
 │  Latency tracking at every stage boundary                           │
 │  Warns if total pipeline > 500ms                                    │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## AI ENGINE (Macro-Strategist Pattern)

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  AI ENGINE — Pillar 3                                               │
 │  (ai_engine/game_theorist_claude.py)  ← ACTIVE                     │
 │  (ai_engine/game_theorist_v2.py)      ← Gemini alternative         │
 │  (ai_engine/game_theorist_grok.py)    ← Grok alternative           │
 │                                                                     │
 │  Architecture: Macro-Strategist (NOT per-candle micro-manager)      │
 │    • Called every 15 minutes by regime_scheduler                    │
 │    • Declares a MarketRegime for the next 15 minutes                │
 │    • Execution engine uses cached regime on every 1-min candle      │
 │    • ~25 API calls/day during market hours                          │
 │                                                                     │
 │  Claude-specific:                                                   │
 │    • AsyncAnthropic client (native async, no thread wrapper)        │
 │    • Assistant prefill '{' forces raw JSON output                   │
 │    • 3-layer JSON extraction: raw → markdown fences → regex         │
 │    • Pydantic ValidationError handling                              │
 │    • Consecutive error tracking (warns after 3 failures)            │
 │    • Model: claude-sonnet-4-20250514                                │
 │                                                                     │
 │  Output: MarketRegime (Pydantic)                                    │
 │    regime:        TRENDING_BULL | TRENDING_BEAR | RANGING |         │
 │                   HIGH_VOL_BREAKOUT | AVOID                         │
 │    trap_bias:     0-100 (institutional trap probability)            │
 │    confidence:    0-100                                             │
 │    rsi_threshold: 50-90 (regime-adaptive RSI OB level)              │
 │    vwap_weight:   0-1 (VWAP filter strength)                       │
 │    reasoning:     one-sentence rationale                            │
 │                                                                     │
 │  Fallback: AVOID (trap=100, conf=0) when API unavailable            │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## EXECUTION PIPELINE (Signal → Order)

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  OrderExecutor.evaluate_and_execute()                               │
 │  (execution/order_executor.py) — Pillar 4                           │
 │                                                                     │
 │  Gate 1: RISK MANAGER CHECK                                         │
 │    │  RiskManager.is_trade_allowed()                                │
 │    │  • Kill switch fired? → PASS                                   │
 │    │  • Daily loss > -5%? → trigger kill switch → PASS              │
 │    │  • New calendar day? → reset daily PnL                         │
 │    │                                                                │
 │  Gate 2: DATA QUALITY CHECK (Mandate 2)                             │
 │    │  DataGapHealer.is_degraded()                                   │
 │    │  • If DATA_DEGRADED state → PASS                               │
 │    │                                                                │
 │  Gate 3: STATE RECONCILIATION CHECK (Mandate 1)                     │
 │    │  StateReconciler.is_suspended()                                │
 │    │  • If mismatch debounce in progress → PASS                     │
 │    │                                                                │
 │  Gate 4: STRATEGY ROUTER                                            │
 │    │  evaluate_trade_signal(features, regime)                       │
 │    │  (execution/strategy_router.py)                                │
 │    │                                                                │
 │    │  normalise_ai_context(regime) → SignalContext:                  │
 │    │    AVOID → stance=Wait, trap_prob=100 (forced)                 │
 │    │    TRENDING_BULL/BEAR → stance=Follow                          │
 │    │    RANGING → stance=Fade                                       │
 │    │    HIGH_VOL_BREAKOUT → stance=Wait, conf capped at 35          │
 │    │                                                                │
 │    │  Gate 4a: Trap veto (trap_prob > 70 → PASS)                    │
 │    │  Gate 4b: AI stance = Wait → PASS                              │
 │    │  Gate 4c: Confidence < 40 → PASS                               │
 │    │                                                                │
 │    │  Signal logic (regime-adaptive):                               │
 │    │    Fade + RSI > rsi_ob + above VWAP + bp > 0.55 → SELL        │
 │    │    Fade + RSI < rsi_os + below VWAP + bp < 0.45 → BUY         │
 │    │    Follow + above VWAP + RSI 45-65 + bp > 0.55 → BUY          │
 │    │    Follow + below VWAP + RSI 45-65 + bp < 0.45 → SELL         │
 │    │    Otherwise → PASS (no clean setup)                           │
 │    │                                                                │
 │    │  SL = close ± ATR × 1.5                                       │
 │    │  Target = close ∓ ATR × 3.0 (1:2 R:R)                        │
 │    │                                                                │
 │  Gate 5: DETERMINISTIC VETO (Mandate 3)                             │
 │    │  DeterministicVeto.apply() — 8 rules:                         │
 │    │    1. BUY below VWAP with bearish RSI                          │
 │    │    2. SELL above VWAP with bullish RSI                         │
 │    │    3. Dead volume (< 50% of avg)                               │
 │    │    4. BUY too far above VWAP (> 2%)                            │
 │    │    5. SELL too far below VWAP (> 2%)                           │
 │    │    6. BUY in overbought (RSI > 70)                             │
 │    │    7. SELL in oversold (RSI < 30)                              │
 │    │    8. Invalid price data                                       │
 │    │                                                                │
 │  Gate 5a: MODULAR CIRCUIT BREAKER (Phase 9)                         │
 │    │  DeterministicCircuitBreaker.evaluate_trade() — 4 rules:       │
 │    │    1. TimeOfDay: no trades 09:15-09:30 or after 15:15 IST      │
 │    │    2. LowLiquidity: volume < 40% of SMA                        │
 │    │    3. TrendContradiction: BUY below VWAP+EMA20 / SELL above    │
 │    │    4. ExtremeVolatility: candle spread > 3× ATR                │
 │    │                                                                │
 │  Gate 6: POSITION SIZING                                            │
 │    │  RiskManager.calculate_position_size()                         │
 │    │  qty = min(balance × 2% / SL_pts, balance / price)            │
 │    │  If qty = 0 → PASS                                            │
 │    │                                                                │
 │  Gate 7: ORDER PLACEMENT                                            │
 │    │  PAPER mode → VirtualPortfolio.open_position()                 │
 │    │    • Slippage: buy × 1.0005, sell × 0.9995                    │
 │    │    • Full Indian tax model: STT + brokerage + exchange +       │
 │    │      SEBI + stamp duty + GST                                   │
 │    │  LIVE mode → Upstox limit order (ask × 1.001 / bid × 0.999)   │
 │    │  MOCK mode → log only                                          │
 │    │                                                                │
 │  Gate 8: DB LOGGING                                                 │
 │    │  DBManager.log_signal() — every signal (BUY/SELL/PASS)         │
 │    │  DBManager.log_order() — every order placed                    │
 │    │  Converts MarketRegime Pydantic → dict via model_dump()        │
 │    │                                                                │
 │  Gate 9: REGISTER POSITION                                          │
 │    │  PositionMonitor.register() — SL/target watchdog               │
 │    │  StateReconciler.register_in_flight() — order tracking         │
 │    │                                                                │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## POSITION MONITORING & EXIT

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  PositionMonitor  (execution/position_monitor.py)                   │
 │  Runs as asyncio.Task, checks every 100ms                          │
 │                                                                     │
 │  State: {instrument_key: OpenPosition}                              │
 │    • side, quantity, entry_price, stop_loss, target, current_price  │
 │    • Thread-safe via threading.RLock (Flask reads from diff thread) │
 │                                                                     │
 │  Price updates: update_price() called by DataStitcher on every tick │
 │                                                                     │
 │  Exit conditions:                                                   │
 │    BUY position:  ltp ≤ stop_loss → STOP_LOSS_HIT                  │
 │                   ltp ≥ target    → TARGET_HIT                      │
 │    SELL position: ltp ≥ stop_loss → STOP_LOSS_HIT                  │
 │                   ltp ≤ target    → TARGET_HIT                      │
 │    Time: 15:15 IST → SESSION_END_SQUAREOFF (force close all)        │
 │                                                                     │
 │  On exit:                                                           │
 │    Paper → VirtualPortfolio.close_position() → calculate_real_pnl() │
 │    Live  → OrderExecutor._place_protected_order() (market exit)     │
 │    DB log + RiskManager.record_trade_pnl()                          │
 │                                                                     │
 │  Broker reconciliation (every 60s, LIVE mode only):                 │
 │    • Fetch Upstox positions via REST API                            │
 │    • Detect ghost positions → force_liquidate()                     │
 │    • Detect quantity mismatches → force_liquidate()                  │
 │    • Detect phantom local positions → purge local state             │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## SAFETY NET (3 Mandates)

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  MANDATE 1: State Reconciler  (core/state_reconciler.py)            │
 │  Prevents ghost positions (broker vs local mismatch)                │
 │                                                                     │
 │  • Runs every 60s as asyncio.Task                                   │
 │  • PAPER mode: skips broker query entirely                          │
 │  • LIVE mode: GET /v2/portfolio/positions (tag=AI_BOT_V1)           │
 │  • 3-way match: Broker State vs (Local State + In-Flight Orders)    │
 │  • On mismatch: suspend trading → 3s debounce → re-query            │
 │  • Persistent mismatch → force_liquidate() delta                    │
 │  • In-flight tracking: register_in_flight() / clear_in_flight()     │
 │    (cleared by WS order update handler on COMPLETE/REJECTED)        │
 ├─────────────────────────────────────────────────────────────────────┤
 │  MANDATE 2: Data Gap Healer  (core/data_gap_healer.py)              │
 │  Prevents stale indicators after WebSocket drops                    │
 │                                                                     │
 │  • Watchdog checks every 1s as asyncio.Task                         │
 │  • record_tick() called on every tick (wired via ingest_with_healer)│
 │  • If no tick for >5s → state = DATA_DEGRADED                       │
 │  • Execution engine checks is_degraded() → PASS if degraded         │
 │  • Fetches missing candles via GET /v2/historical-candle/...        │
 │  • Injects into FeatureEngine → recalculates RSI/VWAP              │
 │  • Sets state back to ACTIVE                                        │
 ├─────────────────────────────────────────────────────────────────────┤
 │  MANDATE 3: Deterministic Veto  (execution/deterministic_veto.py)   │
 │  Math overrules AI — prevents hallucination-driven trades           │
 │                                                                     │
 │  • 8 hard-coded rules (see Execution Pipeline Gate 5)               │
 │  • Applied AFTER AI signal, BEFORE order placement                  │
 │  • Cannot be overridden by AI confidence                            │
 │  • Tracks veto count and reasons for dashboard                      │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## KILL SWITCH CHAIN

```
 TRIGGER (any one):
   • WebSocket latency > MAX_API_LATENCY_MS
   • WebSocket errors ≥ MAX_CONSECUTIVE_WS_ERRORS (3)
   • Daily loss ≥ -5% of starting balance
   • Manual via dashboard POST /api/kill_switch

       │
       ▼
 on_kill(reason)  [main.py]
       │
       ├──► OrderExecutor.flatten_all_and_halt()
       │      • Paper: VirtualPortfolio.flatten_all()
       │      • Live: market orders to close all positions
       │      • Sets _halted = True (all future signals → PASS)
       │      • Cancels all asyncio tasks
       │
       ├──► RiskManager.trigger_kill_switch()
       │      • Sets _kill_switch_fired = True
       │      • is_trade_allowed() returns False forever
       │
       └──► PositionMonitor.stop()
              • Stops the 100ms check loop
```

---

## DATABASE SCHEMA

```
 SQLite: algo_trading_system/database/trading.db  (WAL mode)

 ┌─────────────────────────────────────────────────────────────────────┐
 │  trade_logs (one row per evaluate_trade_signal() call)              │
 │                                                                     │
 │  id, timestamp, instrument_key, close, vwap, rsi_14, atr_14,       │
 │  buy_pressure, obi, poc_price, ai_context (JSON), trap_prob,        │
 │  ai_stance, final_action (BUY|SELL|PASS), stop_loss, target,        │
 │  quantity, reason, is_paper_trade, paper_entry_price,               │
 │  paper_exit_price, paper_gross_pnl, paper_costs, paper_net_pnl,     │
 │  paper_cost_detail (JSON)                                           │
 ├─────────────────────────────────────────────────────────────────────┤
 │  orders (one row per order submitted)                               │
 │                                                                     │
 │  id, timestamp, instrument_key, side, quantity, order_type,         │
 │  price, upstox_order_id, status (PLACED|REJECTED|MOCK|PAPER),       │
 │  error_msg                                                          │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## THREADING MODEL

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  MAIN THREAD (asyncio event loop)                                   │
 │                                                                     │
 │  All trading logic runs here:                                       │
 │    • WebSocket receive loop                                         │
 │    • Tick pipeline (DataStitcher → FeatureEngine → Executor)        │
 │    • Position monitor (100ms check loop)                            │
 │    • State reconciler (60s cycle)                                   │
 │    • Data gap healer (1s watchdog)                                  │
 │    • Regime scheduler (60s check, 15-min AI call)                   │
 │                                                                     │
 │  Single event loop = no race conditions between trading components  │
 ├─────────────────────────────────────────────────────────────────────┤
 │  DASHBOARD THREAD (daemon, Flask)                                   │
 │                                                                     │
 │  Reads shared state via ComponentRegistry (thread-safe singleton)   │
 │  PositionMonitor uses threading.RLock for dict access               │
 │  VirtualPortfolio accessed directly (no async methods from Flask)   │
 │  DB queries use separate sqlite3 connection (not aiosqlite)         │
 │                                                                     │
 │  Health check: passive (auto-poll, zero API calls) vs               │
 │                deep (manual button, real API pings)                  │
 └─────────────────────────────────────────────────────────────────────┘
```

---

## EXTERNAL API CALLS

```
 ┌──────────────────┬────────────────────────────────────────────────────┐
 │  API             │  When / How                                        │
 ├──────────────────┼────────────────────────────────────────────────────┤
 │  Upstox WS V3   │  Persistent connection, binary protobuf frames     │
 │                  │  wss://api.upstox.com/v3/feed/market-data-feed     │
 │                  │  ~2-3 messages/second during market hours           │
 ├──────────────────┼────────────────────────────────────────────────────┤
 │  Upstox REST     │  State reconciler (60s, LIVE only)                 │
 │                  │  Data gap healer (on WS drop, historical candles)  │
 │                  │  Order placement (LIVE mode only)                  │
 │                  │  Deep health check (manual button only)            │
 ├──────────────────┼────────────────────────────────────────────────────┤
 │  Claude API      │  Regime scheduler: ~25 calls/day (every 15 min)   │
 │                  │  Deep health check: 1 call per button click        │
 │                  │  Model: claude-sonnet-4-20250514                   │
 │                  │  ~500 tokens/call, ~$0.05/day                      │
 ├──────────────────┼────────────────────────────────────────────────────┤
 │  Gemini API      │  Alternative AI provider (AI_PROVIDER=gemini)      │
 │                  │  Model: gemini-2.5-flash                           │
 ├──────────────────┼────────────────────────────────────────────────────┤
 │  Grok API        │  Alternative AI provider (AI_PROVIDER=grok)        │
 │                  │  Model: grok-3-mini (credits exhausted)            │
 └──────────────────┴────────────────────────────────────────────────────┘
```

---

## FILE MAP

```
 algo_trading_system/
 ├── main.py                          Entry point, wires everything
 ├── config/
 │   └── settings.py                  All constants, API keys, watchlist
 ├── core/
 │   ├── websocket_client.py          Pillar 1: WS + CandleAggregator
 │   ├── data_stitcher.py             Central pipeline coordinator
 │   ├── depth_decoder.py             V3 protobuf → tick dict decoder
 │   ├── state_reconciler.py          Mandate 1: broker vs local match
 │   └── data_gap_healer.py           Mandate 2: heal WS data gaps
 ├── features/
 │   └── feature_engine.py            Pillar 2: RSI/VWAP/ATR/OBI/POC
 ├── ai_engine/
 │   ├── game_theorist_claude.py      Pillar 3: Claude regime engine
 │   ├── game_theorist_v2.py          Pillar 3: Gemini alternative
 │   ├── game_theorist_grok.py        Pillar 3: Grok alternative
 │   └── game_theorist.py             Legacy v1 (per-candle, unused)
 ├── execution/
 │   ├── order_executor.py            Pillar 4: signal → order pipeline
 │   ├── strategy_router.py           Signal logic (regime-adaptive)
 │   ├── position_monitor.py          SL/target watchdog + session close
 │   ├── risk_manager.py              Position sizing + kill switch
 │   ├── virtual_portfolio.py         Paper trading with real cost model
 │   ├── deterministic_veto.py        Mandate 3: 8 math-overrules-AI rules
 │   └── circuit_breaker.py           Phase 9: modular 4-rule breaker
 ├── database/
 │   └── db_manager.py                Async SQLite (aiosqlite, WAL mode)
 ├── dashboard/
 │   ├── app.py                       Flask API + health check endpoints
 │   └── templates/index.html         Control center UI
 └── .env                             API keys, AI_PROVIDER, DB_PATH
```
