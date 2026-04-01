"""Quick Claude API test"""
import os
from dotenv import load_dotenv
from anthropic import Anthropic

load_dotenv()
client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

try:
    msg = client.messages.create(
        model="claude-3-haiku-20240307",
        max_tokens=10,
        messages=[{"role": "user", "content": "Hi"}]
    )
    print(f"✅ CLAUDE WORKS: {msg.content[0].text}")
except Exception as e:
    print(f"❌ FAILED: {str(e)[:100]}")
