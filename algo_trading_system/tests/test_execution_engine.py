"""
tests/test_execution_engine.py
-------------------------------
Test suite for the full Execution, Risk & Logging stack.

Modules tested:
  - execution/strategy_router.py
  - execution/risk_manager.py
  - execution/order_executor.py  (mock_mode=True — no live API calls)
  - database/db_manager.py       (in-memory SQLite)

Tests:
  1.  Trap veto: trap_prob=85 → always PASS regardless of technicals.
  2.  Overbought + Fade → SELL signal generated.
  3.  Oversold + Fade → BUY signal generated.
  4.  AI stance=Wait → PASS.
  5.  Low AI confidence → PASS.
  6.  Follow momentum BUY (RSI neutral, price above VWAP).
  7.  Position sizing: correct quantity calculation.
  8.  Position sizing: zero quantity when SL too tight.
  9.  Daily loss kill switch: PnL < -5% → is_trade_allowed() = False.
  10. Net PnL calculation includes STT + brokerage.
  11. Full pipeline: overbought + trap → PASS + row logged to SQLite.
  12. Full pipeline: clean BUY setup → order logged as MOCK in DB.
  13. flatten_all_and_halt in mock mode: halts executor, no further orders.

Run:
    python tests/test_execution_engine.py
  or:
    python -m pytest tests/test_execution_engine.py -v
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from execution.strategy_router import evaluate_trade_signal, TradeSignal, TRAP_VETO_THRESH
from execution.risk_manager import RiskManager, MAX_DAILY_LOSS_PCT
from execution.order_executor import OrderExecutor
from database.db_manager import DBManager

# ── Fixtures ──────────────────────────────────────────────────────────────────

def overbought_technicals(instrument="NSE_EQ|RELIANCE") -> dict:
    return {
        "instrument_key": instrument,
        "close":        2550.0,
        "vwap":         2480.0,   # price ABOVE vwap
        "rsi_14":       74.5,     # OVERBOUGHT
        "atr_14":       18.0,
        "poc_price":    2460.0,
        "buy_pressure": 0.78,     # buy-dominant
        "obi":          0.004,
        "best_bid":     2549.5,
        "best_ask":     2550.5,
    }

def oversold_technicals() -> dict:
    return {
        "instrument_key": "NSE_EQ|INFY",
        "close":        1380.0,
        "vwap":         1430.0,   # price BELOW vwap
        "rsi_14":       27.3,     # OVERSOLD
        "atr_14":       12.0,
        "poc_price":    1420.0,
        "buy_pressure": 0.22,     # sell-dominant
        "obi":         -0.005,
        "best_bid":     1379.5,
        "best_ask":     1380.5,
    }

def neutral_technicals() -> dict:
    return {
        "instrument_key": "NSE_EQ|TCS",
        "close":        3510.0,
        "vwap":         3490.0,   # price ABOVE vwap
        "rsi_14":       55.0,     # neutral
        "atr_14":       10.0,
        "poc_price":    3480.0,
        "buy_pressure": 0.62,
        "obi":          0.002,
        "best_bid":     3509.5,
        "best_ask":     3510.5,
    }

def ai_trap(trap_prob=85, stance="Fade", confidence=75) -> dict:
    return {
        "headline_sentiment":           "Positive",
        "retail_expected_action":       "Retail buying aggressively",
        "institutional_expected_action":"Institutions distributing into retail buying",
        "is_trap_probability":          trap_prob,
        "recommended_stance":           stance,
        "confidence_score":             confidence,
        "reasoning":                    "Classic bull trap at resistance.",
    }

def ai_clean_fade(trap_prob=20, stance="Fade", confidence=72) -> dict:
    return {**ai_trap(trap_prob, stance, confidence),
            "reasoning": "Genuine overbought fade setup."}

def ai_follow(trap_prob=15, stance="Follow", confidence=68) -> dict:
    return {**ai_trap(trap_prob, stance, confidence),
            "reasoning": "Institutional accumulation confirmed."}

def ai_wait() -> dict:
    return {**ai_trap(30, "Wait", 50), "reasoning": "Ambiguous setup."}


# ── In-memory DB helper ───────────────────────────────────────────────────────

async def make_db() -> DBManager:
    db = DBManager(db_path=":memory:")
    await db.init()
    return db


# ── Unit Tests: Strategy Router ───────────────────────────────────────────────

def test_trap_veto():
    signal = evaluate_trade_signal(overbought_technicals(), ai_trap(trap_prob=85))
    assert signal.action == "PASS"
    assert "trap veto" in signal.reason.lower() or "trap" in signal.reason.lower()
    print("PASS test_trap_veto")

def test_overbought_fade_sell():
    signal = evaluate_trade_signal(overbought_technicals(), ai_clean_fade())
    assert signal.action == "SELL", f"Expected SELL, got {signal.action}: {signal.reason}"
    assert signal.stop_loss is not None
    assert signal.target is not None
    assert signal.stop_loss > overbought_technicals()["close"]   # stop above entry for short
    print(f"PASS test_overbought_fade_sell  (SL={signal.stop_loss}, T={signal.target})")

def test_oversold_fade_buy():
    signal = evaluate_trade_signal(oversold_technicals(), ai_clean_fade(stance="Fade"))
    assert signal.action == "BUY", f"Expected BUY, got {signal.action}: {signal.reason}"
    assert signal.stop_loss < oversold_technicals()["close"]     # stop below entry for long
    print(f"PASS test_oversold_fade_buy  (SL={signal.stop_loss}, T={signal.target})")

def test_ai_wait_pass():
    signal = evaluate_trade_signal(overbought_technicals(), ai_wait())
    assert signal.action == "PASS"
    print("PASS test_ai_wait_pass")

def test_low_confidence_pass():
    low_conf = {**ai_clean_fade(), "confidence_score": 25}
    signal = evaluate_trade_signal(overbought_technicals(), low_conf)
    assert signal.action == "PASS"
    print("PASS test_low_confidence_pass")

def test_follow_momentum_buy():
    signal = evaluate_trade_signal(neutral_technicals(), ai_follow())
    assert signal.action == "BUY", f"Expected BUY, got {signal.action}: {signal.reason}"
    print(f"PASS test_follow_momentum_buy  (reason={signal.reason})")


# ── Unit Tests: Risk Manager ──────────────────────────────────────────────────

def test_position_sizing():
    rm = RiskManager(account_balance=100_000)
    # Risk 2% of 100k = ₹2000, SL = ₹10 → qty = 200
    qty = rm.calculate_position_size(current_price=500, stop_loss_pts=10)
    assert qty == 200, f"Expected 200, got {qty}"
    print(f"PASS test_position_sizing  (qty={qty})")

def test_position_sizing_capital_cap():
    rm = RiskManager(account_balance=10_000)
    # Risk 2% of 10k = ₹200, SL = ₹1 → qty_by_risk=200, but price=5000 → capital cap=2
    qty = rm.calculate_position_size(current_price=5_000, stop_loss_pts=1)
    assert qty == 2, f"Expected 2 (capital cap), got {qty}"
    print(f"PASS test_position_sizing_capital_cap  (qty={qty})")

def test_daily_loss_kill_switch():
    rm = RiskManager(account_balance=100_000)
    assert rm.is_trade_allowed() is True

    # Simulate -5.1% loss
    rm.record_trade_pnl(-5_100)
    assert rm.kill_switch_fired is True
    assert rm.is_trade_allowed() is False
    print("PASS test_daily_loss_kill_switch")

def test_net_pnl_calculation():
    rm = RiskManager()
    # BUY 100 shares at 500, exit at 510
    # Gross = 1000, STT = 510*100*0.00025 = 12.75, Brokerage = 40
    net = rm.calculate_net_pnl(entry=500, exit_price=510, qty=100, side="BUY")
    expected = 1000 - (510 * 100 * 0.00025) - 40
    assert abs(net - expected) < 0.01, f"Expected {expected:.2f}, got {net}"
    print(f"PASS test_net_pnl_calculation  (net=₹{net})")


# ── Integration Tests: Full Pipeline ─────────────────────────────────────────

async def test_full_pipeline_trap_pass_logged():
    """
    Overbought technicals + high trap probability → PASS.
    Verify the PASS decision is logged to SQLite with correct fields.
    No live Upstox API call must occur.
    """
    db = await make_db()
    rm = RiskManager(account_balance=100_000)
    executor = OrderExecutor(risk_manager=rm, db_manager=db, mock_mode=True)

    tech = overbought_technicals()
    ai   = ai_trap(trap_prob=85, stance="Fade", confidence=75)

    signal = await executor.evaluate_and_execute(tech, ai)

    assert signal.action == "PASS", f"Expected PASS, got {signal.action}"
    assert "trap" in signal.reason.lower()

    # Verify DB row
    rows = await db.get_recent_signals(limit=5)
    assert len(rows) == 1
    row = rows[0]
    assert row["final_action"] == "PASS"
    assert row["instrument_key"] == tech["instrument_key"]
    assert row["trap_prob"] == 85
    assert row["ai_stance"] == "Fade"

    # Verify AI JSON was stored correctly
    stored_ai = json.loads(row["ai_context"])
    assert stored_ai["is_trap_probability"] == 85
    assert stored_ai["recommended_stance"] == "Fade"

    await db.close()
    print("PASS test_full_pipeline_trap_pass_logged")

async def test_full_pipeline_clean_buy_mock_order():
    """
    Clean BUY setup (neutral RSI, Follow stance, price above VWAP).
    Verify BUY signal generated, mock order logged to DB.
    """
    db = await make_db()
    rm = RiskManager(account_balance=100_000)
    executor = OrderExecutor(risk_manager=rm, db_manager=db, mock_mode=True)

    tech = neutral_technicals()
    ai   = ai_follow(trap_prob=15, confidence=68)

    signal = await executor.evaluate_and_execute(tech, ai)

    assert signal.action == "BUY", f"Expected BUY, got {signal.action}: {signal.reason}"
    assert signal.quantity > 0

    # Verify trade_logs row
    rows = await db.get_recent_signals(limit=5)
    assert len(rows) == 1
    assert rows[0]["final_action"] == "BUY"
    assert rows[0]["quantity"] == signal.quantity

    # Verify orders row
    async with db._conn.execute("SELECT * FROM orders") as cur:
        order_rows = await cur.fetchall()
    assert len(order_rows) == 1
    order = dict(order_rows[0])
    assert order["side"] == "BUY"
    assert order["status"] == "MOCK"
    assert order["order_type"] == "LIMIT"
    # Limit price should be ask × (1 + 0.001)
    expected_limit = round(tech["best_ask"] * 1.001, 2)
    assert abs(order["price"] - expected_limit) < 0.01

    await db.close()
    print(f"PASS test_full_pipeline_clean_buy_mock_order  (qty={signal.quantity}, limit=₹{order['price']})")

async def test_flatten_all_halts_executor():
    """
    After flatten_all_and_halt(), executor must reject all further signals.
    """
    db = await make_db()
    rm = RiskManager(account_balance=100_000)
    executor = OrderExecutor(risk_manager=rm, db_manager=db, mock_mode=True)

    # Patch _shutdown_loop to avoid actually stopping the test's event loop
    executor._shutdown_loop = lambda: None

    await executor.flatten_all_and_halt("test kill")

    assert executor._halted is True
    assert rm.kill_switch_fired is True

    # Any subsequent signal must be ignored
    signal = await executor.evaluate_and_execute(neutral_technicals(), ai_follow())
    assert signal.action == "PASS"
    assert "halted" in signal.reason.lower()

    await db.close()
    print("PASS test_flatten_all_halts_executor")

async def test_kill_switch_blocks_after_daily_loss():
    """
    Record a -5.1% loss, then attempt a trade — must be blocked.
    """
    db = await make_db()
    rm = RiskManager(account_balance=100_000)
    executor = OrderExecutor(risk_manager=rm, db_manager=db, mock_mode=True)

    rm.record_trade_pnl(-5_100)   # -5.1% → triggers kill switch

    signal = await executor.evaluate_and_execute(neutral_technicals(), ai_follow())
    assert signal.action == "PASS"
    assert rm.kill_switch_fired is True

    # Verify PASS was still logged
    rows = await db.get_recent_signals(limit=5)
    assert len(rows) == 1
    assert rows[0]["final_action"] == "PASS"

    await db.close()
    print("PASS test_kill_switch_blocks_after_daily_loss")


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_async():
    await test_full_pipeline_trap_pass_logged()
    await test_full_pipeline_clean_buy_mock_order()
    await test_flatten_all_halts_executor()
    await test_kill_switch_blocks_after_daily_loss()

if __name__ == "__main__":
    print("\n=== Execution Engine Tests ===\n")

    # Sync tests
    test_trap_veto()
    test_overbought_fade_sell()
    test_oversold_fade_buy()
    test_ai_wait_pass()
    test_low_confidence_pass()
    test_follow_momentum_buy()
    test_position_sizing()
    test_position_sizing_capital_cap()
    test_daily_loss_kill_switch()
    test_net_pnl_calculation()

    # Async integration tests
    asyncio.run(_run_async())

    print("\nAll tests passed.\n")
