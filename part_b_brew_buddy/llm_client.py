"""Lightweight, zero-dependency LLM client supporting Gemini, Groq, OpenAI, and Anthropic.

Reads configuration from environment variables or a root `.env` file and returns
`(answer_text, input_tokens, output_tokens)` using provider-reported token usage.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_MODELS = {
    "gemini": {
        "baseline": "gemini-3-flash-preview",
        "fast": "gemini-3.5-flash-lite",
        "strong": "gemini-3-flash-preview",
    },
    "groq": {
        "baseline": "llama-3.3-70b-versatile",
        "fast": "llama-3.1-8b-instant",
        "strong": "llama-3.3-70b-versatile",
    },
    "openai": {
        "baseline": "gpt-4o-mini",
        "fast": "gpt-4o-mini",
        "strong": "gpt-4o",
    },
    "anthropic": {
        "baseline": "claude-3-5-haiku-latest",
        "fast": "claude-3-5-haiku-latest",
        "strong": "claude-3-7-sonnet-latest",
    },
}

# Approximate public API pricing in USD per 1M tokens (used for cost comparison).
# Update if your provider pricing changes.
MODEL_PRICING_USD_PER_1M = {
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.5-flash": (0.30, 2.50),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.0-flash": (0.10, 0.40),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-7-sonnet-latest": (3.00, 15.00),
}


def load_env() -> None:
    """Load key=value pairs from `.env` in repo root or parent folders.

    Later lines in the same `.env` override earlier lines (e.g. placeholders),
    while pre-existing process environment variables remain untouched.
    """
    here = Path(__file__).resolve().parent
    candidates = [here / ".env", here.parent / ".env", Path.cwd() / ".env"]
    for env_path in candidates:
        if env_path.is_file():
            parsed: dict[str, str] = {}
            for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key:
                    parsed[key] = value
            for key, value in parsed.items():
                if key not in os.environ:
                    os.environ[key] = value
            break


def get_provider() -> str:
    load_env()
    return os.environ.get("LLM_PROVIDER", "gemini").strip().lower()


def get_model(tier: str = "baseline") -> str:
    """Resolve model name for tier: 'baseline' | 'fast' | 'strong'."""
    load_env()
    provider = get_provider()
    env_map = {
        "baseline": "BASELINE_MODEL",
        "fast": "FAST_MODEL",
        "strong": "STRONG_MODEL",
    }
    env_var = env_map.get(tier, "BASELINE_MODEL")
    override = os.environ.get(env_var, "").strip()
    if override:
        return override
    provider_defaults = DEFAULT_MODELS.get(provider, DEFAULT_MODELS["gemini"])
    return provider_defaults.get(tier, provider_defaults["baseline"])


def _post_json(
    url: str, payload: dict, headers: dict[str, str], timeout: int = 60, max_retries: int = 4
) -> dict:
    import re
    import time

    data = json.dumps(payload).encode("utf-8")
    merged_headers = {"User-Agent": "DailyBrew-BrewBuddy/1.0", **headers}
    safe_url = url.split("?", 1)[0]

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=data, headers=merged_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if attempt < max_retries and (
                (exc.code == 429 and "PerDay" not in body) or exc.code == 503
            ):
                match = re.search(r"retry in ([0-9.]+)s", body, flags=re.IGNORECASE)
                wait_s = float(match.group(1)) + 1.5 if match else (5.0 * (attempt + 1))
                time.sleep(min(wait_s, 65.0))
                continue
            raise RuntimeError(f"LLM API HTTP {exc.code} from {safe_url}: {body}") from exc
    raise RuntimeError(f"LLM API failed after retries: {safe_url}")


def _call_gemini(system: str, user: str, model: str) -> tuple[str, int, int]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        raise RuntimeError("Missing GEMINI_API_KEY in environment or .env")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800},
    }
    data = _post_json(url, payload, {"Content-Type": "application/json"})
    candidates = data.get("candidates", [])
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates: {data}")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts).strip()

    usage = data.get("usageMetadata", {})
    tok_in = int(usage.get("promptTokenCount", 0))
    tok_out = int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))
    if tok_out == 0 and usage.get("totalTokenCount"):
        tok_out = max(0, int(usage["totalTokenCount"]) - tok_in)
    return text, tok_in, tok_out


def _call_openai_compatible(
    url: str, api_key: str, model: str, system: str, user: str
) -> tuple[str, int, int]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.2,
        "max_tokens": 300,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    data = _post_json(url, payload, headers)
    text = data["choices"][0]["message"]["content"].strip()
    usage = data.get("usage", {})
    tok_in = int(usage.get("prompt_tokens", 0))
    tok_out = int(usage.get("completion_tokens", 0))
    return text, tok_in, tok_out


def _call_anthropic(system: str, user: str, model: str) -> tuple[str, int, int]:
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        raise RuntimeError("Missing ANTHROPIC_API_KEY in environment or .env")

    url = "https://api.anthropic.com/v1/messages"
    payload = {
        "model": model,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "temperature": 0.2,
        "max_tokens": 300,
    }
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    data = _post_json(url, payload, headers)
    blocks = data.get("content", [])
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    usage = data.get("usage", {})
    tok_in = int(usage.get("input_tokens", 0))
    tok_out = int(usage.get("output_tokens", 0))
    return text, tok_in, tok_out


def call_provider(system: str, user: str, tier: str = "baseline") -> tuple[str, int, int, str]:
    """Call configured LLM provider and return `(text, input_tokens, output_tokens, model_used)`."""
    load_env()
    provider = get_provider()
    model = get_model(tier)

    if provider == "gemini":
        text, tok_in, tok_out = _call_gemini(system, user, model)
        return text, tok_in, tok_out, model

    if provider == "groq":
        api_key = os.environ.get("GROQ_API_KEY", "").strip()
        if not api_key or api_key.startswith("your_"):
            raise RuntimeError("Missing GROQ_API_KEY in environment or .env")
        text, tok_in, tok_out = _call_openai_compatible(
            "https://api.groq.com/openai/v1/chat/completions",
            api_key,
            model,
            system,
            user,
        )
        return text, tok_in, tok_out, model

    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key or api_key.startswith("your_"):
            raise RuntimeError("Missing OPENAI_API_KEY in environment or .env")
        text, tok_in, tok_out = _call_openai_compatible(
            "https://api.openai.com/v1/chat/completions",
            api_key,
            model,
            system,
            user,
        )
        return text, tok_in, tok_out, model

    if provider == "anthropic":
        text, tok_in, tok_out = _call_anthropic(system, user, model)
        return text, tok_in, tok_out, model

    raise ValueError(f"Unsupported LLM_PROVIDER: {provider}")
