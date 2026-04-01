"""
main.py
-------
The complete trading engine entry point.

Wires all modules into a single asyncio event loop:

  WebSocket (Pillar 1)
    └─► CandleAggregator
          └─► FeatureEngine (Pillar 2)          [every 1-min candle]
                └─► OrderExecutor (Pillar 4)    [evaluate + execute]
                      └─► PositionMonitor       [SL/target watchdog]

  GameTheoryEngineV2 (Pillar 3)                 [every 15 min, background]
    └─► regime cached → used by strategy_router on every candle

  DBManager                                     [every signal logged]
  RiskManager                                   [every trade gated]
  Flask Dashboard                               [separate thread, port 5050]

Startup sequence:
  1. Init DB (create tables, migrate schema)
  2. Build shared objects (RiskManager, DBManager, VirtualPortfolio)
  3. Build OrderExecutor + PositionMonitor, wire them together
  4. Start Flask dashboard in background thread
  5. Start AI regime scheduler (15-min background task)
  6. Start WebSocket client + candle pipeline
  7. Start PositionMonitor background task

Kill switch chain:
  WebSocket latency breach / WS errors
    → on_kill() → OrderExecutor.flatten_all_and_halt()
    → RiskManager.trigger_kill_switch()
    → PositionMonitor.stop()
    → asyncio event loop cancelled

Usage:
  python main.py
  python main.py --paper     # force paper trading mode
  python main.py --no-dash   # skip Flask dashboard
"""

import argparse
import asyncio
import logging
import os
import sys
import threading
from datetime import datetime, timezone

# ── Bootstrap ─────────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("main")

# ── Imports ───────────────────────────────────────────────────────────────────
from config.settings import (
    UPSTOX_ACCESS_TOKEN,
    WATCHLIST,
    PAPER_TRADING_MODE,
    PAPER_STARTING_BALANCE,
    GEMINI_API_KEY,
    GROK_API_KEY,
    ANTHROPIC_API_KEY,
    AI_PROVIDER,
    DB_PATH,
)
from core.websocket_client import UpstoxWSClient
from core.data_stitcher import DataStitcher
from core.state_reconciler import StateReconciler
from core.data_gap_healer import DataGapHealer
from features.feature_engine import FeatureEngine
from ai_engine.game_theorist_v2 import GameTheoryEngineV2, REGIME_FALLBACK as REGIME_FALLBACK_GEMINI
from ai_engine.game_theorist_grok import GrokGameTheoryEngine, REGIME_FALLBACK as REGIME_FALLBACK_GROK
from ai_engine.game_theorist_claude import ClaudeGameTheoryEngine, REGIME_FALLBACK as REGIME_FALLBACK_CLAUDE
from execution.risk_manager import RiskManager
from execution.order_executor import OrderExecutor
from execution.position_monitor import PositionMonitor
from execution.virtual_portfolio import VirtualPortfolio
from database.db_manager import DBManager


# ── Shared state (module-level so kill switch can reach everything) ───────────
_executor: OrderExecutor = None
_monitor:  PositionMonitor = None
_db:       DBManager = None
_reconciler: StateReconciler = None
_healer:   DataGapHealer = None


# ── Kill switch callback ──────────────────────────────────────────────────────

async def on_kill(reason: str):
    """
    Called by WebSocket latency watchdog or manual trigger.
    Flattens all positions and stops the event loop.
    """
    logger.critical("KILL SWITCH FIRED: %s", reason)
    if _executor:
        await _executor.flatten_all_and_halt(reason)
    if _monitor:
        _monitor.stop()


# ── AI regime scheduler ───────────────────────────────────────────────────────

async def regime_scheduler(
    ai_engine: GameTheoryEngineV2,
    feature_engine: FeatureEngine,
    headlines: list,
):
    """
    Background task: evaluates market regime every 15 minutes.
    Passes aggregated session stats from FeatureEngine to Gemini.
    """
    while True:
        try:
            if ai_engine.is_regime_stale():
                # Build session stats from latest features across all instruments
                all_features = [
                    feature_engine.get_latest(k)
                    for k in WATCHLIST
                    if feature_engine.get_latest(k)
                ]
                logger.info(
                    "[Regime] Building stats: %d/%d instruments have features",
                    len(all_features), len(WATCHLIST),
                )
                if all_features:
                    session_stats = {
                        "instrument_count":  len(all_features),
                        "avg_rsi":           sum(f.get("rsi_14", 50) for f in all_features) / len(all_features),
                        "pct_above_vwap":    sum(1 for f in all_features if f.get("close", 0) > f.get("vwap", 0)) / len(all_features) * 100,
                        "avg_buy_pressure":  sum(f.get("buy_pressure", 0.5) for f in all_features) / len(all_features),
                        "avg_obi":           sum(f.get("obi", 0) for f in all_features) / len(all_features),
                        "session_high":      max(f.get("high", 0) for f in all_features),
                        "session_low":       min(f.get("low", 0) for f in all_features),
                        "volume_ratio":      1.0,  # placeholder — needs historical avg
                    }
                else:
                    session_stats = {}

                regime = await ai_engine.evaluate_regime(
                    headlines=headlines,
                    session_stats=session_stats,
                )
                logger.info(
                    "[Regime] %s | trap=%d | conf=%d | rsi_thresh=%.1f",
                    regime.regime, regime.trap_bias,
                    regime.confidence, regime.rsi_threshold,
                )
        except Exception as exc:
            logger.error("[Regime] Scheduler error: %s", exc)

        await asyncio.sleep(60)  # check every minute, AI call only when stale


# ── Tick pipeline (with DataStitcher) ────────────────────────────────────────

async def tick_pipeline(
    tick_queue:     asyncio.Queue,
    data_stitcher:  DataStitcher,
):
    """
    Core trading loop with integrated data stitching.
    
    DataStitcher handles the entire pipeline:
      1. Tick validation
      2. Candle aggregation
      3. Feature computation
      4. AI regime sync
      5. Signal evaluation
      6. Order execution
      7. Position monitoring
    
    All data quality checks, latency tracking, and error recovery
    are handled inside DataStitcher.
    """
    logger.info("Tick pipeline with DataStitcher started.")

    while True:
        try:
            tick = await tick_queue.get()
            
            # DataStitcher handles the entire pipeline
            stitched = await data_stitcher.ingest_tick(tick)
            
            if stitched and stitched.latency_ms.get("total", 0) > 100:
                logger.debug(
                    "[Pipeline] %s processed in %.1fms | signal=%s",
                    stitched.instrument_key,
                    stitched.latency_ms["total"],
                    stitched.signal.action if stitched.signal else "N/A"
                )
            
            tick_queue.task_done()

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("Tick pipeline error: %s", exc)
            tick_queue.task_done()


# ── Dashboard thread ──────────────────────────────────────────────────────────

def start_dashboard():
    """Start Flask dashboard in a daemon thread."""
    try:
        from dashboard.app import app
        logger.info("Dashboard starting at http://127.0.0.1:5050")
        app.run(host="127.0.0.1", port=5050, debug=False,
                threaded=True, use_reloader=False)
    except Exception as exc:
        logger.error("Dashboard failed to start: %s", exc)


# ── Main ──────────────────────────────────────────────────────────────────────

async def main(paper_mode: bool, run_dashboard: bool):
    global _executor, _monitor, _db, _reconciler, _healer

    logger.info("=" * 60)
    logger.info("  AlgoGT Trading Engine starting")
    logger.info("  Mode: %s", "PAPER" if paper_mode else "LIVE")
    logger.info("  Instruments: %s", WATCHLIST)
    logger.info("  Phase 8: Institutional Safety Net ACTIVE")
    logger.info("=" * 60)

    if not UPSTOX_ACCESS_TOKEN:
        raise EnvironmentError(
            "UPSTOX_ACCESS_TOKEN not set. Copy .env.example → .env and fill in values."
        )

    # ── Step 1: Database ──────────────────────────────────────────────────────
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    _db = DBManager(db_path=DB_PATH)
    await _db.init()
    logger.info("Database ready: %s", DB_PATH)

    # ── Step 2: Shared components ─────────────────────────────────────────────
    risk_manager = RiskManager(
        account_balance=PAPER_STARTING_BALANCE if paper_mode else 100_000.0,
        on_kill=lambda reason: asyncio.create_task(on_kill(reason)),
    )
    virtual_portfolio = VirtualPortfolio(PAPER_STARTING_BALANCE) if paper_mode else None
    feature_engine    = FeatureEngine()

    # ── Step 3: AI engine ─────────────────────────────────────────────────────
    ai_engine = None
    REGIME_FALLBACK = None
    
    if AI_PROVIDER == "anthropic":
        if ANTHROPIC_API_KEY:
            ai_engine = ClaudeGameTheoryEngine()
            REGIME_FALLBACK = REGIME_FALLBACK_CLAUDE
            logger.info("AI engine: ClaudeGameTheoryEngine (claude-sonnet-4, 15-min regime)")
        else:
            logger.warning("ANTHROPIC_API_KEY not set — AI engine disabled, using AVOID fallback.")
    elif AI_PROVIDER == "grok":
        if GROK_API_KEY:
            ai_engine = GrokGameTheoryEngine()
            REGIME_FALLBACK = REGIME_FALLBACK_GROK
            logger.info("AI engine: GrokGameTheoryEngine (grok-3-mini, 15-min regime)")
        else:
            logger.warning("GROK_API_KEY not set — AI engine disabled, using AVOID fallback.")
    elif AI_PROVIDER == "gemini":
        if GEMINI_API_KEY:
            ai_engine = GameTheoryEngineV2()
            REGIME_FALLBACK = REGIME_FALLBACK_GEMINI
            logger.info("AI engine: GameTheoryEngineV2 (gemini-2.5-flash, 15-min regime)")
        else:
            logger.warning("GEMINI_API_KEY not set — AI engine disabled, using AVOID fallback.")
    else:
        logger.warning(f"Unknown AI_PROVIDER '{AI_PROVIDER}' — AI engine disabled, using AVOID fallback.")
    
    if not REGIME_FALLBACK:
        REGIME_FALLBACK = REGIME_FALLBACK_GEMINI

    class _FallbackAI:
        """Stub AI engine when no API key is set."""
        def get_current_regime(self): return REGIME_FALLBACK
        def is_regime_stale(self): return False
        async def evaluate_regime(self, **_): return REGIME_FALLBACK

    effective_ai = ai_engine or _FallbackAI()

    # ── Step 4: Executor + Monitor ────────────────────────────────────────────
    _executor = OrderExecutor(
        access_token=UPSTOX_ACCESS_TOKEN,
        risk_manager=risk_manager,
        db_manager=_db,
        paper_trading=paper_mode,
        virtual_portfolio=virtual_portfolio,
        state_reconciler=None,
        data_gap_healer=None,
    )
    _monitor = PositionMonitor(
        executor=_executor,
        db=_db,
        risk=risk_manager,
    )
    _executor.attach_monitor(_monitor)
    
    # ── Step 4a: Mandate 1 - State Reconciler ─────────────────────────────────
    _reconciler = StateReconciler(
        access_token=UPSTOX_ACCESS_TOKEN,
        position_monitor=_monitor,
        order_executor=_executor,
    )
    _executor._reconciler = _reconciler
    logger.info("Mandate 1: State Reconciler (60s, 3-way match)")
    
    # ── Step 4b: Mandate 2 - Data Gap Healer ──────────────────────────────────
    _healer = DataGapHealer(
        access_token=UPSTOX_ACCESS_TOKEN,
        feature_engine=feature_engine,
        watchlist=WATCHLIST,
    )
    _executor._healer = _healer
    logger.info("Mandate 2: Data Gap Healer (5s threshold)")
    logger.info("Mandate 3: Deterministic Veto (8 rules)")

    # ── Step 5: Dashboard ─────────────────────────────────────────────────────
    # Dashboard will be started after all components are created (Step 7a)

    # ── Step 6: WebSocket + tick queue ───────────────────────────────────────
    tick_queue: asyncio.Queue = asyncio.Queue()

    ws_client = UpstoxWSClient(
        access_token=UPSTOX_ACCESS_TOKEN,
        instrument_keys=WATCHLIST,
        candle_queue=tick_queue,
        on_kill=on_kill,
        state_reconciler=_reconciler,
    )
    
    # ── Step 7: DataStitcher (central coordinator) ───────────────────────────
    data_stitcher = DataStitcher(
        candle_aggregator=ws_client._aggregator,
        feature_engine=feature_engine,
        ai_engine=effective_ai,
        strategy_router=None,
        order_executor=_executor,
        position_monitor=_monitor,
    )
    
    # Wire healer to receive tick updates
    original_ingest = data_stitcher.ingest_tick
    async def ingest_with_healer(tick):
        if _healer:
            _healer.record_tick(tick.get("instrument_key"), tick.get("timestamp"))
        return await original_ingest(tick)
    data_stitcher.ingest_tick = ingest_with_healer

    # ── Step 7a: Start Dashboard with all components ─────────────────────────
    if run_dashboard:
        from dashboard.app import init_dashboard
        init_dashboard(
            risk_manager,
            executor=_executor,
            monitor=_monitor,
            ai_engine=effective_ai,
            ws_client=ws_client,
            data_stitcher=data_stitcher,
            reconciler=_reconciler,
            healer=_healer,
        )
        dash_thread = threading.Thread(
            target=start_dashboard,
            daemon=True,
            name="dashboard",
        )
        dash_thread.start()
        logger.info("Dashboard wired with all components")

    # ── Step 8: Launch all async tasks ───────────────────────────────────────
    tasks = [
        asyncio.create_task(ws_client.start(),          name="websocket"),
        asyncio.create_task(_monitor.run(),              name="position_monitor"),
        asyncio.create_task(_reconciler.run(),           name="state_reconciler"),
        asyncio.create_task(_healer.run(),               name="data_gap_healer"),
        asyncio.create_task(tick_pipeline(
            tick_queue, data_stitcher,
        ), name="tick_pipeline"),
    ]

    if ai_engine:
        tasks.append(asyncio.create_task(
            regime_scheduler(ai_engine, feature_engine, headlines=[]),
            name="regime_scheduler",
        ))

    logger.info("All tasks started. Engine is live.")

    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        logger.info("Engine shutting down.")
    finally:
        await _db.close()
        logger.info("Database closed. Goodbye.")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AlgoGT Trading Engine")
    parser.add_argument("--paper",   action="store_true",
                        help="Force paper trading mode (overrides .env)")
    parser.add_argument("--no-dash", action="store_true",
                        help="Disable Flask dashboard")
    args = parser.parse_args()

    paper = args.paper or PAPER_TRADING_MODE

    asyncio.run(main(
        paper_mode=paper,
        run_dashboard=not args.no_dash,
    ))
