"""
core/websocket_client.py
------------------------
Pillar 1: Upstox WebSocket V3 client.

Responsibilities:
  - Authenticate and maintain a persistent WS connection to Upstox V3 feed.
  - Decode protobuf-encoded market data ticks.
  - Aggregate raw ticks into 1-min and 5-min OHLCV candles using Polars.
  - Maintain Order Book Imbalance (OBI) metric per instrument.
  - Expose an asyncio.Queue so downstream consumers (AI engine, feature engine)
    receive candle-close events without blocking the data stream.
  - Trigger the Kill Switch on latency breach or repeated WS errors.

Threading model:
  - Single asyncio event loop.
  - WS receive loop runs as a Task; candle aggregation runs as a separate Task.
  - Downstream consumers attach to `candle_queue` (asyncio.Queue).

Usage:
    client = UpstoxWSClient(access_token, instrument_keys)
    asyncio.run(client.start())
"""

import asyncio
import json
import time
import logging
import struct
from datetime import datetime, timezone
from typing import Optional

import polars as pl
import websockets
from websockets.exceptions import ConnectionClosedError, WebSocketException

# Upstox protobuf generated module (V3 feed uses MarketDataFeedV3_pb2)
try:
    from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as pb
    from google.protobuf import json_format as _json_format
    _PROTO_AVAILABLE = True
except ImportError:
    _PROTO_AVAILABLE = False
    logging.warning("Protobuf module not found — falling back to JSON mode (limited fields).")

from config.settings import (
    UPSTOX_WS_URL,
    MAX_API_LATENCY_MS,
    MAX_CONSECUTIVE_WS_ERRORS,
    CANDLE_INTERVALS_MIN,
)
from core.depth_decoder import decode_protobuf_tick, decode_json_tick

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)


# ── Data Structures ───────────────────────────────────────────────────────────

# Schema for the raw tick buffer (one row per tick)
TICK_SCHEMA = {
    "instrument_key": pl.Utf8,
    "timestamp": pl.Datetime("ms", "UTC"),
    "ltp": pl.Float64,
    "volume": pl.Int64,
    "best_bid": pl.Float64,
    "best_ask": pl.Float64,
}

# Schema for aggregated candles
CANDLE_SCHEMA = {
    "instrument_key": pl.Utf8,
    "interval_min": pl.Int32,
    "open_time": pl.Datetime("ms", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Int64,
    "obi": pl.Float64,   # Order Book Imbalance = (bid_vol - ask_vol) / (bid_vol + ask_vol)
}


# ── Candle Aggregator ─────────────────────────────────────────────────────────

class CandleAggregator:
    """
    Maintains a rolling tick buffer per (instrument, interval) and emits closed candles.
    Each interval has its own independent buffer so shorter intervals don't prune
    data still needed by longer intervals.

    OBI (Order Book Imbalance):
        Approximated per-candle as mean((best_bid - best_ask) / (best_bid + best_ask)).
        Positive OBI → buy pressure; Negative → sell pressure.
    """

    def __init__(self, intervals: list[int]):
        self.intervals = intervals  # e.g. [1, 5]
        # {(instrument_key, interval): list[dict]} — independent buffer per interval
        self._tick_buffer: dict[tuple, list[dict]] = {}
        # {(instrument_key, interval): datetime} — current candle open time
        self._candle_open: dict[tuple, Optional[datetime]] = {}

    def ingest(self, tick: dict) -> list[dict]:
        """
        Add a tick and return a list of closed candle dicts (may be empty).
        Each returned dict matches CANDLE_SCHEMA.
        """
        key = tick["instrument_key"]
        closed = []
        for interval in self.intervals:
            buf_key = (key, interval)
            self._tick_buffer.setdefault(buf_key, []).append(tick)
            candle = self._try_close(buf_key, key, interval, tick["timestamp"])
            if candle:
                closed.append(candle)
        return closed

    def _try_close(self, buf_key: tuple, key: str, interval: int, now: datetime) -> Optional[dict]:
        """Close a candle if the current tick crosses a candle boundary."""
        ticks = self._tick_buffer.get(buf_key, [])
        if not ticks:
            return None

        candle_open = _floor_to_interval(now, interval)
        prev_open = self._candle_open.get(buf_key)

        if prev_open is None:
            self._candle_open[buf_key] = candle_open
            return None

        if candle_open <= prev_open:
            return None  # still inside the same candle

        # Boundary crossed → close the previous candle from buffered ticks
        candle_ticks = [t for t in ticks if _floor_to_interval(t["timestamp"], interval) == prev_open]
        if not candle_ticks:
            self._candle_open[buf_key] = candle_open
            return None

        df = pl.DataFrame(candle_ticks, schema=TICK_SCHEMA)
        obi = _compute_obi(df)

        candle = {
            "instrument_key": key,
            "interval_min": interval,
            "open_time": prev_open,
            "open": df["ltp"][0],
            "high": df["ltp"].max(),
            "low": df["ltp"].min(),
            "close": df["ltp"][-1],
            "volume": df["volume"].max() - df["volume"][0],  # cumulative vol delta
            "obi": obi,
        }

        # Prune only ticks older than the new candle open for this interval's buffer
        self._tick_buffer[buf_key] = [t for t in ticks if t["timestamp"] >= candle_open]
        self._candle_open[buf_key] = candle_open
        return candle


def _floor_to_interval(dt: datetime, interval_min: int) -> datetime:
    """Floor a datetime to the nearest candle interval boundary."""
    total_seconds = int(dt.timestamp())
    interval_seconds = interval_min * 60
    floored = (total_seconds // interval_seconds) * interval_seconds
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def _compute_obi(df: pl.DataFrame) -> float:
    """Order Book Imbalance averaged over all ticks in the candle."""
    spread = df["best_bid"] + df["best_ask"]
    # Avoid division by zero
    valid = spread.filter(spread > 0)
    if valid.is_empty():
        return 0.0
    diff = (df["best_bid"] - df["best_ask"]).filter(spread > 0)
    return float((diff / valid).mean())


# ── WebSocket Client ──────────────────────────────────────────────────────────

class UpstoxWSClient:
    """
    Upstox WebSocket V3 streaming client.

    Args:
        access_token:     OAuth2 access token from Upstox.
        instrument_keys:  List of Upstox instrument keys to subscribe.
        candle_queue:     asyncio.Queue where closed candle dicts are pushed.
                          Downstream consumers (AI engine etc.) await this queue.
        on_kill:          Optional async callback invoked when kill switch fires.
        state_reconciler: Optional StateReconciler instance for in-flight order cleanup.
    """

    def __init__(
        self,
        access_token: str,
        instrument_keys: list[str],
        candle_queue: Optional[asyncio.Queue] = None,
        on_kill: Optional[callable] = None,
        state_reconciler = None,
    ):
        self.access_token = access_token
        self.instrument_keys = instrument_keys
        self.candle_queue: asyncio.Queue = candle_queue or asyncio.Queue()
        self.on_kill = on_kill
        self.state_reconciler = state_reconciler

        self._aggregator = CandleAggregator(CANDLE_INTERVALS_MIN)
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._running = False
        self._error_count = 0
        self._last_recv_ts: float = 0.0

    # ── Public API ────────────────────────────────────────────────────────────

    async def start(self):
        """Entry point. Connects and runs until stopped or kill switch fires."""
        self._running = True
        logger.info("Starting Upstox WS client for %d instruments.", len(self.instrument_keys))
        await asyncio.gather(
            self._connect_loop(),
            self._latency_watchdog(),
        )

    async def stop(self):
        """Graceful shutdown."""
        self._running = False
        if self._ws:
            await self._ws.close()
        logger.info("WS client stopped.")

    # ── Connection Loop ───────────────────────────────────────────────────────

    async def _connect_loop(self):
        """Reconnect with exponential backoff on transient errors."""
        backoff = 1
        while self._running:
            try:
                await self._run_session()
                backoff = 1  # reset on clean exit
            except (ConnectionClosedError, WebSocketException, OSError) as exc:
                self._error_count += 1
                logger.warning("WS error #%d: %s", self._error_count, exc)
                if self._error_count >= MAX_CONSECUTIVE_WS_ERRORS:
                    await self._kill("Max consecutive WS errors reached.")
                    return
                await asyncio.sleep(min(backoff, 30))
                backoff *= 2
            except asyncio.CancelledError:
                break

    async def _run_session(self):
        """Open one WS session: authenticate, subscribe, receive ticks."""
        headers = {"Authorization": f"Bearer {self.access_token}"}
        async with websockets.connect(UPSTOX_WS_URL, additional_headers=headers) as ws:
            self._ws = ws
            self._error_count = 0
            logger.info("WS connected.")
            await self._subscribe(ws)
            async for raw in ws:
                self._last_recv_ts = time.monotonic()
                messages = self._decode_message(raw)
                for msg in messages:
                    if msg.get("type") == "order_update":
                        await self._handle_order_update(msg)
                    elif msg.get("type") == "tick":
                        await self.candle_queue.put(msg["data"])

    async def _subscribe(self, ws):
        """Send subscription message for all instruments in full mode.
        V3 API requires subscription sent as binary frame."""
        payload = json.dumps({
            "guid": f"sub_{int(time.time())}",
            "method": "sub",
            "data": {
                "mode": "full",
                "instrumentKeys": self.instrument_keys,
            },
        }).encode("utf-8")  # V3 requires binary frame
        await ws.send(payload)
        logger.info("Subscribed to: %s", self.instrument_keys)

    # ── Message Decoding ──────────────────────────────────────────────────────

    def _decode_message(self, raw) -> list[dict]:
        """
        Decode a raw WS message into a list of normalised message dicts.
        V3 feed sends protobuf binary with multiple instruments per message.
        Returns list of {"type": "tick", "data": tick_dict} dicts.
        """
        results = []
        try:
            # Text frames = order updates
            if not isinstance(raw, bytes):
                msg = json.loads(raw)
                if "order_id" in msg or "status" in msg:
                    return [{"type": "order_update", "data": msg}]
                return []

            # Binary frames = protobuf market data (V3)
            if not _PROTO_AVAILABLE:
                return []

            feed = pb.FeedResponse()
            feed.ParseFromString(raw)
            data_dict = _json_format.MessageToDict(feed)

            # Skip non-data messages (market_info, etc.)
            msg_type = data_dict.get("type", "")
            if msg_type == "market_info":
                return []

            feeds = data_dict.get("feeds", {})
            for key, feed_data in feeds.items():
                tick = decode_json_tick(feed_data, key)
                if tick:
                    results.append({"type": "tick", "data": tick})
        except Exception as exc:
            logger.debug("Message decode error: %s", exc)
        return results

    # ── Latency Watchdog ──────────────────────────────────────────────────────

    async def _latency_watchdog(self):
        """
        Polls every second. If no tick received within MAX_API_LATENCY_MS,
        fires the kill switch.
        """
        await asyncio.sleep(5)  # grace period on startup
        while self._running:
            await asyncio.sleep(1)
            if self._last_recv_ts == 0:
                continue
            elapsed_ms = (time.monotonic() - self._last_recv_ts) * 1000
            if elapsed_ms > MAX_API_LATENCY_MS:
                await self._kill(f"Latency breach: {elapsed_ms:.0f}ms > {MAX_API_LATENCY_MS}ms")
                return

    # ── Order Update Handler ──────────────────────────────────────────────────

    async def _handle_order_update(self, msg: dict):
        """
        Handle order confirmation/update messages from WebSocket.
        Clears in-flight orders in StateReconciler when fills are confirmed.
        """
        try:
            data = msg.get("data", {})
            order_id = data.get("order_id")
            status = data.get("status", "").upper()
            instrument_key = data.get("instrument_token", "")
            
            # Clear in-flight on COMPLETE or REJECTED
            if status in ("COMPLETE", "REJECTED", "CANCELLED") and instrument_key:
                if self.state_reconciler:
                    self.state_reconciler.clear_in_flight(instrument_key)
                    logger.info(
                        "[WS] Order %s %s — cleared in-flight for %s",
                        order_id, status, instrument_key
                    )
        except Exception as exc:
            logger.error("Order update handler error: %s", exc)

    # ── Kill Switch ───────────────────────────────────────────────────────────

    async def _kill(self, reason: str):
        """
        Systemic Kill Switch.
        Stops the client and invokes the on_kill callback (which should
        flatten all open positions via the execution layer).
        """
        logger.critical("KILL SWITCH TRIGGERED — %s", reason)
        self._running = False
        if self._ws:
            await self._ws.close()
        if self.on_kill:
            await self.on_kill(reason)
