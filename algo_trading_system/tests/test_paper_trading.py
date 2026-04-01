"""
tests/test_paper_trading.py
----------------------------
Test suite for the paper trading environment.

Contract (current VirtualPortfolio):
  - open_position() stores raw market_price as entry_price
  - Slippage (0.05%) is applied INSIDE calculate_real_world_pnl at close time
  - actual_buy  = entry_price * 1.0005  (accessible via TradeResult.actual_buy)
  - actual_sell = exit_price  * 0.9995  (accessible via TradeResult.actual_sell)
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from execution.virtual_portfolio import VirtualPortfolio, calculate_real_world_pnl
from execution.order_executor import OrderExecutor
from execution.risk_manager import RiskManager
from database.db_manager import DBManager

INSTRUMENT   = "NSE_EQ|RELIANCE"
MARKET_PRICE = 2500.0
EXIT_PRICE   = 2550.0
QUANTITY     = 10


def make_technicals(close=2500.0, rsi=55.0, vwap=2480.0, bp=0.62):
    return {
        "instrument_key": INSTRUMENT,
        "close": close, "vwap": vwap, "rsi_14": rsi,
        "atr_14": 10.0, "buy_pressure": bp, "obi": 0.002,
        "poc_price": 2470.0, "best_bid": close - 0.5, "best_ask": close + 0.5,
    }

def make_ai_follow():
    return {
        "headline_sentiment": "Positive",
        "retail_expected_action": "Buying momentum",
        "institutional_expected_action": "Accumulating",
        "is_trap_probability": 15,
        "recommended_stance": "Follow",
        "confidence_score": 68,
        "reasoning": "Clean momentum setup.",
    }

async def make_db():
    db = DBManager(db_path=":memory:")
    await db.init()
    return db


# ── Unit Tests ────────────────────────────────────────────────────────────────

def test_buy_entry_price_is_market_price():
    """entry_price stores raw market_price; slippage applied at close via cost fn."""
    vp  = VirtualPortfolio(starting_balance=100_000)
    pos = vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    assert pos is not None
    assert pos.entry_price == MARKET_PRICE
    result = vp.close_position(INSTRUMENT, MARKET_PRICE + 10)
    # actual_buy is slippage-adjusted inside calculate_real_world_pnl
    assert result.actual_buy == round(MARKET_PRICE * 1.0005, 4)
    print(f"PASS test_buy_entry_price_is_market_price (entry={pos.entry_price}, actual_buy={result.actual_buy})")

def test_sell_entry_price_is_market_price():
    """SELL entry_price is raw market_price; actual_sell is slippage-adjusted."""
    vp  = VirtualPortfolio(starting_balance=100_000)
    pos = vp.open_position(INSTRUMENT, "SELL", QUANTITY, MARKET_PRICE)
    assert pos is not None
    assert pos.entry_price == MARKET_PRICE
    result = vp.close_position(INSTRUMENT, MARKET_PRICE - 10)
    assert result.actual_sell == round(MARKET_PRICE * 0.9995, 4)
    print(f"PASS test_sell_entry_price_is_market_price (entry={pos.entry_price}, actual_sell={result.actual_sell})")

def test_unrealised_pnl_updates():
    vp  = VirtualPortfolio(starting_balance=100_000)
    vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    vp.update_tick(INSTRUMENT, 2520.0)
    snap = vp.get_portfolio_snapshot()
    assert snap["unrealised_pnl"] > 0
    print(f"PASS test_unrealised_pnl_updates (unrealised={snap['unrealised_pnl']})")

def test_full_trade_lifecycle():
    vp     = VirtualPortfolio(starting_balance=100_000)
    pos    = vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    vp.update_tick(INSTRUMENT, EXIT_PRICE)
    result = vp.close_position(INSTRUMENT, EXIT_PRICE)

    assert result is not None
    assert result.net_pnl < result.gross_pnl, "Net must be less than gross after costs"
    assert result.net_pnl > 0, "Should be profitable after costs"
    # actual_buy/sell come from calculate_real_world_pnl
    assert result.actual_buy  == round(MARKET_PRICE * 1.0005, 4)
    assert result.actual_sell == round(EXIT_PRICE   * 0.9995, 4)
    print(f"PASS test_full_trade_lifecycle (gross={result.gross_pnl} net={result.net_pnl})")

def test_indian_cost_stack():
    """Verify cost breakdown keys and values match calculate_real_world_pnl."""
    vp = VirtualPortfolio(starting_balance=100_000)
    vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    result = vp.close_position(INSTRUMENT, EXIT_PRICE)

    # Re-derive expected using canonical function
    expected = calculate_real_world_pnl(MARKET_PRICE, EXIT_PRICE, QUANTITY)
    cb = result.cost_breakdown

    assert abs(cb["brokerage"]       - expected["cost_breakdown"]["brokerage"])       < 0.01
    assert abs(cb["stt"]             - expected["cost_breakdown"]["stt"])             < 0.01
    assert abs(cb["exchange_charge"] - expected["cost_breakdown"]["exchange_charge"]) < 0.01
    assert abs(cb["sebi_charge"]     - expected["cost_breakdown"]["sebi_charge"])     < 0.001
    assert abs(cb["stamp_duty"]      - expected["cost_breakdown"]["stamp_duty"])      < 0.001
    assert abs(cb["gst"]             - expected["cost_breakdown"]["gst"])             < 0.01
    print(f"PASS test_indian_cost_stack (fees={result.total_costs})")

def test_net_pnl_equals_gross_minus_costs():
    vp = VirtualPortfolio(starting_balance=100_000)
    vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    result = vp.close_position(INSTRUMENT, EXIT_PRICE)
    assert abs(result.net_pnl - (result.gross_pnl - result.total_costs)) < 0.01
    print(f"PASS test_net_pnl_equals_gross_minus_costs (net={result.net_pnl})")

def test_insufficient_margin_blocked():
    vp  = VirtualPortfolio(starting_balance=100)
    pos = vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    assert pos is None
    print("PASS test_insufficient_margin_blocked")

def test_duplicate_position_blocked():
    vp = VirtualPortfolio(starting_balance=100_000)
    p1 = vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    p2 = vp.open_position(INSTRUMENT, "BUY", QUANTITY, MARKET_PRICE)
    assert p1 is not None
    assert p2 is None
    print("PASS test_duplicate_position_blocked")

def test_flatten_all():
    vp = VirtualPortfolio(starting_balance=100_000)
    vp.open_position("NSE_EQ|RELIANCE", "BUY",  10, 2500.0)
    vp.open_position("NSE_EQ|INFY",     "SELL",  5, 1400.0)
    results = vp.flatten_all({"NSE_EQ|RELIANCE": 2510.0, "NSE_EQ|INFY": 1390.0})
    assert len(results) == 2
    assert len(vp._positions) == 0
    print(f"PASS test_flatten_all (closed {len(results)} positions)")


# ── Integration Tests ─────────────────────────────────────────────────────────

async def test_paper_signal_logged_to_db():
    db  = await make_db()
    rm  = RiskManager(account_balance=100_000)
    vp  = VirtualPortfolio(starting_balance=100_000)
    exe = OrderExecutor(risk_manager=rm, db_manager=db, paper_trading=True, virtual_portfolio=vp)

    signal = await exe.evaluate_and_execute(make_technicals(), make_ai_follow())
    assert signal.action == "BUY", f"Expected BUY, got {signal.action}: {signal.reason}"

    rows = await db.get_recent_signals(limit=5)
    assert len(rows) == 1
    row = rows[0]
    assert row["is_paper_trade"] == 1
    assert row["final_action"]   == "BUY"
    assert row["paper_entry_price"] is not None
    # entry_price stored is raw market_price
    assert abs(row["paper_entry_price"] - make_technicals()["close"]) < 0.01

    await db.close()
    print(f"PASS test_paper_signal_logged_to_db (entry={row['paper_entry_price']})")

async def test_paper_mode_no_live_api_called():
    db  = await make_db()
    rm  = RiskManager(account_balance=100_000)
    exe = OrderExecutor(risk_manager=rm, db_manager=db, paper_trading=True)
    assert exe._order_api is None
    assert exe._paper is True
    signal = await exe.evaluate_and_execute(make_technicals(), make_ai_follow())
    assert signal.action in ("BUY", "PASS")
    await db.close()
    print("PASS test_paper_mode_no_live_api_called")

async def test_close_paper_position_updates_db():
    db  = await make_db()
    rm  = RiskManager(account_balance=100_000)
    vp  = VirtualPortfolio(starting_balance=100_000)
    exe = OrderExecutor(risk_manager=rm, db_manager=db, paper_trading=True, virtual_portfolio=vp)

    await exe.evaluate_and_execute(make_technicals(), make_ai_follow())
    close_result = exe.close_paper_position(INSTRUMENT, EXIT_PRICE)
    assert close_result is not None
    assert close_result["net_pnl"] > 0

    await db.log_signal(
        technicals=make_technicals(close=EXIT_PRICE),
        ai_context=make_ai_follow(),
        final_action="SELL",
        reason="Target hit",
        is_paper_trade=True,
        paper_trade_result=close_result,
    )

    rows = await db.get_recent_signals(limit=5)
    close_row = rows[0]
    assert close_row["paper_net_pnl"]  > 0
    assert close_row["paper_costs"]    > 0
    assert close_row["is_paper_trade"] == 1
    cost_detail = json.loads(close_row["paper_cost_detail"])
    assert "stt" in cost_detail
    assert "gst" in cost_detail

    await db.close()
    print(f"PASS test_close_paper_position_updates_db (net={close_row['paper_net_pnl']})")

async def test_dashboard_paper_mode_flag():
    from dashboard.app import app
    import config.settings as s
    original = s.PAPER_TRADING_MODE
    s.PAPER_TRADING_MODE = True
    client = app.test_client()
    r = client.get("/api/system_status")
    data = r.get_json()
    assert data["paper_mode"] is True
    s.PAPER_TRADING_MODE = original
    print("PASS test_dashboard_paper_mode_flag")


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_async():
    await test_paper_signal_logged_to_db()
    await test_paper_mode_no_live_api_called()
    await test_close_paper_position_updates_db()
    await test_dashboard_paper_mode_flag()

if __name__ == "__main__":
    print("\n=== Paper Trading Tests ===\n")
    test_buy_entry_price_is_market_price()
    test_sell_entry_price_is_market_price()
    test_unrealised_pnl_updates()
    test_full_trade_lifecycle()
    test_indian_cost_stack()
    test_net_pnl_equals_gross_minus_costs()
    test_insufficient_margin_blocked()
    test_duplicate_position_blocked()
    test_flatten_all()
    asyncio.run(_run_async())
    print("\nAll tests passed.\n")
