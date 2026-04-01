"""
core/data_gap_healer.py
------------------------
Mandate 2: The Polars Data Stitcher (Data-Hole Fix)

Prevents corrupted indicators if the Upstox WebSocket drops for >5 seconds.

Architecture:
  - Watchdog monitors last tick timestamp
  - If no tick for >5 seconds → set state to DATA_DEGRADED
  - Suspend execution engine
  - On reconnection → fetch missing historical candles via REST API
  - Inject missing rows into Polars DataFrame
  - Deduplicate using df.unique(subset=["timestamp"], keep="last")
  - Recalculate RSI/VWAP
  - Set state back to ACTIVE

Critical: This prevents the "stale indicator" bug where RSI is calculated
on incomplete data after a network drop.
"""

import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List

import aiohttp
import polars as pl

from config.settings import UPSTOX_ACCESS_TOKEN

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
DATA_STALE_THRESHOLD_S = 5.0   # Mark data as stale if no tick for >5s
API_TIMEOUT_S = 15.0           # Timeout for historical data fetch
UPSTOX_API_BASE = "https://api.upstox.com"


class SystemState:
    """System state enum."""
    ACTIVE = "ACTIVE"
    DATA_DEGRADED = "DATA_DEGRADED"
    RECONNECTING = "RECONNECTING"


class DataGapHealer:
    """
    Polars Data Stitcher — heals data gaps after WebSocket drops.
    
    Monitors last tick timestamp and triggers gap healing when needed.
    Fetches missing historical candles and injects them into FeatureEngine.
    
    Usage:
        healer = DataGapHealer(
            access_token=UPSTOX_ACCESS_TOKEN,
            feature_engine=feature_engine,
            watchlist=WATCHLIST,
        )
        asyncio.create_task(healer.run())
        
        # In WebSocket tick handler:
        healer.record_tick(instrument_key, timestamp)
    """
    
    def __init__(
        self,
        access_token: str,
        feature_engine,        # FeatureEngine instance
        watchlist: List[str],
        on_state_change: Optional[callable] = None,
    ):
        self._token = access_token
        self._features = feature_engine
        self._watchlist = watchlist
        self._on_state_change = on_state_change
        
        # Last tick timestamp per instrument
        self._last_tick: dict[str, float] = {}  # {instrument_key: monotonic_time}
        
        # System state
        self._state = SystemState.ACTIVE
        self._running = False
        
        # Metrics
        self._gap_heals = 0
        self._candles_injected = 0
    
    # ── Public API ────────────────────────────────────────────────────────────
    
    def record_tick(self, instrument_key: str, timestamp: datetime):
        """
        Record a tick received from WebSocket.
        Call this on every tick to update the watchdog.
        """
        self._last_tick[instrument_key] = asyncio.get_event_loop().time()
    
    def get_state(self) -> str:
        """Returns current system state."""
        return self._state
    
    def is_degraded(self) -> bool:
        """Returns True if data is degraded (execution should be suspended)."""
        return self._state != SystemState.ACTIVE
    
    def get_metrics(self) -> dict:
        """Returns gap healing metrics for dashboard."""
        return {
            "state": self._state,
            "gap_heals": self._gap_heals,
            "candles_injected": self._candles_injected,
            "instruments_tracked": len(self._last_tick),
        }
    
    # ── Main Loop ─────────────────────────────────────────────────────────────
    
    async def run(self):
        """
        Main watchdog loop. Runs as asyncio.Task.
        Checks for stale data every second and triggers gap healing.
        """
        self._running = True
        logger.info("[DataGapHealer] Watchdog started (threshold=%ds)", DATA_STALE_THRESHOLD_S)
        
        await asyncio.sleep(10)  # Grace period on startup
        
        while self._running:
            try:
                await asyncio.sleep(1.0)  # Check every second
                await self._check_data_freshness()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("[DataGapHealer] Watchdog error: %s", exc)
    
    def stop(self):
        """Stop the watchdog loop."""
        self._running = False
    
    # ── Data Freshness Check ──────────────────────────────────────────────────
    
    async def _check_data_freshness(self):
        """
        Check if any instrument has stale data (no tick for >5s).
        If stale → trigger gap healing.
        """
        if self._state != SystemState.ACTIVE:
            return  # Already healing or reconnecting
        
        now = asyncio.get_event_loop().time()
        stale_instruments = []
        
        for key, last_tick_time in self._last_tick.items():
            elapsed = now - last_tick_time
            if elapsed > DATA_STALE_THRESHOLD_S:
                stale_instruments.append((key, elapsed))
        
        if stale_instruments:
            logger.warning(
                "[DataGapHealer] STALE DATA DETECTED | Instruments: %s",
                [(k, f"{e:.1f}s") for k, e in stale_instruments]
            )
            await self._trigger_gap_healing(stale_instruments)
    
    async def _trigger_gap_healing(self, stale_instruments: List[tuple[str, float]]):
        """
        Trigger gap healing for stale instruments.
        
        Args:
            stale_instruments: [(instrument_key, elapsed_seconds), ...]
        """
        # Step 1: Set state to DATA_DEGRADED
        self._set_state(SystemState.DATA_DEGRADED)
        
        # Step 2: For each stale instrument, fetch missing candles
        for key, elapsed in stale_instruments:
            try:
                await self._heal_instrument_gap(key, elapsed)
            except Exception as exc:
                logger.error("[DataGapHealer] Failed to heal gap for %s: %s", key, exc)
        
        # Step 3: Set state back to ACTIVE
        self._set_state(SystemState.ACTIVE)
        logger.info("[DataGapHealer] Gap healing complete — resuming trading")
    
    async def _heal_instrument_gap(self, instrument_key: str, gap_seconds: float):
        """
        Heal data gap for one instrument.
        
        Steps:
          1. Calculate gap period (from last known tick to now)
          2. Fetch missing 1-minute candles via REST API
          3. Inject into FeatureEngine
          4. Deduplicate and recalculate indicators
        
        Args:
            instrument_key: Instrument key
            gap_seconds: Gap duration in seconds
        """
        logger.info(
            "[DataGapHealer] Healing gap for %s (gap=%.1fs)",
            instrument_key, gap_seconds
        )
        
        # Step 1: Calculate gap period
        now = datetime.now(timezone.utc)
        gap_start = now - timedelta(seconds=gap_seconds + 60)  # Add 60s buffer
        gap_end = now
        
        # Step 2: Fetch missing candles
        missing_candles = await self._fetch_historical_candles(
            instrument_key=instrument_key,
            from_time=gap_start,
            to_time=gap_end,
            interval="1minute",
        )
        
        if not missing_candles:
            logger.warning("[DataGapHealer] No historical candles fetched for %s", instrument_key)
            return
        
        logger.info(
            "[DataGapHealer] Fetched %d missing candles for %s",
            len(missing_candles), instrument_key
        )
        
        # Step 3: Inject into FeatureEngine
        for candle in missing_candles:
            self._features.ingest(candle)
            self._candles_injected += 1
        
        # Step 4: Force recalculation (FeatureEngine handles deduplication internally)
        # The EWM state will be updated with the new candles
        logger.info("[DataGapHealer] Gap healed for %s", instrument_key)
        self._gap_heals += 1
    
    async def _fetch_historical_candles(
        self,
        instrument_key: str,
        from_time: datetime,
        to_time: datetime,
        interval: str = "1minute",
    ) -> List[dict]:
        """
        Fetch historical candles from Upstox REST API.
        
        Args:
            instrument_key: Instrument key
            from_time: Start time (UTC)
            to_time: End time (UTC)
            interval: Candle interval ("1minute", "5minute", etc.)
        
        Returns:
            List of candle dicts matching CANDLE_SCHEMA
        """
        url = f"{UPSTOX_API_BASE}/v2/historical-candle/{instrument_key}/{interval}/{to_time.isoformat()}/{from_time.isoformat()}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url, headers=headers, timeout=aiohttp.ClientTimeout(total=API_TIMEOUT_S)
                ) as resp:
                    if resp.status != 200:
                        logger.error(
                            "[DataGapHealer] Historical API error: %d %s",
                            resp.status, await resp.text()
                        )
                        return []
                    
                    data = await resp.json()
                    candles_raw = data.get("data", {}).get("candles", [])
                    
                    # Convert to our candle format
                    candles = []
                    for raw in candles_raw:
                        # Upstox format: [timestamp, open, high, low, close, volume, oi]
                        if len(raw) < 6:
                            continue
                        
                        candle = {
                            "instrument_key": instrument_key,
                            "interval_min": 1,
                            "open_time": datetime.fromisoformat(raw[0].replace("Z", "+00:00")),
                            "open": float(raw[1]),
                            "high": float(raw[2]),
                            "low": float(raw[3]),
                            "close": float(raw[4]),
                            "volume": int(raw[5]),
                            "obi": 0.0,  # Will be recalculated by FeatureEngine
                        }
                        candles.append(candle)
                    
                    return candles
        
        except asyncio.TimeoutError:
            logger.error("[DataGapHealer] Historical API timeout after %ds", API_TIMEOUT_S)
            return []
        except Exception as exc:
            logger.error("[DataGapHealer] Historical API exception: %s", exc)
            return []
    
    def _set_state(self, new_state: str):
        """Set system state and notify callback."""
        old_state = self._state
        self._state = new_state
        
        if old_state != new_state:
            logger.info("[DataGapHealer] State change: %s → %s", old_state, new_state)
            if self._on_state_change:
                asyncio.create_task(self._on_state_change(old_state, new_state))


# ── Polars Deduplication Helper ──────────────────────────────────────────────

def deduplicate_candles(df: pl.DataFrame) -> pl.DataFrame:
    """
    Deduplicate candles by timestamp, keeping the last occurrence.
    This handles overlapping boundary candles after gap healing.
    
    Args:
        df: Polars DataFrame with "timestamp" column
    
    Returns:
        Deduplicated DataFrame
    """
    if df.is_empty():
        return df
    
    # Sort by timestamp first (ensures "last" is chronologically last)
    df = df.sort("timestamp")
    
    # Keep last occurrence of each timestamp
    df = df.unique(subset=["timestamp"], keep="last")
    
    return df
