"""
execution/virtual_portfolio.py
-------------------------------
Paper Trading — Virtual Portfolio Engine.

Slippage + Tax model (Upstox Intraday Equity / MIS):
  Uses calculate_real_world_pnl() — the canonical cost function for this system.
  All paper trade PnL MUST flow through this function. Do not bypass it.

  actual_buy  = paper_buy_price  * 1.0005   (0.05% slippage)
  actual_sell = paper_sell_price * 0.9995   (0.05% slippage)
  brokerage   = min(20, buy_turnover  * 0.0005)
              + min(20, sell_turnover * 0.0005)
  stt         = sell_turnover * 0.00025     (sell side only)
  exchange    = total_turnover * 0.0000322
  sebi        = total_turnover * 0.000001
  stamp       = buy_turnover   * 0.00003    (buy side only)
  gst         = (brokerage + exchange + sebi) * 0.18
  net_pnl     = (sell_turnover - buy_turnover) - total_friction

Margin check uses market_price (pre-slippage) — consistent with
RiskManager.calculate_position_size() which also uses market_price.

Usage:
    vp  = VirtualPortfolio(starting_balance=50_000)
    pos = vp.open_position("NSE_EQ|RELIANCE", "BUY", 100, 2900.0)
    vp.update_tick("NSE_EQ|RELIANCE", 2910.0)
    result = vp.close_position("NSE_EQ|RELIANCE", 2910.0)
    # result.net_pnl reflects exact Upstox MIS charges
"""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from config.settings import PAPER_STARTING_BALANCE

logger = logging.getLogger(__name__)


# ── Canonical cost function ───────────────────────────────────────────────────

def calculate_real_world_pnl(
    paper_buy_price: float,
    paper_sell_price: float,
    quantity: int,
) -> dict:
    """
    Calculate net PnL for a completed intraday equity (MIS) round-trip.

    This is the single source of truth for all paper trade cost calculations.
    Reflects exact Upstox charges as of 2024.

    Args:
        paper_buy_price:  Entry price (pre-slippage market price).
        paper_sell_price: Exit price (pre-slippage market price).
        quantity:         Number of shares.

    Returns:
        {
            "net_pnl":        float,  # after all friction
            "fees":           float,  # total friction amount
            "actual_buy":     float,  # slippage-adjusted entry fill
            "actual_sell":    float,  # slippage-adjusted exit fill
            "cost_breakdown": dict,   # itemised fees
        }
    """
    # 1. Slippage (0.05% penalty on both sides)
    actual_buy  = paper_buy_price  * 1.0005
    actual_sell = paper_sell_price * 0.9995

    buy_turnover   = actual_buy  * quantity
    sell_turnover  = actual_sell * quantity
    total_turnover = buy_turnover + sell_turnover

    # 2. Brokerage — lower of Rs.20 or 0.05% per order leg
    total_brokerage = (
        min(20.0, buy_turnover  * 0.0005) +
        min(20.0, sell_turnover * 0.0005)
    )

    # 3. Regulatory taxes
    stt             = sell_turnover  * 0.00025    # sell side only
    exchange_charge = total_turnover * 0.0000322
    sebi_charge     = total_turnover * 0.000001
    stamp_duty      = buy_turnover   * 0.00003    # buy side only
    gst             = (total_brokerage + exchange_charge + sebi_charge) * 0.18

    total_friction = (
        total_brokerage + stt + exchange_charge +
        sebi_charge + stamp_duty + gst
    )

    net_pnl = (sell_turnover - buy_turnover) - total_friction

    return {
        "net_pnl":    round(net_pnl, 4),
        "fees":       round(total_friction, 4),
        "actual_buy": round(actual_buy, 4),
        "actual_sell":round(actual_sell, 4),
        "cost_breakdown": {
            "brokerage":       round(total_brokerage, 4),
            "stt":             round(stt, 4),
            "exchange_charge": round(exchange_charge, 4),
            "sebi_charge":     round(sebi_charge, 4),
            "stamp_duty":      round(stamp_duty, 4),
            "gst":             round(gst, 4),
            "total":           round(total_friction, 4),
        },
    }


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class VirtualPosition:
    instrument_key: str
    side:           str       # "BUY" | "SELL"
    quantity:       int
    entry_price:    float     # raw market price at entry (pre-slippage)
    entry_time:     datetime  = field(default_factory=lambda: datetime.now(timezone.utc))
    current_price:  float     = 0.0
    unrealised_pnl: float     = 0.0

    def update_price(self, ltp: float):
        """Refresh unrealised PnL from latest tick (approximate, pre-cost)."""
        self.current_price = ltp
        if self.side == "BUY":
            self.unrealised_pnl = (ltp - self.entry_price) * self.quantity
        else:
            self.unrealised_pnl = (self.entry_price - ltp) * self.quantity


@dataclass
class TradeResult:
    instrument_key: str
    side:           str
    quantity:       int
    entry_price:    float     # raw market price (pre-slippage)
    exit_price:     float     # raw market price (pre-slippage)
    actual_buy:     float     # slippage-adjusted fill (from cost fn)
    actual_sell:    float     # slippage-adjusted fill (from cost fn)
    gross_pnl:      float     # (exit - entry) * qty, no costs
    total_costs:    float     # total friction from calculate_real_world_pnl
    net_pnl:        float     # from calculate_real_world_pnl
    cost_breakdown: dict
    duration_secs:  float


# ── Virtual Portfolio ─────────────────────────────────────────────────────────

class VirtualPortfolio:
    """
    Simulated portfolio for paper trading. Async-safe via asyncio.Lock.

    All cost calculations use calculate_real_world_pnl() — the single
    source of truth for Upstox MIS intraday equity charges.
    """

    def __init__(self, starting_balance: float = PAPER_STARTING_BALANCE):
        self._lock             = asyncio.Lock()  # FIX: Use asyncio.Lock for async context
        self._starting_balance = starting_balance
        self._available_margin = starting_balance
        self._positions:     dict[str, VirtualPosition] = {}
        self._realised_pnl:  float = 0.0
        self._trade_history: list[TradeResult] = []

    # ── Public API ────────────────────────────────────────────────────────────

    async def open_position(
        self,
        instrument_key: str,
        side: str,
        quantity: int,
        market_price: float,
    ) -> Optional[VirtualPosition]:
        """
        Record a virtual entry at market_price.
        Margin check uses market_price (pre-slippage) — consistent with
        RiskManager.calculate_position_size().
        """
        required_margin = market_price * quantity

        async with self._lock:
            if instrument_key in self._positions:
                logger.warning("Position already open for %s — skipping.", instrument_key)
                return None

            if required_margin > self._available_margin:
                logger.warning(
                    "Insufficient margin: need Rs.%.2f, have Rs.%.2f",
                    required_margin, self._available_margin,
                )
                return None

            pos = VirtualPosition(
                instrument_key=instrument_key,
                side=side,
                quantity=quantity,
                entry_price=market_price,
                current_price=market_price,
            )
            self._positions[instrument_key] = pos
            self._available_margin -= required_margin

            logger.info(
                "[PAPER] OPEN %s %s x%d @ Rs.%.2f",
                side, instrument_key, quantity, market_price,
            )
            return pos

    async def close_position(
        self,
        instrument_key: str,
        market_price: float,
    ) -> Optional[TradeResult]:
        """
        Close a virtual position. Calls calculate_real_world_pnl() for
        exact Upstox MIS cost deduction.
        """
        async with self._lock:
            pos = self._positions.get(instrument_key)
            if not pos:
                logger.warning("No open position for %s", instrument_key)
                return None

            # Route through canonical cost function
            if pos.side == "BUY":
                cost_result = calculate_real_world_pnl(
                    paper_buy_price=pos.entry_price,
                    paper_sell_price=market_price,
                    quantity=pos.quantity,
                )
            else:
                # SHORT: entry was a sell, exit is a buy — flip the prices
                cost_result = calculate_real_world_pnl(
                    paper_buy_price=market_price,
                    paper_sell_price=pos.entry_price,
                    quantity=pos.quantity,
                )

            gross_pnl = round(
                (market_price - pos.entry_price) * pos.quantity
                if pos.side == "BUY"
                else (pos.entry_price - market_price) * pos.quantity,
                4,
            )
            duration = (datetime.now(timezone.utc) - pos.entry_time).total_seconds()

            result = TradeResult(
                instrument_key=instrument_key,
                side=pos.side,
                quantity=pos.quantity,
                entry_price=pos.entry_price,
                exit_price=market_price,
                actual_buy=cost_result["actual_buy"],
                actual_sell=cost_result["actual_sell"],
                gross_pnl=gross_pnl,
                total_costs=cost_result["fees"],
                net_pnl=cost_result["net_pnl"],
                cost_breakdown=cost_result["cost_breakdown"],
                duration_secs=duration,
            )

            self._realised_pnl    += result.net_pnl
            self._available_margin += pos.entry_price * pos.quantity
            del self._positions[instrument_key]
            self._trade_history.append(result)

            logger.info(
                "[PAPER] CLOSE %s %s x%d | entry=Rs.%.2f exit=Rs.%.2f "
                "gross=Rs.%.4f fees=Rs.%.4f net=Rs.%.4f",
                pos.side, instrument_key, pos.quantity,
                pos.entry_price, market_price,
                gross_pnl, result.total_costs, result.net_pnl,
            )
            return result

    async def update_tick(self, instrument_key: str, ltp: float):
        """Update unrealised PnL on every WebSocket tick (pre-cost approximation)."""
        async with self._lock:
            pos = self._positions.get(instrument_key)
            if pos:
                pos.update_price(ltp)

    async def get_portfolio_snapshot(self) -> dict:
        """Serialisable snapshot for the Flask dashboard."""
        async with self._lock:
            unrealised = sum(p.unrealised_pnl for p in self._positions.values())
            total_pnl  = self._realised_pnl + unrealised
            return {
                "starting_balance": self._starting_balance,
                "available_margin": round(self._available_margin, 2),
                "realised_pnl":     round(self._realised_pnl, 4),
                "unrealised_pnl":   round(unrealised, 4),
                "total_pnl":        round(total_pnl, 4),
                "total_pnl_pct":    round(total_pnl / self._starting_balance * 100, 4),
                "open_positions": [
                    {
                        "instrument_key": p.instrument_key,
                        "side":           p.side,
                        "quantity":       p.quantity,
                        "entry_price":    p.entry_price,
                        "current_price":  p.current_price,
                        "unrealised_pnl": round(p.unrealised_pnl, 4),
                    }
                    for p in self._positions.values()
                ],
                "trade_count": len(self._trade_history),
            }

    async def flatten_all(self, current_prices: dict) -> list:
        """Close all open positions at given prices (kill switch)."""
        results = []
        for key in list(self._positions.keys()):
            price  = current_prices.get(key, self._positions[key].current_price)
            result = await self.close_position(key, price)
            if result:
                results.append(result)
        return results
