"""
execution/risk_manager.py
--------------------------
Pillar 4 — Risk Management Shield.

Responsibilities:
  - Calculate position size from account balance, risk %, and stop-loss distance.
  - Track intraday realised PnL and trigger the Kill Switch at -5% daily loss.
  - Provide a pre-trade gate: is_trade_allowed() returns False when the kill
    switch has fired or daily loss limit is breached.
  - Calculate realistic net PnL after Indian STT + brokerage fees.

Position sizing formula (fixed fractional):
    risk_amount  = account_balance × risk_pct          (max 2%)
    quantity     = floor(risk_amount / stop_loss_pts)
    max_quantity = floor(account_balance / current_price)  ← capital cap
    final_qty    = min(quantity, max_quantity)

Kill Switch conditions (any one triggers):
  1. Realised daily PnL < -5% of starting balance.
  2. Externally triggered via trigger_kill_switch(reason).
     (WebSocket latency breach calls this from core/websocket_client.py)

Usage:
    rm = RiskManager(account_balance=100_000)
    qty = rm.calculate_position_size(current_price=500, stop_loss_pts=10)
    rm.record_trade_pnl(pnl=250.0)
    if not rm.is_trade_allowed():
        # kill switch fired — do not place orders
"""

import logging
import math
from datetime import date, datetime, timezone
from typing import Optional

from config.settings import (
    ACCOUNT_SIZE_INR,
    RISK_PER_TRADE_PCT,
    SLIPPAGE_BUFFER_PCT,
    STT_PCT,
    BROKERAGE_PER_ORDER,
)

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

MAX_DAILY_LOSS_PCT: float = 0.05      # -5% of starting balance triggers kill switch
MAX_RISK_PER_TRADE_PCT: float = 0.02  # hard cap — cannot be overridden by caller
MIN_QUANTITY: int = 1


class RiskManager:
    """
    Stateful risk manager. One instance per trading session.

    Args:
        account_balance: Starting capital for the session (default from settings).
        on_kill:         Optional sync callback invoked when kill switch fires.
                         Signature: on_kill(reason: str)
    """

    def __init__(
        self,
        account_balance: float = ACCOUNT_SIZE_INR,
        on_kill: Optional[callable] = None,
    ):
        self._starting_balance: float = account_balance
        self._account_balance:  float = account_balance
        self._daily_pnl:        float = 0.0
        self._session_date:     date  = datetime.now(timezone.utc).date()
        self._kill_switch_fired: bool = False
        self._kill_reason:       str  = ""
        self._on_kill = on_kill
        self._trade_count: int = 0

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def account_balance(self) -> float:
        return self._account_balance

    @property
    def daily_pnl(self) -> float:
        return self._daily_pnl

    @property
    def kill_switch_fired(self) -> bool:
        return self._kill_switch_fired

    def is_trade_allowed(self) -> bool:
        """
        Pre-trade gate. Returns False if:
          - Kill switch has been triggered.
          - Daily loss exceeds MAX_DAILY_LOSS_PCT.
          - New calendar day detected (session reset required).
        """
        if self._kill_switch_fired:
            logger.warning("Trade blocked — kill switch active: %s", self._kill_reason)
            return False

        today = datetime.now(timezone.utc).date()
        if today != self._session_date:
            logger.info("New trading day detected — resetting daily PnL tracker.")
            self._reset_session(today)

        loss_pct = abs(min(self._daily_pnl, 0)) / self._starting_balance
        if loss_pct >= MAX_DAILY_LOSS_PCT:
            self.trigger_kill_switch(
                f"Daily loss limit breached: {loss_pct*100:.2f}% >= {MAX_DAILY_LOSS_PCT*100:.0f}%"
            )
            return False

        return True

    def calculate_position_size(
        self,
        current_price: float,
        stop_loss_pts: float,
        risk_pct: float = RISK_PER_TRADE_PCT,
    ) -> int:
        """
        Fixed-fractional position sizing.

        Args:
            current_price: Current LTP of the instrument.
            stop_loss_pts: Distance in ₹ from entry to stop-loss.
            risk_pct:      Fraction of balance to risk (capped at MAX_RISK_PER_TRADE_PCT).

        Returns:
            Integer quantity of shares to trade (minimum 1, 0 if inputs invalid).
        """
        if stop_loss_pts <= 0 or current_price <= 0:
            logger.error("Invalid inputs: price=%.2f sl_pts=%.2f", current_price, stop_loss_pts)
            return 0

        # Hard cap on risk percentage
        effective_risk_pct = min(risk_pct, MAX_RISK_PER_TRADE_PCT)
        risk_amount = self._account_balance * effective_risk_pct

        # Shares based on risk
        qty_by_risk = math.floor(risk_amount / stop_loss_pts)

        # Capital cap: cannot spend more than full balance on one trade
        qty_by_capital = math.floor(self._account_balance / current_price)

        final_qty = max(MIN_QUANTITY, min(qty_by_risk, qty_by_capital))

        logger.info(
            "Position size: qty=%d  risk=₹%.0f  sl_pts=%.2f  price=%.2f",
            final_qty, risk_amount, stop_loss_pts, current_price,
        )
        return final_qty

    def calculate_stop_loss(self, entry_price: float, side: str, atr: float, atr_multiplier: float = 1.5) -> float:
        """
        ATR-based stop-loss price.
        BUY:  stop = entry - (atr × multiplier)
        SELL: stop = entry + (atr × multiplier)
        """
        buffer = atr * atr_multiplier
        if side == "BUY":
            return round(entry_price - buffer, 2)
        return round(entry_price + buffer, 2)

    def calculate_target(self, entry_price: float, side: str, stop_loss_price: float, rr_ratio: float = 2.0) -> float:
        """
        Risk:Reward based target. Default 1:2 R:R.
        """
        risk = abs(entry_price - stop_loss_price)
        if side == "BUY":
            return round(entry_price + risk * rr_ratio, 2)
        return round(entry_price - risk * rr_ratio, 2)

    def calculate_net_pnl(self, entry: float, exit_price: float, qty: int, side: str) -> float:
        """
        Net PnL after Indian STT (on sell leg) + brokerage (both legs).

        STT for intraday equity: 0.025% on sell-side turnover only.
        Brokerage: flat ₹20 per order (Upstox).
        """
        gross_pnl = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
        sell_turnover = exit_price * qty if side == "BUY" else entry * qty
        stt = sell_turnover * STT_PCT
        brokerage = BROKERAGE_PER_ORDER * 2   # entry + exit
        return round(gross_pnl - stt - brokerage, 2)

    def record_trade_pnl(self, pnl: float):
        """
        Update daily PnL after a trade closes.
        Automatically triggers kill switch if daily loss limit is breached.
        """
        self._daily_pnl += pnl
        self._account_balance += pnl
        self._trade_count += 1
        logger.info(
            "Trade PnL recorded: ₹%.2f  |  Daily PnL: ₹%.2f  |  Balance: ₹%.2f",
            pnl, self._daily_pnl, self._account_balance,
        )
        # Check threshold after recording
        self.is_trade_allowed()

    def trigger_kill_switch(self, reason: str):
        """
        Externally callable kill switch (also called by WebSocket latency watchdog).
        Idempotent — safe to call multiple times.
        """
        if self._kill_switch_fired:
            return
        self._kill_switch_fired = True
        self._kill_reason = reason
        logger.critical("RISK KILL SWITCH: %s", reason)
        if self._on_kill:
            self._on_kill(reason)

    def get_session_stats(self) -> dict:
        """Returns a summary dict for dashboard display."""
        return {
            "starting_balance": self._starting_balance,
            "current_balance":  self._account_balance,
            "daily_pnl":        self._daily_pnl,
            "daily_pnl_pct":    round(self._daily_pnl / self._starting_balance * 100, 2),
            "trade_count":      self._trade_count,
            "kill_switch":      self._kill_switch_fired,
            "kill_reason":      self._kill_reason,
        }

    # ── Internal ──────────────────────────────────────────────────────────────

    def _reset_session(self, new_date: date):
        self._session_date  = new_date
        self._daily_pnl     = 0.0
        self._trade_count   = 0
        # Do NOT reset kill switch — requires manual restart
        logger.info("RiskManager session reset for %s", new_date)
