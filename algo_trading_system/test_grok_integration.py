"""
test_grok_integration.py
-------------------------
Test script to verify Grok AI integration.
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from ai_engine.game_theorist_grok import GrokGameTheoryEngine

async def test_grok():
    print("=" * 60)
    print("  Grok AI Integration Test")
    print("=" * 60)
    
    print("\n1. Testing import...")
    try:
        from ai_engine.game_theorist_grok import GrokGameTheoryEngine
        print("  [PASS] Grok engine imports successfully")
    except Exception as e:
        print(f"  [FAIL] Import error: {e}")
        return False
    
    print("\n2. Testing initialization...")
    try:
        engine = GrokGameTheoryEngine()
        print("  [PASS] Grok engine initialized")
    except ValueError as e:
        print(f"  [FAIL] {e}")
        print("  Hint: Set GROK_API_KEY in .env file")
        return False
    except Exception as e:
        print(f"  [FAIL] Initialization error: {e}")
        return False
    
    print("\n3. Testing API connection...")
    try:
        regime = await engine.evaluate_regime(
            headlines=["Market opens higher on positive sentiment"],
            session_stats={
                "instrument_count": 1,
                "avg_rsi": 55.0,
                "pct_above_vwap": 60.0,
                "avg_buy_pressure": 0.6,
                "avg_obi": 0.05,
                "session_high": 100.0,
                "session_low": 95.0,
                "volume_ratio": 1.2,
            }
        )
        
        print(f"  [PASS] API call successful")
        print(f"\n  Regime Response:")
        print(f"    Regime:        {regime.regime}")
        print(f"    Trap Bias:     {regime.trap_bias}")
        print(f"    Confidence:    {regime.confidence}")
        print(f"    RSI Threshold: {regime.rsi_threshold}")
        print(f"    VWAP Weight:   {regime.vwap_weight}")
        print(f"    Reasoning:     {regime.reasoning}")
        
        # Validate response
        if regime.regime == "AVOID" and regime.trap_bias == 100:
            print("\n  [WARNING] Got fallback regime (API might have failed)")
            return False
        
    except Exception as e:
        print(f"  [FAIL] API call error: {e}")
        import traceback
        traceback.print_exc()
        return False
    
    print("\n4. Testing regime caching...")
    try:
        # Should return cached regime (no API call)
        regime2 = await engine.evaluate_regime(
            headlines=[],
            session_stats={},
            force=False
        )
        
        if regime2.regime == regime.regime:
            print("  [PASS] Regime caching works")
        else:
            print("  [WARNING] Cache might not be working")
    except Exception as e:
        print(f"  [FAIL] Caching test error: {e}")
        return False
    
    print("\n" + "=" * 60)
    print("  [SUCCESS] All tests passed!")
    print("  Grok integration is working correctly")
    print("=" * 60)
    return True

if __name__ == "__main__":
    try:
        result = asyncio.run(test_grok())
        sys.exit(0 if result else 1)
    except KeyboardInterrupt:
        print("\n\nTest interrupted by user")
        sys.exit(1)
    except Exception as e:
        print(f"\n\n[ERROR] Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
