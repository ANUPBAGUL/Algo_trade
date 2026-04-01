"""
execution/position_monitor.py
------------------------------
Fix 1: Event-Driven Position Monitor (The Shield).

The missing piece that makes the system production-grade. Without this,
an open position has no automated exit — it stays open until manually closed.

Architecture:
  - Runs as a persistent asyncio.Task alongside the WebSocket.
  - Maintains a shared dict `current_prices` updated on every tick.
  - On every price update, checks all open positions against their
    stop_loss and target levels.
  - On breach: executes exit via OrderExecutor, logs to DB, updates RiskManager.

Broker-level safety (pro-tip implemented):
  - For LIVE mode: simultaneously places an OCO-style bracket order
    (SL + target) at entry time so exchange servers hold the risk,
    not our local Python process.
  - For PAPER mode: the monitor loop handles SL/target in software.

State machine per position:
  OPEN → (price hits SL) → STOP_LOSS_EXIT
  OPEN → (price hits target) → TARGET_EXIT
  OPEN → (session end 15:15 IST) → SESSION_CLOSE

Usage:
    monitor = PositionMonitor(executor, db_manager, risk_manager)
    asyncio.create_task(monitor.run())          # start alongside WebSocket
    monitor.register(instrument_key, signal)    # called after every entry
    monitor.update_price(instrument_key, ltp)   # called on every WS tick
"""

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Optional

from database.db_manager import DBManager
from execution.risk_manager import RiskManager

logger = logging.getLogger(__name__)

IST_OFFSET       = timedelta(hours=5, minutes=30)
SESSION_END_IST  = (15, 15)   # 15:15 IST — force-close all intraday positions
MONITOR_SLEEP_S  = 0.1        # check every 100ms — fast enough, not CPU-heavy


@dataclass
class OpenPosition:
    """Tracks one live position with its risk levels."""
    instrument_key: str
    side:           str       # BUY | SELL
    quantity:       int
    entry_price:    float
    stop_loss:      float
    target:         float
    entry_time:     datetime  = field(default_factory=lambda: datetime.now(timezone.utc))
    current_price:  float     = 0.0


class PositionMonitor:
    """
    Async position monitor. Runs as a background task.

    Shared state:
        _positions:      {instrument_key: OpenPosition}
        _current_prices: {instrument_key: float}  — updated by WS tick handler

    Both dicts are accessed from the WS coroutine (writes) and the monitor
    loop (reads). Since Python's GIL protects dict operations, no lock needed
    for simple get/set on CPython.
    """

    def __init__(
        self,
        executor,           # OrderExecutor — circular import avoided via type hint
        db:      Optional[DBManager]   = None,
        risk:    Optional[RiskManager] = None,
    ):
        self._executor  = executor
        self._db        = db
        self._risk      = risk
        self._positions: dict[str, OpenPosition] = {}
        self._current_prices: dict[str, float]   = {}
        self._running   = False
        self._lock      = threading.RLock()  # FIX: Thread-safe lock for Flask access

    # ── Public API ────────────────────────────────────────────────────────────

    def register(
        self,
        instrument_key: str,
        side:           str,
        quantity:       int,
        entry_price:    float,
        stop_loss:      float,
        target:         float,
    ):
        """
        Register a new open position for monitoring.
        Called immediately after a successful order placement.
        """
        pos = OpenPosition(
            instrument_key=instrument_key,
            side=side,
            quantity=quantity,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target=target,
            current_price=entry_price,
        )
        with self._lock:  # FIX: Protect dict write from Flask thread
            self._positions[instrument_key] = pos
        logger.info(
            "[Monitor] Registered %s %s x%d | SL=%.2f T=%.2f",
            side, instrument_key, quantity, stop_loss, target,
        )

    def update_price(self, instrument_key: str, ltp: float):
        """
        Called on every WebSocket tick. Updates current price for all monitors.
        O(1) — just a dict write.
        """
        self._current_prices[instrument_key] = ltp
        with self._lock:  # FIX: Protect dict read from Flask thread
            pos = self._positions.get(instrument_key)
            if pos:
                pos.current_price = ltp

    def deregister(self, instrument_key: str):
        """Remove a position from monitoring (called after exit)."""
        with self._lock:  # FIX: Protect dict write from Flask thread
            self._positions.pop(instrument_key, None)

    def get_open_positions(self) -> dict:
        """Returns snapshot of all monitored positions for dashboard."""
        with self._lock:  # FIX: Protect dict iteration from Flask thread
            return {
                k: {
                    "side":          p.side,
                    "quantity":      p.quantity,
                    "entry_price":   p.entry_price,
                    "current_price": p.current_price,
                    "stop_loss":     p.stop_loss,
                    "target":        p.target,
                    "unrealised_pnl": round(
                        (p.current_price - p.entry_price) * p.quantity
                        if p.side == "BUY"
                        else (p.entry_price - p.current_price) * p.quantity,
                        2,
                    ),
                }
                for k, p in self._positions.items()
            }

    # ── Monitor Loop ──────────────────────────────────────────────────────────

    async def run(self):
        """
        Main monitor loop. Runs as asyncio.Task.
        Checks every MONITOR_SLEEP_S seconds for SL/target breach or session end.
        """
        self._running = True
        logger.info("[Monitor] Position monitor started.")
        
        last_reconcile = time.monotonic()

        while self._running:
            await asyncio.sleep(MONITOR_SLEEP_S)
            
            # Broker Reconciliation Loop (Every 60s)
            now = time.monotonic()
            if now - last_reconcile >= 60.0:
                last_reconcile = now
                asyncio.create_task(self._reconcile_broker())

            with self._lock:  # FIX: Protect dict access in monitor loop
                if not self._positions:
                    continue
                
                # Create snapshot to avoid holding lock during async operations
                positions_snapshot = list(self._positions.items())

            now_ist = datetime.now(timezone.utc) + IST_OFFSET

            # Session end force-close (15:15 IST)
            if (now_ist.hour, now_ist.minute) >= SESSION_END_IST:
                await self._close_all_session_end()
                continue

            # Check each position
            for key, pos in positions_snapshot:
                if not pos or pos.current_price == 0:
                    continue

                exit_reason = self._check_exit(pos)
                if exit_reason:
                    await self._execute_exit(pos, exit_reason)

    async def _reconcile_broker(self):
        """Active Ghost Fleet Mitigation: Pull state from broker and diff against local."""
        if not hasattr(self._executor, 'get_live_positions') or getattr(self._executor, '_paper', False) or getattr(self._executor, '_mock_mode', False):
            return
            
        try:
            live_positions = await self._executor.get_live_positions()
            broker_open = {p.instrument_token: p.quantity for p in live_positions}
            
            # 1. Check for rogue positions (exist on broker, not locally)
            for b_key, b_qty in broker_open.items():
                local_pos = self._positions.get(b_key)
                if not local_pos:
                    logger.critical("[RECONCILIATION] Ghost position from broker: %s (%d)! Force liquidating.", b_key, b_qty)
                    await self._executor.force_liquidate(b_key, b_qty, "GHOST_POSITION_DETECTED")
                    continue
                
                # 2. Check for quantity mismatches
                local_qty = local_pos.quantity if local_pos.side == "BUY" else -local_pos.quantity
                if local_qty != b_qty:
                    logger.critical("[RECONCILIATION] State mismatch for %s (Broker: %d vs Local: %d)! Force liquidating.", b_key, b_qty, local_qty)
                    await self._executor.force_liquidate(b_key, b_qty, "STATE_MISMATCH_KILL")
                    self.deregister(b_key)
                    
            # 3. Check for dead/phantom positions (exist locally, not on broker)
            for l_key in list(self._positions.keys()):
                if l_key not in broker_open:
                    logger.warning("[RECONCILIATION] Local phantom position %s does not exist on broker. Purging local state.", l_key)
                    self.deregister(l_key)
                    
        except Exception as exc:
            logger.error("[Monitor] Broker reconciliation failed: %s", exc)

    def stop(self):
        self._running = False

    # ── Exit Logic ────────────────────────────────────────────────────────────

    def _check_exit(self, pos: OpenPosition) -> Optional[str]:
        """
        Returns exit reason string if SL or target is hit, else None.

        BUY position:
          SL hit    → price <= stop_loss
          Target hit → price >= target
        SELL (short) position:
          SL hit    → price >= stop_loss
          Target hit → price <= target
        """
        ltp = pos.current_price

        if pos.side == "BUY":
            if ltp <= pos.stop_loss:
                return "STOP_LOSS_HIT"
            if ltp >= pos.target:
                return "TARGET_HIT"
        else:  # SELL / short
            if ltp >= pos.stop_loss:
                return "STOP_LOSS_HIT"
            if ltp <= pos.target:
                return "TARGET_HIT"

        return None

    async def _execute_exit(self, pos: OpenPosition, reason: str):
        """Close one position and record the result."""
        key = pos.instrument_key
        ltp = pos.current_price

        logger.info(
            "[Monitor] EXIT %s %s x%d @ %.2f | reason=%s",
            pos.side, key, pos.quantity, ltp, reason,
        )

        # Remove from monitoring first to prevent double-exit
        self.deregister(key)

        try:
            if self._executor._paper:
                # Paper mode: close via VirtualPortfolio
                result = await self._executor.close_paper_position(key, ltp)
                if result and self._db:
                    exit_side = "SELL" if pos.side == "BUY" else "BUY"
                    await self._db.log_signal(
                        technicals={
                            "instrument_key": key,
                            "close": ltp,
                            "vwap": 0, "rsi_14": 0, "atr_14": 0,
                            "buy_pressure": 0, "obi": 0, "poc_price": 0,
                        },
                        ai_context={"is_trap_probability": 0, "recommended_stance": "Exit",
                                    "confidence_score": 100, "reasoning": reason},
                        final_action=exit_side,
                        quantity=pos.quantity,
                        reason=f"Auto-exit: {reason}",
                        is_paper_trade=True,
                        paper_trade_result=result,
                    )
                    if self._risk and result.get("net_pnl") is not None:
                        self._risk.record_trade_pnl(result["net_pnl"])
                        logger.info(
                            "[Monitor] Trade closed | net_pnl=Rs.%.2f | reason=%s",
                            result["net_pnl"], reason,
                        )
            else:
                # Live mode: place market order via executor
                exit_side = "SELL" if pos.side == "BUY" else "BUY"
                await self._executor._place_protected_order(
                    instrument_key=key,
                    side=exit_side,
                    quantity=pos.quantity,
                    current_price=ltp,
                    best_bid=ltp,
                    best_ask=ltp,
                )

        except Exception as exc:
            logger.error("[Monitor] Exit failed for %s: %s", key, exc)
            # Re-register so we try again on next tick
            self._positions[key] = pos

    async def _close_all_session_end(self):
        """Force-close all positions at 15:15 IST (intraday MIS auto-square-off)."""
        if not self._positions:
            return
        logger.warning("[Monitor] SESSION END — force-closing %d positions.", len(self._positions))
        for key in list(self._positions.keys()):
            pos = self._positions.get(key)
            if pos:
                await self._execute_exit(pos, "SESSION_END_SQUAREOFF")
