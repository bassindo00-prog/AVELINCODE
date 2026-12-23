"""IntegrationManager: plugin registry, multi-account persistence, secure credential storage."""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Optional

from avelin.app.config import DATA_DIR
from avelin.integrations.base import IntegrationAccount, IntegrationError, IntegrationPlugin
from avelin.integrations.canva import CanvaPlugin
from avelin.integrations.google_workspace import (
    GmailPlugin, GoogleDrivePlugin, GoogleWorkspacePlugin, YouTubeMusicPlugin,
)
from avelin.integrations.hostinger import HostingerPlugin
from avelin.integrations.oauth_apps import GOOGLE_PLUGIN_IDS, get_builtin_oauth

log = logging.getLogger(__name__)
INTEGRATIONS_PATH = DATA_DIR / "integrations.json"


class IntegrationManager:
    def __init__(self, secrets, db=None):
        self.secrets = secrets
        self.db = db
        self._lock = threading.RLock()
        self._plugins: dict[str, IntegrationPlugin] = {}
        self._state: dict[str, dict] = {}  # plugin_id -> {"active_account": str, "accounts": [...], "client_id": str}

        for cls in (
            GmailPlugin,
            GoogleDrivePlugin,
            GoogleWorkspacePlugin,
            HostingerPlugin,
            CanvaPlugin,
            YouTubeMusicPlugin,
        ):
            self.register(cls(self))
        self.load()

    def register(self, plugin: IntegrationPlugin) -> None:
        self._plugins[plugin.id] = plugin

    def list_plugins(self) -> list[IntegrationPlugin]:
        return list(self._plugins.values())

    def get_plugin(self, pid: str) -> Optional[IntegrationPlugin]:
        return self._plugins.get(pid)

    def load(self) -> None:
        if INTEGRATIONS_PATH.exists():
            try:
                self._state = json.loads(INTEGRATIONS_PATH.read_text(encoding="utf-8"))
            except Exception as exc:
                log.error("Failed to load integrations state: %s", exc)
                self._state = {}

    def save(self) -> None:
        with self._lock:
            INTEGRATIONS_PATH.write_text(json.dumps(self._state, indent=2), encoding="utf-8")

    # Account helpers -------------------------------------------------------
    def accounts(self, pid: str) -> list[IntegrationAccount]:
        raw = (self._state.get(pid) or {}).get("accounts") or []
        return [IntegrationAccount.from_dict(a) for a in raw]

    def active_account(self, pid: str) -> Optional[IntegrationAccount]:
        st = self._state.get(pid) or {}
        aid = st.get("active_account", "")
        accs = self.accounts(pid)
        for a in accs:
            if a.id == aid:
                return a
        return accs[0] if accs else None

    def is_connected(self, pid: str) -> bool:
        acc = self.active_account(pid)
        plugin = self.get_plugin(pid)
        if not acc or not plugin:
            return False
        # Only truly connected if a real credential/token exists in SecretStore
        return bool(self.secrets.get(plugin.token_key(acc.id)))

    def saved_client_id(self, pid: str) -> str:
        own = (self._state.get(pid) or {}).get("client_id", "")
        if own:
            return own
        # Share saved Google OAuth Client ID across all Google plugins so user/dev only sets it once
        if pid in GOOGLE_PLUGIN_IDS:
            for gpid in GOOGLE_PLUGIN_IDS:
                v = (self._state.get(gpid) or {}).get("client_id", "")
                if v:
                    return v
        builtin_id, _ = get_builtin_oauth(pid)
        return builtin_id

    def resolved_oauth_app(self, pid: str) -> tuple[str, str]:
        """Returns (client_id, client_secret) from built-in app config or saved developer config."""
        builtin_id, builtin_sec = get_builtin_oauth(pid)
        if builtin_id:
            return builtin_id, builtin_sec
        cid = self.saved_client_id(pid)
        plugin = self.get_plugin(pid)
        csec = ""
        if plugin:
            csec = self.secrets.get(plugin.client_secret_key()) or ""
            if not csec and pid in GOOGLE_PLUGIN_IDS:
                for gpid in GOOGLE_PLUGIN_IDS:
                    gp = self.get_plugin(gpid)
                    if gp:
                        csec = self.secrets.get(gp.client_secret_key()) or ""
                        if csec:
                            break
        return cid, csec

    def set_saved_client_id(self, pid: str, client_id: str) -> None:
        st = self._state.setdefault(pid, {"accounts": [], "active_account": ""})
        st["client_id"] = client_id.strip()
        self.save()

    def set_active_account(self, pid: str, account_id: str) -> None:
        st = self._state.setdefault(pid, {"accounts": [], "active_account": ""})
        st["active_account"] = account_id
        self.save()

    def _add_account(self, pid: str, acc: IntegrationAccount) -> None:
        st = self._state.setdefault(pid, {"accounts": [], "active_account": ""})
        accs = [a for a in st.get("accounts", []) if a.get("id") != acc.id]
        accs.append(acc.to_dict())
        st["accounts"] = accs
        st["active_account"] = acc.id
        self.save()

    # Connect / Disconnect / Test / Execute ---------------------------------
    async def connect_oauth(self, pid: str, client_id: str, client_secret: str, scopes: list[str]) -> IntegrationAccount:
        plugin = self.get_plugin(pid)
        if not plugin or not hasattr(plugin, "connect_oauth"):
            raise IntegrationError(f"Plugin '{pid}' does not support OAuth.")
        self.set_saved_client_id(pid, client_id)
        acc = await plugin.connect_oauth(client_id, client_secret, scopes)
        self._add_account(pid, acc)
        if self.db:
            self.db.log_action(f"integration:connect:{pid}", f"Connected {acc.email}", "ok")
        return acc

    async def connect_api_key(self, pid: str, api_key: str, label: str, scopes: list[str] | None = None) -> IntegrationAccount:
        plugin = self.get_plugin(pid)
        if not plugin or not hasattr(plugin, "connect_api_key"):
            raise IntegrationError(f"Plugin '{pid}' does not support API key auth.")
        acc = await plugin.connect_api_key(api_key, label, scopes)
        self._add_account(pid, acc)
        if self.db:
            self.db.log_action(f"integration:connect:{pid}", f"Connected {acc.label}", "ok")
        return acc

    async def disconnect(self, pid: str, account_id: str | None = None) -> None:
        plugin = self.get_plugin(pid)
        if not plugin:
            return
        acc = next((a for a in self.accounts(pid) if a.id == account_id), None) if account_id else self.active_account(pid)
        if not acc:
            return
        await plugin.revoke(acc)
        self.secrets.delete(plugin.token_key(acc.id))
        st = self._state.get(pid) or {}
        st["accounts"] = [a for a in st.get("accounts", []) if a.get("id") != acc.id]
        if st.get("active_account") == acc.id:
            st["active_account"] = st["accounts"][0]["id"] if st["accounts"] else ""
        self.save()
        if self.db:
            self.db.log_action(f"integration:disconnect:{pid}", f"Disconnected {acc.id}", "ok")

    async def test(self, pid: str, account_id: str | None = None) -> str:
        plugin = self.get_plugin(pid)
        if not plugin:
            raise IntegrationError(f"Unknown plugin: {pid}")
        acc = next((a for a in self.accounts(pid) if a.id == account_id), None) if account_id else self.active_account(pid)
        if not acc or not self.is_connected(pid):
            raise IntegrationError(f"{plugin.name} is not connected.")
        return await plugin.test_connection(acc)

    async def execute(self, pid: str, action: str, params: dict, account_id: str | None = None) -> Any:
        plugin = self.get_plugin(pid)
        if not plugin:
            raise IntegrationError(f"Unknown integration: {pid}")
        acc = next((a for a in self.accounts(pid) if a.id == account_id), None) if account_id else self.active_account(pid)
        if not acc or not self.is_connected(pid):
            raise IntegrationError(f"{plugin.name} is not connected. Open Integrations to authorize first.")
        return await plugin.execute(action, params, acc)

    def status_summary(self) -> list[dict]:
        out = []
        for p in self.list_plugins():
            acc = self.active_account(p.id)
            conn = self.is_connected(p.id)
            out.append({
                "id": p.id, "name": p.name, "category": p.category, "connected": conn,
                "account": acc.email if (acc and conn) else "",
                "scopes": acc.scopes if (acc and conn) else [],
            })
        return out
