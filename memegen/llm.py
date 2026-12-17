"""LLM providers (Anthropic Claude and OpenAI), selectable at runtime.

Locally the official SDKs (`anthropic`, `openai`) are used. When the app runs in
the browser (stlite / Pyodide, e.g. on GitHub Pages) those SDKs cannot open
network connections, so the same requests are sent with `requests`, which stlite
patches to go through the browser's fetch machinery.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass

IN_BROWSER = sys.platform == "emscripten"

PROVIDERS = {
    "Anthropic (Claude)": {
        "key": "anthropic",
        "env": "ANTHROPIC_API_KEY",
        "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
    },
    "OpenAI": {
        "key": "openai",
        "env": "OPENAI_API_KEY",
        "models": ["gpt-5-mini", "gpt-5", "gpt-4.1-mini"],
    },
}

DEFAULT_PROVIDER = "Anthropic (Claude)"

# Claude models that accept the server-side refusal fallback ("fallbacks": "default").
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    pass


@dataclass
class LLMConfig:
    provider: str = "anthropic"  # "anthropic" | "openai"
    model: str = "claude-opus-5-5"
    api_key: str | None = None  # None -> SDK default credential lookup (env vars, profiles)
    effort: str = "low"  # Claude only: short analysis + captions don't need deep thinking

    @classmethod
    def from_env(cls) -> "LLMConfig":
        provider = os.environ.get("MEME_LLM_PROVIDER", "anthropic").lower()
        default_model = "claude-opus-5-5" if provider == "anthropic" else "gpt-5-mini"
        return cls(provider=provider, model=os.environ.get("MEME_LLM_MODEL", default_model))


def complete(cfg: LLMConfig, system: str, prompt: str, schema: dict | None = None, max_tokens: int = 4000) -> str:
    """Send one system+user prompt and return the text answer.

    If `schema` (a JSON schema) is given, the model is constrained to answer with
    JSON matching it (structured outputs on both providers).
    """
    if cfg.provider == "anthropic":
        return _anthropic(cfg, system, prompt, schema, max_tokens)
    if cfg.provider == "openai":
        return _openai(cfg, system, prompt, schema, max_tokens)
    raise LLMError(f"Unknown provider: {cfg.provider}")


def complete_json(cfg: LLMConfig, system: str, prompt: str, schema: dict, max_tokens: int = 4000) -> dict:
    text = complete(cfg, system, prompt, schema, max_tokens)
    return parse_json(text)


def parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            return json.loads(match.group(0))
        raise LLMError(f"Model did not return JSON: {text[:300]}")


# ---------------------------------------------------------------- Anthropic

def _anthropic_body(cfg: LLMConfig, system: str, prompt: str, schema: dict | None, max_tokens: int) -> dict:
    body: dict = {
        "model": cfg.model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
        "output_config": {"effort": cfg.effort},
    }
    if schema is not None:
        body["output_config"]["format"] = {"type": "json_schema", "schema": schema}
    return body


def _anthropic_text(blocks, stop_reason) -> str:
    if stop_reason == "refusal":
        raise LLMError("Claude declined this request (stop_reason=refusal).")
    texts = [b["text"] if isinstance(b, dict) else b.text for b in blocks
             if (b["type"] if isinstance(b, dict) else b.type) == "text"]
    if not texts:
        raise LLMError(f"Empty answer from Claude (stop_reason={stop_reason}).")
    return "".join(texts)


def _anthropic(cfg: LLMConfig, system: str, prompt: str, schema: dict | None, max_tokens: int) -> str:
    body = _anthropic_body(cfg, system, prompt, schema, max_tokens)
    use_fallback = cfg.model in _FALLBACK_MODELS

    if IN_BROWSER:
        if not cfg.api_key:
            raise LLMError("An Anthropic API key is required.")
        import requests

        headers = {
            "x-api-key": cfg.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            # Required for calls made directly from a web page.
            "anthropic-dangerous-direct-browser-access": "true",
        }
        if use_fallback:
            headers["anthropic-beta"] = _FALLBACK_BETA
            body["fallbacks"] = "default"
        r = requests.post("https://api.anthropic.com/v1/messages", headers=headers, data=json.dumps(body), timeout=300)
        data = r.json()
        if r.status_code != 200:
            raise LLMError(f"Anthropic API error {r.status_code}: {data.get('error', {}).get('message', data)}")
        return _anthropic_text(data["content"], data.get("stop_reason"))

    import anthropic

    client = anthropic.Anthropic(api_key=cfg.api_key) if cfg.api_key else anthropic.Anthropic()
    try:
        if use_fallback:
            resp = client.beta.messages.create(betas=[_FALLBACK_BETA], fallbacks="default", **body)
        else:
            resp = client.messages.create(**body)
    except anthropic.AuthenticationError as e:
        raise LLMError("Invalid Anthropic API key.") from e
    except anthropic.NotFoundError as e:
        raise LLMError(f"Unknown Claude model: {cfg.model}") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Anthropic rate limit hit, try again in a moment.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Could not reach the Anthropic API.") from e
    return _anthropic_text(resp.content, resp.stop_reason)


# ---------------------------------------------------------------- OpenAI

def _openai_body(cfg: LLMConfig, system: str, prompt: str, schema: dict | None, max_tokens: int) -> dict:
    body: dict = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_completion_tokens": max_tokens,
    }
    if schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "result", "schema": schema, "strict": True},
        }
    return body


def _openai(cfg: LLMConfig, system: str, prompt: str, schema: dict | None, max_tokens: int) -> str:
    body = _openai_body(cfg, system, prompt, schema, max_tokens)

    if IN_BROWSER:
        if not cfg.api_key:
            raise LLMError("An OpenAI API key is required.")
        import requests

        headers = {"Authorization": f"Bearer {cfg.api_key}", "content-type": "application/json"}
        r = requests.post("https://api.openai.com/v1/chat/completions", headers=headers, data=json.dumps(body), timeout=300)
        data = r.json()
        if r.status_code != 200:
            raise LLMError(f"OpenAI API error {r.status_code}: {data.get('error', {}).get('message', data)}")
        content = data["choices"][0]["message"].get("content")
    else:
        import openai

        client = openai.OpenAI(api_key=cfg.api_key) if cfg.api_key else openai.OpenAI()
        try:
            resp = client.chat.completions.create(**body)
        except openai.APIStatusError as e:
            raise LLMError(f"OpenAI API error {e.status_code}: {e.message}") from e
        except openai.APIConnectionError as e:
            raise LLMError("Could not reach the OpenAI API.") from e
        content = resp.choices[0].message.content

    if not content:
        raise LLMError("Empty answer from OpenAI.")
    return content
