import asyncio
import json
from typing import TypeVar

import httpx
from opentelemetry import trace
from pydantic import BaseModel, ValidationError

from app.common.logger import RETRIES, TOKENS, stage
from app.config.settings import Settings
from app.core.guardrails import RunError, check_output, safe_url, search_query

Result = TypeVar("Result", bound=BaseModel)


class Gateway:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        tracer: trace.Tracer,
        model: str,
    ):
        self.settings = settings
        self.client = client
        self.tracer = tracer
        self.model = model
        self.tokens = 0
        self.calls = 0

    async def post(self, provider: str, url: str, key: str, payload: dict) -> dict:
        if not key:
            raise RunError(
                "configuration",
                f"{provider} is unavailable. Check server configuration.",
                503,
            )
        with stage(self.tracer, provider):
            for attempt in range(2):
                delay_seconds = 0.5
                try:
                    response = await self.client.post(
                        url, headers={"Authorization": f"Bearer {key}"}, json=payload
                    )
                except httpx.TransportError:
                    if attempt:
                        raise RunError(
                            "unavailable", "Provider connection failed.", 503
                        ) from None
                else:
                    if response.is_success:
                        try:
                            return response.json()
                        except ValueError:
                            raise RunError(
                                "invalid_response", "Provider returned invalid JSON."
                            ) from None
                    if response.status_code not in (429, 502, 503, 504):
                        raise RunError(
                            "provider_error", "Provider rejected the request."
                        )
                    if attempt:
                        raise RunError(
                            "unavailable", "Provider unavailable. Try again later.", 503
                        )
                    delay = response.headers.get("Retry-After", "1")
                    if not delay.isdigit() or len(delay) > 2 or int(delay) > 5:
                        raise RunError(
                            "unavailable", "Provider busy. Try again later.", 503
                        )
                    delay_seconds = int(delay)
                RETRIES.labels(provider).inc()
                await asyncio.sleep(delay_seconds)

    async def complete(
        self, schema: type[Result], instruction: str, data: dict
    ) -> Result:
        limit = min(
            self.settings.max_completion_tokens,
            self.settings.max_run_tokens - self.tokens,
        )
        if limit < 512 or self.calls >= 6:
            raise RunError("budget", "Run budget exhausted.")
        self.calls += 1
        payload = {
            "model": self.model,
            "max_completion_tokens": limit,
            "reasoning_effort": "low",
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": schema.model_json_schema(),
                },
            },
        }
        result = await self.post(
            "groq",
            self.settings.groq_base_url.rstrip("/") + "/chat/completions",
            self.settings.groq_api_key.get_secret_value(),
            payload,
        )
        try:
            usage = result["usage"]
            counts = [usage["prompt_tokens"], usage["completion_tokens"]]
            if any(type(n) is not int or n < 0 for n in counts):
                raise ValueError
            self.tokens += sum(counts)
            for kind, count in zip(("input", "output"), counts):
                TOKENS.labels(self.model, kind).inc(count)
            if self.tokens > self.settings.max_run_tokens:
                raise RunError("budget", "Run budget exhausted.")
            choice = result["choices"][0]
            if choice["finish_reason"] != "stop":
                raise RunError("incomplete", "The model did not complete its response.")
            parsed = schema.model_validate_json(
                choice["message"]["content"], strict=True
            )
        except (KeyError, IndexError, ValueError, TypeError, ValidationError):
            raise RunError(
                "invalid_response", "Model response failed validation."
            ) from None
        check_output(parsed.model_dump_json())
        return parsed

    async def search(self, query: str) -> list[dict]:
        result = await self.post(
            "tavily",
            "https://api.tavily.com/search",
            self.settings.tavily_api_key.get_secret_value(),
            {"query": search_query(query), "max_results": 3, "search_depth": "basic"},
        )
        sources = []
        if isinstance(result, dict) and isinstance(result.get("results"), list):
            for item in result["results"][:3]:
                if not isinstance(item, dict):
                    continue
                url, text = item.get("url"), item.get("content")
                if (
                    not isinstance(url, str)
                    or not safe_url(url)
                    or not isinstance(text, str)
                ):
                    continue
                if not text.strip() or len(url) > 2048:
                    continue
                sources.append({"url": url, "excerpt": text[:1500]})
        if not sources:
            raise RunError("no_sources", "Search returned no usable sources.")
        return sources
