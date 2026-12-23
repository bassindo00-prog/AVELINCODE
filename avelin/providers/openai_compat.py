"""OpenAI Chat Completions protocol adapter.

Used by: OpenAI, OpenRouter, DeepSeek, Groq, Mistral, xAI, Together, Fireworks,
LM Studio, Ollama (OpenAI mode) and any custom OpenAI-compatible endpoint.
"""
from __future__ import annotations

import json
from typing import AsyncIterator

from avelin.providers.base import (
    DoneEvent, ProviderAdapter, ProviderError, ReasoningDelta, TextDelta, ToolCall, ToolCallArgDelta,
    ToolCallsEvent, ToolSpec, UsageEvent, iter_sse, new_call_id, parse_json_args,
)

_REASONING_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def to_openai_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        role = m["role"]
        if role == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": tc["id"], "type": "function",
                     "function": {"name": tc["name"], "arguments": json.dumps(tc.get("arguments") or {})}}
                    for tc in m["tool_calls"]
                ]
            if msg["content"] is None and not msg.get("tool_calls"):
                msg["content"] = ""
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content", "")})
        elif role == "user" and m.get("images"):
            parts: list[dict] = [{"type": "text", "text": m.get("content", "")}]
            for img in m["images"]:
                parts.append({"type": "image_url", "image_url": {"url": f"data:{img['mime']};base64,{img['data']}"}})
            out.append({"role": "user", "content": parts})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


class OpenAICompatAdapter(ProviderAdapter):
    protocol = "openai"

    def headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.config.preset == "openrouter":
            h["HTTP-Referer"] = "https://github.com/avelin-code"
            h["X-Title"] = "AVELIN CODE"
        h.update(self.config.extra_headers or {})
        return h

    def _payload(self, messages, tools, model, temperature, max_tokens) -> dict:
        body: dict = {"model": model, "messages": to_openai_messages(messages), "stream": True}
        is_reasoning = self.config.preset == "openai" and model.lower().startswith(_REASONING_PREFIXES)
        if temperature is not None and not is_reasoning:
            body["temperature"] = temperature
        if max_tokens:
            body["max_completion_tokens" if is_reasoning else "max_tokens"] = max_tokens
        if self.config.stream_usage:
            body["stream_options"] = {"include_usage": True}
        if self.config.preset == "openrouter":
            body["usage"] = {"include": True}
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": t.parameters}}
                for t in tools
            ]
            body["tool_choice"] = "auto"
        return body

    @staticmethod
    def _adapt_on_error(body: dict, err: ProviderError) -> bool:
        """Mutate the payload to work around unsupported-parameter errors. True if changed."""
        msg = str(err).lower()
        changed = False
        if "stream_options" in msg and "stream_options" in body:
            body.pop("stream_options"); changed = True
        if "temperature" in msg and "temperature" in body:
            body.pop("temperature"); changed = True
        if "max_tokens" in msg and "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens"); changed = True
        elif "max_completion_tokens" in msg and "max_completion_tokens" in body:
            body["max_tokens"] = body.pop("max_completion_tokens"); changed = True
        if "usage" in msg and "usage" in body:
            body.pop("usage"); changed = True
        if "tool_choice" in msg and "tool_choice" in body:
            body.pop("tool_choice"); changed = True
        return changed

    async def stream_chat(self, messages, tools: list[ToolSpec], model, temperature, max_tokens
                          ) -> AsyncIterator:
        body = self._payload(messages, tools, model, temperature, max_tokens)
        url = f"{self.base()}/chat/completions"
        async with self.client() as client:
            for _ in range(4):
                async with client.stream("POST", url, headers=self.headers(), json=body) as resp:
                    if resp.status_code in (400, 422):
                        try:
                            await self.raise_for_status(resp)
                        except ProviderError as err:
                            if self._adapt_on_error(body, err):
                                continue
                            raise
                    await self.raise_for_status(resp)
                    async for ev in self._parse(resp):
                        yield ev
                    return

    async def _parse(self, resp) -> AsyncIterator:
        calls: dict[int, dict] = {}
        finish = "stop"
        usage_sent = False
        async for _event, data in iter_sse(resp):
            if data.strip() == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if "error" in chunk:
                err = chunk["error"]
                msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                low = msg.lower()
                transient = any(k in low for k in (
                    "interrupted", "timeout", "timed out", "overloaded", "rate",
                    "temporarily", "unavailable", "upstream", "connection", "reset",
                    "502", "503", "504", "429", "provider error",
                ))
                raise ProviderError(msg, retryable=transient)
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or choice.get("message") or {}
                if delta.get("content"):
                    yield TextDelta(delta["content"])
                rc = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(rc, str) and rc:
                    yield ReasoningDelta(rc)
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", len(calls))
                    slot = calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        a = fn["arguments"]
                        a_str = a if isinstance(a, str) else json.dumps(a)
                        slot["args"] += a_str
                        yield ToolCallArgDelta(idx, slot["name"], a_str)
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
            u = chunk.get("usage")
            if u:
                usage_sent = True
                yield UsageEvent(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0),
                                 u.get("cost") if isinstance(u.get("cost"), (int, float)) else None)
        if calls:
            yield ToolCallsEvent([
                ToolCall(c["id"] or new_call_id(), c["name"], parse_json_args(c["args"]))
                for _, c in sorted(calls.items()) if c["name"]
            ])
            finish = "tool_calls"
        _ = usage_sent
        yield DoneEvent(finish)

    async def list_models(self) -> list[str]:
        async with self.client(60) as client:
            resp = await client.get(f"{self.base()}/models", headers=self.headers())
            await self.raise_for_status(resp)
            data = resp.json()
        items = data.get("data", data if isinstance(data, list) else [])
        ids = [m.get("id") for m in items if isinstance(m, dict) and m.get("id")]
        return sorted(set(ids))
