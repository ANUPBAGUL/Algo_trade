"""
diagnose_claude.py
------------------
Detailed Claude API diagnostics.
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

print("="*70)
print("CLAUDE API DETAILED DIAGNOSTICS")
print("="*70)

if not ANTHROPIC_API_KEY:
    print("[ERROR] ANTHROPIC_API_KEY not set")
    sys.exit(1)

print(f"\nAPI Key: {ANTHROPIC_API_KEY[:20]}...")
print(f"Length: {len(ANTHROPIC_API_KEY)}")

try:
    from anthropic import Anthropic
    
    client = Anthropic(api_key=ANTHROPIC_API_KEY)
    
    # Try the newest models first
    models_to_test = [
        "claude-3-5-sonnet-20241022",
        "claude-3-5-sonnet-20240620", 
        "claude-3-5-haiku-20241022",
        "claude-3-opus-20240229",
        "claude-3-sonnet-20240229",
        "claude-3-haiku-20240307",
    ]
    
    print("\nTesting models...")
    working_model = None
    
    for model_name in models_to_test:
        print(f"\n[*] Testing: {model_name}")
        try:
            message = client.messages.create(
                model=model_name,
                max_tokens=10,
                messages=[{"role": "user", "content": "Hi"}]
            )
            
            print(f"[SUCCESS] {model_name} WORKS!")
            print(f"Response: {message.content[0].text}")
            print(f"Tokens: {message.usage.input_tokens} in, {message.usage.output_tokens} out")
            working_model = model_name
            break
            
        except Exception as e:
            error_str = str(e)
            
            if "404" in error_str or "not_found" in error_str:
                print(f"[SKIP] Model not found")
            elif "401" in error_str or "authentication_error" in error_str:
                print(f"[ERROR] Authentication failed - API key invalid")
                print(f"Error: {error_str[:200]}")
                break
            elif "403" in error_str or "permission" in error_str:
                print(f"[ERROR] Permission denied - check billing")
                print(f"Error: {error_str[:200]}")
            elif "429" in error_str:
                print(f"[ERROR] Rate limit")
            else:
                print(f"[ERROR] {error_str[:150]}")
    
    print("\n" + "="*70)
    if working_model:
        print(f"SUCCESS: {working_model} is working!")
        print(f"\nUpdate game_theorist_v2.py to use: {working_model}")
    else:
        print("FAILED: No models available")
        print("\nPossible issues:")
        print("1. Payment not yet processed (wait 5-10 minutes)")
        print("2. API key doesn't have model access")
        print("3. Need to enable API access in console")
        print("\nCheck: https://console.anthropic.com/settings/keys")
    print("="*70)
    
except Exception as e:
    print(f"\n[ERROR] {e}")
    import traceback
    traceback.print_exc()
