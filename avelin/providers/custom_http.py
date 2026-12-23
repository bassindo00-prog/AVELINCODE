"""Generic custom HTTP endpoint adapter.

The user configures:
  url              - full endpoint URL
  method           - POST (default) or PUT
  headers          - JSON object; values may contain {{api_key}}
  body_template    - JSON text with placeholders:
                       {{model}} {{messages}} {{prompt}} {{system}} {{temperature}} {{max_tokens}}
                     Placeholders are substituted with JSON-encoded values.
  response_path    - dotted path to the reply text, e.g. "choices.0.message.content"
  usage_in_path / usage_out_path - optional dotted paths to token counts
  models_url / models_path       - optional model listing endpoint

Tool calling is done with the prompt-based protocol implemented by the agent engine.
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

from avelin.providers.base import DoneEvent, ProviderAdapter, ProviderError, TextDelta, UsageEvent

DEFAULT_BODY = '{"model": {{model}}, "messages": {{messages}}, "temperature": {{temperature}}, "max_tokens": {{max_tokens}}}'


def dig(obj: Any, path: str) -> Any:
    if not path:
        return obj
    for part in path.split("."):
        if isinstance(obj, list):
            try:
                obj = obj[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(obj, dict):
            obj = obj.get(part)
        else:
            return None
    return obj


def flatten(messages: list[dict]) -> tuple[str, list[dict], str]:
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    simple: list[dict] = []
    lines: list[str] = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "user" if m["role"] == "tool" else m["role"]
        content = m.get("content") or ""
        simple.append({"role": role, "content": content})
        lines.append(f"{role.upper()}: {content}")
    return system, simple, "\n\n".join(lines) + "\n\nASSISTANT:"


class CustomHTTPAdapter(ProviderAdapter):
    protocol = "custom_http"
    supports_native_tools = False

    def _cfg(self, key: str, default: str = "") -> str:
        return (self.config.custom or {}).get(key) or default

    def _headers(self) -> dict:
        raw = self._cfg("headers", '{"Content-Type": "application/json", "Authorization": "Bearer {{api_key}}"}')
        try:
            h = json.loads(raw.replace("{{api_key}}", self.api_key))
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid headers JSON in custom provider: {exc}")
        return {str(k): str(v) for k, v in h.items()}

    async def stream_chat(self, messages, tools, model, temperature, max_tokens) -> AsyncIterator:
        system, simple, prompt = flatten(messages)
        if system:
            simple = [{"role": "system", "content": system}] + simple
        tpl = self._cfg("body_template", DEFAULT_BODY)
        subs = {
            "{{model}}": json.dumps(model), "{{messages}}": json.dumps(simple), "{{prompt}}": json.dumps(prompt),
            "{{system}}": json.dumps(system),
            "{{temperature}}": json.dumps(temperature if temperature is not None else 0.2),
            "{{max_tokens}}": json.dumps(max_tokens or 4096),
        }
        for k, v in subs.items():
            tpl = tpl.replace(k, v)
        try:
            body = json.loads(tpl)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Body template is not valid JSON after substitution: {exc}")
        url = self._cfg("url", self.config.base_url)
        async with self.client() as client:
            resp = await client.request(self._cfg("method", "POST").upper(), url, headers=self._headers(), json=body)
            await self.raise_for_status(resp)
            try:
                data = resp.json()
                text = dig(data, self._cfg("response_path", "choices.0.message.content"))
            except Exception:
                data, text = None, resp.text
        if text is None:
            raise ProviderError(f"response_path did not match. Raw response: {resp.text[:1500]}")
        yield TextDelta(str(text))
        if data is not None and self._cfg("usage_in_path"):
            yield UsageEvent(int(dig(data, self._cfg("usage_in_path")) or 0),
                             int(dig(data, self._cfg("usage_out_path")) or 0))
        yield DoneEvent("stop")

    async def list_models(self) -> list[str]:
        url = self._cfg("models_url")
        if not url:
            raise ProviderError("No models_url configured for this custom provider")
        async with self.client(60) as client:
            resp = await client.get(url, headers=self._headers())
            await self.raise_for_status(resp)
            items = dig(resp.json(), self._cfg("models_path", "data")) or []
        return sorted(str(i.get("id") or i.get("name")) if isinstance(i, dict) else str(i) for i in items)
