AlgoGT Trading System — Complete Technical Documentation
What This System Does
An automated intraday trading system for Indian equity markets (NSE/BSE). It connects to Upstox broker via WebSocket, receives real-time market data, computes technical indicators, uses Claude AI to assess market regime every 15 minutes, generates BUY/SELL/PASS signals through a multi-layer filter chain, and executes paper trades with a realistic Indian tax/slippage cost model. Everything is monitored via a Flask dashboard on port 5050.

How To Start
cd e:\Algo_trading\algo_trading_system
python main.py              # paper mode (default)
python main.py --paper      # force paper mode
python main.py --no-dash    # skip dashboard

Copy
The system reads .env for all configuration. Key settings:

AI_PROVIDER=anthropic — uses Claude Sonnet 4 for regime analysis

PAPER_TRADING_MODE=True — no real orders

PAPER_STARTING_BALANCE=50000

DB_PATH=algo_trading_system/database/trading.db

Dashboard: http://127.0.0.1:5050

The Data Pipeline (tick to signal)
Step 1: WebSocket Connection (core/websocket_client.py)

Connects to wss://api.upstox.com/v3/feed/market-data-feed with Bearer token. The V3 API requires the subscription message to be sent as a binary frame (not text). The server sends protobuf binary messages containing market data for all subscribed instruments in a single message.

The protobuf is decoded using MarketDataFeedV3_pb2 (not the old MarketDataFeed_pb2 — this was a critical bug we fixed). The decoded protobuf is converted to a Python dict via google.protobuf.json_format.MessageToDict(), then each instrument's data is extracted by decode_json_tick() in core/depth_decoder.py.

Two types of instruments are handled:

Equity (marketFF): has LTP, volume, and Level 2 depth (5 bid/ask levels). OBI is computed from depth.

Index (indexFF): has LTP only, no depth. OBI = 0, volume = 0.

Each decoded tick dict has: instrument_key, timestamp, ltp, volume, best_bid, best_ask, obi, depth.

Ticks are pushed to an asyncio.Queue consumed by the tick pipeline.

The WebSocket client also runs a latency watchdog — if no message received for MAX_API_LATENCY_MS (currently 999999, effectively disabled), it fires the kill switch.

Step 2: Data Stitcher (core/data_stitcher.py)

The central coordinator. Every tick flows through DataStitcher.ingest_tick():

Validate tick: checks required fields exist, price is between ₹1 and ₹1L, not NaN, timestamp is monotonic. Flags price spikes >10% but doesn't drop them. Tracks ticks_received and ticks_dropped per instrument.

Aggregate into candle: passes tick to CandleAggregator.ingest() (lives inside websocket_client.py). The aggregator maintains per-(instrument, interval) tick buffers. When a tick crosses a minute boundary, it closes the previous candle: OHLCV from the buffered ticks, OBI averaged across all ticks in the candle. Emits both 1-min and 5-min candles, but only 1-min candles enter the main pipeline.

Compute features: passes closed 1-min candle to FeatureEngine.ingest().

Get AI regime: reads cached MarketRegime from the AI engine (zero latency, no API call).

Update position monitor: sends latest price to PositionMonitor.update_price().

Evaluate and execute: calls OrderExecutor.evaluate_and_execute(features, regime) which runs the full signal → order pipeline.

Tracks latency at every stage boundary. Warns if total pipeline exceeds 500ms.

Step 3: Feature Engine (features/feature_engine.py)

Stateful, per-instrument computation. Maintains _EWMState, _VWAPState, _POCState, _PressureState objects per instrument. All state is carried forward as scalars — no full-history recomputation.

Features computed on each 1-min candle:

VWAP: cumulative (typical_price × volume) / cumulative volume. Resets daily at 9:15 IST. For zero-volume candles (indices), returns close price.

RSI(14): Wilder's smoothed EWM with α = 1/14. First candle seeds the averages. Returns 100.0 when avg_loss = 0.

ATR(14): Wilder's smoothed EWM on True Range. Same α = 1/14.

POC: Volume Point of Control. Price bucket (₹0.50 width) with highest cumulative session volume. Uses a dict accumulator, O(1) update.

Buy Pressure: Rolling 14-candle ratio of bullish volume (close > open) to total volume. Returns 0.5 when no volume.

OBI: Passed through from candle (computed in CandleAggregator from Level 2 depth).

Output: dict with instrument_key, open_time, open, high, low, close, volume, obi, vwap, rsi_14, atr_14, poc_price, buy_pressure.

get_latest(instrument_key) returns the most recent feature dict for any instrument. This is used by both the tick pipeline (for signal evaluation) and the regime scheduler (for building session stats sent to Claude).

The AI Engine
Architecture: Macro-strategist pattern. The AI is NOT called on every candle. It runs on a 15-minute schedule via regime_scheduler() in main.py. The scheduler checks every 60 seconds if the regime is stale (>15 min old). If stale, it builds session stats from FeatureEngine.get_latest() across all watchlist instruments and calls the AI.

Claude Engine (ai_engine/game_theorist_claude.py) — the active provider:

Uses AsyncAnthropic client (native async, no thread wrapper needed)

Model: claude-sonnet-4-20250514

Assistant prefill { forces raw JSON output without markdown fences

3-layer JSON extraction: raw JSON → markdown fences → regex fallback

Pydantic MarketRegime validation on every response

Consecutive error tracking (warns after 3 failures)

Timeout: 20 seconds

~25 API calls/day during market hours, ~500 tokens each, ~$0.05/day

Output: MarketRegime Pydantic model with:

regime: TRENDING_BULL, TRENDING_BEAR, RANGING, HIGH_VOL_BREAKOUT, or AVOID

trap_bias: 0-100 (institutional trap probability)

confidence: 0-100

rsi_threshold: 50-90 (regime-adaptive RSI overbought level)

vwap_weight: 0-1 (VWAP filter strength)

reasoning: one-sentence rationale

Fallback: If API fails, returns AVOID with trap_bias=100, confidence=0. This blocks all trading until the next successful evaluation.

Alternative engines (same public API, switchable via AI_PROVIDER in .env):

game_theorist_v2.py — Gemini 2.5 Flash (google-genai SDK, native Pydantic parsing)

game_theorist_grok.py — Grok 3 Mini (OpenAI-compatible API via xAI). Credits currently exhausted.

The Execution Pipeline
When OrderExecutor.evaluate_and_execute(features, regime) is called, it runs through 10 gates:

Gate 1: Risk Manager — RiskManager.is_trade_allowed(). Blocks if kill switch fired or daily loss > -5%.

Gate 2: Data Quality — DataGapHealer.is_degraded(). Blocks if WebSocket dropped for >5s and gap healing is in progress.

Gate 3: State Reconciliation — StateReconciler.is_suspended(). Blocks if broker vs local position mismatch is being resolved.

Gate 4: Strategy Router — evaluate_trade_signal(features, regime) in execution/strategy_router.py. This is where the actual signal logic lives.

First, normalise_ai_context(regime) converts the MarketRegime into a SignalContext:

AVOID → stance=Wait, trap_prob forced to 100

TRENDING_BULL/BEAR → stance=Follow

RANGING → stance=Fade

HIGH_VOL_BREAKOUT → stance=Wait, confidence capped at 35

Then three sub-gates:

Gate 4a: Trap veto — if trap_prob > 70, PASS

Gate 4b: Stance = Wait → PASS

Gate 4c: Confidence < 40 → PASS

If all pass, signal logic runs:

Fade overbought SELL: stance=Fade AND RSI > rsi_threshold AND above VWAP AND buy_pressure > 0.55

Fade oversold BUY: stance=Fade AND RSI < (100 - rsi_threshold) AND below VWAP AND buy_pressure < 0.45

Follow momentum BUY: stance=Follow AND above VWAP AND RSI in 45-65 AND buy_pressure > 0.55

Follow momentum SELL: stance=Follow AND below VWAP AND RSI in 45-65 AND buy_pressure < 0.45

Stop-loss = close ± ATR × 1.5. Target = close ∓ ATR × 3.0 (1:2 risk:reward).

Gate 5: Deterministic Veto (execution/deterministic_veto.py) — 8 hardcoded rules that override AI. Math always beats AI. Rules: contrarian BUY in bearish zone, contrarian SELL in bullish zone, dead volume, BUY too far above VWAP (>2%), SELL too far below VWAP, BUY in overbought (RSI>70), SELL in oversold (RSI<30), invalid price data.

Gate 5a: Circuit Breaker (execution/circuit_breaker.py) — 4 modular rules: no trades 09:15-09:30 or after 15:15 IST, low liquidity (volume < 40% SMA), trend contradiction (BUY below both VWAP and EMA20), extreme volatility (candle spread > 3× ATR).

Gate 6: Position Sizing — RiskManager.calculate_position_size(). qty = min(balance × 2% / SL_distance, balance / price). Minimum 1 share.

Gate 7: Order Placement — Paper mode: VirtualPortfolio.open_position(). Live mode: Upstox limit order via REST API. Mock mode: log only.

Gate 8: DB Logging — Every signal (BUY, SELL, or PASS) is logged to trade_logs table with full technicals, AI context, and reason. The AI context (MarketRegime Pydantic object) is converted to dict via model_dump() before DB insertion.

Gate 9: Position Registration — If BUY/SELL with valid SL and quantity > 0, registers with PositionMonitor for SL/target monitoring.

Gate 10: In-flight Tracking — Registers with StateReconciler so it knows an order was sent but not yet confirmed.

Position Monitoring
PositionMonitor (execution/position_monitor.py) runs as an asyncio task, checking every 100ms.

For each open position, checks:

BUY: ltp ≤ stop_loss → STOP_LOSS_HIT. ltp ≥ target → TARGET_HIT.

SELL: ltp ≥ stop_loss → STOP_LOSS_HIT. ltp ≤ target → TARGET_HIT.

Time: 15:15 IST → SESSION_END_SQUAREOFF (force close all).

On exit: Paper mode closes via VirtualPortfolio.close_position() which runs calculate_real_world_pnl() — the canonical cost function that models exact Upstox MIS intraday charges: slippage (0.05% both sides), brokerage (min ₹20 or 0.05%), STT (0.025% sell-side), exchange charges, SEBI charges, stamp duty, GST (18% on brokerage+exchange+SEBI).

Thread safety: _positions dict protected by threading.RLock because Flask dashboard reads it from a different thread.

Safety Net (3 Mandates)
Mandate 1: State Reconciler (core/state_reconciler.py)

Runs every 60s. In paper mode, skips broker query entirely (no wasted API calls). In live mode, fetches positions from Upstox REST API, filters by tag AI_BOT_V1, compares broker state vs (local state + in-flight orders). On mismatch: suspends trading → 3s debounce → re-query → if persistent, force-liquidates the delta via market order.

Mandate 2: Data Gap Healer (core/data_gap_healer.py)

Watchdog checks every 1s. record_tick() is called on every tick (wired via monkey-patched ingest_with_healer in main.py). If no tick for >5s on any instrument, sets state to DATA_DEGRADED, which blocks execution (Gate 2). Fetches missing historical candles from Upstox REST API, injects into FeatureEngine, then sets state back to ACTIVE.

Mandate 3: Deterministic Veto (execution/deterministic_veto.py)

8 rules that override AI decisions. Applied after strategy router, before order placement. Cannot be bypassed by high AI confidence. Prevents: buying into falling knives, selling into rallies, trading on dead volume, chasing extended moves.

Kill Switch Chain
Triggers: WS latency breach, WS errors ≥ 3, daily loss ≥ -5%, manual via dashboard.

Chain: on_kill() → OrderExecutor.flatten_all_and_halt() (closes all positions, sets _halted=True, cancels all asyncio tasks) → RiskManager.trigger_kill_switch() (sets _kill_switch_fired=True, all future is_trade_allowed() returns False) → PositionMonitor.stop().

Dashboard
Flask app on port 5050, runs in a daemon thread. Shares engine state via ComponentRegistry singleton.

Two-tier health check:

GET /api/health_check — passive, auto-polled every 5s. Reads in-memory state only. Zero API calls. Zero cost.

POST /api/health_check/deep — manual button only. Real API pings to Claude and Upstox REST. ~3s, costs ~₹0.01 per click.

Key endpoints: /api/system_status, /api/latest_trades, /api/regime, /api/open_positions, /api/paper_summary, /api/kill_switch (POST), /api/trading/start (POST), /api/trading/stop (POST), /api/weekend_review (POST).

The dashboard accesses VirtualPortfolio attributes directly (not via async methods) to avoid the async-from-sync-Flask problem that was causing 500 errors.

Database
SQLite with WAL mode via aiosqlite. Path: algo_trading_system/database/trading.db.

Two tables:

trade_logs — one row per evaluate_trade_signal() call. Contains full technicals, AI context (JSON), final action, SL/target, quantity, reason, paper trade results (entry/exit/gross/costs/net PnL with cost breakdown JSON).

orders — one row per order submitted. Contains side, quantity, order type, price, Upstox order ID, status.

Schema auto-migrates on startup (adds paper trading columns to existing DBs).

Weekend Review
weekend_review.py — standalone script, also triggerable from dashboard.

Fetches all losing paper trades from past N days, builds a hindsight prompt for each, calls Gemini to analyze what went wrong, saves insights to ai_learning_logs table, writes human-readable report to logs/weekly_report.txt.

Watchlist
Currently: NSE_EQ|INE848E01016 (NHPC, ₹75) and NSE_INDEX|Nifty 50. Configured in config/settings.py WATCHLIST.

NHPC is too low-priced for profitable trading after friction. Nifty 50 index has no volume/depth data. The system needs 8-10 liquid large-caps priced ₹500+ to generate meaningful signals.

Known Issues and Fixes Applied
V3 protobuf module name: Changed MarketDataFeed_pb2 → MarketDataFeedV3_pb2

Binary subscription: V3 WS requires subscription sent as binary frame, not text

V3 dict format: fullFeed.marketFF (not ff.marketFF), camelCase keys (bidP/bidQ not bp/bq)

Grok model name: Updated to grok-3-mini (old names invalid)

Event loop crash: flatten_all_and_halt now cancels tasks instead of calling loop.stop()

DB logging: MarketRegime Pydantic object converted to dict via model_dump() before DB insert

Dashboard 500s: Async methods no longer called from sync Flask — VirtualPortfolio accessed directly

Health check credit burn: Split into passive (zero API calls, auto-polled) and deep (manual button only)

State reconciler in paper mode: Skips broker API calls entirely

AI provider: Built Claude engine (game_theorist_claude.py) with assistant prefill for reliable JSON output

main.py                          — Entry point, wires all components
config/settings.py               — All constants, API keys, watchlist
core/websocket_client.py         — WS client + CandleAggregator
core/data_stitcher.py            — Central pipeline coordinator
core/depth_decoder.py            — V3 protobuf → tick dict decoder
core/state_reconciler.py         — Mandate 1: broker vs local match
core/data_gap_healer.py          — Mandate 2: heal WS data gaps
features/feature_engine.py       — RSI/VWAP/ATR/OBI/POC computation
ai_engine/game_theorist_claude.py — Claude regime engine (active)
ai_engine/game_theorist_v2.py    — Gemini alternative
ai_engine/game_theorist_grok.py  — Grok alternative
ai_engine/game_theorist.py       — Legacy v1 (unused)
execution/order_executor.py      — Signal → order pipeline (10 gates)
execution/strategy_router.py     — Signal logic (regime-adaptive)
execution/position_monitor.py    — SL/target watchdog
execution/risk_manager.py        — Position sizing + kill switch
execution/virtual_portfolio.py   — Paper trading with real cost model
execution/deterministic_veto.py  — Mandate 3: 8 math-overrules-AI rules
execution/circuit_breaker.py     — Phase 9: 4 modular veto rules
database/db_manager.py           — Async SQLite (aiosqlite, WAL mode)
dashboard/app.py                 — Flask API + health check endpoints
dashboard/templates/index.html   — Control center UI
dashboard/console.py             — Log streaming web console (port 5051)
backtester/vectorized_backtester.py — Polars backtester (exists, never run)
weekend_review.py                — Post-mortem analysis engine
.env                             — API keys, AI_PROVIDER, DB_PATH
ARCHITECTURE.md                  — Architecture diagram
