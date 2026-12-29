"""Groq and opt-in Gemini via their OpenAI-compatible HTTP endpoints."""
import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from email.utils import parsedate_to_datetime

import httpx

from app.core.config import settings
from app.core.logging import logger


ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
}


class LLMError(RuntimeError):
    """Safe to log: never include headers, request bodies or provider error text."""


class LLMClient:
    def __init__(self, config=settings, transport=None):
        self.config = config
        self.transport = transport
        self.cache = OrderedDict()
        self.cooldown = {}

    async def generate(self, system, prompt, *, structured=False, use_cache=True, temperature=None):
        cfg = self.config
        error = "LLM unavailable"
        for provider, model in cfg.llm_models.items():
            key = getattr(cfg, provider + "_api_key").strip()
            if not key:
                error = f"{provider} API key missing"
                continue
            body = {
                "model": model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "temperature": cfg.llm_temperature if temperature is None else temperature,
                "max_completion_tokens" if provider == "groq" else "max_tokens": cfg.llm_max_tokens,
            }
            if structured:
                body["response_format"] = {"type": "json_object"}
            if provider == "groq" and model.startswith("openai/gpt-oss-"):
                body["include_reasoning"] = False
                body["reasoning_effort"] = "low" if structured and use_cache else "medium"
            digest = hashlib.sha256(json.dumps([provider, body]).encode()).digest()
            if use_cache and digest in self.cache:
                expires, value = self.cache[digest]
                if expires > time.monotonic():
                    self.cache.move_to_end(digest)
                    return value
            if self.cooldown.get((provider, model), 0) > time.monotonic():
                error = f"{provider} rate limited; retry later"
                continue
            try:
                value = await self._request(provider, key, body, structured)
            except LLMError as exc:
                error = str(exc)
                logger.warning("LLM request failed", provider=provider, model=model, reason=error)
                continue
            if use_cache:
                self.cache[digest] = (time.monotonic() + 3600, value)
                if len(self.cache) > 256:
                    self.cache.popitem(last=False)
            return value
        raise LLMError(error)

    async def _request(self, provider, key, body, structured):
        timeout = self.config.llm_timeout_seconds
        async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
            for attempt in range(2):
                try:
                    response = await asyncio.wait_for(client.post(
                        ENDPOINTS[provider], headers={"Authorization": f"Bearer {key}"}, json=body
                    ), timeout)
                except (httpx.TimeoutException, asyncio.TimeoutError):
                    raise LLMError(f"{provider} timed out") from None
                except httpx.RequestError:
                    raise LLMError(f"{provider} connection failed") from None
                status = response.status_code
                if status == 429:
                    try:
                        delay = max(1, float(response.headers.get("retry-after", "60")))
                    except ValueError:
                        try:
                            delay = max(1, parsedate_to_datetime(response.headers["retry-after"]).timestamp() - time.time())
                        except (ValueError, TypeError, OverflowError):
                            delay = 60
                    self.cooldown[provider, body["model"]] = time.monotonic() + delay
                    raise LLMError(f"{provider} rate limited; retry later")
                if status in (502, 503, 504) and not attempt and "retry-after" not in response.headers:
                    await asyncio.sleep(0.5)
                    continue
                if not response.is_success:
                    raise LLMError(f"{provider} HTTP {status}; check model, credentials and quota")
                try:
                    choice = response.json()["choices"][0]
                    value = choice["message"]["content"]
                    if choice.get("finish_reason") != "stop" or not isinstance(value, str) or not value.strip():
                        raise ValueError
                    if structured and not isinstance(json.loads(value), dict):
                        raise ValueError
                except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                    raise LLMError(f"{provider} incomplete or malformed response") from None
                return value.strip()
