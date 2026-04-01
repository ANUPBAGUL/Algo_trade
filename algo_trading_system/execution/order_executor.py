"""
execution/order_executor.py
----------------------------
Pillar 4 — Order Execution Engine.

Modes:
  PAPER (PAPER_TRADING_MODE=True)  — routes to VirtualPortfolio, no live API
  MOCK  (upstox SDK not installed) — logs orders, no live API
  LIVE  (PAPER_TRADING_MODE=False) — places real Upstox limit orders

Market-protection order logic (LIVE mode):
  BUY  → limit = ask × (1 + SLIPPAGE_BUFFER_PCT)
  SELL → limit = bid × (1 - SLIPPAGE_BUFFER_PCT)

Usage:
    executor = OrderExecutor(risk_manager=rm, db_manager=db)
    await executor.evaluate_and_execute(technicals, ai_context)
    await executor.flatten_all_and_halt("manual kill")
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from config.settings import (
    UPSTOX_ACCESS_TOKEN,
    SLIPPAGE_BUFFER_PCT,
    PAPER_TRADING_MODE,
)
from database.db_manager import DBManager
from execution.risk_manager import RiskManager
from execution.strategy_router import TradeSignal, evaluate_trade_signal
from execution.virtual_portfolio import VirtualPortfolio
from execution.deterministic_veto import DeterministicVeto
from execution.circuit_breaker import DeterministicCircuitBreaker
# PositionMonitor imported lazily to avoid circular import

logger = logging.getLogger(__name__)

# ── Upstox SDK (graceful fallback) ────────────────────────────────────────────
try:
    import upstox_client
    _SDK_AVAILABLE = True
except ImportError:
    _SDK_AVAILABLE = False
    logger.warning("upstox_client SDK not installed — running in MOCK mode.")


class OrderExecutor:
    """
    Full execution engine: strategy routing → risk → order → DB log.

    Args:
        access_token:      Upstox OAuth2 token.
        risk_manager:      Shared RiskManager instance.
        db_manager:        Shared DBManager instance (must be initialised).
        mock_mode:         Force mock mode (no live API, no paper portfolio).
        paper_trading:     Route orders through VirtualPortfolio.
                           Defaults to PAPER_TRADING_MODE from .env.
        virtual_portfolio: Inject a pre-built VirtualPortfolio (optional).
    """

    def __init__(
        self,
        access_token: str = UPSTOX_ACCESS_TOKEN,
        risk_manager: Optional[RiskManager] = None,
        db_manager:   Optional[DBManager]   = None,
        mock_mode:    bool = False,
        paper_trading: bool = PAPER_TRADING_MODE,
        virtual_portfolio: Optional[VirtualPortfolio] = None,
        state_reconciler: Optional[object] = None,  # StateReconciler instance
        data_gap_healer: Optional[object] = None,   # DataGapHealer instance
    ):
        self._token     = access_token
        self._risk      = risk_manager or RiskManager()
        self._db        = db_manager
        self._paper     = paper_trading
        self._mock_mode = mock_mode or (not _SDK_AVAILABLE and not paper_trading)
        self._halted    = False
        self._vp        = virtual_portfolio or (VirtualPortfolio() if paper_trading else None)
        self._monitor   = None  # set via attach_monitor() after construction
        self._reconciler = state_reconciler
        self._healer    = data_gap_healer
        self._veto      = DeterministicVeto()  # Mandate 3: Deterministic Circuit Breaker
        self._breaker   = DeterministicCircuitBreaker()  # Phase 9: Modular Circuit Breaker

        if not self._mock_mode and not self._paper:
            cfg = upstox_client.Configuration()
            cfg.access_token = access_token
            api_client = upstox_client.ApiClient(cfg)
            self._order_api     = upstox_client.OrderApi(api_client)
            self._portfolio_api = upstox_client.PortfolioApi(api_client)
        else:
            self._order_api     = None
            self._portfolio_api = None

        mode = "PAPER" if self._paper else ("MOCK" if self._mock_mode else "LIVE")
        logger.info("OrderExecutor ready (mode=%s)", mode)

    def attach_monitor(self, monitor):
        """Wire a PositionMonitor after construction (avoids circular import)."""
        self._monitor = monitor

    # ── Main Entry Point ──────────────────────────────────────────────────────

    async def evaluate_and_execute(
        self,
        technicals: dict,
        ai_context: dict,
    ) -> TradeSignal:
        """
        Full pipeline for one candle event:
          1. Kill switch / daily loss gate.
          2. Check data quality (Mandate 2: Data Gap Healer).
          3. Check state reconciliation (Mandate 1: State Reconciler).
          4. Signal routing.
          5. Deterministic veto (Mandate 3: Circuit Breaker).
          6. Position sizing.
          7. Order placement (paper or live).
          8. DB logging.
          9. Register with StateReconciler (in-flight tracking).
        """
        if self._halted:
            logger.warning("Executor halted — ignoring signal.")
            return TradeSignal(action="PASS", reason="Executor halted")

        # Step 1: risk gate
        if not self._risk.is_trade_allowed():
            signal = TradeSignal(action="PASS", reason="Risk gate blocked trade")
            await self._log_signal(technicals, ai_context, signal)
            return signal
        
        # Step 2: Check data quality (Mandate 2)
        if self._healer and self._healer.is_degraded():
            signal = TradeSignal(action="PASS", reason="Data degraded — healing in progress")
            await self._log_signal(technicals, ai_context, signal)
            return signal
        
        # Step 3: Check state reconciliation (Mandate 1)
        if self._reconciler and self._reconciler.is_suspended():
            signal = TradeSignal(action="PASS", reason="State reconciliation in progress")
            await self._log_signal(technicals, ai_context, signal)
            return signal

        # Step 4: signal routing
        signal = evaluate_trade_signal(technicals, ai_context)
        logger.info("[%s] %s — %s", technicals.get("instrument_key"), signal.action, signal.reason)
        
        # Step 5: Deterministic veto (Mandate 3)
        signal = self._veto.apply(signal, technicals, ai_context)
        if signal.action == "PASS" and "VETO" in signal.reason:
            logger.warning("[%s] Trade vetoed: %s", technicals.get("instrument_key"), signal.reason)
            await self._log_signal(technicals, ai_context, signal)
            return signal
        
        # Step 5a: Modular Circuit Breaker (Phase 9)
        if signal.action in ("BUY", "SELL"):
            allowed, breaker_reason = self._breaker.evaluate_trade(
                ai_signal=signal.action,
                technicals=technicals,
                current_time=datetime.now(timezone.utc),
            )
            
            if not allowed:
                logger.warning(
                    "[%s] Circuit breaker veto: %s",
                    technicals.get("instrument_key"), breaker_reason
                )
                signal = TradeSignal(
                    action="PASS",
                    reason=breaker_reason,
                    confidence=signal.confidence,
                )
                await self._log_signal(technicals, ai_context, signal)
                return signal

        # Step 6: position sizing
        if signal.action in ("BUY", "SELL") and signal.stop_loss is not None:
            close  = float(technicals.get("close", 0))
            sl_pts = abs(close - signal.stop_loss)
            signal.quantity = self._risk.calculate_position_size(close, sl_pts)
            if signal.quantity == 0:
                signal = TradeSignal(
                    action="PASS",
                    reason="Position size 0 — insufficient capital or SL too tight",
                    confidence=signal.confidence,
                )

        # Step 7: order placement
        paper_result = None
        if signal.action in ("BUY", "SELL"):
            if self._paper:
                paper_result = await self._place_paper_order(
                    instrument_key=technicals.get("instrument_key", ""),
                    side=signal.action,
                    quantity=signal.quantity,
                    market_price=float(technicals.get("close", 0)),
                )
            else:
                await self._place_protected_order(
                    instrument_key=technicals.get("instrument_key", ""),
                    side=signal.action,
                    quantity=signal.quantity,
                    current_price=float(technicals.get("close", 0)),
                    best_bid=float(technicals.get("best_bid", technicals.get("close", 0))),
                    best_ask=float(technicals.get("best_ask", technicals.get("close", 0))),
                )

        # Step 8: DB log
        await self._log_signal(technicals, ai_context, signal, paper_result)

        # Step 9: Register with PositionMonitor if entry was taken
        if signal.action in ("BUY", "SELL") and signal.stop_loss and signal.quantity > 0:
            if self._monitor is not None:
                self._monitor.register(
                    instrument_key=technicals.get("instrument_key", ""),
                    side=signal.action,
                    quantity=signal.quantity,
                    entry_price=float(technicals.get("close", 0)),
                    stop_loss=signal.stop_loss,
                    target=signal.target,
                )
            
            # Step 10: Register with StateReconciler (Mandate 1: in-flight tracking)
            if self._reconciler is not None:
                self._reconciler.register_in_flight(
                    instrument_key=technicals.get("instrument_key", ""),
                    side=signal.action,
                    quantity=signal.quantity,
                )

        return signal

    # ── Paper Order ───────────────────────────────────────────────────────────

    async def _place_paper_order(
        self,
        instrument_key: str,
        side: str,
        quantity: int,
        market_price: float,
    ) -> Optional[dict]:
        """Open a virtual position. Returns entry dict for DB logging."""
        pos = await self._vp.open_position(instrument_key, side, quantity, market_price)
        if not pos:
            return None
        if self._db:
            await self._db.log_order(
                instrument_key=instrument_key,
                side=side,
                quantity=quantity,
                order_type="PAPER",
                price=pos.entry_price,
                upstox_order_id=None,
                status="PAPER",
            )
        return {
            "entry_price":    pos.entry_price,
            "exit_price":     None,
            "gross_pnl":      None,
            "total_costs":    None,
            "net_pnl":        None,
            "cost_breakdown": None,
        }

    async def close_paper_position(self, instrument_key: str, market_price: float) -> Optional[dict]:
        """
        Close an open paper position (call on SL/target hit or session end).
        Returns cost-itemised result dict for DB logging.
        """
        if not self._vp:
            return None
        result = await self._vp.close_position(instrument_key, market_price)
        if not result:
            return None
        return {
            "entry_price":    result.entry_price,
            "exit_price":     result.exit_price,
            "gross_pnl":      result.gross_pnl,
            "total_costs":    result.total_costs,
            "net_pnl":        result.net_pnl,
            "cost_breakdown": result.cost_breakdown,
        }

    async def update_paper_tick(self, instrument_key: str, ltp: float):
        """Forward a live tick to VirtualPortfolio for unrealised PnL update."""
        if self._vp:
            await self._vp.update_tick(instrument_key, ltp)

    async def get_paper_snapshot(self) -> Optional[dict]:
        """Returns VirtualPortfolio snapshot for the dashboard."""
        return await self._vp.get_portfolio_snapshot() if self._vp else None

    # ── Live Order ────────────────────────────────────────────────────────────

    async def _place_protected_order(
        self,
        instrument_key: str,
        side: str,
        quantity: int,
        current_price: float,
        best_bid: float,
        best_ask: float,
    ):
        """Place a market-protection limit order via Upstox REST API."""
        if side == "BUY":
            ref   = best_ask if best_ask > 0 else current_price
            limit = round(ref * (1 + SLIPPAGE_BUFFER_PCT), 2)
        else:
            ref   = best_bid if best_bid > 0 else current_price
            limit = round(ref * (1 - SLIPPAGE_BUFFER_PCT), 2)

        if self._mock_mode:
            logger.info("[MOCK ORDER] %s %s x%d @ %.2f", side, instrument_key, quantity, limit)
            if self._db:
                await self._db.log_order(
                    instrument_key=instrument_key, side=side, quantity=quantity,
                    order_type="LIMIT", price=limit, upstox_order_id=None, status="MOCK",
                )
            return

        try:
            body = upstox_client.PlaceOrderRequest(
                quantity=quantity, product="I", validity="DAY", price=limit,
                tag="algo_gt_engine", instrument_token=instrument_key,
                order_type="LIMIT", transaction_type=side,
                disclosed_quantity=0, trigger_price=0, is_amo=False,
            )
            resp     = await asyncio.to_thread(self._order_api.place_order, body, "2.0")
            order_id = resp.data.order_id if resp.data else None
            logger.info("Order placed: %s %s x%d @ %.2f | ID=%s", side, instrument_key, quantity, limit, order_id)
            if self._db:
                await self._db.log_order(
                    instrument_key=instrument_key, side=side, quantity=quantity,
                    order_type="LIMIT", price=limit, upstox_order_id=order_id, status="PLACED",
                )
        except Exception as exc:
            logger.error("Order placement failed for %s: %s", instrument_key, exc)
            if self._db:
                await self._db.log_order(
                    instrument_key=instrument_key, side=side, quantity=quantity,
                    order_type="LIMIT", price=limit, upstox_order_id=None,
                    status="REJECTED", error_msg=str(exc),
                )

    async def get_live_positions(self) -> list:
        """Fetch all non-zero positions directly from Upstox API."""
        if not self._portfolio_api or self._mock_mode or self._paper:
            return []
        try:
            positions = await asyncio.to_thread(self._portfolio_api.get_positions, "2.0")
            return [p for p in (positions.data or []) if p.quantity != 0]
        except Exception as exc:
            logger.error("[Executor] get_live_positions failed: %s", exc)
            return []

    async def force_liquidate(self, instrument_key: str, quantity: int, reason: str = "RECONCILIATION_KILL"):
        """Emergency REST API Market Order for ghost positions or partial fills."""
        if self._mock_mode or self._paper:
            return
            
        side = "SELL" if quantity > 0 else "BUY"
        qty  = abs(quantity)
        try:
            body = upstox_client.PlaceOrderRequest(
                quantity=qty, product="I", validity="DAY", price=0,
                tag="algo_reconcile", instrument_token=instrument_key,
                order_type="MARKET", transaction_type=side,
                disclosed_quantity=0, trigger_price=0, is_amo=False,
            )
            resp = await asyncio.to_thread(self._order_api.place_order, body, "2.0")
            order_id = resp.data.order_id if resp.data else None
            
            logger.critical("[Executor] FORCE LIQUIDATED %s %s x%d | Reason: %s", side, instrument_key, qty, reason)
            if self._db:
                await self._db.log_order(
                    instrument_key=instrument_key, side=side, quantity=qty,
                    order_type="MARKET", price=0, upstox_order_id=order_id, status="PLACED", error_msg=reason
                )
        except Exception as exc:
            logger.error("[Executor] Failed to force liquidate %s: %s", instrument_key, exc)

    # ── Kill Switch ───────────────────────────────────────────────────────────

    async def flatten_all_and_halt(self, reason: str = "Manual kill"):
        """
        Systemic Kill Switch — idempotent.
        Paper mode: closes all virtual positions at last known price.
        Live mode:  places opposite-side market orders via Upstox.
        """
        if self._halted:
            return
        self._halted = True
        self._risk.trigger_kill_switch(reason)
        logger.critical("FLATTEN ALL AND HALT — %s", reason)

        if self._paper and self._vp:
            prices = {
                k: v.current_price for k, v in self._vp._positions.items()
            }
            await self._vp.flatten_all(prices)
            logger.info("[PAPER] All virtual positions closed.")
            self._shutdown_loop()
            return

        if self._mock_mode:
            logger.info("[MOCK] flatten_all_and_halt: no live positions.")
            self._shutdown_loop()
            return

        try:
            positions = await asyncio.to_thread(self._portfolio_api.get_positions, "2.0")
            open_pos  = [p for p in (positions.data or []) if p.quantity != 0]
            if open_pos:
                await asyncio.gather(*[self._close_position(p) for p in open_pos], return_exceptions=True)
            else:
                logger.info("No open positions to flatten.")
        except Exception as exc:
            logger.error("Error fetching positions during flatten: %s", exc)

        self._shutdown_loop()

    async def _close_position(self, position):
        side = "SELL" if position.quantity > 0 else "BUY"
        qty  = abs(position.quantity)
        key  = position.instrument_token
        try:
            body = upstox_client.PlaceOrderRequest(
                quantity=qty, product="I", validity="DAY", price=0,
                tag="algo_flatten", instrument_token=key,
                order_type="MARKET", transaction_type=side,
                disclosed_quantity=0, trigger_price=0, is_amo=False,
            )
            await asyncio.to_thread(self._order_api.place_order, body, "2.0")
            logger.info("Closed: %s %s x%d (MARKET)", side, key, qty)
        except Exception as exc:
            logger.error("Failed to close %s: %s", key, exc)

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _log_signal(
        self,
        technicals: dict,
        ai_context,
        signal: TradeSignal,
        paper_result: Optional[dict] = None,
    ):
        if not self._db:
            return
        try:
            # Convert MarketRegime Pydantic object to dict for DB logging
            if hasattr(ai_context, "model_dump"):
                ctx_dict = ai_context.model_dump()
            elif hasattr(ai_context, "dict"):
                ctx_dict = ai_context.dict()
            elif isinstance(ai_context, dict):
                ctx_dict = ai_context
            else:
                ctx_dict = {"raw": str(ai_context)}

            await self._db.log_signal(
                technicals=technicals,
                ai_context=ctx_dict,
                final_action=signal.action,
                stop_loss=signal.stop_loss,
                target=signal.target,
                quantity=signal.quantity if signal.quantity else None,
                reason=signal.reason,
                is_paper_trade=self._paper,
                paper_trade_result=paper_result,
            )
        except Exception as exc:
            logger.error("DB log_signal error: %s", exc)

    @staticmethod
    def _shutdown_loop():
        loop = asyncio.get_event_loop()
        for task in asyncio.all_tasks(loop):
            if task is not asyncio.current_task():
                task.cancel()
        logger.info("All tasks cancelled — shutting down.")
