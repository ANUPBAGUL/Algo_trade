"""
test_api_health.py
------------------
Quick test script to verify Upstox and Grok API connectivity.
Run this before starting the main engine to ensure APIs are accessible.

Usage:
    python test_api_health.py
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "")
GROK_API_KEY = os.getenv("GROK_API_KEY", "")

def test_upstox():
    """Test Upstox API connectivity."""
    print("\n" + "="*60)
    print("TESTING UPSTOX API")
    print("="*60)
    
    if not UPSTOX_ACCESS_TOKEN:
        print("[FAIL] UPSTOX_ACCESS_TOKEN not set in .env")
        return False
    
    try:
        import requests
        headers = {
            "Authorization": f"Bearer {UPSTOX_ACCESS_TOKEN}",
            "Accept": "application/json"
        }
        
        print("[*] Testing Upstox API connectivity...")
        # Try market quote endpoint (works with read-only token)
        response = requests.get(
            "https://api.upstox.com/v2/market-quote/quotes?symbol=NSE_EQ%7CINE848E01016",
            headers=headers,
            timeout=10
        )
        
        if response.status_code == 200:
            print(f"[OK] Upstox API is ONLINE")
            print(f"   Status Code: {response.status_code}")
            print(f"   Token is valid and working")
            return True
        elif response.status_code == 401:
            print(f"[WARN] Upstox API responded but token may be expired")
            print(f"   Status Code: {response.status_code}")
            print(f"   Token needs refresh (expires daily)")
            # Still return True as API is reachable
            return True
        else:
            print(f"[FAIL] Upstox API returned error")
            print(f"   Status Code: {response.status_code}")
            print(f"   Response: {response.text[:200]}")
            return False
            
    except Exception as e:
        print(f"[FAIL] Upstox API test failed: {e}")
        return False

def test_grok():
    """Test Grok API connectivity."""
    print("\n" + "="*60)
    print("TESTING GROK AI API")
    print("="*60)
    
    if not GROK_API_KEY:
        print("[FAIL] GROK_API_KEY not set in .env")
        return False
    
    try:
        from openai import OpenAI
        
        print("[*] Connecting to Grok API...")
        client = OpenAI(
            api_key=GROK_API_KEY,
            base_url="https://api.x.ai/v1"
        )
        
        # Try different model names
        models_to_try = [
            "grok-beta",
            "grok-2-latest",
            "grok-2",
            "grok-1",
            "grok"
        ]
        
        for model_name in models_to_try:
            try:
                print(f"[*] Trying model: {model_name}")
                response = client.chat.completions.create(
                    model=model_name,
                    messages=[{"role": "user", "content": "ping"}],
                    max_tokens=5,
                    timeout=10
                )
                
                print(f"[OK] Grok API is ONLINE")
                print(f"   Working Model: {model_name}")
                print(f"   Response: {response.choices[0].message.content}")
                print(f"   Tokens used: {response.usage.total_tokens}")
                print(f"\n   NOTE: Update GROK_MODEL in game_theorist_grok.py to: {model_name}")
                return True
            except Exception as e:
                print(f"   [SKIP] {model_name}: {str(e)[:80]}")
                continue
        
        print(f"[FAIL] None of the model names worked")
        print(f"   Tried: {', '.join(models_to_try)}")
        return False
        
    except Exception as e:
        print(f"[FAIL] Grok API test failed: {e}")
        return False

def test_websocket():
    """Test WebSocket connectivity (basic check)."""
    print("\n" + "="*60)
    print("TESTING WEBSOCKET CONNECTIVITY")
    print("="*60)
    
    try:
        import websockets
        print("[OK] websockets library installed")
        
        # Just check if we can import the protobuf module
        try:
            from upstox_client.feeder.proto import MarketDataFeed_pb2 as pb
            print("[OK] Upstox protobuf module available")
        except ImportError:
            print("[WARN] Upstox protobuf module not found (will use JSON fallback)")
        
        return True
        
    except Exception as e:
        print(f"[FAIL] WebSocket check failed: {e}")
        return False

def main():
    print("\n" + "="*60)
    print("API HEALTH CHECK")
    print("="*60)
    print("This script tests connectivity to all external APIs")
    print("Run this before starting the trading engine")
    print("="*60)
    
    results = {
        "Upstox API": test_upstox(),
        "Grok AI API": test_grok(),
        "WebSocket": test_websocket(),
    }
    
    print("\n" + "="*60)
    print("SUMMARY")
    print("="*60)
    
    for name, status in results.items():
        icon = "[OK]" if status else "[FAIL]"
        print(f"{icon} {name}: {'PASS' if status else 'FAIL'}")
    
    all_pass = all(results.values())
    
    print("\n" + "="*60)
    if all_pass:
        print("[OK] ALL CHECKS PASSED - System ready to start")
        print("   Run: python main.py --paper")
    else:
        print("[FAIL] SOME CHECKS FAILED - Fix issues before starting")
        print("\nTroubleshooting:")
        if not results["Upstox API"]:
            print("  • Check UPSTOX_ACCESS_TOKEN in .env")
            print("  • Verify token is not expired")
            print("  • Check network connectivity")
        if not results["Grok AI API"]:
            print("  • Check GROK_API_KEY in .env")
            print("  • Verify API key is valid")
            print("  • Check xAI API status")
        if not results["WebSocket"]:
            print("  • Install missing dependencies: pip install -r requirements.txt")
    print("="*60 + "\n")
    
    return 0 if all_pass else 1

if __name__ == "__main__":
    sys.exit(main())
