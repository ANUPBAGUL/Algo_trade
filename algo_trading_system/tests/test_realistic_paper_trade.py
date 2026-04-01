"""
tests/test_realistic_paper_trade.py
-------------------------------------
Module 7 — Realistic Paper Trading & Tax Engine Tests.

Core test (as specified):
  - Virtual BUY 100 shares of Reliance @ Rs.2900
  - Price moves to Rs.2910
  - Virtual SELL @ Rs.2910
  - Assert net_pnl in SQLite matches calculate_real_world_pnl() exactly

Additional tests:
  1. calculate_real_world_pnl() — verify every cost component manually.
  2. Slippage applied: actual_buy > paper_buy, actual_sell < paper_sell.
  3. Brokerage cap: min(20, turnover * 0.0005) per leg.
  4. Full lifecycle DB assertion: net_pnl, fees, is_paper_trade=1.
  5. Unrealised PnL updates on tick before close.
  6. PAPER_TRADING_MODE toggle: OrderExecutor routes to VirtualPortfolio.
  7. Dashboard paper_mode flag in /api/system_status.

Run:
    python tests/test_realistic_paper_trade.py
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

# ── Test parameters (as specified in requirements) ────────────────────────────
INSTRUMENT   = "NSE_EQ|RELIANCE"
BUY_PRICE    = 2900.0
SELL_PRICE   = 2910.0
QUANTITY     = 100
BALANCE      = 500_000.0   # Rs.5 lakh — enough for 100 shares @ 2900


# ── Helper ────────────────────────────────────────────────────────────────────

async def make_db() -> DBManager:
    db = DBManager(db_path=":memory:")
    await db.init()
    return db


# ── Test 1: calculate_real_world_pnl — manual verification ───────────────────

def test_cost_function_components():
    """Verify every line of calculate_real_world_pnl() independently."""
    result = calculate_real_world_pnl(BUY_PRICE, SELL_PRICE, QUANTITY)

    actual_buy  = BUY_PRICE  * 1.0005
    actual_sell = SELL_PRICE * 0.9995
    buy_tv      = actual_buy  * QUANTITY
    sell_tv     = actual_sell * QUANTITY
    total_tv    = buy_tv + sell_tv

    exp_brokerage = min(20.0, buy_tv * 0.0005) + min(20.0, sell_tv * 0.0005)
    exp_stt       = sell_tv  * 0.00025
    exp_exchange  = total_tv * 0.0000322
    exp_sebi      = total_tv * 0.000001
    exp_stamp     = buy_tv   * 0.00003
    exp_gst       = (exp_brokerage + exp_exchange + exp_sebi) * 0.18
    exp_friction  = exp_brokerage + exp_stt + exp_exchange + exp_sebi + exp_stamp + exp_gst
    exp_net       = (sell_tv - buy_tv) - exp_friction

    cb = result["cost_breakdown"]
    assert abs(result["actual_buy"]  - actual_buy)    < 0.001
    assert abs(result["actual_sell"] - actual_sell)   < 0.001
    assert abs(cb["brokerage"]       - exp_brokerage) < 0.001
    assert abs(cb["stt"]             - exp_stt)       < 0.001
    assert abs(cb["exchange_charge"] - exp_exchange)  < 0.001
    assert abs(cb["sebi_charge"]     - exp_sebi)      < 0.001
    assert abs(cb["stamp_duty"]      - exp_stamp)     < 0.001
    assert abs(cb["gst"]             - exp_gst)       < 0.001
    assert abs(result["fees"]        - exp_friction)  < 0.001
    assert abs(result["net_pnl"]     - exp_net)       < 0.001

    print(f"PASS test_cost_function_components")
    print(f"     actual_buy=Rs.{result['actual_buy']:.4f}  actual_sell=Rs.{result['actual_sell']:.4f}")
    print(f"     brokerage=Rs.{cb['brokerage']:.4f}  stt=Rs.{cb['stt']:.4f}  "
          f"exchange=Rs.{cb['exchange_charge']:.4f}  sebi=Rs.{cb['sebi_charge']:.4f}  "
          f"stamp=Rs.{cb['stamp_duty']:.4f}  gst=Rs.{cb['gst']:.4f}")
    print(f"     total_fees=Rs.{result['fees']:.4f}  net_pnl=Rs.{result['net_pnl']:.4f}")


def test_slippage_direction():
    """actual_buy must be higher than paper_buy; actual_sell lower than paper_sell."""
    result = calculate_real_world_pnl(BUY_PRICE, SELL_PRICE, QUANTITY)
    assert result["actual_buy"]  > BUY_PRICE,  "Slippage must increase buy price"
    assert result["actual_sell"] < SELL_PRICE, "Slippage must decrease sell price"
    print("PASS test_slippage_direction")


def test_brokerage_cap():
    """For small trades, brokerage = 0.05% of turnover (below Rs.20 cap)."""
    # 1 share @ Rs.10 → turnover = Rs.10 → 0.05% = Rs.0.005 < Rs.20
    result = calculate_real_world_pnl(10.0, 11.0, 1)
    cb = result["cost_breakdown"]
    assert cb["brokerage"] < 20.0, "Small trade brokerage should be below Rs.20 cap"

    # 100 shares @ Rs.5000 → buy turnover = Rs.500,250 → 0.05% = Rs.250.12 → capped at Rs.20
    result2 = calculate_real_world_pnl(5000.0, 5010.0, 100)
    cb2 = result2["cost_breakdown"]
    assert abs(cb2["brokerage"] - 40.0) < 0.01, f"Large trade brokerage should be Rs.40 (2x Rs.20 cap), got {cb2['brokerage']}"
    print(f"PASS test_brokerage_cap  (small=Rs.{cb['brokerage']:.4f}, large=Rs.{cb2['brokerage']:.4f})")


def test_net_pnl_less_than_gross():
    """Net PnL must always be less than gross PnL due to friction."""
    result    = calculate_real_world_pnl(BUY_PRICE, SELL_PRICE, QUANTITY)
    gross_pnl = (SELL_PRICE - BUY_PRICE) * QUANTITY
    assert result["net_pnl"] < gross_pnl
    assert result["fees"]    > 0
    print(f"PASS test_net_pnl_less_than_gross  (gross=Rs.{gross_pnl:.2f}  net=Rs.{result['net_pnl']:.4f}  fees=Rs.{result['fees']:.4f})")


# ── Test 5: Unrealised PnL on tick ────────────────────────────────────────────

def test_unrealised_pnl_on_tick():
    vp  = VirtualPortfolio(starting_balance=BALANCE)
    pos = vp.open_position(INSTRUMENT, "BUY", QUANTITY, BUY_PRICE)
    assert pos is not None

    vp.update_tick(INSTRUMENT, SELL_PRICE)
    snap = vp.get_portfolio_snapshot()

    expected_unrealised = (SELL_PRICE - BUY_PRICE) * QUANTITY   # pre-cost approximation
    assert abs(snap["unrealised_pnl"] - expected_unrealised) < 0.01
    print(f"PASS test_unrealised_pnl_on_tick  (unrealised=Rs.{snap['unrealised_pnl']:.2f})")


# ── CORE TEST: Full lifecycle with DB assertion ───────────────────────────────

async def test_reliance_paper_trade_db_assertion():
    """
    THE CORE TEST (as specified in requirements):

    1. Virtual BUY 100 shares of Reliance @ Rs.2900
    2. Price moves to Rs.2910 (tick update)
    3. Virtual SELL @ Rs.2910
    4. Assert SQLite row has:
       - is_paper_trade = 1
       - paper_net_pnl  = calculate_real_world_pnl(2900, 2910, 100)["net_pnl"]
       - paper_costs    = calculate_real_world_pnl(2900, 2910, 100)["fees"]
       - final_action   = "SELL" (the close log)
    """
    db = await make_db()

    # Pre-compute expected values from the canonical cost function
    expected = calculate_real_world_pnl(BUY_PRICE, SELL_PRICE, QUANTITY)

    vp = VirtualPortfolio(starting_balance=BALANCE)

    # Step 1: Open BUY position
    pos = vp.open_position(INSTRUMENT, "BUY", QUANTITY, BUY_PRICE)
    assert pos is not None, "Position should open successfully"
    assert pos.entry_price == BUY_PRICE

    # Log the BUY signal to DB
    await db.log_signal(
        technicals={"instrument_key": INSTRUMENT, "close": BUY_PRICE,
                    "vwap": 2880.0, "rsi_14": 55.0, "atr_14": 12.0,
                    "buy_pressure": 0.65, "obi": 0.003, "poc_price": 2870.0},
        ai_context={"is_trap_probability": 15, "recommended_stance": "Follow",
                    "confidence_score": 70, "reasoning": "Momentum BUY test"},
        final_action="BUY",
        quantity=QUANTITY,
        reason="Test BUY — Reliance paper trade",
        is_paper_trade=True,
        paper_trade_result={
            "entry_price":    pos.entry_price,
            "exit_price":     None,
            "gross_pnl":      None,
            "total_costs":    None,
            "net_pnl":        None,
            "cost_breakdown": None,
        },
    )

    # Step 2: Price moves to Rs.2910
    vp.update_tick(INSTRUMENT, SELL_PRICE)
    snap = vp.get_portfolio_snapshot()
    assert len(snap["open_positions"]) == 1
    assert snap["open_positions"][0]["current_price"] == SELL_PRICE

    # Step 3: Close position at Rs.2910
    result = vp.close_position(INSTRUMENT, SELL_PRICE)
    assert result is not None
    assert result.entry_price == BUY_PRICE
    assert result.exit_price  == SELL_PRICE

    # Step 4: Assert net_pnl matches canonical cost function EXACTLY
    assert abs(result.net_pnl    - expected["net_pnl"]) < 0.001, (
        f"net_pnl mismatch: got {result.net_pnl}, expected {expected['net_pnl']}"
    )
    assert abs(result.total_costs - expected["fees"]) < 0.001, (
        f"fees mismatch: got {result.total_costs}, expected {expected['fees']}"
    )

    # Log the SELL (close) to DB
    await db.log_signal(
        technicals={"instrument_key": INSTRUMENT, "close": SELL_PRICE,
                    "vwap": 2880.0, "rsi_14": 58.0, "atr_14": 12.0,
                    "buy_pressure": 0.60, "obi": 0.002, "poc_price": 2870.0},
        ai_context={"is_trap_probability": 20, "recommended_stance": "Follow",
                    "confidence_score": 65, "reasoning": "Target hit — closing"},
        final_action="SELL",
        quantity=QUANTITY,
        reason="Target hit — paper trade close",
        is_paper_trade=True,
        paper_trade_result={
            "entry_price":    result.entry_price,
            "exit_price":     result.exit_price,
            "gross_pnl":      result.gross_pnl,
            "total_costs":    result.total_costs,
            "net_pnl":        result.net_pnl,
            "cost_breakdown": result.cost_breakdown,
        },
    )

    # Step 5: Assert DB row
    rows = await db.get_recent_signals(limit=10)
    close_row = rows[0]   # most recent = the SELL log

    assert close_row["is_paper_trade"]    == 1,          "is_paper_trade must be 1"
    assert close_row["final_action"]      == "SELL",     "final_action must be SELL"
    assert close_row["paper_entry_price"] == BUY_PRICE,  f"entry_price must be {BUY_PRICE}"
    assert close_row["paper_exit_price"]  == SELL_PRICE, f"exit_price must be {SELL_PRICE}"

    assert abs(close_row["paper_net_pnl"] - expected["net_pnl"]) < 0.001, (
        f"DB net_pnl={close_row['paper_net_pnl']} != expected={expected['net_pnl']}"
    )
    assert abs(close_row["paper_costs"] - expected["fees"]) < 0.001, (
        f"DB costs={close_row['paper_costs']} != expected={expected['fees']}"
    )

    # Verify cost breakdown JSON stored in DB
    stored_breakdown = json.loads(close_row["paper_cost_detail"])
    assert "stt"             in stored_breakdown
    assert "brokerage"       in stored_breakdown
    assert "exchange_charge" in stored_breakdown
    assert "gst"             in stored_breakdown

    await db.close()

    print(f"PASS test_reliance_paper_trade_db_assertion")
    print(f"     BUY  100 x Reliance @ Rs.{BUY_PRICE}")
    print(f"     SELL 100 x Reliance @ Rs.{SELL_PRICE}")
    print(f"     gross_pnl  = Rs.{result.gross_pnl:.4f}")
    print(f"     fees       = Rs.{result.total_costs:.4f}")
    print(f"     net_pnl    = Rs.{result.net_pnl:.4f}  (DB verified)")
    print(f"     breakdown  : {result.cost_breakdown}")


# ── Test 7: OrderExecutor paper mode toggle ───────────────────────────────────

async def test_order_executor_paper_mode():
    """OrderExecutor with paper_trading=True must not set _order_api."""
    db  = await make_db()
    rm  = RiskManager(account_balance=BALANCE)
    exe = OrderExecutor(risk_manager=rm, db_manager=db, paper_trading=True)

    assert exe._order_api is None, "_order_api must be None in paper mode"
    assert exe._paper     is True
    assert exe._vp        is not None, "VirtualPortfolio must be initialised"
    await db.close()
    print("PASS test_order_executor_paper_mode")


# ── Test 8: Dashboard paper_mode flag ────────────────────────────────────────

def test_dashboard_paper_mode_flag():
    import config.settings as s
    from dashboard.app import app
    original = s.PAPER_TRADING_MODE
    s.PAPER_TRADING_MODE = True

    client = app.test_client()
    r      = client.get("/api/system_status")
    data   = r.get_json()
    assert data["paper_mode"] is True

    s.PAPER_TRADING_MODE = original
    print("PASS test_dashboard_paper_mode_flag")


# ── Runner ────────────────────────────────────────────────────────────────────

async def _run_async():
    await test_reliance_paper_trade_db_assertion()
    await test_order_executor_paper_mode()

if __name__ == "__main__":
    print("\n=== Realistic Paper Trading & Tax Engine Tests ===\n")

    test_cost_function_components()
    test_slippage_direction()
    test_brokerage_cap()
    test_net_pnl_less_than_gross()
    test_unrealised_pnl_on_tick()
    asyncio.run(_run_async())
    test_dashboard_paper_mode_flag()

    print("\nAll tests passed.\n")
