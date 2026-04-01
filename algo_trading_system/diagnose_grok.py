"""
diagnose_grok.py
----------------
Detailed diagnostic for Grok API issues.
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

GROK_API_KEY = os.getenv("GROK_API_KEY", "")

print("="*70)
print("GROK API DETAILED DIAGNOSTICS")
print("="*70)

# Step 1: Check API key
print("\n[STEP 1] Checking API Key...")
print(f"API Key present: {bool(GROK_API_KEY)}")
print(f"API Key length: {len(GROK_API_KEY)}")
print(f"API Key prefix: {GROK_API_KEY[:10]}..." if GROK_API_KEY else "None")
print(f"API Key format: {'Looks valid (gsk_...)' if GROK_API_KEY.startswith('gsk_') else 'Invalid format'}")

if not GROK_API_KEY:
    print("\n[ERROR] GROK_API_KEY not found in .env")
    sys.exit(1)

# Step 2: Check OpenAI library
print("\n[STEP 2] Checking OpenAI library...")
try:
    import openai
    print(f"OpenAI library version: {openai.__version__}")
except ImportError as e:
    print(f"[ERROR] OpenAI library not installed: {e}")
    sys.exit(1)

# Step 3: Test basic connection
print("\n[STEP 3] Testing basic API connection...")
try:
    from openai import OpenAI
    
    client = OpenAI(
        api_key=GROK_API_KEY,
        base_url="https://api.x.ai/v1"
    )
    print("[OK] Client initialized successfully")
    
    # Try to list models
    print("\n[STEP 4] Attempting to list available models...")
    try:
        models = client.models.list()
        print(f"[OK] Models endpoint accessible")
        print(f"Number of models: {len(models.data)}")
        print("\nAvailable models:")
        for model in models.data:
            print(f"  - {model.id}")
            if hasattr(model, 'created'):
                print(f"    Created: {model.created}")
            if hasattr(model, 'owned_by'):
                print(f"    Owner: {model.owned_by}")
    except Exception as e:
        print(f"[WARN] Could not list models: {e}")
        print("This is OK - will try direct model access")
    
    # Step 5: Try each model with a simple request
    print("\n[STEP 5] Testing actual API calls with different models...")
    
    models_to_test = [
        "grok-4.20-reasoning",
        "grok-beta",
        "grok-2-latest",
        "grok-2-1212",
        "grok-2",
        "grok-1",
        "grok",
    ]
    
    working_model = None
    
    for model_name in models_to_test:
        print(f"\n  Testing: {model_name}")
        try:
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "user", "content": "Say 'test' and nothing else"}
                ],
                max_tokens=5,
                timeout=10
            )
            
            print(f"  [SUCCESS] {model_name} works!")
            print(f"    Response: {response.choices[0].message.content}")
            print(f"    Tokens: {response.usage.total_tokens}")
            print(f"    Model used: {response.model}")
            working_model = model_name
            break
            
        except Exception as e:
            error_str = str(e)
            print(f"  [FAIL] {error_str[:100]}")
            
            # Parse error for more details
            if "401" in error_str or "Unauthorized" in error_str:
                print("    -> API key is invalid or expired")
            elif "404" in error_str or "not found" in error_str.lower():
                print("    -> Model name not found")
            elif "400" in error_str:
                print("    -> Bad request (likely wrong model name)")
            elif "429" in error_str:
                print("    -> Rate limit exceeded")
            elif "timeout" in error_str.lower():
                print("    -> Request timed out")
            
            # Check for API key issues
            if "Incorrect API key" in error_str or "API key" in error_str:
                print("    -> API KEY ISSUE DETECTED!")
                print("    -> The API key is being rejected by xAI")
    
    # Step 6: Summary
    print("\n" + "="*70)
    print("DIAGNOSTIC SUMMARY")
    print("="*70)
    
    if working_model:
        print(f"\n[OK] SUCCESS! Grok API is working")
        print(f"   Working model: {working_model}")
        print(f"\n[ACTION] Update these files:")
        print(f"   1. ai_engine/game_theorist_grok.py")
        print(f"      Change: GROK_MODEL = \"{working_model}\"")
        print(f"   2. dashboard/app.py")
        print(f"      Update _test_grok_api() to use: {working_model}")
    else:
        print(f"\n[FAIL] No working model found")
        print(f"\nPossible issues:")
        print(f"  1. API key is invalid or expired")
        print(f"  2. xAI API service is down")
        print(f"  3. Model names have changed")
        print(f"  4. Account doesn't have access to Grok models")
        print(f"\n[ACTION] Troubleshooting steps:")
        print(f"  1. Verify API key at: https://console.x.ai")
        print(f"  2. Check xAI status: https://status.x.ai")
        print(f"  3. Try generating a new API key")
        print(f"  4. Check if your account has Grok API access")
        print(f"  5. Verify billing/payment is active")
        
except Exception as e:
    print(f"\n[ERROR] Unexpected error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n" + "="*70)
