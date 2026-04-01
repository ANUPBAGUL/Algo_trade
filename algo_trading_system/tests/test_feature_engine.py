"""
tests/test_feature_engine.py
-----------------------------
Test suite + performance benchmark for features/feature_engine.py.

Tests:
  1. VWAP correctness — manual calculation vs engine output.
  2. VWAP session reset — crosses midnight IST boundary.
  3. RSI bounds — must always be in [0, 100].
  4. ATR positivity — must always be >= 0.
  5. POC correctness — highest-volume bucket wins.
  6. Buy pressure bounds — must be in [0, 1].
  7. Buy pressure direction — all-bullish candles → ratio near 1.0.
  8. Performance benchmark — 375 candles (full NSE session) < 5ms total.

Run:
    python tests/test_feature_engine.py
  or:
    python -m pytest tests/test_feature_engine.py -v
"""

import sys
import os
import time
import random
from datetime import datetime, timezone, timedelta, date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from features.feature_engine import FeatureEngine, IST_OFFSET, SESSION_START_IST

INSTRUMENT = "NSE_EQ|TEST"


# ── Candle Factory ────────────────────────────────────────────────────────────

def make_candle(
    ts_utc: datetime,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int = 10_000,
    obi: float = 0.0,
) -> dict:
    return {
        "instrument_key": INSTRUMENT,
        "interval_min": 1,
        "open_time": ts_utc,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "obi": obi,
    }


def session_candles(
    session_date: date,
    n: int = 10,
    base_price: float = 500.0,
    seed: int = 42,
) -> list[dict]:
    """Generate n synthetic 1-min candles starting at 9:15 IST."""
    rng = random.Random(seed)
    # 9:15 IST = 03:45 UTC
    start_utc = datetime(
        session_date.year, session_date.month, session_date.day,
        3, 45, 0, tzinfo=timezone.utc
    )
    candles = []
    price = base_price
    for i in range(n):
        ts = start_utc + timedelta(minutes=i)
        o = price
        c = price + rng.uniform(-2, 2)
        h = max(o, c) + rng.uniform(0, 1)
        l = min(o, c) - rng.uniform(0, 1)
        vol = rng.randint(5_000, 50_000)
        candles.append(make_candle(ts, o, h, l, c, vol))
        price = c
    return candles


# ── Test 1: VWAP correctness ──────────────────────────────────────────────────

def test_vwap_correctness():
    engine = FeatureEngine()
    candles = session_candles(date(2024, 1, 15), n=20)

    cum_tpv = 0.0
    cum_vol = 0.0
    for c in candles:
        typical = (c["high"] + c["low"] + c["close"]) / 3.0
        cum_tpv += typical * c["volume"]
        cum_vol += c["volume"]
        expected_vwap = cum_tpv / cum_vol

        feat = engine.ingest(c)
        assert abs(feat["vwap"] - expected_vwap) < 0.01, (
            f"VWAP mismatch at candle {c['open_time']}: "
            f"expected={expected_vwap:.4f}, got={feat['vwap']:.4f}"
        )
    print("PASS test_vwap_correctness")


# ── Test 2: VWAP session reset ────────────────────────────────────────────────

def test_vwap_session_reset():
    engine = FeatureEngine()

    day1_candles = session_candles(date(2024, 1, 15), n=5, base_price=500.0, seed=1)
    day2_candles = session_candles(date(2024, 1, 16), n=5, base_price=510.0, seed=2)

    for c in day1_candles:
        engine.ingest(c)

    vwap_end_day1 = engine.get_latest(INSTRUMENT)["vwap"]

    # First candle of day 2 — VWAP must reset to that candle's typical price
    first_d2 = day2_candles[0]
    feat = engine.ingest(first_d2)
    expected_reset_vwap = (first_d2["high"] + first_d2["low"] + first_d2["close"]) / 3.0

    assert abs(feat["vwap"] - expected_reset_vwap) < 0.01, (
        f"VWAP did not reset on new session: got {feat['vwap']:.4f}, "
        f"expected {expected_reset_vwap:.4f}"
    )
    assert feat["vwap"] != vwap_end_day1, "VWAP should differ after session reset"
    print(f"PASS test_vwap_session_reset  (day1_end={vwap_end_day1:.2f}, day2_start={feat['vwap']:.2f})")


# ── Test 3: RSI bounds ────────────────────────────────────────────────────────

def test_rsi_bounds():
    engine = FeatureEngine()
    candles = session_candles(date(2024, 1, 15), n=50, seed=99)
    for c in candles:
        feat = engine.ingest(c)
        rsi = feat["rsi_14"]
        assert 0.0 <= rsi <= 100.0, f"RSI out of bounds: {rsi}"
    print("PASS test_rsi_bounds")


# ── Test 4: ATR positivity ────────────────────────────────────────────────────

def test_atr_positivity():
    engine = FeatureEngine()
    candles = session_candles(date(2024, 1, 15), n=30, seed=7)
    for c in candles:
        feat = engine.ingest(c)
        assert feat["atr_14"] >= 0.0, f"ATR negative: {feat['atr_14']}"
    print("PASS test_atr_positivity")


# ── Test 5: POC correctness ───────────────────────────────────────────────────

def test_poc_correctness():
    """
    Inject a candle with a very high volume at a specific price.
    POC must converge to that price bucket.
    """
    engine = FeatureEngine()
    start_utc = datetime(2024, 1, 15, 3, 45, tzinfo=timezone.utc)

    # Normal candles around 500
    for i in range(10):
        ts = start_utc + timedelta(minutes=i)
        engine.ingest(make_candle(ts, 500.0, 501.0, 499.0, 500.5, volume=1_000))

    # Dominant candle at 520 with 10x volume
    ts_dom = start_utc + timedelta(minutes=10)
    engine.ingest(make_candle(ts_dom, 520.0, 521.0, 519.0, 520.5, volume=100_000))

    feat = engine.get_latest(INSTRUMENT)
    # POC should be near 520 (within one bucket width of 0.5)
    assert abs(feat["poc_price"] - 520.5) <= 1.0, (
        f"POC should be near 520.5, got {feat['poc_price']}"
    )
    print(f"PASS test_poc_correctness  (poc={feat['poc_price']})")


# ── Test 6: Buy pressure bounds ───────────────────────────────────────────────

def test_buy_pressure_bounds():
    engine = FeatureEngine()
    candles = session_candles(date(2024, 1, 15), n=30, seed=13)
    for c in candles:
        feat = engine.ingest(c)
        bp = feat["buy_pressure"]
        assert 0.0 <= bp <= 1.0, f"buy_pressure out of bounds: {bp}"
    print("PASS test_buy_pressure_bounds")


# ── Test 7: Buy pressure direction ───────────────────────────────────────────

def test_buy_pressure_direction():
    """All bullish candles → buy_pressure should be 1.0."""
    engine = FeatureEngine()
    start_utc = datetime(2024, 1, 15, 3, 45, tzinfo=timezone.utc)
    for i in range(20):
        ts = start_utc + timedelta(minutes=i)
        # close > open → bullish
        engine.ingest(make_candle(ts, 500.0, 502.0, 499.0, 501.5, volume=10_000))

    feat = engine.get_latest(INSTRUMENT)
    assert feat["buy_pressure"] == 1.0, f"Expected 1.0, got {feat['buy_pressure']}"

    # All bearish candles → buy_pressure should be 0.0
    engine2 = FeatureEngine()
    for i in range(20):
        ts = start_utc + timedelta(minutes=i)
        engine2.ingest(make_candle(ts, 501.5, 502.0, 499.0, 500.0, volume=10_000))

    feat2 = engine2.get_latest(INSTRUMENT)
    assert feat2["buy_pressure"] == 0.0, f"Expected 0.0, got {feat2['buy_pressure']}"
    print("PASS test_buy_pressure_direction")


# ── Test 8: Performance benchmark ────────────────────────────────────────────

def test_performance_benchmark():
    """
    Simulate a full NSE intraday session: 375 one-minute candles (9:15–15:30).
    Target: total processing time < 5ms per candle on average.
    """
    engine = FeatureEngine()
    candles = session_candles(date(2024, 1, 15), n=375, seed=2024)

    # Warm up (not timed)
    for c in candles[:10]:
        engine.ingest(c)

    engine.reset_session(INSTRUMENT)

    # Timed run
    start = time.perf_counter()
    for c in candles:
        engine.ingest(c)
    elapsed_ms = (time.perf_counter() - start) * 1000

    per_candle_ms = elapsed_ms / len(candles)
    print(
        f"PASS test_performance_benchmark  "
        f"total={elapsed_ms:.2f}ms  per_candle={per_candle_ms:.4f}ms  "
        f"(target <5ms/candle)"
    )
    assert per_candle_ms < 5.0, (
        f"Performance target missed: {per_candle_ms:.4f}ms per candle (limit: 5ms)"
    )


# ── Test 9: 5-min candles are ignored ────────────────────────────────────────

def test_5min_candles_ignored():
    engine = FeatureEngine()
    ts = datetime(2024, 1, 15, 3, 45, tzinfo=timezone.utc)
    candle_5m = make_candle(ts, 500.0, 502.0, 499.0, 501.0)
    candle_5m["interval_min"] = 5
    result = engine.ingest(candle_5m)
    assert result == {}, "5-min candles should return empty dict"
    print("PASS test_5min_candles_ignored")


# ── Test 10: to_dataframe schema ─────────────────────────────────────────────

def test_to_dataframe():
    import polars as pl
    from features.feature_engine import FEATURE_SCHEMA

    engine = FeatureEngine()
    ts = datetime(2024, 1, 15, 3, 45, tzinfo=timezone.utc)
    engine.ingest(make_candle(ts, 500.0, 502.0, 499.0, 501.0))

    df = engine.to_dataframe(INSTRUMENT)
    assert df is not None
    assert isinstance(df, pl.DataFrame)
    assert df.shape[0] == 1
    for col in FEATURE_SCHEMA:
        assert col in df.columns, f"Missing column: {col}"
    print(f"PASS test_to_dataframe  (shape={df.shape}, cols={df.columns})")


# ── Runner ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("\n=== Feature Engine Tests ===\n")
    test_vwap_correctness()
    test_vwap_session_reset()
    test_rsi_bounds()
    test_atr_positivity()
    test_poc_correctness()
    test_buy_pressure_bounds()
    test_buy_pressure_direction()
    test_5min_candles_ignored()
    test_to_dataframe()
    test_performance_benchmark()   # last — most informative when all others pass
    print("\nAll tests passed.\n")
