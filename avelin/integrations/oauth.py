"""Real OAuth 2.0 Authorization Code + PKCE loopback flow for desktop apps."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from typing import Optional

import httpx

from avelin.integrations.base import IntegrationError


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    return verifier, challenge


async def run_oauth_pkce_flow(
    *,
    auth_url: str,
    token_url: str,
    client_id: str,
    client_secret: str = "",
    scopes: list[str],
    extra_auth_params: Optional[dict] = None,
    timeout_sec: int = 180,
) -> dict:
    """Opens system browser for real OAuth 2.0 login, captures loopback callback, exchanges token."""
    if not client_id.strip():
        raise IntegrationError("OAuth Client ID is required before connecting.")

    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(20)
    result: dict = {}
    done_ev = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path != "/oauth/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("state", [""])[0] != state:
                result["error"] = "OAuth state mismatch."
            elif "error" in qs:
                result["error"] = qs["error"][0]
            elif "code" in qs:
                result["code"] = qs["code"][0]
            else:
                result["error"] = "Missing authorization code."
            html = (
                "<html><body style='font-family:Segoe UI,sans-serif;background:#141414;color:#e4e4e7;padding:40px;text-align:center;'>"
                "<h2>AVELIN CODE</h2>"
                + ("<p style='color:#22c55e;'>Authorization received. You may close this tab and return to AVELIN CODE.</p>"
                   if "code" in result else f"<p style='color:#ef4444;'>Authorization failed: {result.get('error')}</p>")
                + "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            done_ev.set()

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth/callback"

    def serve():
        server.timeout = 1.0
        deadline = time.time() + timeout_sec
        while not done_ev.is_set() and time.time() < deadline:
            server.handle_request()
        server.server_close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()

    params = {
        "client_id": client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if extra_auth_params:
        params.update(extra_auth_params)

    url = auth_url + "?" + urllib.parse.urlencode(params)
    webbrowser.open(url)

    await asyncio.to_thread(done_ev.wait, timeout_sec)
    if not done_ev.is_set():
        raise IntegrationError("OAuth login timed out waiting for browser authorization.")
    if "error" in result:
        raise IntegrationError(f"OAuth authorization failed: {result['error']}")

    form = {
        "grant_type": "authorization_code",
        "code": result["code"],
        "redirect_uri": redirect_uri,
        "client_id": client_id.strip(),
        "code_verifier": verifier,
    }
    if client_secret.strip():
        form["client_secret"] = client_secret.strip()

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(token_url, data=form)
        if resp.status_code >= 400:
            raise IntegrationError(f"Token exchange failed (HTTP {resp.status_code}): {resp.text[:500]}")
        tok = resp.json()
    tok["obtained_at"] = time.time()
    return tok


async def refresh_oauth_token(token_url: str, client_id: str, client_secret: str, refresh_token: str) -> dict:
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id.strip(),
    }
    if client_secret.strip():
        form["client_secret"] = client_secret.strip()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(token_url, data=form)
        if resp.status_code >= 400:
            raise IntegrationError(f"Token refresh failed (HTTP {resp.status_code}): {resp.text[:400]}")
        tok = resp.json()
    tok["obtained_at"] = time.time()
    return tok
