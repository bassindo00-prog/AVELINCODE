"""Persistent user settings stored as JSON in %APPDATA%\\AvelinCode."""
from __future__ import annotations

import copy
import json
import logging
import threading
from typing import Any, Callable

from avelin.app.config import SETTINGS_PATH

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "theme": "dark",
    "accent_color": "#3b82f6",
    "ui_density": "comfortable",  # compact | comfortable
    "language": "en",             # en | id
    "startup_behavior": "last_project",  # last_project | empty
    "auto_save": False,
    "debug_mode": False,
    "font_size": 13,
    "editor_font": "Cascadia Code, Consolas, 'Courier New', monospace",
    "editor": {
        "minimap": True,
        "word_wrap": "off",
        "tab_size": 4,
    },
    "default_shell": "powershell",
    "terminal_font_size": 13,
    "terminal_cwd": "",
    "git_bash_path": "",
    "last_project": "",
    "recent_projects": [],
    "permissions": {
        "read": "allow",      # allow | ask | deny
        "write": "allow",
        "execute": "allow",
        "auto_approve_low_risk": True,
        "allowed_roots": [],  # empty = all drives
        "always_confirm_delete": True,
        "always_confirm_protected": True,
        "always_confirm_dangerous": True,
    },
    "agent": {
        "max_steps": 40,
        "command_timeout": 300,
        "temperature": 0.2,
        "max_output_tokens": 8192,
        "context_char_budget": 400_000,
        "max_attachment_kb": 256,
        "auto_verify": True,
        "multi_agent": False,
        "parallel_tasks": False,
        "active_provider": "",
        "active_model": "",
        "fallback_providers": [],  # list of {"provider": id, "model": str}
        "roles": {
            "manager": {"provider": "", "model": ""},
            "coder": {"provider": "", "model": ""},
            "debugger": {"provider": "", "model": ""},
            "reviewer": {"provider": "", "model": ""},
        },
        "custom_instructions": "",
    },
    "window": {},
    "updates": {
        "auto_check": True,
        "auto_download": False,
        "notify_before_install": True,
        "install_on_restart": True,
        "channel": "stable",          # stable | beta
        "last_checked": "",
        "skipped_version": "",
        "pending_installer": "",
        "pending_version": "",
        "pending_sha256": "",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    """Thread-safe settings store with dotted-key access and change listeners."""

    def __init__(self, path=SETTINGS_PATH):
        self._path = path
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str], None]] = []
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._data = _deep_merge(DEFAULTS, data)
        except Exception as exc:  # corrupt settings should not crash the app
            log.error("Failed to load settings: %s", exc)

    def save(self) -> None:
        with self._lock:
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self._path)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            node: Any = self._data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            parts = key.split(".")
            node = self._data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
            if save:
                self.save()
        for cb in list(self._listeners):
            try:
                cb(key)
            except Exception:
                log.exception("settings listener failed")

    def on_change(self, cb: Callable[[str], None]) -> None:
        self._listeners.append(cb)

    def add_recent_project(self, path: str) -> None:
        recents = [p for p in self.get("recent_projects", []) if p.lower() != path.lower()]
        recents.insert(0, path)
        self.set("recent_projects", recents[:20], save=False)
        self.set("last_project", path)
