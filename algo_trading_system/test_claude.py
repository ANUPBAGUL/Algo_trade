"""
test_claude.py
--------------
Test Claude API connectivity and response.
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

print("="*70)
print("CLAUDE API TEST")
print("="*70)

# Step 1: Check API key
print("\n[STEP 1] Checking API Key...")
print(f"API Key present: {bool(ANTHROPIC_API_KEY)}")
print(f"API Key length: {len(ANTHROPIC_API_KEY)}")
print(f"API Key prefix: {ANTHROPIC_API_KEY[:15]}..." if ANTHROPIC_API_KEY else "None")

if not ANTHROPIC_API_KEY:
    print("[ERROR] ANTHROPIC_API_KEY not set in .env")
    sys.exit(1)

# Step 2: Check Anthropic library
print("\n[STEP 2] Checking Anthropic library...")
try:
    import anthropic
    print(f"[OK] Anthropic library installed")
except ImportError as e:
    print(f"[ERROR] Anthropic library not installed: {e}")
    print("Run: pip install anthropic")
    sys.exit(1)

# Step 3: Test API call with different models
print("\n[STEP 3] Testing Claude API with different models...")

models_to_try = [
    "claude-3-5-sonnet-20241022",
    "claude-3-5-sonnet-20240620",
    "claude-3-opus-20240229",
    "claude-3-sonnet-20240229",
    "claude-3-haiku-20240307",
]

working_model = None

try:
    from anthropic import Anthropic
    
    client = Anthropic(api_key=ANTHROPIC_API_KEY)
    
    for model_name in models_to_try:
        print(f"\n[*] Trying: {model_name}")
        try:
            message = client.messages.create(
                model=model_name,
                max_tokens=50,
                messages=[
                    {"role": "user", "content": "Say 'test' and nothing else."}
                ]
            )
            
            print(f"[SUCCESS] {model_name} works!")
            print(f"Response: {message.content[0].text}")
            print(f"Tokens: {message.usage.input_tokens} in, {message.usage.output_tokens} out")
            working_model = model_name
            break
            
        except Exception as e:
            error_str = str(e)
            if "404" in error_str or "not_found" in error_str:
                print(f"[SKIP] Model not available")
            elif "401" in error_str or "authentication" in error_str.lower():
                print(f"[ERROR] API key invalid")
                break
            else:
                print(f"[ERROR] {error_str[:100]}")
    
    if working_model:
        print("\n" + "="*70)
        print(f"SUCCESS: Claude is ready!")
        print(f"Working model: {working_model}")
        print("="*70)
    else:
        print("\n" + "="*70)
        print("FAILED: No Claude models available")
        print("Check your API key permissions at: https://console.anthropic.com")
        print("="*70)
        sys.exit(1)
        
except Exception as e:
    print(f"\n[ERROR] Unexpected error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

