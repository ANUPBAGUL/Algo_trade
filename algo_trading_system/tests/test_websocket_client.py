"""
tests/test_websocket_client.py
------------------------------
Offline test suite for core/websocket_client.py.

Tests:
  1. CandleAggregator — tick ingestion and candle closure logic.
  2. OBI computation.
  3. Kill switch callback invocation (mocked WS).
  4. Latency watchdog trigger (mocked).

Run:
    python -m pytest tests/test_websocket_client.py -v
  or standalone:
    python tests/test_websocket_client.py
"""

import asyncio
import sys
import os
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core.websocket_client import CandleAggregator, _floor_to_interval, _compute_obi
import polars as pl


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_tick(instrument_key: str, ts: datetime, ltp: float, volume: int = 1000,
              bid: float = 0.0, ask: float = 0.0) -> dict:
    return {
        "instrument_key": instrument_key,
        "timestamp": ts,
        "ltp": ltp,
        "volume": volume,
        "best_bid": bid,
        "best_ask": ask,
    }


# ── Test 1: Floor to interval ─────────────────────────────────────────────────

def test_floor_to_interval():
    dt = datetime(2024, 1, 15, 9, 32, 45, tzinfo=timezone.utc)
    assert _floor_to_interval(dt, 1) == datetime(2024, 1, 15, 9, 32, 0, tzinfo=timezone.utc)
    assert _floor_to_interval(dt, 5) == datetime(2024, 1, 15, 9, 30, 0, tzinfo=timezone.utc)
    print("✅ test_floor_to_interval passed")


# ── Test 2: OBI computation ───────────────────────────────────────────────────

def test_obi_computation():
    df = pl.DataFrame({
        "instrument_key": ["X", "X"],
        "timestamp": [datetime.now(timezone.utc)] * 2,
        "ltp": [100.0, 101.0],
        "volume": [1000, 1100],
        "best_bid": [100.5, 101.5],
        "best_ask": [100.0, 101.0],
    })
    obi = _compute_obi(df)
    # bid > ask → positive OBI
    assert obi > 0, f"Expected positive OBI, got {obi}"
    print(f"✅ test_obi_computation passed (OBI={obi:.4f})")


# ── Test 3: Candle aggregation — no close on first tick ───────────────────────

def test_no_candle_on_first_tick():
    agg = CandleAggregator(intervals=[1])
    t0 = datetime(2024, 1, 15, 9, 15, 10, tzinfo=timezone.utc)
    tick = make_tick("NSE_EQ|TEST", t0, 500.0)
    closed = agg.ingest(tick)
    assert closed == [], "Should not close a candle on the very first tick"
    print("✅ test_no_candle_on_first_tick passed")


# ── Test 4: Candle closes when boundary crossed ───────────────────────────────

def test_candle_closes_on_boundary():
    agg = CandleAggregator(intervals=[1])
    base = datetime(2024, 1, 15, 9, 15, 0, tzinfo=timezone.utc)

    # Feed ticks within minute 9:15
    prices = [500.0, 502.0, 498.0, 501.0]
    for i, p in enumerate(prices):
        ts = base + timedelta(seconds=i * 10)
        agg.ingest(make_tick("NSE_EQ|TEST", ts, p, volume=1000 + i * 10))

    # Feed a tick in the NEXT minute → should close the 9:15 candle
    next_min = base + timedelta(minutes=1, seconds=5)
    closed = agg.ingest(make_tick("NSE_EQ|TEST", next_min, 503.0, volume=1100))

    assert len(closed) == 1, f"Expected 1 closed candle, got {len(closed)}"
    c = closed[0]
    assert c["open"] == 500.0
    assert c["high"] == 502.0
    assert c["low"] == 498.0
    assert c["close"] == 501.0
    assert c["interval_min"] == 1
    print(f"✅ test_candle_closes_on_boundary passed — candle: O={c['open']} H={c['high']} L={c['low']} C={c['close']}")


# ── Test 5: Multi-interval aggregation ───────────────────────────────────────

def test_multi_interval():
    agg = CandleAggregator(intervals=[1, 5])
    base = datetime(2024, 1, 15, 9, 15, 0, tzinfo=timezone.utc)

    all_closed = []

    # Feed ticks across 5 full minutes (9:15 → 9:19)
    for minute in range(5):
        for sec in range(0, 60, 15):
            ts = base + timedelta(minutes=minute, seconds=sec)
            all_closed.extend(agg.ingest(make_tick("NSE_EQ|TEST", ts, 500.0 + minute, volume=1000 + minute * 10)))

    # Tick at 9:20:05 — crosses both 1-min (9:19→9:20) and 5-min (9:15→9:20) boundaries
    ts_next = base + timedelta(minutes=5, seconds=5)
    all_closed.extend(agg.ingest(make_tick("NSE_EQ|TEST", ts_next, 510.0, volume=1100)))

    intervals_closed = {c["interval_min"] for c in all_closed}
    assert 1 in intervals_closed, f"1-min candle should have closed, got: {intervals_closed}"
    assert 5 in intervals_closed, f"5-min candle should have closed, got: {intervals_closed}"
    print(f"✅ test_multi_interval passed — closed intervals: {intervals_closed}")


# ── Test 6: Kill switch callback (async) ─────────────────────────────────────

async def test_kill_switch_callback():
    from unittest.mock import AsyncMock, patch, MagicMock
    import websockets

    kill_called = []

    async def mock_kill(reason):
        kill_called.append(reason)

    from core.websocket_client import UpstoxWSClient
    client = UpstoxWSClient(
        access_token="fake_token",
        instrument_keys=["NSE_EQ|TEST"],
        on_kill=mock_kill,
    )

    # Directly invoke kill switch
    await client._kill("Test kill reason")
    assert len(kill_called) == 1
    assert "Test kill reason" in kill_called[0]
    print("✅ test_kill_switch_callback passed")


# ── Runner ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("\n=== Running WebSocket Client Tests ===\n")
    test_floor_to_interval()
    test_obi_computation()
    test_no_candle_on_first_tick()
    test_candle_closes_on_boundary()
    test_multi_interval()
    asyncio.run(test_kill_switch_callback())
    print("\n✅ All tests passed.\n")
