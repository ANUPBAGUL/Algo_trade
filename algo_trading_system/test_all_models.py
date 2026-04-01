"""Test all Claude models"""
import os
from dotenv import load_dotenv
from anthropic import Anthropic

load_dotenv()
client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

models = [
    "claude-3-5-sonnet-20241022",
    "claude-3-5-sonnet-20240620",
    "claude-3-5-haiku-20241022",
    "claude-3-haiku-20240307",
    "claude-3-sonnet-20240229",
    "claude-3-opus-20240229",
    "claude-instant-1.2",
    "claude-2.1",
    "claude-2.0",
]

print("Testing Claude models...\n")
for model in models:
    try:
        msg = client.messages.create(
            model=model,
            max_tokens=5,
            messages=[{"role": "user", "content": "Hi"}]
        )
        print(f"SUCCESS: {model}")
        print(f"Response: {msg.content[0].text}\n")
        break
    except Exception as e:
        error = str(e)
        if "404" in error:
            print(f"SKIP: {model} - not found")
        elif "401" in error:
            print(f"ERROR: {model} - auth failed")
            break
        elif "403" in error:
            print(f"ERROR: {model} - no access")
        else:
            print(f"ERROR: {model} - {error[:80]}")
