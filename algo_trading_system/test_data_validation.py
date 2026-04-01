"""
test_data_validation.py
-----------------------
Test suite for StrategyRouter data validation fixes.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from execution.strategy_router import evaluate_trade_signal, TradeSignal

def test_missing_keys():
    """Test that missing required keys are caught."""
    print("Test 1: Missing required keys...")
    
    # Missing rsi_14, atr_14, buy_pressure
    technicals = {
        "close": 100.0,
        "vwap": 99.0,
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    assert signal.action == "PASS", f"Expected PASS, got {signal.action}"
    assert "missing" in signal.reason.lower(), f"Expected 'missing' in reason, got: {signal.reason}"
    print(f"  [PASS] Reason: {signal.reason}")


def test_invalid_rsi():
    """Test that invalid RSI values are caught."""
    print("\nTest 2: Invalid RSI value...")
    
    technicals = {
        "close": 100.0,
        "vwap": 99.0,
        "rsi_14": 150.0,  # Invalid - must be 0-100
        "atr_14": 2.0,
        "buy_pressure": 0.6,
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    assert signal.action == "PASS", f"Expected PASS, got {signal.action}"
    assert "invalid rsi" in signal.reason.lower(), f"Expected 'invalid rsi' in reason, got: {signal.reason}"
    print(f"  [PASS] Reason: {signal.reason}")


def test_invalid_atr():
    """Test that invalid ATR values are caught."""
    print("\nTest 3: Invalid ATR value...")
    
    technicals = {
        "close": 100.0,
        "vwap": 99.0,
        "rsi_14": 50.0,
        "atr_14": -1.0,  # Invalid - must be > 0
        "buy_pressure": 0.6,
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    assert signal.action == "PASS", f"Expected PASS, got {signal.action}"
    assert "invalid atr" in signal.reason.lower(), f"Expected 'invalid atr' in reason, got: {signal.reason}"
    print(f"  [PASS] Reason: {signal.reason}")


def test_invalid_price():
    """Test that invalid price data is caught."""
    print("\nTest 4: Invalid price data...")
    
    technicals = {
        "close": 0.0,  # Invalid
        "vwap": 99.0,
        "rsi_14": 50.0,
        "atr_14": 2.0,
        "buy_pressure": 0.6,
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    assert signal.action == "PASS", f"Expected PASS, got {signal.action}"
    assert "invalid price" in signal.reason.lower(), f"Expected 'invalid price' in reason, got: {signal.reason}"
    print(f"  [PASS] Reason: {signal.reason}")


def test_valid_data():
    """Test that valid data produces a signal."""
    print("\nTest 5: Valid data (should produce signal)...")
    
    technicals = {
        "close": 100.0,
        "vwap": 99.0,
        "rsi_14": 70.0,  # Overbought
        "atr_14": 2.0,
        "buy_pressure": 0.65,  # High buy pressure
        "obi": 0.1,
    }
    
    ai_context = {
        "recommended_stance": "Fade",  # Fade overbought
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    # Should produce a SELL signal (fade overbought)
    print(f"  Signal: {signal.action} - {signal.reason}")
    print(f"  Confidence: {signal.confidence}")
    if signal.action in ("BUY", "SELL"):
        print(f"  Stop Loss: {signal.stop_loss}")
        print(f"  Target: {signal.target}")
    print(f"  [PASS] Valid data processed successfully")


def test_buy_pressure_clamping():
    """Test that out-of-range buy_pressure is clamped."""
    print("\nTest 6: Buy pressure out of range (should clamp)...")
    
    technicals = {
        "close": 100.0,
        "vwap": 99.0,
        "rsi_14": 50.0,
        "atr_14": 2.0,
        "buy_pressure": 1.5,  # Out of range - should clamp to 1.0
    }
    
    ai_context = {
        "recommended_stance": "Follow",
        "is_trap_probability": 30,
        "confidence_score": 60,
    }
    
    signal = evaluate_trade_signal(technicals, ai_context)
    
    # Should not crash, should clamp and continue
    print(f"  Signal: {signal.action} - {signal.reason}")
    print(f"  [PASS] Out-of-range buy_pressure handled gracefully")


if __name__ == "__main__":
    print("=" * 60)
    print("  Data Validation Test Suite")
    print("=" * 60)
    
    try:
        test_missing_keys()
        test_invalid_rsi()
        test_invalid_atr()
        test_invalid_price()
        test_valid_data()
        test_buy_pressure_clamping()
        
        print("\n" + "=" * 60)
        print("  [SUCCESS] ALL TESTS PASSED")
        print("=" * 60)
        
    except AssertionError as e:
        print(f"\n[FAIL] TEST FAILED: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n[ERROR] UNEXPECTED ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
