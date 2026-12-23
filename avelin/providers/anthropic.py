"""Anthropic Messages API adapter."""
from __future__ import annotations

import json
from typing import AsyncIterator

from avelin.providers.base import (
    DoneEvent, ProviderAdapter, ProviderError, ReasoningDelta, TextDelta, ToolCall, ToolCallArgDelta,
    ToolCallsEvent, UsageEvent, iter_sse, parse_json_args,
)


def to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts: list[str] = []
    out: list[dict] = []

    def push(role: str, blocks: list[dict]):
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content", ""))
        elif role == "user":
            blocks = [{"type": "text", "text": m.get("content") or " "}]
            for img in m.get("images") or []:
                blocks.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": img["mime"], "data": img["data"]},
                })
            push("user", blocks)
        elif role == "assistant":
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"],
                               "input": tc.get("arguments") or {}})
            if not blocks:
                blocks.append({"type": "text", "text": " "})
            push("assistant", blocks)
        elif role == "tool":
            push("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"],
                           "content": m.get("content") or "(no output)"}])
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(conversation start)"}]})
    return "\n\n".join(system_parts), out


class AnthropicAdapter(ProviderAdapter):
    protocol = "anthropic"

    def headers(self) -> dict:
        h = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
             "content-type": "application/json"}
        h.update(self.config.extra_headers or {})
        return h

    async def stream_chat(self, messages, tools, model, temperature, max_tokens) -> AsyncIterator:
        system, msgs = to_anthropic(messages)
        body: dict = {"model": model, "messages": msgs, "max_tokens": max_tokens or 8192, "stream": True}
        if system:
            body["system"] = system
        if temperature is not None:
            body["temperature"] = temperature
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                             for t in tools]
        async with self.client() as client:
            async with client.stream("POST", f"{self.base()}/v1/messages", headers=self.headers(),
                                     json=body) as resp:
                await self.raise_for_status(resp)
                blocks: dict[int, dict] = {}
                in_tok = out_tok = 0
                finish = "stop"
                async for event, data in iter_sse(resp):
                    try:
                        ev = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    t = ev.get("type", event)
                    if t == "message_start":
                        u = ev.get("message", {}).get("usage", {})
                        in_tok = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) \
                            + int(u.get("cache_creation_input_tokens") or 0)
                    elif t == "content_block_start":
                        cb = ev.get("content_block", {})
                        blocks[ev["index"]] = {"type": cb.get("type"), "id": cb.get("id"),
                                               "name": cb.get("name"), "json": ""}
                        if cb.get("type") == "text" and cb.get("text"):
                            yield TextDelta(cb["text"])
                    elif t == "content_block_delta":
                        d = ev.get("delta", {})
                        dt = d.get("type")
                        if dt == "text_delta":
                            yield TextDelta(d.get("text", ""))
                        elif dt == "thinking_delta":
                            yield ReasoningDelta(d.get("thinking", ""))
                        elif dt == "input_json_delta":
                            blocks.setdefault(ev["index"], {"type": "tool_use", "name": "", "json": ""})
                            pj = d.get("partial_json", "")
                            blocks[ev["index"]]["json"] += pj
                            if pj:
                                yield ToolCallArgDelta(ev["index"], blocks[ev["index"]].get("name") or "", pj)
                    elif t == "message_delta":
                        if ev.get("delta", {}).get("stop_reason"):
                            finish = ev["delta"]["stop_reason"]
                        out_tok = int(ev.get("usage", {}).get("output_tokens") or out_tok)
                    elif t == "error":
                        err = ev.get("error", {})
                        retry = err.get("type") in ("overloaded_error", "api_error", "rate_limit_error")
                        raise ProviderError(f"{err.get('type')}: {err.get('message')}", None, retry)
                calls = [ToolCall(b["id"], b["name"], parse_json_args(b["json"]))
                         for _, b in sorted(blocks.items()) if b.get("type") == "tool_use" and b.get("name")]
                yield UsageEvent(in_tok, out_tok)
                if calls:
                    yield ToolCallsEvent(calls)
                yield DoneEvent("tool_calls" if calls else finish)

    async def list_models(self) -> list[str]:
        async with self.client(60) as client:
            resp = await client.get(f"{self.base()}/v1/models?limit=1000", headers=self.headers())
            await self.raise_for_status(resp)
            return sorted(m["id"] for m in resp.json().get("data", []))
