"""Google Gemini (Generative Language API) adapter."""
from __future__ import annotations

import json
from typing import AsyncIterator

from avelin.providers.base import (
    DoneEvent, ModelInfo, ProviderAdapter, ProviderError, ReasoningDelta, TextDelta, ToolCall,
    ToolCallsEvent, UsageEvent, iter_sse, new_call_id, sanitize_schema,
)


def to_gemini(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts: list[str] = []
    contents: list[dict] = []

    def push(role: str, parts: list[dict]):
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})

    for m in messages:
        role = m["role"]
        if role == "system":
            system_parts.append(m.get("content", ""))
        elif role == "user":
            parts = [{"text": m.get("content") or " "}]
            for img in m.get("images") or []:
                parts.append({"inlineData": {"mimeType": img["mime"], "data": img["data"]}})
            push("user", parts)
        elif role == "assistant":
            parts: list[dict] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for tc in m.get("tool_calls") or []:
                part: dict = {"functionCall": {"name": tc["name"], "args": tc.get("arguments") or {}}}
                sig = (tc.get("extra") or {}).get("thought_signature")
                if sig:
                    part["thoughtSignature"] = sig
                parts.append(part)
            push("model", parts or [{"text": " "}])
        elif role == "tool":
            push("user", [{"functionResponse": {"name": m.get("name", "tool"),
                                                "response": {"result": m.get("content", "")}}}])
    return "\n\n".join(system_parts), contents


class GeminiAdapter(ProviderAdapter):
    protocol = "gemini"

    def headers(self) -> dict:
        h = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        h.update(self.config.extra_headers or {})
        return h

    @staticmethod
    def _model_path(model: str) -> str:
        return model if model.startswith(("models/", "tunedModels/")) else f"models/{model}"

    async def stream_chat(self, messages, tools, model, temperature, max_tokens) -> AsyncIterator:
        system, contents = to_gemini(messages)
        body: dict = {"contents": contents, "generationConfig": {}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if temperature is not None:
            body["generationConfig"]["temperature"] = temperature
        if max_tokens:
            body["generationConfig"]["maxOutputTokens"] = max_tokens
        if tools:
            body["tools"] = [{"functionDeclarations": [
                {"name": t.name, "description": t.description, "parameters": sanitize_schema(t.parameters)}
                for t in tools]}]
        url = f"{self.base()}/v1beta/{self._model_path(model)}:streamGenerateContent?alt=sse"
        async with self.client() as client:
            async with client.stream("POST", url, headers=self.headers(), json=body) as resp:
                await self.raise_for_status(resp)
                calls: list[ToolCall] = []
                usage = UsageEvent()
                finish = "stop"
                async for _e, data in iter_sse(resp):
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:
                        raise ProviderError(chunk["error"].get("message", str(chunk["error"])))
                    for cand in chunk.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            if "functionCall" in part:
                                fc = part["functionCall"]
                                extra = {"thought_signature": part["thoughtSignature"]} \
                                    if part.get("thoughtSignature") else {}
                                calls.append(ToolCall(fc.get("id") or new_call_id(), fc["name"],
                                                      fc.get("args") or {}, extra))
                            elif "text" in part:
                                if part.get("thought"):
                                    yield ReasoningDelta(part["text"])
                                else:
                                    yield TextDelta(part["text"])
                        if cand.get("finishReason"):
                            finish = cand["finishReason"].lower()
                    um = chunk.get("usageMetadata")
                    if um:
                        usage = UsageEvent(int(um.get("promptTokenCount") or 0),
                                           int(um.get("candidatesTokenCount") or 0)
                                           + int(um.get("thoughtsTokenCount") or 0))
                yield usage
                if calls:
                    yield ToolCallsEvent(calls)
                yield DoneEvent("tool_calls" if calls else finish)

    async def list_models_detailed(self) -> list[ModelInfo]:
        out: list[ModelInfo] = []
        seen: set[str] = set()
        token = ""
        async with self.client(60) as client:
            for _ in range(10):
                url = f"{self.base()}/v1beta/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
                resp = await client.get(url, headers=self.headers())
                await self.raise_for_status(resp)
                data = resp.json()
                for m in data.get("models", []):
                    methods = m.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    mid = (m.get("name") or "").removeprefix("models/")
                    if not mid or mid in seen:
                        continue
                    seen.add(mid)
                    low = mid.lower()
                    # Multimodal/vision & tool support based on official Gemini model families
                    is_embed = "embedding" in low or "aqa" in low
                    supports_vision = not is_embed and any(
                        k in low for k in ("gemini-1.5", "gemini-2", "gemini-3", "gemini-exp", "vision", "flash", "pro")
                    )
                    supports_tools = not is_embed and ("gemini" in low)
                    out.append(ModelInfo(
                        id=mid,
                        display_name=m.get("displayName") or mid,
                        description=(m.get("description") or "")[:300],
                        input_limit=int(m.get("inputTokenLimit") or 0),
                        output_limit=int(m.get("outputTokenLimit") or 0),
                        supports_text=True,
                        supports_vision=supports_vision,
                        supports_tools=supports_tools,
                        available=True,
                    ))
                token = data.get("nextPageToken", "")
                if not token:
                    break
        out.sort(key=lambda x: x.id)
        return out

    async def list_models(self) -> list[str]:
        return [m.id for m in await self.list_models_detailed()]
