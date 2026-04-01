"""
test_system_integration.py
---------------------------
Integration test to verify system startup and basic functionality.
"""

import sys
import os
import asyncio

sys.path.insert(0, os.path.dirname(__file__))

# Check imports
print("=" * 60)
print("  System Integration Test")
print("=" * 60)

print("\n1. Testing imports...")
try:
    from core.websocket_client import UpstoxWSClient
    from core.data_stitcher import DataStitcher
    from core.state_reconciler import StateReconciler
    from core.data_gap_healer import DataGapHealer
    from features.feature_engine import FeatureEngine
    from ai_engine.game_theorist_v2 import GameTheoryEngineV2, REGIME_FALLBACK
    from execution.risk_manager import RiskManager
    from execution.order_executor import OrderExecutor
    from execution.position_monitor import PositionMonitor
    from execution.virtual_portfolio import VirtualPortfolio
    from execution.strategy_router import evaluate_trade_signal
    from database.db_manager import DBManager
    print("  [PASS] All imports successful")
except Exception as e:
    print(f"  [FAIL] Import error: {e}")
    sys.exit(1)

print("\n2. Testing component initialization...")
try:
    # RiskManager
    risk = RiskManager(account_balance=100000)
    print("  [PASS] RiskManager initialized")
    
    # VirtualPortfolio
    vp = VirtualPortfolio(starting_balance=50000)
    print("  [PASS] VirtualPortfolio initialized")
    
    # FeatureEngine
    fe = FeatureEngine()
    print("  [PASS] FeatureEngine initialized")
    
    # PositionMonitor (with mock executor)
    class MockExecutor:
        _paper = True
        _mock_mode = False
        async def close_paper_position(self, key, price):
            return {"net_pnl": 0.0}
    
    monitor = PositionMonitor(executor=MockExecutor(), db=None, risk=risk)
    print("  [PASS] PositionMonitor initialized")
    
    # OrderExecutor
    executor = OrderExecutor(
        access_token="mock_token",
        risk_manager=risk,
        db_manager=None,
        mock_mode=True,
        paper_trading=True,
        virtual_portfolio=vp,
    )
    print("  [PASS] OrderExecutor initialized")
    
except Exception as e:
    print(f"  [FAIL] Initialization error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n3. Testing data validation...")
try:
    # Test with valid data
    technicals = {
        "instrument_key": "NSE_EQ|TEST",
        "close": 100.0,
        "vwap": 99.0,
        "rsi_14": 50.0,
        "atr_14": 2.0,
        "buy_pressure": 0.6,
        "obi": 0.1,
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    print(f"  [PASS] Signal generated: {signal.action} - {signal.reason}")
    
    # Test with invalid data
    bad_technicals = {"close": 100.0}  # Missing required keys
    signal = evaluate_trade_signal(bad_technicals, ai_context)
    assert signal.action == "PASS", "Should reject bad data"
    assert "missing" in signal.reason.lower(), "Should mention missing keys"
    print(f"  [PASS] Bad data rejected: {signal.reason}")
    
except Exception as e:
    print(f"  [FAIL] Data validation error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n4. Testing VirtualPortfolio async operations...")
async def test_virtual_portfolio():
    try:
        vp = VirtualPortfolio(starting_balance=50000)
        
        # Open position
        pos = await vp.open_position("NSE_EQ|TEST", "BUY", 10, 100.0)
        assert pos is not None, "Position should open"
        print("  [PASS] Position opened")
        
        # Update tick
        await vp.update_tick("NSE_EQ|TEST", 105.0)
        print("  [PASS] Tick updated")
        
        # Get snapshot
        snapshot = await vp.get_portfolio_snapshot()
        assert snapshot["open_positions"], "Should have open position"
        print(f"  [PASS] Snapshot retrieved: {len(snapshot['open_positions'])} positions")
        
        # Close position
        result = await vp.close_position("NSE_EQ|TEST", 105.0)
        assert result is not None, "Position should close"
        assert result.net_pnl > 0, "Should have profit"
        print(f"  [PASS] Position closed: net_pnl=Rs.{result.net_pnl:.2f}")
        
    except Exception as e:
        print(f"  [FAIL] VirtualPortfolio error: {e}")
        raise

try:
    asyncio.run(test_virtual_portfolio())
except Exception as e:
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n5. Testing PositionMonitor thread safety...")
try:
    import threading
    import time
    
    monitor = PositionMonitor(executor=MockExecutor(), db=None, risk=risk)
    
    # Register position
    monitor.register("NSE_EQ|TEST", "BUY", 10, 100.0, 95.0, 110.0)
    
    # Simulate concurrent access
    errors = []
    
    def read_positions():
        try:
            for _ in range(100):
                positions = monitor.get_open_positions()
                for k, p in positions.items():
                    _ = p["side"]
                time.sleep(0.001)
        except Exception as e:
            errors.append(str(e))
    
    # Start thread
    thread = threading.Thread(target=read_positions)
    thread.start()
    
    # Update from main thread
    for _ in range(100):
        monitor.update_price("NSE_EQ|TEST", 101.0)
        time.sleep(0.001)
    
    thread.join(timeout=5)
    
    if errors:
        print(f"  [FAIL] Thread safety errors: {errors}")
        sys.exit(1)
    
    print("  [PASS] Thread safety verified")
    
except Exception as e:
    print(f"  [FAIL] Thread safety error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n6. Testing AI regime fallback...")
try:
    # Test fallback regime
    regime = REGIME_FALLBACK
    assert regime.regime == "AVOID", "Fallback should be AVOID"
    assert regime.trap_bias == 100, "Fallback should have max trap bias"
    print(f"  [PASS] Fallback regime: {regime.regime} (trap={regime.trap_bias})")
    
except Exception as e:
    print(f"  [FAIL] AI regime error: {e}")
    sys.exit(1)

print("\n" + "=" * 60)
print("  [SUCCESS] ALL INTEGRATION TESTS PASSED")
print("  System is ready for deployment")
print("=" * 60)
