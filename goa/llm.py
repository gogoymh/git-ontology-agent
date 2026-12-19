"""LLM providers: OpenAI, Anthropic, Gemini, xAI, Meta (Llama API), OpenRouter, the Claude Code and
Codex sign-ins (goa.oauth), and offline.

Spec strings look like `openai`, `anthropic:claude-opus-5-5`, `claude-code:opus` or
`openrouter:meta-llama/llama-4-maverick`. Keys come from the usual environment variables; models can be
overridden with GOA_<PROVIDER>_MODEL (GOA_CLAUDE_CODE_MODEL, GOA_CODEX_MODEL).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from . import http, log

_log = log.get("llm")


def _is_local_url(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


class LLM:
    name = "offline"
    offline = True
    reads = False   # can read the user's working folder with its own read-only tools (the sign-in CLIs)

    def complete(self, system: str, prompt: str, schema: Optional[Dict[str, Any]] = None,
                 max_tokens: int = 1024) -> str:
        raise NotImplementedError

    def json(self, system: str, prompt: str, schema: Dict[str, Any], max_tokens: int = 1024) -> Any:
        return parse_json(self.complete(system, prompt, schema, max_tokens))

    def work(self, system: str, prompt: str, schema: Dict[str, Any], max_tokens: int = 1024,
             folder: str = "") -> Any:
        """A work step. A provider that `reads` may look at `folder` (read-only); the others ignore it."""
        return self.json(system, prompt, schema, max_tokens)


class Offline(LLM):
    """No network. The agent falls back to built-in skills and templates."""

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        return ""


def parse_json(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE):
        try:
            return json.loads(m.group(1).strip())
        except ValueError:
            pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                obj, _ = dec.raw_decode(text, i)
                return obj
            except ValueError:
                continue
    raise ValueError(f"no JSON in model output: {text[:200]!r}")


def _key(env: str) -> str:
    v = os.environ.get(env, "")
    if not v:
        raise RuntimeError(f"set {env} to use this provider")
    return v


TRUNCATION_RETRIES = 2  # 400 -> 800 -> 1600 tokens


class OpenAICompatible(LLM):
    """Chat Completions shape, shared by OpenAI, xAI, Meta Llama API and OpenRouter."""
    offline = False

    def __init__(self, name: str, base_url: str, key_env: str, model: str, extra_headers=None):
        self.name, self.base_url, self.key_env, self.model = name, base_url.rstrip("/"), key_env, model
        self.extra_headers = extra_headers or {}

    def request(self, system, prompt, schema=None, max_tokens=1024):
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
        }
        if self.name in ("openai", "opengateway"):
            body["max_completion_tokens"] = body.pop("max_tokens")
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "goa", "schema": schema}}
        key = os.environ.get(self.key_env, "")
        if not key:
            if _is_local_url(self.base_url):
                _log.info("keyless loopback request to %s (%s/%s)", self.base_url, self.name, self.model)
            else:
                key = _key(self.key_env)
        headers = {**({"Authorization": f"Bearer {key}"} if key else {}), **self.extra_headers}
        return f"{self.base_url}/chat/completions", headers, body

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        """Never returns a cut-off answer: on finish_reason `length` (reasoning tokens count against the
        limit) it asks again with a doubled limit, and raises if the answer is still truncated."""
        for attempt in range(TRUNCATION_RETRIES + 1):
            url, headers, body = self.request(system, prompt, schema, max_tokens)
            out = http.post_json(url, headers, body)
            if "error" in out and not out.get("choices"):
                err = out["error"]
                raise RuntimeError(f"{self.name}/{self.model}: {err.get('message', err) if isinstance(err, dict) else err}")
            choices = out.get("choices") or []
            if not choices:
                raise RuntimeError(f"{self.name}/{self.model} returned no choices")
            choice = choices[0]
            msg = choice.get("message") or {}
            content = msg.get("content")
            if isinstance(content, list):  # Meta and some OpenRouter providers return typed parts
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            if isinstance(content, dict):
                content = content.get("text", "")
            content = content or ""
            finish = choice.get("finish_reason")
            _log.debug("%s/%s finish_reason=%s native=%s chars=%d reasoning_chars=%d usage=%s", self.name,
                       self.model, finish, choice.get("native_finish_reason"), len(content),
                       len(msg.get("reasoning") or ""), out.get("usage"))
            if finish != "length":
                return content
            _log.warning("%s/%s answer cut at max_tokens=%d, attempt %d", self.name, self.model,
                         max_tokens, attempt + 1)
            max_tokens *= 2
        raise RuntimeError(f"{self.name}/{self.model} answer still truncated at max_tokens={max_tokens // 2}")


class MetaLlama(OpenAICompatible):
    """Meta Llama API (api.llama.com). Native responses carry `completion_message`."""

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        for attempt in range(TRUNCATION_RETRIES + 1):
            url, headers, body = self.request(system, prompt, schema, max_tokens)
            out = http.post_json(url, headers, body)
            if "completion_message" in out:
                cm = out["completion_message"]
                c = cm.get("content", {})
                text = c.get("text", "") if isinstance(c, dict) else str(c)
                if cm.get("stop_reason") != "length":
                    return text
            else:
                if "error" in out and not out.get("choices"):
                    err = out["error"]
                    raise RuntimeError(f"{self.name}/{self.model}: {err.get('message', err) if isinstance(err, dict) else err}")
                choices = out.get("choices") or []
                if not choices:
                    raise RuntimeError(f"{self.name}/{self.model} returned no choices")
                choice = choices[0]
                msg = choice.get("message") or {}
                content = msg.get("content")
                if isinstance(content, list):
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                if isinstance(content, dict):
                    content = content.get("text", "")
                if choice.get("finish_reason") != "length":
                    return content or ""
            _log.warning("%s/%s answer cut at max_tokens=%d, attempt %d", self.name, self.model,
                         max_tokens, attempt + 1)
            max_tokens *= 2
        raise RuntimeError(f"{self.name}/{self.model} answer still truncated at max_tokens={max_tokens // 2}")


class Anthropic(LLM):
    name, offline = "anthropic", False

    def __init__(self, model: str):
        self.model = model

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        if schema:
            system += "\n\nReply with one JSON object only, matching this JSON Schema:\n" + json.dumps(schema)
        headers = {"x-api-key": _key("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"}
        for attempt in range(TRUNCATION_RETRIES + 1):
            body = {"model": self.model, "max_tokens": max_tokens, "system": system,
                    "messages": [{"role": "user", "content": prompt}]}
            out = http.post_json("https://api.anthropic.com/v1/messages", headers, body)
            text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
            if out.get("stop_reason") != "max_tokens":
                return text
            _log.warning("%s/%s answer cut at max_tokens=%d, attempt %d", self.name, self.model,
                         max_tokens, attempt + 1)
            max_tokens *= 2
        raise RuntimeError(f"{self.name}/{self.model} answer still truncated at max_tokens={max_tokens // 2}")


def gemini_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """JSON Schema -> Gemini OpenAPI subset (uppercase types, no additionalProperties)."""
    out: Dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type":
            out[k] = str(v).upper()
        elif k == "properties":
            out[k] = {p: gemini_schema(s) for p, s in v.items()}
        elif k == "items":
            out[k] = gemini_schema(v)
        elif k in ("enum", "required", "description", "minimum", "maximum"):
            out[k] = v
    return out


class Gemini(LLM):
    name, offline = "gemini", False

    def __init__(self, model: str):
        self.model = model

    def request(self, system, prompt, schema=None, max_tokens=1024):
        cfg: Dict[str, Any] = {"maxOutputTokens": max_tokens}
        if schema:
            cfg["responseMimeType"] = "application/json"
            cfg["responseSchema"] = gemini_schema(schema)
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": cfg}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        return url, {"x-goog-api-key": _key("GEMINI_API_KEY")}, body

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        for attempt in range(TRUNCATION_RETRIES + 1):
            url, headers, body = self.request(system, prompt, schema, max_tokens)
            out = http.post_json(url, headers, body)
            cands = out.get("candidates") or []
            if not cands:
                fb = out.get("promptFeedback") or {}
                reason = fb.get("blockReason") or "no candidates"
                raise RuntimeError(f"{self.name}/{self.model} returned empty response ({reason})")
            cand = cands[0]
            parts = (cand.get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
            if cand.get("finishReason") != "MAX_TOKENS":
                return text
            _log.warning("%s/%s answer cut at max_tokens=%d, attempt %d", self.name, self.model,
                         max_tokens, attempt + 1)
            max_tokens *= 2
        raise RuntimeError(f"{self.name}/{self.model} answer still truncated at max_tokens={max_tokens // 2}")


DEFAULT_MODELS = {
    "openai": "gpt-5.1",
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-2.5-flash",
    "xai": "grok-4",
    "meta": "Llama-4-Maverick-17B-128E-Instruct-FP8",
    "openrouter": "openrouter/auto",
    "opengateway": "openai/gpt-4o",
}
SIGN_INS = {"claude-code": "fable", "codex": ""}   # "" = the model Codex is configured with
PROVIDERS = tuple(DEFAULT_MODELS) + tuple(SIGN_INS) + ("offline",)


def make_llm(spec: str = "offline") -> LLM:
    provider, _, model = (spec or "offline").partition(":")
    provider = provider.lower()
    if provider == "offline":
        return Offline()
    if provider in SIGN_INS:
        from . import oauth  # sign-in providers run the official CLI; they import LLM from here
        model = (model or os.environ.get(f"GOA_{provider.upper().replace('-', '_')}_MODEL")
                 or os.environ.get("GOA_MODEL") or SIGN_INS[provider])
        _log.info("LLM sign-in %s model %s", provider, model or "default")
        return oauth.ClaudeCode(model) if provider == "claude-code" else oauth.Codex(model)
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"unknown LLM provider {provider!r}; pick one of {', '.join(PROVIDERS)}")
    model = model or os.environ.get(f"GOA_{provider.upper()}_MODEL") or os.environ.get("GOA_MODEL") or DEFAULT_MODELS[provider]
    _log.info("LLM provider %s model %s", provider, model)
    if provider == "openai":
        base = os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        return OpenAICompatible("openai", base, "OPENAI_API_KEY", model)
    if provider == "xai":
        return OpenAICompatible("xai", "https://api.x.ai/v1", "XAI_API_KEY", model)
    if provider == "meta":
        return MetaLlama("meta", "https://api.llama.com/compat/v1", "LLAMA_API_KEY", model)
    if provider == "opengateway":
        return OpenAICompatible(provider, "https://apis.opengateway.ai/v1", "OPENGATEWAY_API_KEY", model)
    if provider == "openrouter":
        return OpenAICompatible("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", model,
                                {"X-Title": "Git Ontology Agent"})
    if provider == "anthropic":
        return Anthropic(model)
    return Gemini(model)
