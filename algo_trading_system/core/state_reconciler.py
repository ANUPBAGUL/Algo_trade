"""
core/state_reconciler.py
-------------------------
Mandate 1: The Advanced State Reconciler (3-Way Match)

Prevents "Ghost Positions" without triggering the "Ping-Pong of Death".

Architecture:
  Every 60 seconds, query Upstox REST API for live positions.
  Compare: Broker State vs Expected State (Local + In-Flight Orders).
  If mismatch detected → 3-second debounce → re-query → flatten rogue quantity.

3-Way Match Logic:
  Expected State = Local State + In-Flight Orders
  If Broker State != Expected State:
    1. Suspend AI trading
    2. Wait 3 seconds (debounce)
    3. Re-query broker
    4. If mismatch persists → execute market order to flatten delta
    5. Log critical alert

Thread Safety:
  - in_flight_orders: asyncio-safe dict (single event loop, no locks needed)
  - Local state accessed via PositionMonitor (already thread-safe)

Tag Filtering:
  Only reconcile positions with tag="AI_BOT_V1" to ignore manual trades.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Optional, Dict

import aiohttp

from config.settings import UPSTOX_ACCESS_TOKEN, PAPER_TRADING_MODE

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
RECONCILE_INTERVAL_S = 60      # Check every 60 seconds
DEBOUNCE_DELAY_S = 3           # Wait 3 seconds before re-query
API_TIMEOUT_S = 10.0           # Timeout for REST calls
BOT_TAG = "AI_BOT_V1"          # Filter positions by this tag
UPSTOX_API_BASE = "https://api.upstox.com"


@dataclass
class PositionState:
    """Represents a position state (local or broker)."""
    instrument_key: str
    quantity: int          # Positive = long, negative = short
    avg_price: float
    tag: Optional[str] = None


class StateReconciler:
    """
    Advanced State Reconciler with 3-way match.
    
    Runs as a background asyncio task, queries broker every 60 seconds,
    and reconciles against local state + in-flight orders.
    
    Usage:
        reconciler = StateReconciler(
            access_token=UPSTOX_ACCESS_TOKEN,
            position_monitor=monitor,
            order_executor=executor,
        )
        asyncio.create_task(reconciler.run())
    """
    
    def __init__(
        self,
        access_token: str,
        position_monitor,      # PositionMonitor instance
        order_executor,        # OrderExecutor instance
        on_critical_mismatch: Optional[callable] = None,
    ):
        self._token = access_token
        self._monitor = position_monitor
        self._executor = order_executor
        self._on_critical = on_critical_mismatch
        
        # In-flight orders: {instrument_key: quantity}
        # Positive = BUY order sent, negative = SELL order sent
        self._in_flight: Dict[str, int] = {}
        
        self._running = False
        self._suspended = False  # Set to True during debounce
        
        # Metrics
        self._reconcile_count = 0
        self._mismatch_count = 0
        self._ghost_kills = 0
    
    # ── Public API ────────────────────────────────────────────────────────────
    
    def register_in_flight(self, instrument_key: str, side: str, quantity: int):
        """
        Register an order that was sent but not yet confirmed by WebSocket.
        Call this immediately after placing an order.
        
        Args:
            instrument_key: Instrument key
            side: "BUY" or "SELL"
            quantity: Number of shares
        """
        delta = quantity if side == "BUY" else -quantity
        current = self._in_flight.get(instrument_key, 0)
        self._in_flight[instrument_key] = current + delta
        logger.debug(
            "[Reconciler] In-flight registered: %s %s x%d (total in-flight: %d)",
            side, instrument_key, quantity, self._in_flight[instrument_key]
        )
    
    def clear_in_flight(self, instrument_key: str):
        """
        Clear in-flight orders for an instrument (call after WebSocket confirms fill).
        """
        if instrument_key in self._in_flight:
            del self._in_flight[instrument_key]
            logger.debug("[Reconciler] In-flight cleared: %s", instrument_key)
    
    def is_suspended(self) -> bool:
        """Returns True if reconciler has suspended trading due to mismatch."""
        return self._suspended
    
    def get_metrics(self) -> dict:
        """Returns reconciliation metrics for dashboard."""
        return {
            "reconcile_count": self._reconcile_count,
            "mismatch_count": self._mismatch_count,
            "ghost_kills": self._ghost_kills,
            "in_flight_orders": len(self._in_flight),
            "suspended": self._suspended,
        }
    
    # ── Main Loop ─────────────────────────────────────────────────────────────
    
    async def run(self):
        """
        Main reconciliation loop. Runs as asyncio.Task.
        Queries broker every 60 seconds and performs 3-way match.
        """
        self._running = True
        logger.info("[Reconciler] State reconciler started (interval=%ds)", RECONCILE_INTERVAL_S)
        
        await asyncio.sleep(30)  # Grace period on startup
        
        while self._running:
            try:
                await asyncio.sleep(RECONCILE_INTERVAL_S)
                await self._reconcile_cycle()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("[Reconciler] Reconcile cycle error: %s", exc)
    
    def stop(self):
        """Stop the reconciler loop."""
        self._running = False
    
    # ── Reconciliation Logic ──────────────────────────────────────────────────
    
    async def _reconcile_cycle(self):
        """
        One reconciliation cycle:
          1. Fetch broker positions
          2. Build expected state (local + in-flight)
          3. Compare
          4. If mismatch → debounce → re-query → flatten delta
        """
        self._reconcile_count += 1
        logger.debug("[Reconciler] Cycle #%d starting", self._reconcile_count)
        
        # Paper mode: no broker positions to reconcile against
        if PAPER_TRADING_MODE:
            logger.debug("[Reconciler] Paper mode — skipping broker query")
            return
        
        # Step 1: Fetch broker positions
        broker_positions = await self._fetch_broker_positions()
        if broker_positions is None:
            logger.warning("[Reconciler] Failed to fetch broker positions — skipping cycle")
            return
        
        # Step 2: Build expected state
        expected_positions = self._build_expected_state()
        
        # Step 3: Compare
        mismatches = self._find_mismatches(broker_positions, expected_positions)
        
        if not mismatches:
            logger.debug("[Reconciler] No mismatches detected")
            return
        
        # Step 4: Mismatch detected → debounce
        self._mismatch_count += 1
        logger.warning(
            "[Reconciler] MISMATCH DETECTED | Count: %d | Mismatches: %s",
            self._mismatch_count, mismatches
        )
        
        await self._handle_mismatch(mismatches)
    
    async def _fetch_broker_positions(self) -> Optional[Dict[str, PositionState]]:
        """
        Fetch live positions from Upstox REST API.
        Returns: {instrument_key: PositionState} or None on error.
        """
        url = f"{UPSTOX_API_BASE}/v2/portfolio/positions"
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
                            "[Reconciler] Broker API error: %d %s",
                            resp.status, await resp.text()
                        )
                        return None
                    
                    data = await resp.json()
                    positions = data.get("data", [])
                    
                    # Filter by tag and build dict
                    result = {}
                    for pos in positions:
                        tag = pos.get("tag", "")
                        if tag != BOT_TAG:
                            continue  # Ignore manual trades
                        
                        key = pos.get("instrument_token", "")
                        qty = int(pos.get("quantity", 0))
                        avg = float(pos.get("average_price", 0))
                        
                        if qty != 0:  # Only track non-zero positions
                            result[key] = PositionState(
                                instrument_key=key,
                                quantity=qty,
                                avg_price=avg,
                                tag=tag,
                            )
                    
                    logger.debug(
                        "[Reconciler] Fetched %d broker positions (tag=%s)",
                        len(result), BOT_TAG
                    )
                    return result
        
        except asyncio.TimeoutError:
            logger.error("[Reconciler] Broker API timeout after %ds", API_TIMEOUT_S)
            return None
        except Exception as exc:
            logger.error("[Reconciler] Broker API exception: %s", exc)
            return None
    
    def _build_expected_state(self) -> Dict[str, PositionState]:
        """
        Build expected state = local state + in-flight orders.
        Returns: {instrument_key: PositionState}
        """
        expected = {}
        
        # Get local positions from PositionMonitor
        local_positions = self._monitor.get_open_positions()
        
        for key, pos_data in local_positions.items():
            qty = pos_data["quantity"]
            if pos_data["side"] == "SELL":
                qty = -qty  # Short position
            
            expected[key] = PositionState(
                instrument_key=key,
                quantity=qty,
                avg_price=pos_data["entry_price"],
            )
        
        # Add in-flight orders
        for key, in_flight_qty in self._in_flight.items():
            if key in expected:
                expected[key].quantity += in_flight_qty
            else:
                expected[key] = PositionState(
                    instrument_key=key,
                    quantity=in_flight_qty,
                    avg_price=0.0,  # Unknown until filled
                )
        
        logger.debug(
            "[Reconciler] Expected state: %d positions (local=%d, in-flight=%d)",
            len(expected), len(local_positions), len(self._in_flight)
        )
        return expected
    
    def _find_mismatches(
        self,
        broker: Dict[str, PositionState],
        expected: Dict[str, PositionState],
    ) -> Dict[str, tuple[int, int]]:
        """
        Compare broker vs expected state.
        Returns: {instrument_key: (broker_qty, expected_qty)} for mismatches.
        """
        mismatches = {}
        
        # Check all expected positions
        for key, exp_pos in expected.items():
            broker_pos = broker.get(key)
            broker_qty = broker_pos.quantity if broker_pos else 0
            
            if broker_qty != exp_pos.quantity:
                mismatches[key] = (broker_qty, exp_pos.quantity)
        
        # Check for ghost positions (exist on broker but not expected)
        for key, broker_pos in broker.items():
            if key not in expected and broker_pos.quantity != 0:
                mismatches[key] = (broker_pos.quantity, 0)
        
        return mismatches
    
    async def _handle_mismatch(self, mismatches: Dict[str, tuple[int, int]]):
        """
        Handle detected mismatches with 3-second debounce.
        
        Args:
            mismatches: {instrument_key: (broker_qty, expected_qty)}
        """
        # Step 1: Suspend AI trading
        self._suspended = True
        logger.critical(
            "[Reconciler] SUSPENDING AI TRADING | Debouncing for %ds",
            DEBOUNCE_DELAY_S
        )
        
        # Step 2: Wait 3 seconds (allow WebSocket to catch up)
        await asyncio.sleep(DEBOUNCE_DELAY_S)
        
        # Step 3: Re-query broker
        broker_positions = await self._fetch_broker_positions()
        if broker_positions is None:
            logger.error("[Reconciler] Re-query failed — cannot reconcile")
            self._suspended = False
            return
        
        # Step 4: Re-check mismatches
        expected_positions = self._build_expected_state()
        persistent_mismatches = self._find_mismatches(broker_positions, expected_positions)
        
        if not persistent_mismatches:
            logger.info("[Reconciler] Mismatch resolved after debounce — resuming")
            self._suspended = False
            return
        
        # Step 5: Persistent mismatch → flatten delta
        logger.critical(
            "[Reconciler] PERSISTENT MISMATCH | Flattening rogue quantities: %s",
            persistent_mismatches
        )
        
        for key, (broker_qty, expected_qty) in persistent_mismatches.items():
            delta = broker_qty - expected_qty
            if delta == 0:
                continue
            
            # Execute market order to flatten delta
            await self._flatten_delta(key, delta)
            self._ghost_kills += 1
        
        # Step 6: Resume trading
        self._suspended = False
        logger.info("[Reconciler] Reconciliation complete — resuming AI trading")
        
        # Step 7: Notify critical handler
        if self._on_critical:
            await self._on_critical("STATE_MISMATCH_RESOLVED", persistent_mismatches)
    
    async def _flatten_delta(self, instrument_key: str, delta: int):
        """
        Execute a market order to flatten the quantity delta.
        
        Args:
            instrument_key: Instrument key
            delta: Quantity delta (positive = need to sell, negative = need to buy)
        """
        side = "SELL" if delta > 0 else "BUY"
        qty = abs(delta)
        
        logger.critical(
            "[Reconciler] FLATTENING DELTA | %s %s x%d (ghost position kill)",
            side, instrument_key, qty
        )
        
        try:
            # Use executor's force_liquidate method (market order)
            await self._executor.force_liquidate(
                instrument_key=instrument_key,
                quantity=delta,
                reason="STATE_RECONCILIATION_KILL"
            )
        except Exception as exc:
            logger.error("[Reconciler] Failed to flatten delta for %s: %s", instrument_key, exc)
