"""Hostinger Official REST API plugin (domains, hosting/subscriptions, VPS, DNS, status)."""
from __future__ import annotations

import json
from typing import Any

import httpx

from avelin.integrations.base import IntegrationAccount, IntegrationError, IntegrationPlugin

HOSTINGER_API_BASE = "https://developers.hostinger.com/api"


class HostingerPlugin(IntegrationPlugin):
    id = "hostinger"
    name = "Hostinger"
    category = "Hosting & Deploy"
    auth_type = "api_key"
    description = "Manage Hostinger domains, DNS records, VPS, and hosting subscriptions via the official Hostinger API."
    available_scopes = [
        ("domains:read", "List & inspect domains"),
        ("dns:manage", "Read & manage DNS records"),
        ("vps:read", "Inspect VPS instances & status"),
        ("billing:read", "List active hosting subscriptions"),
    ]
    limitations_note = (
        "Uses the official Hostinger API (developers.hostinger.com). Direct shared-hosting file upload "
        "requires FTP/SFTP or Git deployment configured in hPanel if not exposed by your Hostinger API plan."
    )
    oauth_setup_hint = "Generate an API Token in Hostinger hPanel → Profile → API."

    async def connect_api_key(self, api_token: str, label: str = "Hostinger Account",
                              scopes: list[str] | None = None) -> IntegrationAccount:
        token = api_token.strip()
        if not token:
            raise IntegrationError("Hostinger API token is required.")
        # Verify token against official Hostinger API before marking Connected
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.get(
                f"{HOSTINGER_API_BASE}/billing/v1/subscriptions",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if resp.status_code in (401, 403):
                raise IntegrationError(f"Invalid Hostinger API token (HTTP {resp.status_code}).")
            if resp.status_code >= 400:
                raise IntegrationError(f"Hostinger API verification failed (HTTP {resp.status_code}): {resp.text[:400]}")

        acc_id = label.lower().replace(" ", "-") or "default"
        acc = IntegrationAccount(
            id=acc_id,
            label=label.strip() or "Hostinger",
            email=label.strip(),
            scopes=scopes or [s for s, _ in self.available_scopes],
        )
        self.secrets.set(self.token_key(acc_id), json.dumps({"api_token": token}))
        return acc

    def _get_token(self, account: IntegrationAccount) -> str:
        raw = self.secrets.get(self.token_key(account.id))
        if not raw:
            raise IntegrationError("Hostinger API token missing. Please reconnect.")
        return json.loads(raw)["api_token"]

    async def _api(self, method: str, path: str, account: IntegrationAccount, **kw) -> Any:
        token = self._get_token(account)
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.request(method, f"{HOSTINGER_API_BASE}{path}", headers=headers, **kw)
            if r.status_code >= 400:
                raise IntegrationError(f"Hostinger API HTTP {r.status_code}: {r.text[:500]}")
            return r.json() if r.content else {}

    async def test_connection(self, account: IntegrationAccount) -> str:
        subs = await self._api("GET", "/billing/v1/subscriptions", account)
        count = len(subs) if isinstance(subs, list) else len(subs.get("data", [])) if isinstance(subs, dict) else 0
        return f"Connected to Hostinger API ({count} subscription(s) found)"

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        if action == "list_subscriptions":
            return await self._api("GET", "/billing/v1/subscriptions", account)
        if action == "list_domains":
            return await self._api("GET", "/domains/v1/portfolio", account)
        if action == "list_vps":
            return await self._api("GET", "/vps/v1/virtual-machines", account)
        if action == "list_dns_records":
            domain = params["domain"]
            return await self._api("GET", f"/dns/v1/zones/{domain}", account)
        raise IntegrationError(f"Unsupported Hostinger action: {action}")
