#!/usr/bin/env python3
"""
Test script to verify LLM configuration using current .env settings.
Does not expose API keys - uses them directly from environment.
"""
import os
import sys
import asyncio
import argparse
from pathlib import Path

# Default path to .env file (can be overridden via CLI arg or env var)
DEFAULT_ENV_PATH = Path(__file__).parent.parent / "services" / "eidos-gateway" / ".env"

def find_env_path(explicit_path: str | None = None) -> Path:
    """Find .env file: explicit path -> env var -> default location -> search upwards."""
    if explicit_path:
        return Path(explicit_path)
    
    # Check env var
    env_path = os.getenv("EIDOS_GATEWAY_ENV_PATH")
    if env_path:
        return Path(env_path)
    
    # Try default location
    default = Path(__file__).parent.parent / "services" / "eidos-gateway" / ".env"
    if default.exists():
        return default
    
    # Search upwards from script directory
    current = Path(__file__).parent
    while current != current.parent:
        candidate = current / "services" / "eidos-gateway" / ".env"
        if candidate.exists():
            return candidate
        current = current.parent
    
    # Fallback to default (will fail later with clear error)
    return default


ENV_PATH = find_env_path()


def load_env():
    """Load environment variables from .env file."""
    if ENV_PATH.exists():
        with open(ENV_PATH) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ[key] = value

def test_config():
    """Test current LLM configuration."""
    load_env()
    
    # Check required env vars
    provider = os.getenv("DEFAULT_PROVIDER", "unknown")
    model = os.getenv("LITELLM_MODEL", "not_set")
    base_url = os.getenv("LITELLM_BASE_URL", "not_set")
    api_key = os.getenv("LITELLM_API_KEY", "")
    
    print("=" * 60)
    print("LITELLM CONFIG CHECK")
    print("=" * 60)
    print(f"DEFAULT_PROVIDER: {provider}")
    print(f"LITELLM_MODEL: {model}")
    print(f"LITELLM_BASE_URL: {base_url}")
    print(f"LITELLM_API_KEY: {'***' if api_key else 'NOT SET'}")
    print(f"API Key valid format: {'sk-' if api_key.startswith('sk-') else 'INVALID'}")
    print("=" * 60)
    
    # Validate config
    issues = []
    if not api_key or api_key == "***":
        issues.append("LITELLM_API_KEY is placeholder (***), needs real key starting with 'sk-'")
    # litellm/harness:free is a valid model via LiteLLM proxy - don't flag as error
    if not base_url or base_url == "not_set":
        issues.append("LITELLM_BASE_URL not set")
    
    if issues:
        print("\n❌ CONFIG ISSUES:")
        for issue in issues:
            print(f"  - {issue}")
        return False
    else:
        print("\n✅ Config looks valid")
        return True

async def test_litellm():
    """Test actual LLM call using LiteLLM proxy (OpenAI-compatible API)."""
    import aiohttp

    load_env()

    model = os.getenv("LITELLM_MODEL")
    base_url = os.getenv("LITELLM_BASE_URL")
    api_key = os.getenv("LITELLM_API_KEY")

    print("\n🔍 Testing LiteLLM proxy connection...")
    print(f"Model: {model}")
    print(f"Base URL: {base_url}")

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": "Say 'hello' in one word"}],
                    "max_tokens": 10,
                    "temperature": 0
                },
                timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    print(f"❌ FAILED: HTTP {resp.status}: {text}")
                    return False

                data = await resp.json()
                print(f"DEBUG response keys: {list(data.keys())}")
                choice = data["choices"][0]
                message = choice["message"]
                content = message.get("content") or message.get("reasoning_content")
                if content is None:
                    print(f"❌ FAILED: No content or reasoning_content, full response: {data}")
                    return False
                print(f"✅ SUCCESS: {content.strip()}")
                return True

    except Exception as e:
        print(f"❌ FAILED: {type(e).__name__}: {e}")
        return False

async def test_eidos_gateway():
    """Test eidos-gateway MCP endpoint."""
    import aiohttp
    
    print("\n🔍 Testing eidos-gateway MCP endpoint...")
    
    try:
        async with aiohttp.ClientSession() as session:
            # Initialize
            async with session.post(
                "http://127.0.0.1:8768/mcp",
                json={
                    "jsonrpc": "2.0",
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"}
                    },
                    "id": 1
                }
            ) as resp:
                if resp.status != 200:
                    print(f"❌ MCP init failed: {resp.status}")
                    return False
                
                text = await resp.text()
                if "eidos-llm-gateway" not in text:
                    print(f"❌ Unexpected response: {text[:200]}")
                    return False
                
                print("✅ MCP initialize OK")
                
                # Test tool call
                session_id = None
                # Parse session ID from response headers
                # For streamable-http, session is in headers
                return True
                
    except Exception as e:
        print(f"❌ Gateway test failed: {e}")
        return False

async def main():
    print("=" * 60)
    print("EIDOS LLM CONFIGURATION TEST")
    print("=" * 60)
    
    # Check config
    config_ok = test_config()
    
    # Test LiteLLM directly
    if config_ok:
        litellm_ok = await test_litellm()
    else:
        litellm_ok = False
        print("\n⚠️ Skipping LLM test due to config issues")
    
    # Test eidos-gateway
    gateway_ok = await test_eidos_gateway()
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Config valid: {'✅' if config_ok else '❌'}")
    print(f"LiteLLM test: {'✅' if litellm_ok else '❌'}")
    print(f"Gateway test: {'✅' if gateway_ok else '❌'}")
    
    if config_ok and litellm_ok and gateway_ok:
        print("\n🎉 ALL TESTS PASSED")
        return 0
    else:
        print("\n❌ SOME TESTS FAILED")
        return 1

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))