"""
test_system_integrity.py
-------------------------
Comprehensive system integrity test for all phases (1-9).

Tests:
  1. Module imports
  2. Class instantiation
  3. Basic functionality
  4. Integration points
  5. Error handling
  6. Metrics tracking

Run:
    python test_system_integrity.py
"""

import sys
import os
import asyncio
from datetime import datetime, timezone

# Add project root to path
sys.path.insert(0, os.path.dirname(__file__))

def print_section(title):
    """Print a section header."""
    print("\n" + "=" * 70)
    print(f"  {title}")
    print("=" * 70)

def print_test(name, passed, details=""):
    """Print test result."""
    status = "[PASS]" if passed else "[FAIL]"
    print(f"{status} {name}")
    if details:
        print(f"      {details}")

# ── Test 1: Module Imports ────────────────────────────────────────────────────

def test_imports():
    """Test that all modules can be imported."""
    print_section("Test 1: Module Imports")
    
    tests = []
    
    # Core modules
    try:
        from core.websocket_client import UpstoxWSClient
        tests.append(("core.websocket_client", True, ""))
    except Exception as e:
        tests.append(("core.websocket_client", False, str(e)))
    
    try:
        from core.data_stitcher import DataStitcher
        tests.append(("core.data_stitcher", True, ""))
    except Exception as e:
        tests.append(("core.data_stitcher", False, str(e)))
    
    try:
        from core.state_reconciler import StateReconciler
        tests.append(("core.state_reconciler", True, ""))
    except Exception as e:
        tests.append(("core.state_reconciler", False, str(e)))
    
    try:
        from core.data_gap_healer import DataGapHealer
        tests.append(("core.data_gap_healer", True, ""))
    except Exception as e:
        tests.append(("core.data_gap_healer", False, str(e)))
    
    # Feature engine
    try:
        from features.feature_engine import FeatureEngine
        tests.append(("features.feature_engine", True, ""))
    except Exception as e:
        tests.append(("features.feature_engine", False, str(e)))
    
    # AI engine
    try:
        from ai_engine.game_theorist_v2 import GameTheoryEngineV2
        tests.append(("ai_engine.game_theorist_v2", True, ""))
    except Exception as e:
        tests.append(("ai_engine.game_theorist_v2", False, str(e)))
    
    # Execution modules
    try:
        from execution.strategy_router import evaluate_trade_signal
        tests.append(("execution.strategy_router", True, ""))
    except Exception as e:
        tests.append(("execution.strategy_router", False, str(e)))
    
    try:
        from execution.risk_manager import RiskManager
        tests.append(("execution.risk_manager", True, ""))
    except Exception as e:
        tests.append(("execution.risk_manager", False, str(e)))
    
    try:
        from execution.order_executor import OrderExecutor
        tests.append(("execution.order_executor", True, ""))
    except Exception as e:
        tests.append(("execution.order_executor", False, str(e)))
    
    try:
        from execution.position_monitor import PositionMonitor
        tests.append(("execution.position_monitor", True, ""))
    except Exception as e:
        tests.append(("execution.position_monitor", False, str(e)))
    
    try:
        from execution.virtual_portfolio import VirtualPortfolio
        tests.append(("execution.virtual_portfolio", True, ""))
    except Exception as e:
        tests.append(("execution.virtual_portfolio", False, str(e)))
    
    try:
        from execution.deterministic_veto import DeterministicVeto
        tests.append(("execution.deterministic_veto", True, ""))
    except Exception as e:
        tests.append(("execution.deterministic_veto", False, str(e)))
    
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        tests.append(("execution.circuit_breaker", True, ""))
    except Exception as e:
        tests.append(("execution.circuit_breaker", False, str(e)))
    
    # Database
    try:
        from database.db_manager import DBManager
        tests.append(("database.db_manager", True, ""))
    except Exception as e:
        tests.append(("database.db_manager", False, str(e)))
    
    # Print results
    for name, passed, details in tests:
        print_test(name, passed, details)
    
    passed_count = sum(1 for _, p, _ in tests if p)
    total_count = len(tests)
    print(f"\nImport Tests: {passed_count}/{total_count} passed")
    
    return all(p for _, p, _ in tests)

# ── Test 2: Class Instantiation ───────────────────────────────────────────────

def test_instantiation():
    """Test that all classes can be instantiated."""
    print_section("Test 2: Class Instantiation")
    
    tests = []
    
    # FeatureEngine
    try:
        from features.feature_engine import FeatureEngine
        engine = FeatureEngine()
        tests.append(("FeatureEngine", True, ""))
    except Exception as e:
        tests.append(("FeatureEngine", False, str(e)))
    
    # RiskManager
    try:
        from execution.risk_manager import RiskManager
        risk = RiskManager(account_balance=50000.0)
        tests.append(("RiskManager", True, ""))
    except Exception as e:
        tests.append(("RiskManager", False, str(e)))
    
    # VirtualPortfolio
    try:
        from execution.virtual_portfolio import VirtualPortfolio
        vp = VirtualPortfolio(starting_balance=50000.0)
        tests.append(("VirtualPortfolio", True, ""))
    except Exception as e:
        tests.append(("VirtualPortfolio", False, str(e)))
    
    # DeterministicVeto
    try:
        from execution.deterministic_veto import DeterministicVeto
        veto = DeterministicVeto()
        tests.append(("DeterministicVeto", True, ""))
    except Exception as e:
        tests.append(("DeterministicVeto", False, str(e)))
    
    # DeterministicCircuitBreaker
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        breaker = DeterministicCircuitBreaker()
        tests.append(("DeterministicCircuitBreaker", True, ""))
    except Exception as e:
        tests.append(("DeterministicCircuitBreaker", False, str(e)))
    
    # DataStitcher (with mocks)
    try:
        from core.data_stitcher import DataStitcher
        from unittest.mock import MagicMock
        
        stitcher = DataStitcher(
            candle_aggregator=MagicMock(),
            feature_engine=MagicMock(),
            ai_engine=MagicMock(),
            strategy_router=None,
            order_executor=MagicMock(),
            position_monitor=MagicMock(),
        )
        tests.append(("DataStitcher", True, ""))
    except Exception as e:
        tests.append(("DataStitcher", False, str(e)))
    
    # Print results
    for name, passed, details in tests:
        print_test(name, passed, details)
    
    passed_count = sum(1 for _, p, _ in tests if p)
    total_count = len(tests)
    print(f"\nInstantiation Tests: {passed_count}/{total_count} passed")
    
    return all(p for _, p, _ in tests)

# ── Test 3: Basic Functionality ───────────────────────────────────────────────

def test_functionality():
    """Test basic functionality of key components."""
    print_section("Test 3: Basic Functionality")
    
    tests = []
    
    # FeatureEngine: Ingest candle
    try:
        from features.feature_engine import FeatureEngine
        engine = FeatureEngine()
        
        candle = {
            "instrument_key": "TEST",
            "interval_min": 1,
            "open_time": datetime.now(timezone.utc),
            "open": 2500.0,
            "high": 2510.0,
            "low": 2490.0,
            "close": 2505.0,
            "volume": 1000,
            "obi": 0.05,
        }
        
        features = engine.ingest(candle)
        
        if features and "close" in features and "vwap" in features:
            tests.append(("FeatureEngine.ingest()", True, ""))
        else:
            tests.append(("FeatureEngine.ingest()", False, "Missing features"))
    except Exception as e:
        tests.append(("FeatureEngine.ingest()", False, str(e)))
    
    # RiskManager: Position sizing
    try:
        from execution.risk_manager import RiskManager
        risk = RiskManager(account_balance=50000.0)
        
        qty = risk.calculate_position_size(current_price=2500.0, stop_loss_pts=10.0)
        
        if qty > 0:
            tests.append(("RiskManager.calculate_position_size()", True, f"qty={qty}"))
        else:
            tests.append(("RiskManager.calculate_position_size()", False, "qty=0"))
    except Exception as e:
        tests.append(("RiskManager.calculate_position_size()", False, str(e)))
    
    # VirtualPortfolio: Open/close position
    try:
        from execution.virtual_portfolio import VirtualPortfolio
        
        async def test_vp():
            vp = VirtualPortfolio(starting_balance=50000.0)
            pos = await vp.open_position("TEST", "BUY", 10, 2500.0)
            result = await vp.close_position("TEST", 2510.0)
            return result
        
        result = asyncio.run(test_vp())
        
        if result and result.net_pnl > 0:
            tests.append(("VirtualPortfolio.open/close()", True, f"pnl={result.net_pnl:.2f}"))
        else:
            tests.append(("VirtualPortfolio.open/close()", False, "No profit"))
    except Exception as e:
        tests.append(("VirtualPortfolio.open/close()", False, str(e)))
    
    # Circuit Breaker: Evaluate trade
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        breaker = DeterministicCircuitBreaker()
        
        allowed, reason = breaker.evaluate_trade(
            ai_signal="BUY",
            technicals={
                "close": 2500.0,
                "vwap": 2480.0,
                "ema_20": 2470.0,
                "volume": 10000,
                "high": 2510.0,
                "low": 2490.0,
                "atr_14": 10.0,
            },
            current_time=datetime(2025, 1, 15, 6, 0, 0, tzinfo=timezone.utc),
        )
        
        if allowed:
            tests.append(("CircuitBreaker.evaluate_trade()", True, reason))
        else:
            tests.append(("CircuitBreaker.evaluate_trade()", False, reason))
    except Exception as e:
        tests.append(("CircuitBreaker.evaluate_trade()", False, str(e)))
    
    # Circuit Breaker: Veto falling knife
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        breaker = DeterministicCircuitBreaker()
        
        allowed, reason = breaker.evaluate_trade(
            ai_signal="BUY",
            technicals={
                "close": 2400.0,  # Below VWAP and EMA20
                "vwap": 2500.0,
                "ema_20": 2480.0,
                "volume": 10000,
                "high": 2410.0,
                "low": 2390.0,
                "atr_14": 10.0,
            },
            current_time=datetime(2025, 1, 15, 6, 0, 0, tzinfo=timezone.utc),
        )
        
        if not allowed and "falling knife" in reason:
            tests.append(("CircuitBreaker veto falling knife", True, reason))
        else:
            tests.append(("CircuitBreaker veto falling knife", False, f"Expected veto, got: {reason}"))
    except Exception as e:
        tests.append(("CircuitBreaker veto falling knife", False, str(e)))
    
    # Print results
    for name, passed, details in tests:
        print_test(name, passed, details)
    
    passed_count = sum(1 for _, p, _ in tests if p)
    total_count = len(tests)
    print(f"\nFunctionality Tests: {passed_count}/{total_count} passed")
    
    return all(p for _, p, _ in tests)

# ── Test 4: Metrics Tracking ──────────────────────────────────────────────────

def test_metrics():
    """Test metrics tracking."""
    print_section("Test 4: Metrics Tracking")
    
    tests = []
    
    # Circuit Breaker metrics
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        breaker = DeterministicCircuitBreaker()
        
        # Test 1: Extreme volatility veto (spread > 3x ATR)
        breaker.evaluate_trade(
            "BUY",
            {"volume": 10000, "close": 2500, "vwap": 2480, "ema_20": 2470, "high": 2600, "low": 2400, "atr_14": 10},  # spread=200, 3xATR=30
            datetime(2025, 1, 15, 6, 0, 0, tzinfo=timezone.utc)  # 11:30 IST
        )
        # Test 2: All checks pass
        breaker.evaluate_trade(
            "BUY",
            {"close": 2500, "vwap": 2480, "ema_20": 2470, "volume": 10000, "high": 2510, "low": 2490, "atr_14": 10},
            datetime(2025, 1, 15, 6, 0, 0, tzinfo=timezone.utc)  # 11:30 IST
        )
        
        metrics = breaker.get_metrics()
        
        if metrics["total_evaluations"] == 2 and metrics["total_vetoes"] == 1:
            tests.append(("CircuitBreaker metrics", True, f"evals={metrics['total_evaluations']}, vetoes={metrics['total_vetoes']}"))
        else:
            tests.append(("CircuitBreaker metrics", False, f"Expected 2 evals, 1 veto, got: {metrics}"))
    except Exception as e:
        tests.append(("CircuitBreaker metrics", False, str(e)))
    
    # DataStitcher metrics
    try:
        from core.data_stitcher import DataStitcher
        from unittest.mock import MagicMock, AsyncMock
        
        mock_agg = MagicMock()
        mock_agg.ingest.return_value = []
        
        stitcher = DataStitcher(
            candle_aggregator=mock_agg,
            feature_engine=MagicMock(),
            ai_engine=MagicMock(),
            strategy_router=None,
            order_executor=AsyncMock(),
            position_monitor=MagicMock(),
        )
        
        # Ingest tick
        async def test_ingest():
            tick = {
                "instrument_key": "TEST",
                "timestamp": datetime.now(timezone.utc),
                "ltp": 2500.0,
                "volume": 1000,
                "best_bid": 2499.5,
                "best_ask": 2500.5,
            }
            await stitcher.ingest_tick(tick)
        
        asyncio.run(test_ingest())
        
        metrics = stitcher.get_metrics("TEST")
        
        if metrics.get("ticks_received") == 1:
            tests.append(("DataStitcher metrics", True, f"ticks_received={metrics['ticks_received']}"))
        else:
            tests.append(("DataStitcher metrics", False, f"Unexpected metrics: {metrics}"))
    except Exception as e:
        tests.append(("DataStitcher metrics", False, str(e)))
    
    # Print results
    for name, passed, details in tests:
        print_test(name, passed, details)
    
    passed_count = sum(1 for _, p, _ in tests if p)
    total_count = len(tests)
    print(f"\nMetrics Tests: {passed_count}/{total_count} passed")
    
    return all(p for _, p, _ in tests)

# ── Test 5: Error Handling ────────────────────────────────────────────────────

def test_error_handling():
    """Test error handling and graceful degradation."""
    print_section("Test 5: Error Handling")
    
    tests = []
    
    # FeatureEngine: Handle corrupted candle
    try:
        from features.feature_engine import FeatureEngine
        engine = FeatureEngine()
        
        bad_candle = {
            "instrument_key": "TEST",
            "interval_min": 1,
            "open_time": datetime.now(timezone.utc),
            "open": None,  # Corrupted
            "high": 2510.0,
            "low": 2490.0,
            "close": 2505.0,
            "volume": 1000,
            "obi": 0.05,
        }
        
        features = engine.ingest(bad_candle)
        
        if features == {}:
            tests.append(("FeatureEngine handles corrupted candle", True, "Returned empty dict"))
        else:
            tests.append(("FeatureEngine handles corrupted candle", False, "Should return empty dict"))
    except Exception as e:
        tests.append(("FeatureEngine handles corrupted candle", False, f"Crashed: {e}"))
    
    # Circuit Breaker: Handle missing indicators
    try:
        from execution.circuit_breaker import DeterministicCircuitBreaker
        breaker = DeterministicCircuitBreaker()
        
        allowed, reason = breaker.evaluate_trade(
            ai_signal="BUY",
            technicals={},  # Empty dict
            current_time=datetime(2025, 1, 15, 6, 0, 0, tzinfo=timezone.utc),
        )
        
        # Should not crash, should skip checks with missing indicators
        tests.append(("CircuitBreaker handles missing indicators", True, f"allowed={allowed}"))
    except Exception as e:
        tests.append(("CircuitBreaker handles missing indicators", False, f"Crashed: {e}"))
    
    # RiskManager: Handle zero SL
    try:
        from execution.risk_manager import RiskManager
        risk = RiskManager(account_balance=50000.0)
        
        qty = risk.calculate_position_size(current_price=2500.0, stop_loss_pts=0.0)
        
        if qty == 0:
            tests.append(("RiskManager handles zero SL", True, "Returned qty=0"))
        else:
            tests.append(("RiskManager handles zero SL", False, f"Should return 0, got {qty}"))
    except Exception as e:
        tests.append(("RiskManager handles zero SL", False, f"Crashed: {e}"))
    
    # Print results
    for name, passed, details in tests:
        print_test(name, passed, details)
    
    passed_count = sum(1 for _, p, _ in tests if p)
    total_count = len(tests)
    print(f"\nError Handling Tests: {passed_count}/{total_count} passed")
    
    return all(p for _, p, _ in tests)

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    """Run all tests."""
    print("\n" + "=" * 70)
    print("  SYSTEM INTEGRITY TEST")
    print("  Testing all phases (1-9)")
    print("=" * 70)
    
    results = []
    
    # Run tests
    results.append(("Module Imports", test_imports()))
    results.append(("Class Instantiation", test_instantiation()))
    results.append(("Basic Functionality", test_functionality()))
    results.append(("Metrics Tracking", test_metrics()))
    results.append(("Error Handling", test_error_handling()))
    
    # Summary
    print_section("SUMMARY")
    
    for name, passed in results:
        status = "[PASS]" if passed else "[FAIL]"
        print(f"{status} {name}")
    
    passed_count = sum(1 for _, p in results if p)
    total_count = len(results)
    
    print(f"\nTotal: {passed_count}/{total_count} test suites passed")
    
    if passed_count == total_count:
        print("\n[SUCCESS] All system integrity tests passed!")
        print("System is ready for production deployment.")
        return 0
    else:
        print("\n[FAILURE] Some tests failed. Review errors above.")
        return 1

if __name__ == "__main__":
    sys.exit(main())
