"""
test_grok_responses.py
----------------------
Test Grok using the /responses endpoint (reasoning models)
"""

import os
import requests
from dotenv import load_dotenv

load_dotenv()

GROK_API_KEY = os.getenv("GROK_API_KEY", "")

print("="*70)
print("TESTING GROK REASONING ENDPOINT")
print("="*70)

if not GROK_API_KEY:
    print("[ERROR] GROK_API_KEY not set")
    exit(1)

print(f"\nAPI Key: {GROK_API_KEY[:15]}...")

# Test the /responses endpoint (for reasoning models)
url = "https://api.x.ai/v1/responses"
headers = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {GROK_API_KEY}"
}
data = {
    "model": "grok-4.20-reasoning",
    "input": "What is 2+2?"
}

print(f"\nTesting: {url}")
print(f"Model: {data['model']}")

try:
    response = requests.post(url, headers=headers, json=data, timeout=15)
    
    print(f"\nStatus Code: {response.status_code}")
    
    if response.status_code == 200:
        print("[SUCCESS] Grok API is working!")
        result = response.json()
        print(f"Response: {result}")
    else:
        print(f"[FAIL] Error response:")
        print(response.text)
        
except Exception as e:
    print(f"[ERROR] {e}")

print("="*70)
