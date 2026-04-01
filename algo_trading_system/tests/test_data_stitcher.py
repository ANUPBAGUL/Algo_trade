"""
tests/test_data_stitcher.py
----------------------------
Unit tests for DataStitcher — validates data quality controls.

Run:
    pytest tests/test_data_stitcher.py -v
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.data_stitcher import DataStitcher, DataQualityMetrics


@pytest.fixture
def mock_components():
    """Create mock components for DataStitcher."""
    aggregator = MagicMock()
    features = MagicMock()
    ai = MagicMock()
    router = MagicMock()
    executor = AsyncMock()
    monitor = MagicMock()
    
    return {
        "aggregator": aggregator,
        "features": features,
        "ai": ai,
        "router": router,
        "executor": executor,
        "monitor": monitor,
    }


@pytest.fixture
def stitcher(mock_components):
    """Create DataStitcher instance with mocked components."""
    return DataStitcher(
        candle_aggregator=mock_components["aggregator"],
        feature_engine=mock_components["features"],
        ai_engine=mock_components["ai"],
        strategy_router=mock_components["router"],
        order_executor=mock_components["executor"],
        position_monitor=mock_components["monitor"],
    )


def make_tick(instrument_key="NSE_EQ|RELIANCE", ltp=2500.0, volume=1000):
    """Helper to create a valid tick dict."""
    return {
        "instrument_key": instrument_key,
        "timestamp": datetime.now(timezone.utc),
        "ltp": ltp,
        "volume": volume,
        "best_bid": ltp - 0.5,
        "best_ask": ltp + 0.5,
    }


# ── Tick Validation Tests ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_valid_tick_passes(stitcher, mock_components):
    """Valid tick should pass validation and be processed."""
    tick = make_tick()
    mock_components["aggregator"].ingest.return_value = []  # No candle closed yet
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is None  # No candle closed
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_received"] == 1
    assert metrics["ticks_dropped"] == 0


@pytest.mark.asyncio
async def test_nan_price_rejected(stitcher):
    """Tick with NaN price should be rejected."""
    tick = make_tick(ltp=float('nan'))
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is None
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_dropped"] == 1


@pytest.mark.asyncio
async def test_negative_price_rejected(stitcher):
    """Tick with negative price should be rejected."""
    tick = make_tick(ltp=-100.0)
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is None
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_dropped"] == 1


@pytest.mark.asyncio
async def test_zero_price_rejected(stitcher):
    """Tick with zero price should be rejected."""
    tick = make_tick(ltp=0.0)
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is None
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_dropped"] == 1


@pytest.mark.asyncio
async def test_missing_fields_rejected(stitcher):
    """Tick with missing required fields should be rejected."""
    tick = {"instrument_key": "NSE_EQ|RELIANCE"}  # Missing ltp, volume, timestamp
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is None
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_dropped"] == 1


@pytest.mark.asyncio
async def test_price_spike_flagged(stitcher, mock_components):
    """Price spike >10% should be flagged but not rejected."""
    mock_components["aggregator"].ingest.return_value = []
    
    # First tick at 2500
    tick1 = make_tick(ltp=2500.0)
    await stitcher.ingest_tick(tick1)
    
    # Second tick at 3000 (20% jump)
    tick2 = make_tick(ltp=3000.0)
    await stitcher.ingest_tick(tick2)
    
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["ticks_received"] == 2
    assert metrics["ticks_dropped"] == 0  # Not dropped, just flagged
    assert metrics["price_anomalies"] == 1


# ── Candle Processing Tests ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_candle_closed_triggers_pipeline(stitcher, mock_components):
    """When a candle closes, full pipeline should execute."""
    tick = make_tick()
    candle = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "interval_min": 1,
        "open_time": datetime.now(timezone.utc),
        "open": 2500.0,
        "high": 2510.0,
        "low": 2490.0,
        "close": 2505.0,
        "volume": 1000,
        "obi": 0.05,
    }
    features = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "close": 2505.0,
        "vwap": 2500.0,
        "rsi_14": 55.0,
        "atr_14": 10.0,
        "buy_pressure": 0.6,
        "obi": 0.05,
        "poc_price": 2500.0,
    }
    
    mock_components["aggregator"].ingest.return_value = [candle]
    mock_components["features"].ingest.return_value = features
    mock_components["ai"].get_current_regime.return_value = MagicMock(regime="RANGING")
    mock_components["executor"].evaluate_and_execute.return_value = MagicMock(action="PASS")
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is not None
    assert result.candle == candle
    assert result.features == features
    assert result.is_valid is True
    
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["candles_closed"] == 1
    assert metrics["features_computed"] == 1


@pytest.mark.asyncio
async def test_duplicate_candle_rejected(stitcher, mock_components):
    """Same candle_id processed twice should be rejected."""
    tick = make_tick()
    candle_time = datetime.now(timezone.utc)
    candle = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "interval_min": 1,
        "open_time": candle_time,
        "open": 2500.0,
        "high": 2510.0,
        "low": 2490.0,
        "close": 2505.0,
        "volume": 1000,
        "obi": 0.05,
    }
    
    mock_components["aggregator"].ingest.return_value = [candle]
    mock_components["features"].ingest.return_value = {"close": 2505.0, "vwap": 2500.0, "rsi_14": 55.0, "atr_14": 10.0}
    mock_components["ai"].get_current_regime.return_value = MagicMock()
    mock_components["executor"].evaluate_and_execute.return_value = MagicMock(action="PASS")
    
    # First ingest
    result1 = await stitcher.ingest_tick(tick)
    assert result1 is not None
    
    # Second ingest (duplicate)
    result2 = await stitcher.ingest_tick(tick)
    assert result2 is None  # Rejected
    
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["duplicates"] == 1


# ── Feature Validation Tests ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_nan_feature_rejected(stitcher, mock_components):
    """Features with NaN in critical fields should be rejected."""
    tick = make_tick()
    candle = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "interval_min": 1,
        "open_time": datetime.now(timezone.utc),
        "open": 2500.0,
        "high": 2510.0,
        "low": 2490.0,
        "close": 2505.0,
        "volume": 1000,
        "obi": 0.05,
    }
    features = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "close": float('nan'),  # NaN in critical field
        "vwap": 2500.0,
        "rsi_14": 55.0,
        "atr_14": 10.0,
    }
    
    mock_components["aggregator"].ingest.return_value = [candle]
    mock_components["features"].ingest.return_value = features
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is not None
    assert result.is_valid is False  # Marked as invalid


@pytest.mark.asyncio
async def test_volume_spike_flagged(stitcher, mock_components):
    """Volume spike >5x average should be flagged."""
    tick = make_tick()
    candle_base = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "interval_min": 1,
        "open_time": datetime.now(timezone.utc),
        "open": 2500.0,
        "high": 2510.0,
        "low": 2490.0,
        "close": 2505.0,
        "obi": 0.05,
    }
    
    # Ingest 5 normal candles (volume=1000)
    for i in range(5):
        candle = {**candle_base, "volume": 1000}
        features = {"close": 2505.0, "vwap": 2500.0, "rsi_14": 55.0, "atr_14": 10.0, "volume": 1000}
        mock_components["aggregator"].ingest.return_value = [candle]
        mock_components["features"].ingest.return_value = features
        mock_components["ai"].get_current_regime.return_value = MagicMock()
        mock_components["executor"].evaluate_and_execute.return_value = MagicMock(action="PASS")
        await stitcher.ingest_tick(tick)
    
    # Ingest spike candle (volume=10000, 10x average)
    candle_spike = {**candle_base, "volume": 10000}
    features_spike = {"close": 2505.0, "vwap": 2500.0, "rsi_14": 55.0, "atr_14": 10.0, "volume": 10000}
    mock_components["aggregator"].ingest.return_value = [candle_spike]
    mock_components["features"].ingest.return_value = features_spike
    await stitcher.ingest_tick(tick)
    
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    assert metrics["volume_anomalies"] == 1


# ── Latency Tracking Tests ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_latency_tracked(stitcher, mock_components):
    """Latency should be tracked for each pipeline stage."""
    tick = make_tick()
    candle = {
        "instrument_key": "NSE_EQ|RELIANCE",
        "interval_min": 1,
        "open_time": datetime.now(timezone.utc),
        "open": 2500.0,
        "high": 2510.0,
        "low": 2490.0,
        "close": 2505.0,
        "volume": 1000,
        "obi": 0.05,
    }
    features = {"close": 2505.0, "vwap": 2500.0, "rsi_14": 55.0, "atr_14": 10.0}
    
    mock_components["aggregator"].ingest.return_value = [candle]
    mock_components["features"].ingest.return_value = features
    mock_components["ai"].get_current_regime.return_value = MagicMock()
    mock_components["executor"].evaluate_and_execute.return_value = MagicMock(action="PASS")
    
    result = await stitcher.ingest_tick(tick)
    
    assert result is not None
    assert "tick_validation" in result.latency_ms
    assert "candle_aggregation" in result.latency_ms
    assert "feature_computation" in result.latency_ms
    assert "ai_regime_fetch" in result.latency_ms
    assert "signal_evaluation" in result.latency_ms
    assert "total" in result.latency_ms
    assert result.latency_ms["total"] > 0


# ── Metrics API Tests ─────────────────────────────────────────────────────────

def test_get_metrics_returns_dict(stitcher):
    """get_metrics() should return a dict with all metric fields."""
    metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
    
    assert isinstance(metrics, dict)
    # Empty metrics for new instrument
    assert metrics == {}


@pytest.mark.asyncio
async def test_get_all_metrics(stitcher, mock_components):
    """get_all_metrics() should return metrics for all instruments."""
    mock_components["aggregator"].ingest.return_value = []
    
    tick1 = make_tick("NSE_EQ|RELIANCE")
    tick2 = make_tick("NSE_EQ|TCS")
    
    await stitcher.ingest_tick(tick1)
    await stitcher.ingest_tick(tick2)
    
    all_metrics = stitcher.get_all_metrics()
    
    assert "NSE_EQ|RELIANCE" in all_metrics
    assert "NSE_EQ|TCS" in all_metrics
    assert all_metrics["NSE_EQ|RELIANCE"]["ticks_received"] == 1
    assert all_metrics["NSE_EQ|TCS"]["ticks_received"] == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
