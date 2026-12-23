"""Permission system: READ / WRITE / EXECUTE levels, protected paths, risky commands."""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from avelin.app.config import PROTECTED_PATHS

# (regex, human readable reason)
DANGEROUS_COMMAND_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)\b", "Recursive forced delete (rm -rf)"),
    (r"\bremove-item\b.*-recurse", "Recursive delete (Remove-Item -Recurse)"),
    (r"\b(rmdir|rd)\b\s+.*?/s", "Recursive directory delete (rmdir /s)"),
    (r"\bdel\b\s+.*?/[sq]", "Bulk file delete (del /s /q)"),
    (r"\b(remove-item|ri|del|erase|rm|rmdir|rd)\b", "Deletes files or directories"),
    (r"\bformat(\.com)?\s+[a-z]:", "Formats a drive"),
    (r"\bdiskpart\b", "Disk partitioning tool"),
    (r"\bbcdedit\b", "Modifies boot configuration"),
    (r"\breg(\.exe)?\s+(add|delete|import|load|unload|restore)\b", "Modifies the Windows registry"),
    (r"\b(set|new|remove)-item(property)?\b.*\b(hklm|hkcu|hkcr|hku|registry::)", "Modifies the Windows registry"),
    (r"\bregedit\b", "Registry editor"),
    (r"-verb\s+runas\b", "Requests administrator elevation"),
    (r"\brunas\b", "Runs as another user / administrator"),
    (r"\bsudo\b", "Requests elevation"),
    (r"\b(shutdown|restart-computer|stop-computer)\b", "Shuts down or restarts the computer"),
    (r"\bset-executionpolicy\b", "Changes PowerShell execution policy"),
    (r"\b(takeown|icacls|cacls)\b", "Changes file ownership / ACLs"),
    (r"\bnetsh\b", "Changes network configuration"),
    (r"\bsc(\.exe)?\s+(delete|config|create|stop)\b", "Modifies Windows services"),
    (r"\b(stop|remove|set)-service\b", "Modifies Windows services"),
    (r"\bvssadmin\b", "Shadow copy administration"),
    (r"\bwmic\b", "WMI command line"),
    (r"\b(invoke-expression|iex)\b", "Executes dynamically downloaded/constructed code"),
    (r"(curl|wget|invoke-webrequest|iwr|irm|invoke-restmethod).*\|\s*(iex|sh|bash|powershell|pwsh|cmd)", "Pipes remote content into a shell"),
    (r"\bgit\s+(push\s+.*--force|push\s+-f|reset\s+--hard|clean\s+-[a-z]*f)", "Destructive git operation"),
    (r"\bschtasks\b", "Modifies scheduled tasks"),
    (r"\bcipher\s+/w", "Wipes free disk space"),
    (r"\bmkfs|dd\s+if=", "Low level disk write"),
    (r"\bclear-recyclebin\b", "Empties the recycle bin"),
    (r"\bsetx\b.*\s/m\b", "Changes system-wide environment variables"),
    (r"\b(npm|pnpm|yarn)\s+.*\s-g\b|\bnpm\s+(i|install)\s+-g\b", "Installs packages globally"),
    (r"\bwinget\s+(install|uninstall|upgrade)\b", "Installs/uninstalls system software"),
    (r"\bchoco\s+(install|uninstall)\b", "Installs/uninstalls system software"),
]

_COMPILED = [(re.compile(p, re.IGNORECASE), r) for p, r in DANGEROUS_COMMAND_PATTERNS]


@dataclass
class PermissionRequest:
    kind: str                     # read | write | delete | execute
    title: str
    detail: str
    target: str = ""
    risk: str = "low"             # low | medium | high
    reasons: list[str] = field(default_factory=list)
    old_text: Optional[str] = None
    new_text: Optional[str] = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


# returns "allow", "allow_session" or "deny"
ConfirmCallback = Callable[[PermissionRequest], Awaitable[str]]


class PermissionDenied(Exception):
    pass


def norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.expandvars(os.path.expanduser(path))))


class PermissionManager:
    def __init__(self, settings, db=None):
        self.settings = settings
        self.db = db
        self.confirm_callback: Optional[ConfirmCallback] = None
        self._session_allow: set[str] = set()   # kinds allowed for the session

    # ------------------------------------------------------------------ config
    def mode(self, level: str) -> str:
        return self.settings.get(f"permissions.{level}", "ask")

    def reset_session(self) -> None:
        self._session_allow.clear()

    @staticmethod
    def is_protected(path: str) -> bool:
        p = norm(path)
        for prot in PROTECTED_PATHS:
            if not prot:
                continue
            q = norm(prot)
            if p == q or p.startswith(q.rstrip("\\") + "\\"):
                return True
        return False

    def in_allowed_roots(self, path: str) -> bool:
        roots = self.settings.get("permissions.allowed_roots", []) or []
        if not roots:
            return True
        p = norm(path)
        for r in roots:
            q = norm(r)
            if p == q or p.startswith(q.rstrip("\\") + "\\"):
                return True
        return False

    @staticmethod
    def assess_command(command: str) -> list[str]:
        reasons: list[str] = []
        for rx, reason in _COMPILED:
            if rx.search(command) and reason not in reasons:
                reasons.append(reason)
        for prot in PROTECTED_PATHS:
            if prot and prot.lower() in command.lower():
                reasons.append(f"References protected system path: {prot}")
                break
        return reasons

    # ----------------------------------------------------------------- checks
    async def _ask(self, req: PermissionRequest, session_key: Optional[str]) -> None:
        if session_key and session_key in self._session_allow:
            return
        if self.confirm_callback is None:
            raise PermissionDenied(f"{req.title}: confirmation required but no UI is attached")
        answer = await self.confirm_callback(req)
        if self.db:
            self.db.log_action(f"permission:{req.kind}", f"{req.title}\n{req.target}", answer)
        if answer == "allow_session" and session_key:
            self._session_allow.add(session_key)
        elif answer not in ("allow", "allow_session"):
            raise PermissionDenied(f"User denied: {req.title}")

    def _check_mode(self, level: str, what: str) -> str:
        mode = self.mode(level)
        if mode == "deny":
            raise PermissionDenied(f"{level.upper()} permission is disabled in settings ({what})")
        return mode

    async def check_read(self, path: str) -> None:
        mode = self._check_mode("read", path)
        if not self.in_allowed_roots(path):
            await self._ask(PermissionRequest("read", "Read outside allowed folders", path, path, "medium",
                                              ["Path is outside configured allowed roots"]), None)
            return
        if mode == "ask":
            await self._ask(PermissionRequest("read", "Read file/directory", path, path), "read")

    async def check_write(self, path: str, old_text: Optional[str], new_text: Optional[str],
                          action: str = "write") -> None:
        mode = self._check_mode("write", path)
        reasons: list[str] = []
        risk = "low"
        forced = False
        if self.is_protected(path) and self.settings.get("permissions.always_confirm_protected", True):
            reasons.append("Target is a protected system location")
            risk, forced = "high", True
        if not self.in_allowed_roots(path):
            reasons.append("Path is outside configured allowed roots")
            risk, forced = ("high" if risk == "high" else "medium"), True
        auto_low = bool(self.settings.get("permissions.auto_approve_low_risk", True))
        if forced or (mode == "ask" and not auto_low):
            title = {"write": "Write file", "create": "Create file", "edit": "Edit file",
                     "move": "Move / rename", "mkdir": "Create directory"}.get(action, action)
            await self._ask(PermissionRequest("write", title, path, path, risk, reasons, old_text, new_text),
                            None if forced else "write")

    async def check_delete(self, path: str, is_dir: bool) -> None:
        self._check_mode("write", path)
        reasons = ["Deleting a directory and all its contents" if is_dir else "Deleting a file"]
        risk = "high" if is_dir else "medium"
        if self.is_protected(path):
            reasons.append("Target is a protected system location")
            risk = "high"
        force = self.settings.get("permissions.always_confirm_delete", True)
        if force or self.mode("write") == "ask":
            await self._ask(PermissionRequest("delete", "Delete " + ("directory" if is_dir else "file"),
                                              path, path, risk, reasons), None if force else "write")

    async def check_execute(self, command: str, shell: str, cwd: str) -> None:
        mode = self._check_mode("execute", command)
        reasons = self.assess_command(command)
        dangerous = bool(reasons) and self.settings.get("permissions.always_confirm_dangerous", True)
        auto_low = bool(self.settings.get("permissions.auto_approve_low_risk", True))
        if dangerous or (mode == "ask" and not auto_low):
            await self._ask(
                PermissionRequest("execute", f"Run command ({shell})", f"cwd: {cwd}", command,
                                  "high" if reasons else "low", reasons),
                None if dangerous else "execute",
            )
