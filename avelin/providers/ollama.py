"""Ollama native /api/chat adapter (NDJSON streaming, native tool calling)."""
from __future__ import annotations

import json
from typing import AsyncIterator

from avelin.providers.base import (
    DoneEvent, ProviderAdapter, ProviderError, ReasoningDelta, TextDelta, ToolCall, ToolCallsEvent,
    UsageEvent, new_call_id, parse_json_args,
)


def to_ollama(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"function": {"name": tc["name"], "arguments": tc.get("arguments") or {}}}
                                     for tc in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m.get("content", ""), "tool_name": m.get("name", "")})
        else:
            msg = {"role": m["role"], "content": m.get("content", "")}
            if m.get("images"):
                msg["images"] = [img["data"] for img in m["images"]]
            out.append(msg)
    return out


class OllamaAdapter(ProviderAdapter):
    protocol = "ollama"

    def headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        h.update(self.config.extra_headers or {})
        return h

    async def stream_chat(self, messages, tools, model, temperature, max_tokens) -> AsyncIterator:
        body: dict = {"model": model, "messages": to_ollama(messages), "stream": True, "options": {}}
        if temperature is not None:
            body["options"]["temperature"] = temperature
        if max_tokens:
            body["options"]["num_predict"] = max_tokens
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                               "parameters": t.parameters}} for t in tools]
        async with self.client() as client:
            async with client.stream("POST", f"{self.base()}/api/chat", headers=self.headers(),
                                     json=body) as resp:
                await self.raise_for_status(resp)
                calls: list[ToolCall] = []
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise ProviderError(str(chunk["error"]))
                    msg = chunk.get("message") or {}
                    if msg.get("thinking"):
                        yield ReasoningDelta(msg["thinking"])
                    if msg.get("content"):
                        yield TextDelta(msg["content"])
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function", {})
                        calls.append(ToolCall(tc.get("id") or new_call_id(), fn.get("name", ""),
                                              parse_json_args(fn.get("arguments"))))
                    if chunk.get("done"):
                        yield UsageEvent(int(chunk.get("prompt_eval_count") or 0), int(chunk.get("eval_count") or 0), 0.0)
                        break
                if calls:
                    yield ToolCallsEvent(calls)
                yield DoneEvent("tool_calls" if calls else "stop")

    async def list_models(self) -> list[str]:
        async with self.client(30) as client:
            resp = await client.get(f"{self.base()}/api/tags", headers=self.headers())
            await self.raise_for_status(resp)
            return sorted(m["name"] for m in resp.json().get("models", []))
