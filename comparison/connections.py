import os
import sys
import requests
import litellm
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

litellm.suppress_debug_info = True


def check_fastapi() -> tuple[bool, str]:
    try:
        r = requests.get("http://localhost:8000/health", timeout=5)
        if r.status_code == 200 and r.json().get("status") == "ok":
            return True, "healthy"
        return False, f"unexpected response: {r.text}"
    except Exception as e:
        return False, str(e)


def check_ollama() -> tuple[bool, str]:
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=5)
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}"
        models = [m.get("name", "") for m in r.json().get("models", [])]
        llama3_found = any("llama3" in m for m in models)
        if llama3_found:
            return True, "ready"
        available = ", ".join(models) if models else "none"
        return False, f"llama3 not found. Available: {available}"
    except Exception as e:
        return False, str(e)


def check_gemini() -> tuple[bool, str]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return False, "GEMINI_API_KEY not set"
    try:
        litellm.completion(
            model="gemini/gemini-2.5-flash",
            messages=[{"role": "user", "content": "say hi"}],
            api_key=api_key,
            max_tokens=5,
        )
        return True, "connected"
    except Exception as e:
        msg = str(e)
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
            return False, "rate limited / quota exceeded — requests still work but may fail"
        if "404" in msg or "NOT_FOUND" in msg:
            return False, "model not found — check model name"
        if "401" in msg or "403" in msg or "API_KEY" in msg.upper():
            return False, "invalid API key"
        return False, msg[:100]


def check_groq() -> tuple[bool, str]:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return False, "GROQ_API_KEY not set"
    if api_key.startswith("xai-"):
        return False, "GROQ_API_KEY looks like an xAI key (starts with 'xai-'). Set a valid Groq key from console.groq.com"
    try:
        litellm.completion(
            model="groq/llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": "say hi"}],
            api_key=api_key,
            max_tokens=5,
        )
        return True, "connected"
    except Exception as e:
        msg = str(e)
        if "invalid_api_key" in msg or "Invalid API Key" in msg:
            return False, "invalid Groq API key — get one at console.groq.com"
        return False, msg[:100]


def run_all() -> dict:
    checks = [
        ("FastAPI agent", check_fastapi),
        ("Ollama llama3", check_ollama),
        ("Gemini Flash",   check_gemini),
        ("Groq Llama3.3",  check_groq),
    ]
    results = {}
    all_ok = True
    for label, fn in checks:
        ok, msg = fn()
        status = "✅" if ok else "❌"
        pad = 18 - len(label)
        print(f"  {status} {label}{' ' * pad}— {msg}")
        results[label] = {"ok": ok, "msg": msg}
        if not ok:
            all_ok = False
    return {"all_ok": all_ok, "results": results}


if __name__ == "__main__":
    print("\nChecking service connections...\n")
    result = run_all()
    print()
    if not result["all_ok"]:
        sys.exit(1)
