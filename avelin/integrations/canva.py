"""Canva Connect Official OAuth 2.0 & REST API plugin."""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

from avelin.integrations.base import IntegrationAccount, IntegrationError, IntegrationPlugin
from avelin.integrations.oauth import refresh_oauth_token, run_oauth_pkce_flow

CANVA_AUTH_URL = "https://www.canva.com/api/oauth/authorize"
CANVA_TOKEN_URL = "https://api.canva.com/rest/v1/oauth/token"
CANVA_API_BASE = "https://api.canva.com/rest/v1"


class CanvaPlugin(IntegrationPlugin):
    id = "canva"
    name = "Canva"
    category = "Design"
    auth_type = "oauth2"
    description = "List, inspect, create, and export Canva designs via the official Canva Connect API."
    available_scopes = [
        ("design:meta:read", "Read design metadata"),
        ("design:content:read", "Read design contents"),
        ("design:content:write", "Create & update designs"),
        ("profile:read", "Read user profile"),
    ]
    limitations_note = (
        "Uses Canva Connect API (canva.dev). Design export & creation capabilities depend on scopes granted "
        "to your Canva Connect OAuth integration."
    )
    oauth_setup_hint = "Create a Canva Connect integration at canva.dev and add http://127.0.0.1/oauth/callback."

    async def connect_oauth(self, client_id: str, client_secret: str, scopes: list[str]) -> IntegrationAccount:
        tok = await run_oauth_pkce_flow(
            auth_url=CANVA_AUTH_URL,
            token_url=CANVA_TOKEN_URL,
            client_id=client_id,
            client_secret=client_secret,
            scopes=scopes or [s for s, _ in self.available_scopes],
        )
        access = tok.get("access_token")
        if not access:
            raise IntegrationError("Canva OAuth did not return an access_token.")

        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(f"{CANVA_API_BASE}/users/me/profile", headers={"Authorization": f"Bearer {access}"})
            if r.status_code >= 400:
                raise IntegrationError(f"Canva profile verification failed (HTTP {r.status_code}).")
            prof = r.json().get("profile", {})

        name = prof.get("display_name") or "Canva User"
        acc_id = name.lower().replace(" ", "-")
        acc = IntegrationAccount(id=acc_id, label=name, email=name, scopes=scopes, meta={"client_id": client_id.strip()})
        self.secrets.set(self.token_key(acc_id), json.dumps(tok))
        if client_secret.strip():
            self.secrets.set(self.client_secret_key(), client_secret.strip())
        return acc

    async def _access_token(self, account: IntegrationAccount) -> str:
        raw = self.secrets.get(self.token_key(account.id))
        if not raw:
            raise IntegrationError("Canva token missing. Please reconnect.")
        tok = json.loads(raw)
        if time.time() > float(tok.get("obtained_at", 0)) + float(tok.get("expires_in", 3600)) - 90:
            rt = tok.get("refresh_token")
            cid = (account.meta or {}).get("client_id", "")
            csec = self.secrets.get(self.client_secret_key()) or ""
            if not rt or not cid:
                raise IntegrationError("Canva token expired. Please reconnect.")
            new_tok = await refresh_oauth_token(CANVA_TOKEN_URL, cid, csec, rt)
            tok.update(new_tok)
            self.secrets.set(self.token_key(account.id), json.dumps(tok))
        return tok["access_token"]

    async def _api(self, method: str, path: str, account: IntegrationAccount, **kw) -> Any:
        token = await self._access_token(account)
        async with httpx.AsyncClient(timeout=35.0) as client:
            r = await client.request(method, f"{CANVA_API_BASE}{path}",
                                     headers={"Authorization": f"Bearer {token}"}, **kw)
            if r.status_code >= 400:
                raise IntegrationError(f"Canva API HTTP {r.status_code}: {r.text[:500]}")
            return r.json() if r.content else {}

    async def test_connection(self, account: IntegrationAccount) -> str:
        prof = await self._api("GET", "/users/me/profile", account)
        name = prof.get("profile", {}).get("display_name", account.label)
        return f"Connected to Canva as {name}"

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        if action == "list_designs":
            q = {"query": params["query"]} if params.get("query") else {}
            return await self._api("GET", "/designs", account, params=q)
        if action == "get_design":
            return await self._api("GET", f"/designs/{params['design_id']}", account)
        if action == "create_design":
            return await self._api("POST", "/designs", account, json={
                "design_type": {"type": "preset", "name": params.get("preset", "presentation")},
                "title": params.get("title", "New Design"),
            })
        if action == "export_design":
            return await self._api("POST", "/exports", account, json={
                "design_id": params["design_id"],
                "format": {"type": params.get("format", "png")},
            })
        if action == "get_export_job":
            return await self._api("GET", f"/exports/{params['export_id']}", account)
        raise IntegrationError(f"Unknown Canva action: {action}")
