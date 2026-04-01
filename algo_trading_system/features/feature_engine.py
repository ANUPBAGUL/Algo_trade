"""
features/feature_engine.py
--------------------------
Pillar 2: Intraday Feature Engineering Pipeline.

Responsibilities:
  - Ingest closed 1-min OHLCV candle dicts from the WebSocket candle_queue.
  - Maintain a per-instrument rolling DataFrame for the current session.
  - Compute all features incrementally: append one row, update tail only.
  - Expose `get_latest(instrument_key)` → dict of features for the AI engine.

Features computed (all via native Polars expressions — zero pandas, zero loops):
  ┌─────────────────────────────────────────────────────────────────────────┐
  │ Feature          │ Method                                               │
  ├─────────────────────────────────────────────────────────────────────────┤
  │ vwap             │ Cumulative (price×vol) / cumulative vol, reset 9:15  │
  │ rsi_14           │ Wilder EWM (α=1/14) on up/down moves                 │
  │ atr_14           │ Wilder EWM (α=1/14) on True Range                    │
  │ poc_price        │ Price bucket with max session volume (group_by)       │
  │ buy_pressure     │ Rolling(14) sum of buy_vol / total_vol                │
  └─────────────────────────────────────────────────────────────────────────┘

State management:
  - Full recalc is done only on session reset (9:15 AM IST).
  - On every subsequent candle: one `vstack` + tail-slice EWM update.
  - EWM state (avg_gain, avg_loss, avg_tr) is carried forward as scalars
    to avoid reprocessing the entire history on each tick.

Performance target: < 5ms per candle append + feature update.

IST offset: UTC+5:30 (no pytz dependency — handled via timedelta).
"""

import logging
from collections import deque
from datetime import datetime, timezone, timedelta, time as dt_time
from typing import Optional

import polars as pl

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

RSI_PERIOD = 14
ATR_PERIOD = 14
PRESSURE_WINDOW = 14          # rolling candles for buy/sell pressure ratio
PERCENTILE_WINDOW = 60        # rolling candles for adaptive RSI percentile
W_OBI_CANDLE_WINDOW = 60      # rolling candles for W-OBI history
POC_BUCKET_SIZE = 0.5         # ₹0.50 price bucket width for POC histogram
IST_OFFSET = timedelta(hours=5, minutes=30)
SESSION_START_IST = dt_time(9, 15)   # VWAP / POC anchor time

# Wilder smoothing factor (equivalent to EMA with α = 1/period)
_WILDER_ALPHA = 1.0 / RSI_PERIOD


# ── EWM State ─────────────────────────────────────────────────────────────────

class _EWMState:
    """
    Carries Wilder's smoothed averages across candles so we never reprocess
    the full history. Updated with one scalar operation per new candle.

    Wilder update:  new_avg = prev_avg * (1 - α) + new_value * α
    """
    __slots__ = ("avg_gain", "avg_loss", "avg_tr", "prev_close", "prev_high", "prev_low")

    def __init__(self):
        self.avg_gain: float = 0.0
        self.avg_loss: float = 0.0
        self.avg_tr:   float = 0.0
        self.prev_close: float = 0.0
        self.prev_high:  float = 0.0
        self.prev_low:   float = 0.0

    def reset(self):
        self.avg_gain = self.avg_loss = self.avg_tr = 0.0
        self.prev_close = self.prev_high = self.prev_low = 0.0

    def update(self, o: float, h: float, l: float, c: float) -> tuple[float, float, float]:
        """
        Update EWM state with one new OHLC candle.
        Returns (rsi, atr, true_range) — NaN-safe (returns 0.0 until warmed up).
        """
        # True Range
        if self.prev_close == 0.0:
            tr = h - l
        else:
            tr = max(h - l, abs(h - self.prev_close), abs(l - self.prev_close))

        # Price change for RSI
        delta = c - self.prev_close if self.prev_close != 0.0 else 0.0
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)

        # Wilder smoothing
        if self.avg_tr == 0.0:
            # Seed on first candle
            self.avg_tr   = tr
            self.avg_gain = gain
            self.avg_loss = loss
        else:
            self.avg_tr   = self.avg_tr   * (1 - _WILDER_ALPHA) + tr   * _WILDER_ALPHA
            self.avg_gain = self.avg_gain * (1 - _WILDER_ALPHA) + gain * _WILDER_ALPHA
            self.avg_loss = self.avg_loss * (1 - _WILDER_ALPHA) + loss * _WILDER_ALPHA

        # RSI
        if self.avg_loss == 0.0:
            rsi = 100.0
        else:
            rs = self.avg_gain / self.avg_loss
            rsi = 100.0 - (100.0 / (1.0 + rs))

        self.prev_close = c
        self.prev_high  = h
        self.prev_low   = l
        return rsi, self.avg_tr, tr


# ── VWAP State ────────────────────────────────────────────────────────────────

class _VWAPState:
    """
    Cumulative VWAP anchored to 9:15 AM IST.
    Resets automatically when a new session is detected.

    VWAP = Σ(typical_price × volume) / Σ(volume)
    typical_price = (high + low + close) / 3
    """
    __slots__ = ("cum_tpv", "cum_vol", "session_date")

    def __init__(self):
        self.cum_tpv: float = 0.0
        self.cum_vol: float = 0.0
        self.session_date: Optional[datetime] = None

    def reset(self):
        self.cum_tpv = self.cum_vol = 0.0
        self.session_date = None

    def update(self, h: float, l: float, c: float, vol: int, candle_time_utc: datetime) -> float:
        """Returns current VWAP. Resets if a new session is detected."""
        ist_time = candle_time_utc + IST_OFFSET
        session_date = ist_time.date()

        if self.session_date != session_date:
            # New trading day — reset accumulator
            self.cum_tpv = 0.0
            self.cum_vol = 0.0
            self.session_date = session_date
            logger.debug("VWAP reset for new session: %s", session_date)

        typical = (h + l + c) / 3.0
        self.cum_tpv += typical * vol
        self.cum_vol += vol
        return self.cum_tpv / self.cum_vol if self.cum_vol > 0 else c


# ── POC State ─────────────────────────────────────────────────────────────────

class _POCState:
    """
    Volume Point of Control: price bucket with highest cumulative session volume.
    Uses a dict accumulator (O(1) update) instead of full group_by on every tick.
    Bucket width = POC_BUCKET_SIZE (₹0.50 default).
    """
    __slots__ = ("_buckets", "session_date")

    def __init__(self):
        self._buckets: dict[float, int] = {}
        self.session_date: Optional[datetime] = None

    def reset(self):
        self._buckets.clear()
        self.session_date = None

    def update(self, h: float, l: float, c: float, vol: int, candle_time_utc: datetime) -> float:
        """Returns the POC price (bucket midpoint with max volume)."""
        ist_time = candle_time_utc + IST_OFFSET
        session_date = ist_time.date()

        if self.session_date != session_date:
            self._buckets.clear()
            self.session_date = session_date

        typical = (h + l + c) / 3.0
        bucket = round(round(typical / POC_BUCKET_SIZE) * POC_BUCKET_SIZE, 2)
        self._buckets[bucket] = self._buckets.get(bucket, 0) + vol

        return max(self._buckets, key=self._buckets.__getitem__)


# ── Pressure Buffer ───────────────────────────────────────────────────────────

class _PressureState:
    """
    Rolling buy/sell pressure ratio over the last PRESSURE_WINDOW candles.

    Buy volume  = volume if close > open  (bullish candle)
    Sell volume = volume if close < open  (bearish candle)
    Ratio       = buy_vol_sum / (buy_vol_sum + sell_vol_sum)  ∈ [0, 1]
    0.5 = neutral, >0.5 = buy-dominant, <0.5 = sell-dominant
    """
    __slots__ = ("_buy_buf", "_sell_buf")

    def __init__(self):
        self._buy_buf:  list[int] = []
        self._sell_buf: list[int] = []

    def reset(self):
        self._buy_buf.clear()
        self._sell_buf.clear()

    def update(self, o: float, c: float, vol: int) -> float:
        """Returns rolling buy pressure ratio."""
        buy_vol  = vol if c > o else 0
        sell_vol = vol if c < o else 0

        self._buy_buf.append(buy_vol)
        self._sell_buf.append(sell_vol)

        # Keep only the last PRESSURE_WINDOW entries
        if len(self._buy_buf) > PRESSURE_WINDOW:
            self._buy_buf.pop(0)
            self._sell_buf.pop(0)

        total_buy  = sum(self._buy_buf)
        total_sell = sum(self._sell_buf)
        denom = total_buy + total_sell
        return total_buy / denom if denom > 0 else 0.5


# ── W-OBI Candle State ─────────────────────────────────────────────────────

class _WOBIState:
    """
    Tracks distance-weighted OBI across candles.
    Accumulates per-tick W-OBI values within a candle, then stores
    the candle average in a rolling buffer for cross-candle analysis.

    Exposes:
      current  — average W-OBI of the current (just-closed) candle
      previous — average W-OBI of the prior candle
    The transition from previous to current is the primary alpha signal.
    """
    __slots__ = ("_tick_buf", "_candle_buf")

    def __init__(self):
        self._tick_buf: list[float] = []
        self._candle_buf: deque[float] = deque(maxlen=W_OBI_CANDLE_WINDOW)

    def reset(self):
        self._tick_buf.clear()
        self._candle_buf.clear()

    def record_tick(self, w_obi: float):
        """Called on every raw tick (before candle close)."""
        self._tick_buf.append(w_obi)

    def close_candle(self) -> tuple[float, float]:
        """Called when a 1-min candle closes. Returns (current, previous)."""
        prev = self._candle_buf[-1] if self._candle_buf else 0.0
        current = sum(self._tick_buf) / len(self._tick_buf) if self._tick_buf else 0.0
        self._candle_buf.append(current)
        self._tick_buf.clear()
        return round(current, 6), round(prev, 6)


# ── Percentile State ────────────────────────────────────────────────────

class _PercentileState:
    """
    Rolling percentile rank for any indicator.
    Replaces hardcoded thresholds with adaptive ones.

    Example: RSI percentile of 0.92 means the current RSI is higher
    than 92% of the last 60 readings — regardless of absolute value.
    In a bull trend where RSI ranges 50-75, "overbought" fires at 73.
    In a range where RSI oscillates 40-60, it fires at 58.
    """
    __slots__ = ("_buffer",)

    def __init__(self):
        self._buffer: deque[float] = deque(maxlen=PERCENTILE_WINDOW)

    def reset(self):
        self._buffer.clear()

    def update(self, value: float) -> float:
        """Returns percentile rank in [0.0, 1.0]. 0.5 until warmed up."""
        self._buffer.append(value)
        if len(self._buffer) < 10:
            return 0.5
        rank = sum(1 for v in self._buffer if v <= value)
        return round(rank / len(self._buffer), 4)


# ── Feature Engine ────────────────────────────────────────────────────────────

# Output schema — what get_latest() returns and what the AI engine consumes
FEATURE_SCHEMA = {
    "instrument_key": pl.Utf8,
    "open_time":      pl.Datetime("ms", "UTC"),
    "open":           pl.Float64,
    "high":           pl.Float64,
    "low":            pl.Float64,
    "close":          pl.Float64,
    "volume":         pl.Int64,
    "obi":            pl.Float64,
    "vwap":           pl.Float64,
    "rsi_14":         pl.Float64,
    "atr_14":         pl.Float64,
    "poc_price":      pl.Float64,
    "buy_pressure":   pl.Float64,   # rolling ratio ∈ [0, 1]
}


class FeatureEngine:
    """
    Stateful, per-instrument feature computation engine.

    Usage:
        engine = FeatureEngine()
        engine.ingest(candle_dict)          # called for every closed candle
        features = engine.get_latest("NSE_EQ|RELIANCE")  # → dict

    The engine maintains one FeatureEngine._InstrumentState per instrument key,
    so it naturally handles a multi-instrument watchlist.
    """

    class _InstrumentState:
        """All mutable state for one instrument."""
        __slots__ = ("ewm", "vwap", "poc", "pressure", "w_obi", "rsi_pct", "last_features")

        def __init__(self):
            self.ewm      = _EWMState()
            self.vwap     = _VWAPState()
            self.poc      = _POCState()
            self.pressure = _PressureState()
            self.w_obi    = _WOBIState()
            self.rsi_pct  = _PercentileState()
            self.last_features: Optional[dict] = None

        def reset(self):
            self.ewm.reset()
            self.vwap.reset()
            self.poc.reset()
            self.pressure.reset()
            self.w_obi.reset()
            self.rsi_pct.reset()

    def __init__(self):
        self._states: dict[str, FeatureEngine._InstrumentState] = {}

    # ── Public API ────────────────────────────────────────────────────────────

    def ingest(self, candle: dict) -> dict:
        """
        Process one closed candle dict (from CandleAggregator).
        Returns the full feature dict for this candle, or {} on bad input.

        Input validation: any None, non-numeric, or zero-price value causes
        the candle to be dropped with a warning — the asyncio loop never crashes.
        """
        if candle.get("interval_min", 1) != 1:
            return {}

        # ── Input validation — drop corrupted ticks safely ────────────────────
        try:
            o   = float(candle["open"])
            h   = float(candle["high"])
            l   = float(candle["low"])
            c   = float(candle["close"])
            vol = int(float(candle["volume"]))
        except (TypeError, ValueError, KeyError) as exc:
            logger.warning(
                "[DataIntegrity] Dropping corrupted candle for %s: %s — %s",
                candle.get("instrument_key", "UNKNOWN"), exc,
                {k: candle.get(k) for k in ("open", "high", "low", "close", "volume")},
            )
            return {}

        if any(v != v for v in (o, h, l, c)):  # NaN check (NaN != NaN)
            logger.warning("[DataIntegrity] NaN value in candle — dropping.")
            return {}

        key = candle["instrument_key"]
        if key not in self._states:
            self._states[key] = FeatureEngine._InstrumentState()

        state = self._states[key]
        ts  = candle["open_time"]   # datetime (UTC)
        obi = float(candle.get("obi", 0.0))

        # All feature groups — each is a single scalar operation
        vwap         = state.vwap.update(h, l, c, vol, ts)
        rsi, atr, _  = state.ewm.update(o, h, l, c)
        poc          = state.poc.update(h, l, c, vol, ts)
        buy_pressure = state.pressure.update(o, c, vol)

        # Adaptive indicators
        rsi_percentile = state.rsi_pct.update(rsi)
        w_obi_current, w_obi_prev = state.w_obi.close_candle()

        features = {
            "instrument_key": key,
            "open_time":      ts,
            "open":           o,
            "high":           h,
            "low":            l,
            "close":          c,
            "volume":         vol,
            "obi":            obi,
            "vwap":           round(vwap, 4),
            "rsi_14":         round(rsi, 4),
            "atr_14":         round(atr, 4),
            "poc_price":      poc,
            "buy_pressure":   round(buy_pressure, 4),
            # New adaptive features
            "w_obi":          w_obi_current,
            "w_obi_prev":     w_obi_prev,
            "rsi_percentile": rsi_percentile,
        }
        state.last_features = features
        return features

    def record_tick_w_obi(self, instrument_key: str, w_obi: float):
        """Record per-tick W-OBI for accumulation into candle average."""
        if instrument_key not in self._states:
            self._states[instrument_key] = FeatureEngine._InstrumentState()
        self._states[instrument_key].w_obi.record_tick(w_obi)

    def get_latest(self, instrument_key: str) -> Optional[dict]:
        """Returns the most recent feature dict for an instrument, or None."""
        state = self._states.get(instrument_key)
        return state.last_features if state else None

    def reset_session(self, instrument_key: Optional[str] = None):
        """
        Force a session reset. Called at 9:15 AM IST or on reconnect.
        If instrument_key is None, resets all instruments.
        """
        if instrument_key:
            if instrument_key in self._states:
                self._states[instrument_key].reset()
        else:
            for state in self._states.values():
                state.reset()
        logger.info("Session reset: %s", instrument_key or "ALL")

    def to_dataframe(self, instrument_key: str) -> Optional[pl.DataFrame]:
        """
        Returns a single-row Polars DataFrame of the latest features.
        Useful for feeding directly into the ML Strategy Router (Pillar 3).
        """
        feat = self.get_latest(instrument_key)
        if feat is None:
            return None
        return pl.DataFrame([feat], schema=FEATURE_SCHEMA)
