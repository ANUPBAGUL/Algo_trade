"""Test dashboard health check with Claude"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from dashboard.app import _test_claude_api, _test_upstox_api, _test_ai_api

print("="*70)
print("DASHBOARD HEALTH CHECK TEST")
print("="*70)

print("\n1. Testing Upstox API...")
upstox_result = _test_upstox_api()
print(f"   Available: {upstox_result['available']}")
print(f"   Status Code: {upstox_result.get('status_code')}")
if upstox_result.get('error'):
    print(f"   Error: {upstox_result['error']}")

print("\n2. Testing Claude API directly...")
claude_result = _test_claude_api()
print(f"   Available: {claude_result['available']}")
print(f"   Model: {claude_result.get('model')}")
if claude_result.get('error'):
    print(f"   Error: {claude_result['error']}")

print("\n3. Testing AI API (via AI_PROVIDER setting)...")
ai_result = _test_ai_api()
print(f"   Available: {ai_result['available']}")
print(f"   Model: {ai_result.get('model')}")
if ai_result.get('error'):
    print(f"   Error: {ai_result['error']}")

print("\n" + "="*70)
if upstox_result['available'] and claude_result['available']:
    print("✅ SUCCESS: Both Upstox and Claude APIs are working!")
    print("\nYou can now start the dashboard:")
    print("  python main.py --paper")
    print("\nThen open: http://127.0.0.1:5050")
elif claude_result['available']:
    print("⚠️  PARTIAL: Claude works, but Upstox has issues")
elif upstox_result['available']:
    print("⚠️  PARTIAL: Upstox works, but Claude has issues")
else:
    print("❌ FAILED: Both APIs have issues")
print("="*70)
