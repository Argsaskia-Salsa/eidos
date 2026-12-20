#!/usr/bin/env python3
"""
Simple script to test LLM endpoint using .env configuration.
Loads OPENROUTER_API_KEY, OPENROUTER_BASE_URL, LLM_MODEL from .env
"""

import os
import sys
import asyncio
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

try:
    from dotenv import load_dotenv
except ImportError:
    print("Installing python-dotenv...")
    import subprocess
    subprocess.run([sys.executable, "-m", "pip", "install", "python-dotenv", "-q"], check=True)
    from dotenv import load_dotenv

# Load .env
env_path = PROJECT_ROOT.parent / ".env"
load_dotenv(env_path)

API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
BASE_URL = os.environ.get("OPENROUTER_BASE_URL", "")
MODEL = os.environ.get("LLM_MODEL", "")

print("=" * 60)
print("LLM ENDPOINT TEST")
print("=" * 60)
print(f"BASE_URL: {BASE_URL}")
print(f"MODEL:    {MODEL}")
print(f"API_KEY:  {'SET' if API_KEY and API_KEY != '***' else 'NOT SET / PLACEHOLDER'}")
if API_KEY and API_KEY != '***':
    print(f"  Preview: {API_KEY[:20]}...")
print("=" * 60)

if not API_KEY or API_KEY == '***':
    print("\n❌ OPENROUTER_API_KEY not set in .env (still placeholder ***)")
    print("   Edit .env and put real key: OPENROUTER_API_KEY=sk-or-...")
    sys.exit(1)

if not BASE_URL:
    print("\n❌ OPENROUTER_BASE_URL not set in .env")
    sys.exit(1)


async def test_completion():
    import aiohttp
    
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }
    
    # Test /models endpoint first
    print(f"\n--- Testing GET {BASE_URL}/models ---")
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{BASE_URL}/models", headers=headers) as resp:
            print(f"Status: {resp.status}")
            text = await resp.text()
            print(f"Response: {text[:500]}")
            
            if resp.status == 401:
                print("\n❌ Invalid API key for this endpoint")
                return False
            elif resp.status != 200:
                print(f"\n❌ Unexpected status: {resp.status}")
                return False
    
    # Test completion
    print(f"\n--- Testing POST {BASE_URL}/chat/completions ---")
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Say OK in one word"}],
        "max_tokens": 16,
        "temperature": 0
    }
    
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{BASE_URL}/chat/completions", headers=headers, json=payload) as resp:
            print(f"Status: {resp.status}")
            text = await resp.text()
            print(f"Response: {text[:1000]}")
            
            if resp.status == 200:
                print("\n✅ Completion works!")
                return True
            else:
                print("\n❌ Completion failed")
                return False


async def test_structured():
    import aiohttp
    import json
    
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }
    
    print(f"\n--- Testing structured output ---")
    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1}
        },
        "required": ["answer", "confidence"]
    }
    
    # OpenRouter structured output format
    payload = {
        "model": MODEL,
        "messages": [{
            "role": "user", 
            "content": f'Return JSON with answer="hello" and confidence=0.9. Schema: {json.dumps(schema)}'
        }],
        "max_tokens": 64,
        "temperature": 0,
        "response_format": {"type": "json_object"}
    }
    
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{BASE_URL}/chat/completions", headers=headers, json=payload) as resp:
            print(f"Status: {resp.status}")
            text = await resp.text()
            print(f"Response: {text[:1000]}")
            
            if resp.status == 200:
                print("\n✅ Structured output works!")
                return True
            else:
                print("\n❌ Structured output failed (model may not support it)")
                return False


async def main():
    print(f"\nTesting endpoint: {BASE_URL}")
    print(f"Model: {MODEL}")
    
    ok1 = await test_completion()
    ok2 = await test_structured()
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    if ok1:
        print("✅ Basic completion: OK")
    else:
        print("❌ Basic completion: FAILED")
    if ok2:
        print("✅ Structured output: OK")
    else:
        print("❌ Structured output: FAILED")
    
    if ok1 and ok2:
        print("\n🎉 Model ready for PaperBench production!")
        return 0
    elif ok1:
        print("\n⚠️  Basic works, structured output not supported")
        return 0
    else:
        print("\n💥 Endpoint not working - check API key / URL")
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))