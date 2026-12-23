"""ProviderManager: provider CRUD, API keys, adapter creation, fallback streaming."""
from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass
from typing import AsyncIterator, Callable, Optional

from avelin.app.config import DATA_DIR
from avelin.providers.base import (
    ProviderAdapter, ProviderConfig, ProviderError, StreamEvent, UsageEvent, stream_with_retries,
)
from avelin.providers.registry import ADAPTERS, PRESETS, estimate_cost

log = logging.getLogger(__name__)
PROVIDERS_PATH = DATA_DIR / "providers.json"

BUILTIN_VPS_PROVIDER = {
    "id": "vps-llm",
    "name": "AVELIN VPS LLM",
    "preset": "vps_llm",
    "protocol": "openai",
    "base_url": "http://151.244.239.230:8643/llm/v1",
    "default_model": "auto",
    "models": [
        "auto",
        "fusion",
        "claude-opus-4-5",
        "claude-sonnet-4-5",
        "claude-haiku-4-5",
        "gemini-3.8-flash",
        "gemini-flash",
        "qwen3.8-flash-next",
        "deepseek-v4.1-flash-1017",
    ],
    "api_key": "freellmapi-4027ef7e7d4ef5e84ed3398e920c06e76961d68f642ef844",
}


@dataclass
class ModelRef:
    provider_id: str
    model: str


class ProviderManager:
    def __init__(self, secrets, db=None):
        self.secrets = secrets
        self.db = db
        self._lock = threading.RLock()
        self._providers: dict[str, ProviderConfig] = {}
        self._listeners: list[Callable[[], None]] = []
        self.load()
        self._ensure_builtin_providers()

    def _ensure_builtin_providers(self) -> None:
        """Ensure the built-in pure LLM provider (FreeLLMAPI on VPS) is permanently seeded."""
        # Clean up legacy vps-hermes if it was auto-seeded earlier
        if "vps-hermes" in self._providers:
            self.delete("vps-hermes")
        b = BUILTIN_VPS_PROVIDER
        pid = b["id"]
        if pid not in self._providers:
            cfg = ProviderConfig(
                id=pid,
                name=b["name"],
                preset=b["preset"],
                protocol=b["protocol"],
                base_url=b["base_url"],
                default_model=b["default_model"],
                models=list(b["models"]),
                key_labels=["default"],
                active_key="default",
                requires_key=True,
                tool_mode="native",
                stream_usage=True,
                enabled=True,
            )
            self._providers[pid] = cfg
            self.secrets.set(self._key_name(pid, "default"), b["api_key"])
            self.save()
        elif not self.get_key(pid):
            self.set_key(pid, "default", b["api_key"], make_active=True)

        # Ensure major official API-key providers are pre-listed in Settings -> AI Providers
        # (inactive in chat switcher until the user enters their API key)
        added_any = False
        for preset_key in ("gemini", "openai", "anthropic", "openrouter", "deepseek", "groq"):
            if preset_key not in self._providers and preset_key in PRESETS:
                pr = PRESETS[preset_key]
                init_models = list(pr.get("models") or [])
                if not init_models and preset_key == "gemini":
                    init_models = ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"]
                cfg = ProviderConfig(
                    id=preset_key,
                    name=pr["name"],
                    preset=preset_key,
                    protocol=pr["protocol"],
                    base_url=pr["base_url"],
                    default_model=pr.get("default_model") or (init_models[0] if init_models else ""),
                    models=init_models,
                    requires_key=bool(pr.get("requires_key", True)),
                    tool_mode=pr.get("tool_mode", "native"),
                    enabled=True,
                )
                self._providers[preset_key] = cfg
                added_any = True
        if added_any:
            self.save()

    # ----------------------------------------------------------- persistence
    def load(self) -> None:
        if PROVIDERS_PATH.exists():
            try:
                for d in json.loads(PROVIDERS_PATH.read_text(encoding="utf-8")):
                    cfg = ProviderConfig.from_dict(d)
                    self._providers[cfg.id] = cfg
            except Exception as exc:
                log.error("Failed to load providers: %s", exc)

    def save(self) -> None:
        with self._lock:
            PROVIDERS_PATH.write_text(json.dumps([p.to_dict() for p in self._providers.values()], indent=2),
                                      encoding="utf-8")
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                log.exception("provider listener failed")

    def on_change(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    # ------------------------------------------------------------------ CRUD
    def list(self) -> list[ProviderConfig]:
        return list(self._providers.values())

    def get(self, pid: str) -> Optional[ProviderConfig]:
        return self._providers.get(pid)

    def create_from_preset(self, preset: str, name: str | None = None) -> ProviderConfig:
        p = PRESETS[preset]
        base_id = re.sub(r"[^a-z0-9]+", "-", (name or p["name"]).lower()).strip("-") or preset
        pid = base_id
        while pid in self._providers:
            pid = f"{base_id}-{uuid.uuid4().hex[:4]}"
        cfg = ProviderConfig(
            id=pid, name=name or p["name"], preset=preset, protocol=p["protocol"], base_url=p["base_url"],
            default_model=(p.get("models") or [""])[0], models=list(p.get("models") or []),
            requires_key=p.get("requires_key", True), tool_mode=p.get("tool_mode", "native"),
            stream_usage=p.get("stream_usage", True),
        )
        self._providers[pid] = cfg
        self.save()
        return cfg

    def update(self, cfg: ProviderConfig) -> None:
        self._providers[cfg.id] = cfg
        self.save()

    def delete(self, pid: str) -> None:
        cfg = self._providers.pop(pid, None)
        if cfg:
            for label in cfg.key_labels:
                self.secrets.delete(self._key_name(pid, label))
        self.save()

    # ------------------------------------------------------------------ keys
    @staticmethod
    def _key_name(pid: str, label: str) -> str:
        return f"provider:{pid}:{label}"

    def set_key(self, pid: str, label: str, value: str, make_active: bool = True) -> None:
        cfg = self._providers[pid]
        label = label.strip() or "default"
        self.secrets.set(self._key_name(pid, label), value.strip())
        if label not in cfg.key_labels:
            cfg.key_labels.append(label)
        if make_active or not cfg.active_key:
            cfg.active_key = label
        self.save()

    def remove_key(self, pid: str, label: str) -> None:
        cfg = self._providers[pid]
        self.secrets.delete(self._key_name(pid, label))
        cfg.key_labels = [k for k in cfg.key_labels if k != label]
        if cfg.active_key == label:
            cfg.active_key = cfg.key_labels[0] if cfg.key_labels else ""
        self.save()

    def get_key(self, pid: str, label: str | None = None) -> Optional[str]:
        cfg = self._providers.get(pid)
        if not cfg:
            return None
        label = label or cfg.active_key
        if not label:
            return None
        return self.secrets.get(self._key_name(pid, label))

    @staticmethod
    def mask(key: str | None) -> str:
        if not key:
            return ""
        return key[:4] + "…" + key[-4:] if len(key) > 10 else "••••"

    # -------------------------------------------------------------- adapters
    def adapter(self, pid: str, key_label: str | None = None) -> ProviderAdapter:
        cfg = self._providers.get(pid)
        if not cfg:
            raise ProviderError(f"Provider '{pid}' is not configured")
        key = self.get_key(pid, key_label)
        if cfg.requires_key and not key:
            raise ProviderError(f"No API key set for provider '{cfg.name}'")
        cls = ADAPTERS.get(cfg.protocol)
        if not cls:
            raise ProviderError(f"Unknown protocol '{cfg.protocol}'")
        return cls(cfg, key)

    def uses_native_tools(self, pid: str) -> bool:
        cfg = self._providers.get(pid)
        if not cfg:
            return True
        return cfg.tool_mode == "native" and ADAPTERS[cfg.protocol].supports_native_tools

    async def list_models_detailed(self, pid: str) -> list:
        infos = await self.adapter(pid).list_models_detailed()
        cfg = self._providers[pid]
        if infos:
            cfg.models = [m.id for m in infos]
            cfg.model_details = {m.id: m.to_dict() for m in infos}
            if not cfg.default_model and cfg.models:
                cfg.default_model = cfg.models[0]
            self.save()
        return infos

    async def list_models(self, pid: str) -> list[str]:
        infos = await self.list_models_detailed(pid)
        return [m.id for m in infos]

    async def test(self, pid: str, model: str | None = None) -> str:
        cfg = self._providers[pid]
        return await self.adapter(pid).test_connection(model or cfg.default_model)

    # ------------------------------------------------------------- streaming
    async def stream(self, chain: list[ModelRef], messages: list[dict], tools, temperature, max_tokens,
                     on_notice: Callable[[str], None] | None = None) -> AsyncIterator[tuple[ModelRef, StreamEvent]]:
        """Streams from the first model in `chain`, falling back to later entries on failure.

        Within one provider, all configured API keys are tried on auth/rate-limit errors.
        """
        errors: list[str] = []
        for ref in chain:
            cfg = self._providers.get(ref.provider_id)
            if not cfg or not cfg.enabled:
                continue
            labels = [cfg.active_key] + [k for k in cfg.key_labels if k != cfg.active_key] if cfg.key_labels else [None]
            for label in labels:
                started = False
                try:
                    adapter = self.adapter(ref.provider_id, label)

                    def _retry(attempt, err, wait, _c=cfg):
                        if on_notice:
                            on_notice(f"{_c.name}: {err[:200]} — retry {attempt} in {wait:.0f}s")

                    async for ev in stream_with_retries(adapter, messages, tools, ref.model, temperature,
                                                        max_tokens, on_retry=_retry):
                        started = True
                        if isinstance(ev, UsageEvent):
                            if ev.cost is None:
                                ev.cost = estimate_cost(ref.model, ev.input_tokens, ev.output_tokens)
                            if self.db:
                                self.db.add_usage(cfg.name, ref.model, ev.input_tokens, ev.output_tokens, ev.cost)
                        yield ref, ev
                    return
                except ProviderError as exc:
                    if started:
                        raise
                    errors.append(f"{cfg.name}/{ref.model}: {exc}")
                    if exc.status in (401, 403, 429) and len(labels) > 1:
                        if on_notice:
                            on_notice(f"{cfg.name}: key '{label}' failed ({exc.status}); trying next key")
                        continue
                    break
            if on_notice and ref is not chain[-1]:
                on_notice(f"Falling back from {cfg.name}/{ref.model}: {errors[-1] if errors else ''}")
        raise ProviderError("All providers failed:\n" + "\n".join(errors) if errors else
                            "No usable provider configured. Open Settings → Providers to add one.")
