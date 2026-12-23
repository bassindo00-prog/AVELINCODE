"""Central service container and background asyncio loop."""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from typing import Any, Coroutine

from avelin.app.settings import Settings
from avelin.core.database import Database
from avelin.core.permissions import PermissionManager
from avelin.core.secrets import SecretStore
from avelin.git.git_manager import GitManager
from avelin.integrations.manager import IntegrationManager
from avelin.providers.manager import ModelRef, ProviderManager
from avelin.terminal.pty_session import TerminalManager
from avelin.updater.manager import UpdateManager


class AsyncLoopThread:
    """Dedicated background thread running an asyncio event loop for network & agent tasks."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="avelin-asyncio")
        self._thread.start()
        self._ready.wait()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def submit(self, coro: Coroutine[Any, Any, Any]) -> concurrent.futures.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self) -> None:
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(timeout=2.0)


class Services:
    def __init__(self):
        self.settings = Settings()
        self.db = Database()
        self.secrets = SecretStore()
        self.permissions = PermissionManager(self.settings, self.db)
        self.providers = ProviderManager(self.secrets, self.db)
        cur_p = self.settings.get("agent.active_provider")
        if (not cur_p or cur_p == "vps-hermes") and self.providers.get("vps-llm"):
            self.settings.set("agent.active_provider", "vps-llm", save=False)
            self.settings.set("agent.active_model", "auto", save=True)
        self.terminals = TerminalManager(self.settings)
        self.git = GitManager()
        self.integrations = IntegrationManager(self.secrets, self.db)
        self.updater = UpdateManager(self.settings)
        self.async_loop = AsyncLoopThread()

    def model_chain(self, role: str | None = None) -> list[ModelRef]:
        """Build ordered ModelRef chain (role override -> active -> fallbacks)."""
        chain: list[ModelRef] = []
        seen: set[tuple[str, str]] = set()

        def add(pid: str, model: str) -> None:
            if not pid:
                return
            cfg = self.providers.get(pid)
            if not cfg or not cfg.enabled:
                return
            m = (model or cfg.default_model or (cfg.models[0] if cfg.models else "")).strip()
            if not m:
                return
            key = (pid, m)
            if key not in seen:
                seen.add(key)
                chain.append(ModelRef(pid, m))

        if role:
            r = self.settings.get(f"agent.roles.{role}", {}) or {}
            add(r.get("provider", ""), r.get("model", ""))

        add(self.settings.get("agent.active_provider", ""), self.settings.get("agent.active_model", ""))

        for fb in self.settings.get("agent.fallback_providers", []) or []:
            if isinstance(fb, dict):
                add(fb.get("provider", ""), fb.get("model", ""))

        if not chain:
            for cfg in self.providers.list():
                if cfg.enabled and (not cfg.requires_key or self.providers.get_key(cfg.id)):
                    add(cfg.id, cfg.default_model)
                    break
        return chain

    def shutdown(self) -> None:
        self.terminals.close_all()
        self.async_loop.stop()
