"""LLM translation of one rule text. Supports Anthropic and any OpenAI-compatible API
(OpenAI, Gemini's OpenAI endpoint, Groq, OpenRouter, ...). Configured by env vars:

  LLM_PROVIDER   anthropic | openai          (auto: anthropic if ANTHROPIC_API_KEY is set)
  LLM_MODEL      model name                  (default per provider)
  LLM_API_KEY    key (or ANTHROPIC_API_KEY / OPENAI_API_KEY)
  LLM_BASE_URL   OpenAI-compatible base URL  (default https://api.openai.com/v1)
  LLM_TIMEOUT_S  per-call timeout            (default 6)
"""
import json
import os
import re

import httpx

from .prompt import SYSTEM_PROMPT

_client = None


def _cfg():
    provider = os.environ.get("LLM_PROVIDER")
    if not provider:
        if os.environ.get("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY"):
            provider = "openai"
        else:
            return None
    key = os.environ.get("LLM_API_KEY") or (
        os.environ.get("ANTHROPIC_API_KEY") if provider == "anthropic" else os.environ.get("OPENAI_API_KEY"))
    if not key:
        return None
    model = os.environ.get("LLM_MODEL") or ("claude-sonnet-5-5" if provider == "anthropic" else "gpt-4o")
    return {"provider": provider, "key": key, "model": model,
            "base": os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            "timeout": float(os.environ.get("LLM_TIMEOUT_S", "5"))}


def enabled():
    return _cfg() is not None


def _http():
    global _client
    if _client is None:
        _client = httpx.AsyncClient()
    return _client


def _extract_json(text):
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in LLM output")
    return json.loads(m.group(0))


async def translate(text, draft=None):
    c = _cfg()
    if c is None:
        raise RuntimeError("LLM not configured")
    user = f"Text: {json.dumps(text, ensure_ascii=False)}\n"
    if draft is not None:
        user += ("A rule-based parser produced this draft. It is usually right but can pick a near-miss "
                 "keyword, drop or add a condition, or mis-group. Check every leaf, operator, value type, "
                 "grouping and the outcome against the text and the conventions, then output the correct "
                 f"rule (identical to the draft if it is already right).\nDraft: {json.dumps(draft, ensure_ascii=False)}\n")
    user += "Output:"
    if c["provider"] == "anthropic":
        r = await _http().post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": c["key"], "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": c["model"], "max_tokens": 1500, "temperature": 0,
                  "system": SYSTEM_PROMPT, "messages": [{"role": "user", "content": user}]},
            timeout=c["timeout"])
        r.raise_for_status()
        out = "".join(b.get("text", "") for b in r.json()["content"] if b.get("type") == "text")
    else:
        r = await _http().post(
            f"{c['base']}/chat/completions",
            headers={"Authorization": f"Bearer {c['key']}", "content-type": "application/json"},
            json={"model": c["model"], "temperature": 0,
                  "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                               {"role": "user", "content": user}]},
            timeout=c["timeout"])
        r.raise_for_status()
        out = r.json()["choices"][0]["message"]["content"]
    return _extract_json(out)
