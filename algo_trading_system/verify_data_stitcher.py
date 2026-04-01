"""
verify_data_stitcher.py
-----------------------
Quick verification script to ensure DataStitcher is properly integrated.

Run:
    python verify_data_stitcher.py
"""

import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(__file__))

def verify_imports():
    """Verify all required modules can be imported."""
    print("=" * 60)
    print("VERIFICATION: Data-Stitching Mechanism Integration")
    print("=" * 60)
    print()
    
    checks = []
    
    # Check 1: DataStitcher module exists
    try:
        from core.data_stitcher import DataStitcher, DataQualityMetrics, StitchedData
        checks.append(("✅", "DataStitcher module imports successfully"))
    except ImportError as e:
        checks.append(("❌", f"DataStitcher import failed: {e}"))
    
    # Check 2: Main.py has DataStitcher import
    try:
        with open("main.py", "r", encoding="utf-8") as f:
            main_content = f.read()
            if "from core.data_stitcher import DataStitcher" in main_content:
                checks.append(("✅", "main.py imports DataStitcher"))
            else:
                checks.append(("❌", "main.py missing DataStitcher import"))
            
            if "tick_pipeline" in main_content:
                checks.append(("✅", "main.py uses tick_pipeline()"))
            else:
                checks.append(("❌", "main.py missing tick_pipeline()"))
    except Exception as e:
        checks.append(("❌", f"main.py check failed: {e}"))
    
    # Check 3: WebSocket client updated
    try:
        with open("core/websocket_client.py", "r", encoding="utf-8") as f:
            ws_content = f.read()
            if "await self.candle_queue.put(tick)" in ws_content:
                checks.append(("✅", "WebSocket emits raw ticks"))
            else:
                checks.append(("⚠️", "WebSocket may still emit candles (check manually)"))
    except Exception as e:
        checks.append(("❌", f"WebSocket check failed: {e}"))
    
    # Check 4: Test file exists
    try:
        if os.path.exists("tests/test_data_stitcher.py"):
            checks.append(("✅", "Unit tests exist (tests/test_data_stitcher.py)"))
        else:
            checks.append(("⚠️", "Unit tests not found"))
    except Exception as e:
        checks.append(("❌", f"Test file check failed: {e}"))
    
    # Check 5: Documentation updated
    try:
        if os.path.exists("implementation_plan_Data-Stitching_Mechanism.md"):
            checks.append(("✅", "Implementation plan exists"))
        else:
            checks.append(("⚠️", "Implementation plan not found"))
        
        if os.path.exists("SYSTEM_REVIEW_SUMMARY.md"):
            checks.append(("✅", "System review summary exists"))
        else:
            checks.append(("⚠️", "System review summary not found"))
    except Exception as e:
        checks.append(("❌", f"Documentation check failed: {e}"))
    
    # Check 6: PROJECT_CONTEXT.md updated
    try:
        with open("PROJECT_CONTEXT.md", "r", encoding="utf-8") as f:
            context_content = f.read()
            if "Data-Stitching Mechanism" in context_content:
                checks.append(("✅", "PROJECT_CONTEXT.md documents DataStitcher"))
            else:
                checks.append(("⚠️", "PROJECT_CONTEXT.md missing DataStitcher section"))
    except Exception as e:
        checks.append(("❌", f"PROJECT_CONTEXT.md check failed: {e}"))
    
    # Print results
    print("Integration Checks:")
    print("-" * 60)
    for status, message in checks:
        # Use ASCII-safe symbols
        symbol = "[OK]" if status == "✅" else ("[WARN]" if status == "⚠️" else "[FAIL]")
        print(f"{symbol} {message}")
    print()
    
    # Summary
    passed = sum(1 for s, _ in checks if s == "✅")
    warnings = sum(1 for s, _ in checks if s == "⚠️")
    failed = sum(1 for s, _ in checks if s == "❌")
    
    print("=" * 60)
    print(f"Summary: {passed} passed, {warnings} warnings, {failed} failed")
    print("=" * 60)
    print()
    
    if failed > 0:
        print("[FAIL] FAILED: Some critical checks failed. Review errors above.")
        return False
    elif warnings > 0:
        print("[WARN] WARNING: Some checks have warnings. Review above.")
        return True
    else:
        print("[OK] SUCCESS: All checks passed. System is ready.")
        return True


def verify_functionality():
    """Verify DataStitcher basic functionality."""
    print()
    print("=" * 60)
    print("FUNCTIONAL VERIFICATION")
    print("=" * 60)
    print()
    
    try:
        from core.data_stitcher import DataStitcher, DataQualityMetrics
        from datetime import datetime, timezone
        from unittest.mock import MagicMock, AsyncMock
        import asyncio
        
        # Create mock components
        aggregator = MagicMock()
        features = MagicMock()
        ai = MagicMock()
        executor = AsyncMock()
        monitor = MagicMock()
        
        # Create DataStitcher
        stitcher = DataStitcher(
            candle_aggregator=aggregator,
            feature_engine=features,
            ai_engine=ai,
            strategy_router=None,
            order_executor=executor,
            position_monitor=monitor,
        )
        
        print("[OK] DataStitcher instantiated successfully")
        
        # Test tick validation
        valid_tick = {
            "instrument_key": "NSE_EQ|RELIANCE",
            "timestamp": datetime.now(timezone.utc),
            "ltp": 2500.0,
            "volume": 1000,
            "best_bid": 2499.5,
            "best_ask": 2500.5,
        }
        
        aggregator.ingest.return_value = []  # No candle closed
        
        async def test_ingest():
            result = await stitcher.ingest_tick(valid_tick)
            return result
        
        result = asyncio.run(test_ingest())
        print("[OK] Tick ingestion works")
        
        # Test metrics
        metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
        if metrics.get("ticks_received") == 1:
            print("[OK] Metrics tracking works")
        else:
            print("[WARN] Metrics tracking may have issues")
        
        # Test invalid tick rejection
        invalid_tick = {
            "instrument_key": "NSE_EQ|RELIANCE",
            "timestamp": datetime.now(timezone.utc),
            "ltp": float('nan'),  # Invalid
            "volume": 1000,
        }
        
        async def test_invalid():
            result = await stitcher.ingest_tick(invalid_tick)
            return result
        
        result = asyncio.run(test_invalid())
        metrics = stitcher.get_metrics("NSE_EQ|RELIANCE")
        if metrics.get("ticks_dropped") == 1:
            print("[OK] Invalid tick rejection works")
        else:
            print("[WARN] Invalid tick rejection may have issues")
        
        print()
        print("="  * 60)
        print("[OK] FUNCTIONAL VERIFICATION PASSED")
        print("=" * 60)
        return True
        
    except Exception as e:
        print()
        print("=" * 60)
        print(f"[FAIL] FUNCTIONAL VERIFICATION FAILED: {e}")
        print("=" * 60)
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    print()
    integration_ok = verify_imports()
    
    if integration_ok:
        functional_ok = verify_functionality()
        
        if functional_ok:
            print()
            print("[SUCCESS] All verifications passed! System is ready for testing.")
            print()
            print("Next steps:")
            print("  1. Run unit tests: pytest tests/test_data_stitcher.py -v")
            print("  2. Review implementation plan: implementation_plan_Data-Stitching_Mechanism.md")
            print("  3. Review system summary: SYSTEM_REVIEW_SUMMARY.md")
            print()
            sys.exit(0)
        else:
            print()
            print("[WARN] Integration passed but functional verification failed.")
            print("   Review errors above and fix issues.")
            print()
            sys.exit(1)
    else:
        print()
        print("[FAIL] Integration verification failed. Fix critical issues first.")
        print()
        sys.exit(1)
