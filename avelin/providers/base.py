"""Provider-neutral types and the adapter base class.

Neutral message format (also what is persisted in the database):
  {"role": "system", "content": str}
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [ToolCall-dict, ...]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
ToolCall-dict: {"id": str, "name": str, "arguments": dict, "extra": dict}
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

import httpx

log = logging.getLogger(__name__)


# --------------------------------------------------------------------- events
@dataclass
class TextDelta:
    text: str


@dataclass
class ReasoningDelta:
    text: str


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "arguments": self.arguments, "extra": self.extra}

    @staticmethod
    def from_dict(d: dict) -> "ToolCall":
        return ToolCall(d.get("id") or new_call_id(), d["name"], d.get("arguments") or {}, d.get("extra") or {})


@dataclass
class ToolCallArgDelta:
    index: int
    name: str
    delta: str


@dataclass
class ToolCallsEvent:
    calls: list[ToolCall]


@dataclass
class UsageEvent:
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Optional[float] = None


@dataclass
class DoneEvent:
    finish_reason: str = "stop"


StreamEvent = TextDelta | ReasoningDelta | ToolCallArgDelta | ToolCallsEvent | UsageEvent | DoneEvent


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON schema (object)


class ProviderError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:24]


def parse_json_args(raw: str | dict | None) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {"value": v}
    except json.JSONDecodeError:
        # attempt a light repair of truncated JSON
        for suffix in ("}", "\"}", "\"}}", "]}", "}}"):
            try:
                v = json.loads(raw + suffix)
                if isinstance(v, dict):
                    return v
            except json.JSONDecodeError:
                continue
        return {"__raw__": raw}


# ------------------------------------------------------------- provider config
@dataclass
class ModelInfo:
    id: str
    display_name: str = ""
    description: str = ""
    input_limit: int = 0
    output_limit: int = 0
    supports_text: bool = True
    supports_vision: bool = False
    supports_tools: bool = True
    available: bool = True

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "ModelInfo":
        known = {k: v for k, v in d.items() if k in ModelInfo.__dataclass_fields__}
        return ModelInfo(**known)


@dataclass
class ProviderConfig:
    id: str
    name: str
    preset: str
    protocol: str                      # openai | anthropic | gemini | ollama | custom_http
    base_url: str
    default_model: str = ""
    models: list[str] = field(default_factory=list)
    model_details: dict[str, dict] = field(default_factory=dict)
    key_labels: list[str] = field(default_factory=list)
    active_key: str = ""
    requires_key: bool = True
    tool_mode: str = "native"          # native | prompt
    stream_usage: bool = True
    extra_headers: dict = field(default_factory=dict)
    enabled: bool = True
    # custom_http specific
    custom: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "ProviderConfig":
        known = {k: v for k, v in d.items() if k in ProviderConfig.__dataclass_fields__}
        return ProviderConfig(**known)


# ----------------------------------------------------------------- adapter base
_SHARED_CLIENTS: dict[int, httpx.AsyncClient] = {}


def get_shared_http_client() -> httpx.AsyncClient:
    """Returns a persistent keep-alive httpx.AsyncClient per running asyncio event loop."""
    loop = asyncio.get_running_loop()
    lid = id(loop)
    client = _SHARED_CLIENTS.get(lid)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(600.0, connect=20.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=30, max_keepalive_connections=15, keepalive_expiry=120.0),
        )
        _SHARED_CLIENTS[lid] = client
    return client


class _PooledClientCtx:
    """Async context manager that yields the pooled keep-alive client without closing it."""
    def __init__(self, timeout: float | None = None):
        self._timeout = timeout

    async def __aenter__(self) -> httpx.AsyncClient:
        return get_shared_http_client()

    async def __aexit__(self, *args) -> None:
        return None


class ProviderAdapter:
    protocol = "base"
    supports_native_tools = True

    def __init__(self, config: ProviderConfig, api_key: Optional[str]):
        self.config = config
        self.api_key = api_key or ""

    # helpers ----------------------------------------------------------------
    def base(self) -> str:
        return self.config.base_url.rstrip("/")

    def client(self, timeout: float = 600.0) -> _PooledClientCtx:
        return _PooledClientCtx(timeout)

    @staticmethod
    async def raise_for_status(resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        try:
            body = (await resp.aread()).decode("utf-8", "replace")
        except Exception:
            body = ""
        msg = body
        try:
            j = json.loads(body)
            err = j.get("error", j) if isinstance(j, dict) else j
            if isinstance(err, dict):
                msg = err.get("message") or json.dumps(err)
            elif isinstance(err, list) and err:
                msg = json.dumps(err[0])
            else:
                msg = str(err)
        except Exception:
            pass
        retryable = resp.status_code in (408, 409, 425, 429, 500, 502, 503, 504, 529)
        raise ProviderError(f"HTTP {resp.status_code}: {msg[:2000]}", resp.status_code, retryable)

    # interface ---------------------------------------------------------------
    async def stream_chat(self, messages: list[dict], tools: list[ToolSpec], model: str,
                          temperature: float | None, max_tokens: int | None) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError
        yield  # pragma: no cover

    async def list_models(self) -> list[str]:
        raise ProviderError("Model listing is not supported by this provider")

    async def list_models_detailed(self) -> list[ModelInfo]:
        ids = await self.list_models()
        return [ModelInfo(id=m, display_name=m) for m in ids]

    async def test_connection(self, model: str) -> str:
        """Performs a real minimal completion; returns the model's reply."""
        text = ""
        async for ev in self.stream_chat(
            [{"role": "user", "content": "Reply with exactly: OK"}], [], model, 0.0, 16
        ):
            if isinstance(ev, TextDelta):
                text += ev.text
        return text.strip() or "(empty response, but request succeeded)"


async def stream_with_retries(adapter: ProviderAdapter, messages, tools, model, temperature, max_tokens,
                              attempts: int = 4, on_retry=None) -> AsyncIterator[StreamEvent]:
    """Retries transient failures as long as no content has been yielded yet."""
    delay = 1.5
    for attempt in range(1, attempts + 1):
        yielded = False
        try:
            async for ev in adapter.stream_chat(messages, tools, model, temperature, max_tokens):
                yielded = True
                yield ev
            return
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            err: Exception = ProviderError(f"Network error: {exc}", None, True)
        except ProviderError as exc:
            err = exc
        if yielded or not getattr(err, "retryable", False) or attempt == attempts:
            raise err
        wait = delay * (2 ** (attempt - 1)) + random.random()
        log.warning("Provider error (attempt %d/%d): %s; retrying in %.1fs", attempt, attempts, err, wait)
        if on_retry:
            on_retry(attempt, str(err), wait)
        await asyncio.sleep(wait)


async def iter_sse(resp: httpx.Response) -> AsyncIterator[tuple[str, str]]:
    """Yields (event, data) pairs from a Server-Sent-Events response."""
    event, data_lines = "", []
    async for line in resp.aiter_lines():
        if line == "":
            if data_lines:
                yield event, "\n".join(data_lines)
            event, data_lines = "", []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        yield event, "\n".join(data_lines)


def sanitize_schema(schema: Any, drop: tuple[str, ...] = ("additionalProperties", "$schema", "default")) -> Any:
    if isinstance(schema, dict):
        return {k: sanitize_schema(v, drop) for k, v in schema.items() if k not in drop}
    if isinstance(schema, list):
        return [sanitize_schema(v, drop) for v in schema]
    return schema
