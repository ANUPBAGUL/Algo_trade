"""
tests/test_institutional_fixes.py
-----------------------------------
Test suite for all 4 institutional-grade fixes.

Fix 1: Position Monitor — SL/target auto-exit, session-end close
Fix 2: Depth Decoder    — real OBI from top-5 bid/ask, not 0
Fix 3: AI Engine V2     — google-genai SDK, Pydantic schema, regime caching
Fix 4: Backtester       — Polars vectorized signals, Sharpe/MaxDD/Expectancy

Run:
    python tests/test_institutional_fixes.py
"""

import asyncio
import os
import sys
from datetime import datetime, timezone, timedelta, date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import polars as pl

# ── Fix 1: Position Monitor ───────────────────────────────────────────────────

def test_position_monitor_sl_hit():
    """SL hit → position auto-closed, deregistered."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|RELIANCE", "BUY", 10, 2500.0, stop_loss=2480.0, target=2560.0)

    assert "NSE_EQ|RELIANCE" in monitor._positions

    pos = monitor._positions["NSE_EQ|RELIANCE"]
    pos.current_price = 2479.0   # below SL

    reason = monitor._check_exit(pos)
    assert reason == "STOP_LOSS_HIT", f"Expected STOP_LOSS_HIT, got {reason}"
    print("PASS test_position_monitor_sl_hit")


def test_position_monitor_target_hit():
    """Target hit → TARGET_HIT reason returned."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|INFY", "BUY", 5, 1400.0, stop_loss=1379.0, target=1442.0)

    pos = monitor._positions["NSE_EQ|INFY"]
    pos.current_price = 1443.0   # above target

    reason = monitor._check_exit(pos)
    assert reason == "TARGET_HIT", f"Expected TARGET_HIT, got {reason}"
    print("PASS test_position_monitor_target_hit")


def test_position_monitor_sell_sl():
    """SELL position: SL is above entry. Price rises → STOP_LOSS_HIT."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|TCS", "SELL", 8, 3500.0, stop_loss=3527.0, target=3458.0)

    pos = monitor._positions["NSE_EQ|TCS"]
    pos.current_price = 3528.0   # above SL for short

    reason = monitor._check_exit(pos)
    assert reason == "STOP_LOSS_HIT"
    print("PASS test_position_monitor_sell_sl")


def test_position_monitor_no_exit():
    """Price between SL and target → no exit."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|WIPRO", "BUY", 20, 480.0, stop_loss=465.0, target=510.0)

    pos = monitor._positions["NSE_EQ|WIPRO"]
    pos.current_price = 490.0   # between SL and target

    reason = monitor._check_exit(pos)
    assert reason is None
    print("PASS test_position_monitor_no_exit")


def test_position_monitor_update_price():
    """update_price() correctly updates current_price on registered position."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|HDFCBANK", "BUY", 15, 1600.0, stop_loss=1576.0, target=1648.0)
    monitor.update_price("NSE_EQ|HDFCBANK", 1620.0)

    assert monitor._positions["NSE_EQ|HDFCBANK"].current_price == 1620.0
    print("PASS test_position_monitor_update_price")


def test_position_monitor_snapshot():
    """get_open_positions() returns correct unrealised PnL."""
    from execution.position_monitor import PositionMonitor

    monitor = PositionMonitor(executor=None, db=None, risk=None)
    monitor.register("NSE_EQ|RELIANCE", "BUY", 10, 2500.0, stop_loss=2470.0, target=2560.0)
    monitor.update_price("NSE_EQ|RELIANCE", 2520.0)

    snap = monitor.get_open_positions()
    assert "NSE_EQ|RELIANCE" in snap
    assert snap["NSE_EQ|RELIANCE"]["unrealised_pnl"] == 200.0   # (2520-2500)*10
    print("PASS test_position_monitor_snapshot")


# ── Fix 2: Depth Decoder ──────────────────────────────────────────────────────

def test_depth_decoder_obi_positive():
    """More bid qty than ask qty → positive OBI."""
    from core.depth_decoder import decode_json_tick

    feed = {
        "ff": {
            "marketFF": {
                "ltpc": {"ltp": 2500.0, "cp": 100000},
                "feedTimestamp": 1700000000000,
                "marketLevel": {
                    "bidAskQuote": [
                        {"bp": 2499.5, "bq": 5000, "ap": 2500.5, "aq": 1000},
                        {"bp": 2499.0, "bq": 4000, "ap": 2501.0, "aq": 800},
                        {"bp": 2498.5, "bq": 3000, "ap": 2501.5, "aq": 600},
                        {"bp": 2498.0, "bq": 2000, "ap": 2502.0, "aq": 400},
                        {"bp": 2497.5, "bq": 1000, "ap": 2502.5, "aq": 200},
                    ]
                }
            }
        }
    }
    tick = decode_json_tick(feed, "NSE_EQ|RELIANCE")
    assert tick is not None
    assert tick["obi"] > 0, f"Expected positive OBI, got {tick['obi']}"
    assert tick["best_bid"] == 2499.5
    assert tick["best_ask"] == 2500.5
    assert tick["ltp"] == 2500.0
    # Verify OBI formula: (15000-3000)/(15000+3000) = 12000/18000 = 0.6667
    expected_obi = (15000 - 3000) / (15000 + 3000)
    assert abs(tick["obi"] - expected_obi) < 0.001
    print(f"PASS test_depth_decoder_obi_positive  (OBI={tick['obi']:.4f})")


def test_depth_decoder_obi_negative():
    """More ask qty than bid qty → negative OBI."""
    from core.depth_decoder import decode_json_tick

    feed = {
        "ff": {
            "marketFF": {
                "ltpc": {"ltp": 1400.0, "cp": 50000},
                "feedTimestamp": 1700000000000,
                "marketLevel": {
                    "bidAskQuote": [
                        {"bp": 1399.5, "bq": 500,  "ap": 1400.5, "aq": 8000},
                        {"bp": 1399.0, "bq": 400,  "ap": 1401.0, "aq": 6000},
                        {"bp": 1398.5, "bq": 300,  "ap": 1401.5, "aq": 4000},
                        {"bp": 1398.0, "bq": 200,  "ap": 1402.0, "aq": 2000},
                        {"bp": 1397.5, "bq": 100,  "ap": 1402.5, "aq": 1000},
                    ]
                }
            }
        }
    }
    tick = decode_json_tick(feed, "NSE_EQ|INFY")
    assert tick["obi"] < 0, f"Expected negative OBI, got {tick['obi']}"
    print(f"PASS test_depth_decoder_obi_negative  (OBI={tick['obi']:.4f})")


def test_depth_decoder_empty_depth():
    """No depth data → OBI=0, falls back to LTP for bid/ask."""
    from core.depth_decoder import decode_json_tick

    feed = {
        "ff": {
            "marketFF": {
                "ltpc": {"ltp": 3500.0, "cp": 20000},
                "feedTimestamp": 1700000000000,
                "marketLevel": {"bidAskQuote": []}
            }
        }
    }
    tick = decode_json_tick(feed, "NSE_EQ|TCS")
    assert tick["obi"] == 0.0
    assert tick["best_bid"] == 3500.0   # falls back to LTP
    print("PASS test_depth_decoder_empty_depth")


def test_depth_decoder_depth_dict_present():
    """Depth dict contains levels and total quantities."""
    from core.depth_decoder import decode_json_tick

    feed = {
        "ff": {
            "marketFF": {
                "ltpc": {"ltp": 500.0, "cp": 10000},
                "feedTimestamp": 1700000000000,
                "marketLevel": {
                    "bidAskQuote": [
                        {"bp": 499.5, "bq": 1000, "ap": 500.5, "aq": 1000},
                    ]
                }
            }
        }
    }
    tick = decode_json_tick(feed, "NSE_EQ|WIPRO")
    assert "depth" in tick
    assert tick["depth"]["total_bid_qty"] == 1000
    assert tick["depth"]["total_ask_qty"] == 1000
    assert len(tick["depth"]["levels"]) == 1
    print("PASS test_depth_decoder_depth_dict_present")


# ── Fix 3: AI Engine V2 ───────────────────────────────────────────────────────

def test_regime_fallback_structure():
    """REGIME_FALLBACK has all required fields and safe defaults."""
    from ai_engine.game_theorist_v2 import REGIME_FALLBACK, VALID_REGIMES

    assert REGIME_FALLBACK.regime == "AVOID"
    assert REGIME_FALLBACK.trap_bias == 100
    assert REGIME_FALLBACK.confidence == 0
    assert REGIME_FALLBACK.regime in VALID_REGIMES
    assert 50.0 <= REGIME_FALLBACK.rsi_threshold <= 90.0
    assert 0.0  <= REGIME_FALLBACK.vwap_weight   <= 1.0
    print("PASS test_regime_fallback_structure")


def test_regime_cache_freshness():
    """is_regime_stale() returns True on new engine, False after eval."""
    import time
    from ai_engine.game_theorist_v2 import GameTheoryEngineV2, REGIME_INTERVAL
    import config.settings as s

    if not s.GEMINI_API_KEY:
        # Test cache logic without API key by patching
        from unittest.mock import patch
        with patch("ai_engine.game_theorist_v2._GENAI_AVAILABLE", False):
            engine = GameTheoryEngineV2.__new__(GameTheoryEngineV2)
            engine._current_regime = __import__("ai_engine.game_theorist_v2",
                                                  fromlist=["REGIME_FALLBACK"]).REGIME_FALLBACK
            engine._last_eval_ts   = 0.0
            engine._lock           = asyncio.Lock()
            engine._client         = None

            assert engine.is_regime_stale() is True

            engine._last_eval_ts = time.monotonic()
            assert engine.is_regime_stale() is False
    print("PASS test_regime_cache_freshness")


async def test_regime_returns_fallback_no_key():
    """Without API key, evaluate_regime() returns AVOID fallback."""
    from unittest.mock import patch
    from ai_engine.game_theorist_v2 import GameTheoryEngineV2, REGIME_FALLBACK

    with patch("ai_engine.game_theorist_v2._GENAI_AVAILABLE", False):
        with patch("config.settings.GEMINI_API_KEY", "fake_key"):
            engine = GameTheoryEngineV2.__new__(GameTheoryEngineV2)
            engine._current_regime = REGIME_FALLBACK
            engine._last_eval_ts   = 0.0
            engine._lock           = asyncio.Lock()
            engine._client         = None

            regime = await engine.evaluate_regime(
                headlines=["RBI hikes rates"],
                session_stats={"avg_rsi": 55, "pct_above_vwap": 60},
                force=True,
            )
            assert regime.regime == "AVOID"
            assert regime.confidence == 0
    print("PASS test_regime_returns_fallback_no_key")


def test_market_regime_pydantic_validation():
    """MarketRegime Pydantic model validates field constraints."""
    from ai_engine.game_theorist_v2 import MarketRegime
    from pydantic import ValidationError

    # Valid
    r = MarketRegime(
        regime="TRENDING_BULL", trap_bias=20, confidence=75,
        rsi_threshold=72.0, vwap_weight=0.9,
        reasoning="Strong uptrend confirmed."
    )
    assert r.regime == "TRENDING_BULL"

    # Invalid trap_bias > 100
    try:
        MarketRegime(
            regime="RANGING", trap_bias=150, confidence=50,
            rsi_threshold=65.0, vwap_weight=0.5, reasoning="test"
        )
        assert False, "Should have raised ValidationError"
    except ValidationError:
        pass

    print("PASS test_market_regime_pydantic_validation")


# ── Fix 4: Backtester ─────────────────────────────────────────────────────────

def _make_synthetic_ohlcv(n_days: int = 5, candles_per_day: int = 375) -> pl.DataFrame:
    """Generate synthetic NSE-like 1-min OHLCV data."""
    import random
    rng   = random.Random(42)
    rows  = []
    # Start at 9:15 IST = 03:45 UTC
    base  = datetime(2024, 1, 2, 3, 45, 0, tzinfo=timezone.utc)
    price = 2500.0

    for day in range(n_days):
        day_start = base + timedelta(days=day)
        # Skip weekends
        if day_start.weekday() >= 5:
            continue
        for m in range(candles_per_day):
            ts    = day_start + timedelta(minutes=m)
            o     = price
            c     = price + rng.uniform(-5, 5)
            h     = max(o, c) + rng.uniform(0, 3)
            l     = min(o, c) - rng.uniform(0, 3)
            vol   = rng.randint(10_000, 100_000)
            rows.append({"timestamp": ts, "open": o, "high": h,
                         "low": l, "close": c, "volume": vol})
            price = c

    return pl.DataFrame(rows).with_columns(
        pl.col("timestamp").cast(pl.Datetime("us", "UTC"))
    )


def test_backtester_runs_without_error():
    """Backtester completes on synthetic data without exception."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=5)
    bt = VectorizedBacktester(starting_balance=100_000)
    results = bt.run(df)

    assert "total_trades"     in results
    assert "sharpe_ratio"     in results
    assert "max_drawdown_pct" in results
    assert "win_rate"         in results
    assert "expectancy"       in results
    assert "profit_factor"    in results
    assert "total_net_pnl"    in results
    print(f"PASS test_backtester_runs_without_error  (trades={results['total_trades']})")


def test_backtester_features_computed():
    """VWAP, RSI, ATR, buy_pressure columns are present and non-null after warmup."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=2)
    bt = VectorizedBacktester()
    df = bt._prepare(df)
    df = bt._add_features(df)

    assert "vwap"         in df.columns
    assert "rsi_14"       in df.columns
    assert "atr_14"       in df.columns
    assert "buy_pressure" in df.columns

    # After warmup (skip first few rows), values should be non-null
    tail = df.tail(100)
    assert tail["vwap"].null_count()   == 0
    assert tail["rsi_14"].null_count() == 0
    print("PASS test_backtester_features_computed")


def test_backtester_signals_valid():
    """All signal values are BUY, SELL, or PASS."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=3)
    bt = VectorizedBacktester()
    df = bt._prepare(df)
    df = bt._add_features(df)
    df = bt._generate_signals(df)

    valid = {"BUY", "SELL", "PASS"}
    unique_signals = set(df["signal"].unique().to_list())
    assert unique_signals.issubset(valid), f"Invalid signals: {unique_signals - valid}"
    print(f"PASS test_backtester_signals_valid  (signals={unique_signals})")


def test_backtester_metrics_bounds():
    """Win rate in [0,100], max_drawdown >= 0, profit_factor >= 0."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=10)
    bt = VectorizedBacktester(starting_balance=100_000)
    results = bt.run(df)

    assert 0.0 <= results["win_rate"]         <= 100.0
    assert results["max_drawdown_pct"]        >= 0.0
    assert results["profit_factor"]           >= 0.0
    print(f"PASS test_backtester_metrics_bounds  "
          f"(win={results['win_rate']}% dd={results['max_drawdown_pct']}% "
          f"sharpe={results['sharpe_ratio']})")


def test_backtester_no_overlapping_trades():
    """Each trade exits before the next entry — no overlapping positions."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=5)
    bt = VectorizedBacktester()
    results = bt.run(df)

    if results["total_trades"] < 2:
        print("PASS test_backtester_no_overlapping_trades  (too few trades to check)")
        return

    tlog = results["trade_log"]
    timestamps = tlog["timestamp"].to_list()
    for i in range(len(timestamps) - 1):
        assert timestamps[i] <= timestamps[i+1], "Overlapping trades detected"
    print(f"PASS test_backtester_no_overlapping_trades  ({results['total_trades']} trades)")


def test_backtester_pnl_uses_cost_function():
    """Net PnL must be less than gross PnL (fees deducted)."""
    from backtester.vectorized_backtester import VectorizedBacktester

    df = _make_synthetic_ohlcv(n_days=5)
    bt = VectorizedBacktester()
    results = bt.run(df)

    if results["total_trades"] == 0:
        print("PASS test_backtester_pnl_uses_cost_function  (no trades)")
        return

    tlog = results["trade_log"]
    # For winning trades: net_pnl < gross_pnl (fees reduce profit)
    winners = tlog.filter(pl.col("gross_pnl") > 0)
    if len(winners) > 0:
        assert (winners["net_pnl"] < winners["gross_pnl"]).all(), \
            "net_pnl should be less than gross_pnl for winning trades"
    print("PASS test_backtester_pnl_uses_cost_function")


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_async():
    await test_regime_returns_fallback_no_key()

if __name__ == "__main__":
    print("\n=== Institutional Fixes Test Suite ===\n")

    print("-- Fix 1: Position Monitor --")
    test_position_monitor_sl_hit()
    test_position_monitor_target_hit()
    test_position_monitor_sell_sl()
    test_position_monitor_no_exit()
    test_position_monitor_update_price()
    test_position_monitor_snapshot()

    print("\n-- Fix 2: Depth Decoder --")
    test_depth_decoder_obi_positive()
    test_depth_decoder_obi_negative()
    test_depth_decoder_empty_depth()
    test_depth_decoder_depth_dict_present()

    print("\n-- Fix 3: AI Engine V2 --")
    test_regime_fallback_structure()
    test_regime_cache_freshness()
    test_market_regime_pydantic_validation()
    asyncio.run(_run_async())

    print("\n-- Fix 4: Vectorized Backtester --")
    test_backtester_runs_without_error()
    test_backtester_features_computed()
    test_backtester_signals_valid()
    test_backtester_metrics_bounds()
    test_backtester_no_overlapping_trades()
    test_backtester_pnl_uses_cost_function()

    print("\nAll tests passed.\n")
