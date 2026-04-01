"""
test_gemini.py
--------------
Test Gemini API connectivity.
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

print("="*70)
print("GEMINI API TEST")
print("="*70)

print(f"\nAPI Key: {GEMINI_API_KEY[:20]}..." if GEMINI_API_KEY else "None")

if not GEMINI_API_KEY:
    print("[ERROR] GEMINI_API_KEY not set")
    sys.exit(1)

try:
    import google.generativeai as genai
    
    genai.configure(api_key=GEMINI_API_KEY)
    
    print("\n[*] Testing Gemini models...")
    
    models_to_try = [
        'gemini-1.5-flash-latest',
        'gemini-1.5-flash',
        'gemini-pro',
        'gemini-1.0-pro',
    ]
    
    working_model = None
    
    for model_name in models_to_try:
        try:
            print(f"\n  Trying: {model_name}")
            model = genai.GenerativeModel(model_name)
            response = model.generate_content("Say 'test' and nothing else.")
            
            print(f"  [SUCCESS] {model_name} works!")
            print(f"  Response: {response.text}")
            working_model = model_name
            break
            
        except Exception as e:
            print(f"  [SKIP] {str(e)[:80]}")
    
    if working_model:
        print(f"\n" + "="*70)
        print(f"SUCCESS: Gemini is ready!")
        print(f"Working model: {working_model}")
        print(f"Cost: FREE (within limits)")
        print("="*70)
    else:
        print(f"\n[ERROR] No Gemini models available")
        sys.exit(1)
    
except Exception as e:
    print(f"\n[ERROR] Gemini test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
