"""
test_position_monitor_thread_safety.py
---------------------------------------
Test suite for PositionMonitor thread safety fixes.
Simulates concurrent access from Flask thread and asyncio tasks.
"""

import sys
import os
import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(__file__))

from execution.position_monitor import PositionMonitor
from execution.risk_manager import RiskManager


class MockExecutor:
    """Mock OrderExecutor for testing."""
    def __init__(self):
        self._paper = True
        self._mock_mode = False
    
    async def close_paper_position(self, key, price):
        return {
            "entry_price": 100.0,
            "exit_price": price,
            "gross_pnl": (price - 100.0) * 10,
            "total_costs": 50.0,
            "net_pnl": (price - 100.0) * 10 - 50.0,
            "cost_breakdown": {},
        }


def test_concurrent_register_and_read():
    """Test concurrent register() from asyncio and get_open_positions() from thread."""
    print("Test 1: Concurrent register + read...")
    
    executor = MockExecutor()
    risk = RiskManager(account_balance=100000)
    monitor = PositionMonitor(executor=executor, db=None, risk=risk)
    
    errors = []
    
    # Asyncio task: Register positions
    async def register_positions():
        try:
            for i in range(100):
                monitor.register(
                    instrument_key=f"NSE_EQ|TEST{i}",
                    side="BUY",
                    quantity=10,
                    entry_price=100.0,
                    stop_loss=95.0,
                    target=110.0,
                )
                await asyncio.sleep(0.001)  # Small delay
        except Exception as e:
            errors.append(f"register_positions: {e}")
    
    # Thread: Read positions repeatedly
    def read_positions():
        try:
            for _ in range(200):
                positions = monitor.get_open_positions()
                # Iterate over positions (this is where race condition would occur)
                for key, pos in positions.items():
                    _ = pos["side"]
                    _ = pos["quantity"]
                time.sleep(0.001)
        except Exception as e:
            errors.append(f"read_positions: {e}")
    
    # Run concurrently
    with ThreadPoolExecutor(max_workers=2) as executor_pool:
        # Start thread
        future = executor_pool.submit(read_positions)
        
        # Run asyncio task
        asyncio.run(register_positions())
        
        # Wait for thread
        future.result(timeout=10)
    
    if errors:
        print(f"  [FAIL] Errors occurred: {errors}")
        return False
    
    print(f"  [PASS] No race conditions detected (registered {len(monitor._positions)} positions)")
    return True


def test_concurrent_update_and_read():
    """Test concurrent update_price() and get_open_positions()."""
    print("\nTest 2: Concurrent update + read...")
    
    executor = MockExecutor()
    risk = RiskManager(account_balance=100000)
    monitor = PositionMonitor(executor=executor, db=None, risk=risk)
    
    # Pre-register some positions
    for i in range(50):
        monitor.register(
            instrument_key=f"NSE_EQ|TEST{i}",
            side="BUY",
            quantity=10,
            entry_price=100.0,
            stop_loss=95.0,
            target=110.0,
        )
    
    errors = []
    
    # Asyncio task: Update prices
    async def update_prices():
        try:
            for _ in range(100):
                for i in range(50):
                    monitor.update_price(f"NSE_EQ|TEST{i}", 100.0 + i * 0.1)
                await asyncio.sleep(0.001)
        except Exception as e:
            errors.append(f"update_prices: {e}")
    
    # Thread: Read positions
    def read_positions():
        try:
            for _ in range(200):
                positions = monitor.get_open_positions()
                for key, pos in positions.items():
                    _ = pos["current_price"]
                    _ = pos["unrealised_pnl"]
                time.sleep(0.001)
        except Exception as e:
            errors.append(f"read_positions: {e}")
    
    # Run concurrently
    with ThreadPoolExecutor(max_workers=2) as executor_pool:
        future = executor_pool.submit(read_positions)
        asyncio.run(update_prices())
        future.result(timeout=10)
    
    if errors:
        print(f"  [FAIL] Errors occurred: {errors}")
        return False
    
    print(f"  [PASS] No race conditions detected")
    return True


def test_concurrent_deregister_and_read():
    """Test concurrent deregister() and get_open_positions()."""
    print("\nTest 3: Concurrent deregister + read...")
    
    executor = MockExecutor()
    risk = RiskManager(account_balance=100000)
    monitor = PositionMonitor(executor=executor, db=None, risk=risk)
    
    # Pre-register positions
    for i in range(100):
        monitor.register(
            instrument_key=f"NSE_EQ|TEST{i}",
            side="BUY",
            quantity=10,
            entry_price=100.0,
            stop_loss=95.0,
            target=110.0,
        )
    
    errors = []
    
    # Asyncio task: Deregister positions
    async def deregister_positions():
        try:
            for i in range(100):
                monitor.deregister(f"NSE_EQ|TEST{i}")
                await asyncio.sleep(0.001)
        except Exception as e:
            errors.append(f"deregister_positions: {e}")
    
    # Thread: Read positions (should handle shrinking dict)
    def read_positions():
        try:
            for _ in range(200):
                positions = monitor.get_open_positions()
                # This is where "dictionary changed size during iteration" would occur
                for key, pos in positions.items():
                    _ = pos["side"]
                time.sleep(0.001)
        except Exception as e:
            errors.append(f"read_positions: {e}")
    
    # Run concurrently
    with ThreadPoolExecutor(max_workers=2) as executor_pool:
        future = executor_pool.submit(read_positions)
        asyncio.run(deregister_positions())
        future.result(timeout=10)
    
    if errors:
        print(f"  [FAIL] Errors occurred: {errors}")
        return False
    
    print(f"  [PASS] No race conditions detected (remaining positions: {len(monitor._positions)})")
    return True


def test_stress_test():
    """Stress test with many concurrent operations."""
    print("\nTest 4: Stress test (1000 operations)...")
    
    executor = MockExecutor()
    risk = RiskManager(account_balance=100000)
    monitor = PositionMonitor(executor=executor, db=None, risk=risk)
    
    errors = []
    
    # Asyncio task: Mixed operations
    async def mixed_operations():
        try:
            for i in range(500):
                # Register
                monitor.register(
                    instrument_key=f"NSE_EQ|STRESS{i}",
                    side="BUY",
                    quantity=10,
                    entry_price=100.0,
                    stop_loss=95.0,
                    target=110.0,
                )
                # Update
                monitor.update_price(f"NSE_EQ|STRESS{i}", 101.0)
                # Deregister some
                if i % 3 == 0:
                    monitor.deregister(f"NSE_EQ|STRESS{i}")
                await asyncio.sleep(0.0001)
        except Exception as e:
            errors.append(f"mixed_operations: {e}")
    
    # Thread: Continuous reads
    def continuous_reads():
        try:
            for _ in range(1000):
                positions = monitor.get_open_positions()
                for key, pos in positions.items():
                    _ = pos["side"]
                    _ = pos["unrealised_pnl"]
                time.sleep(0.0001)
        except Exception as e:
            errors.append(f"continuous_reads: {e}")
    
    # Run concurrently
    start = time.time()
    with ThreadPoolExecutor(max_workers=2) as executor_pool:
        future = executor_pool.submit(continuous_reads)
        asyncio.run(mixed_operations())
        future.result(timeout=30)
    elapsed = time.time() - start
    
    if errors:
        print(f"  [FAIL] Errors occurred: {errors}")
        return False
    
    print(f"  [PASS] Stress test completed in {elapsed:.2f}s (no race conditions)")
    return True


if __name__ == "__main__":
    print("=" * 60)
    print("  PositionMonitor Thread Safety Test Suite")
    print("=" * 60)
    
    results = []
    
    try:
        results.append(test_concurrent_register_and_read())
        results.append(test_concurrent_update_and_read())
        results.append(test_concurrent_deregister_and_read())
        results.append(test_stress_test())
        
        print("\n" + "=" * 60)
        if all(results):
            print("  [SUCCESS] ALL TESTS PASSED")
            print("  Thread safety verified - no race conditions detected")
        else:
            print("  [FAIL] SOME TESTS FAILED")
            sys.exit(1)
        print("=" * 60)
        
    except Exception as e:
        print(f"\n[ERROR] UNEXPECTED ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
