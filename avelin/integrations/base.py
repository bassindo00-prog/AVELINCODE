"""Base classes for modular integration plugins."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional


class IntegrationError(Exception):
    pass


@dataclass
class IntegrationAccount:
    id: str
    label: str
    email: str = ""
    scopes: list[str] = field(default_factory=list)
    connected_at: float = field(default_factory=time.time)
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @staticmethod
    def from_dict(d: dict) -> "IntegrationAccount":
        known = {k: v for k, v in d.items() if k in IntegrationAccount.__dataclass_fields__}
        return IntegrationAccount(**known)


class IntegrationPlugin:
    """Base interface implemented by every online service plugin."""

    id: str = ""
    name: str = ""
    category: str = "General"
    auth_type: str = "oauth2"  # oauth2 | api_key
    description: str = ""
    available_scopes: list[tuple[str, str]] = []  # (scope_id, human_label)
    limitations_note: str = ""
    oauth_setup_hint: str = ""

    def __init__(self, manager: Any):
        self.manager = manager

    @property
    def secrets(self):
        return self.manager.secrets

    def token_key(self, account_id: str) -> str:
        return f"integration:{self.id}:{account_id}"

    def client_secret_key(self) -> str:
        return f"integration:{self.id}:oauth_client_secret"

    async def test_connection(self, account: IntegrationAccount) -> str:
        raise NotImplementedError

    async def revoke(self, account: IntegrationAccount) -> None:
        pass

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        raise IntegrationError(f"Unsupported action '{action}' for {self.name}")
