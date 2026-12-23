"""Official Google OAuth 2.0 plugins: Gmail, Google Drive, Google Workspace (Docs/Sheets/Slides), YouTube Music."""
from __future__ import annotations

import base64
import email.mime.text
import json
import os
import time
from typing import Any

import httpx

from avelin.integrations.base import IntegrationAccount, IntegrationError, IntegrationPlugin
from avelin.integrations.oauth import refresh_oauth_token, run_oauth_pkce_flow

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


class _GoogleBasePlugin(IntegrationPlugin):
    auth_type = "oauth2"
    oauth_setup_hint = (
        "Create a Desktop App OAuth 2.0 Client ID in Google Cloud Console "
        "(APIs & Services → Credentials) and enable the corresponding Google API."
    )

    async def connect_oauth(self, client_id: str, client_secret: str, scopes: list[str]) -> IntegrationAccount:
        full_scopes = list(dict.fromkeys(["openid", "email", "profile"] + scopes))
        tok = await run_oauth_pkce_flow(
            auth_url=GOOGLE_AUTH_URL,
            token_url=GOOGLE_TOKEN_URL,
            client_id=client_id,
            client_secret=client_secret,
            scopes=full_scopes,
            extra_auth_params={"access_type": "offline", "prompt": "consent select_account"},
        )
        access = tok.get("access_token")
        if not access:
            raise IntegrationError("Google OAuth did not return an access_token.")

        # Verify identity via official Google UserInfo API
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access}"})
            if r.status_code >= 400:
                raise IntegrationError(f"Failed to verify Google account: HTTP {r.status_code}")
            info = r.json()

        email_addr = info.get("email") or info.get("id") or "google-user"
        acc_id = email_addr.lower()
        acc = IntegrationAccount(
            id=acc_id,
            label=info.get("name") or email_addr,
            email=email_addr,
            scopes=scopes,
            meta={"client_id": client_id.strip()},
        )
        self.secrets.set(self.token_key(acc_id), json.dumps(tok))
        if client_secret.strip():
            self.secrets.set(self.client_secret_key(), client_secret.strip())
        return acc

    async def _access_token(self, account: IntegrationAccount) -> str:
        raw = self.secrets.get(self.token_key(account.id))
        if not raw:
            raise IntegrationError(f"{self.name}: no stored token for {account.email}. Reconnect in Integrations.")
        tok = json.loads(raw)
        obtained = float(tok.get("obtained_at", 0))
        expires_in = float(tok.get("expires_in", 3600))
        if time.time() > obtained + expires_in - 90:
            rt = tok.get("refresh_token")
            cid = (account.meta or {}).get("client_id", "")
            csec = self.secrets.get(self.client_secret_key()) or ""
            if not rt or not cid:
                raise IntegrationError(f"{self.name}: access token expired. Please reconnect.")
            new_tok = await refresh_oauth_token(GOOGLE_TOKEN_URL, cid, csec, rt)
            tok.update(new_tok)
            if "refresh_token" not in new_tok:
                tok["refresh_token"] = rt
            self.secrets.set(self.token_key(account.id), json.dumps(tok))
        return tok["access_token"]

    async def _api(self, method: str, url: str, account: IntegrationAccount, **kw) -> dict:
        token = await self._access_token(account)
        headers = dict(kw.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.request(method, url, headers=headers, **kw)
            if resp.status_code >= 400:
                raise IntegrationError(f"{self.name} API error HTTP {resp.status_code}: {resp.text[:600]}")
            return resp.json() if resp.content else {}

    async def test_connection(self, account: IntegrationAccount) -> str:
        info = await self._api("GET", GOOGLE_USERINFO_URL, account)
        return f"Connected as {info.get('email', account.email)}"

    async def revoke(self, account: IntegrationAccount) -> None:
        raw = self.secrets.get(self.token_key(account.id))
        if raw:
            try:
                tok = json.loads(raw)
                t = tok.get("refresh_token") or tok.get("access_token")
                if t:
                    async with httpx.AsyncClient(timeout=15.0) as client:
                        await client.post(GOOGLE_REVOKE_URL, params={"token": t})
            except Exception:
                pass


class GmailPlugin(_GoogleBasePlugin):
    id = "gmail"
    name = "Gmail"
    category = "Google Workspace"
    description = "Read, search, draft, send, and reply to emails via official Gmail API."
    available_scopes = [
        ("https://www.googleapis.com/auth/gmail.readonly", "Read & search emails"),
        ("https://www.googleapis.com/auth/gmail.compose", "Create drafts & send emails"),
        ("https://www.googleapis.com/auth/gmail.modify", "Modify labels & reply"),
    ]

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        base = "https://gmail.googleapis.com/gmail/v1/users/me"
        if action == "list_messages":
            q = params.get("query", "")
            limit = int(params.get("limit", 10))
            data = await self._api("GET", f"{base}/messages", account, params={"q": q, "maxResults": limit})
            out = []
            for m in (data.get("messages") or [])[:limit]:
                detail = await self._api("GET", f"{base}/messages/{m['id']}", account,
                                         params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
                hdrs = {h["name"]: h["value"] for h in detail.get("payload", {}).get("headers", [])}
                out.append({"id": m["id"], "threadId": m.get("threadId"), "snippet": detail.get("snippet", ""), **hdrs})
            return out
        if action == "get_message":
            mid = params["message_id"]
            return await self._api("GET", f"{base}/messages/{mid}", account, params={"format": "full"})
        if action in ("create_draft", "send_email", "reply_email"):
            msg = email.mime.text.MIMEText(params.get("body", ""), "plain", "utf-8")
            msg["To"] = params["to"]
            msg["Subject"] = params.get("subject", "")
            if params.get("in_reply_to"):
                msg["In-Reply-To"] = params["in_reply_to"]
                msg["References"] = params["in_reply_to"]
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            payload: dict = {"raw": raw}
            if params.get("thread_id"):
                payload["threadId"] = params["thread_id"]
            if action == "create_draft":
                return await self._api("POST", f"{base}/drafts", account, json={"message": payload})
            return await self._api("POST", f"{base}/messages/send", account, json=payload)
        raise IntegrationError(f"Unknown Gmail action: {action}")


class GoogleDrivePlugin(_GoogleBasePlugin):
    id = "gdrive"
    name = "Google Drive"
    category = "Google Workspace"
    description = "Browse, search, create folders, upload, download, and move files via Drive API v3."
    available_scopes = [
        ("https://www.googleapis.com/auth/drive.readonly", "Read & download Drive files"),
        ("https://www.googleapis.com/auth/drive.file", "Create & manage app-created files"),
        ("https://www.googleapis.com/auth/drive", "Full Drive file management"),
    ]

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        base = "https://www.googleapis.com/drive/v3"
        if action == "list_files":
            q = params.get("query", "trashed = false")
            limit = int(params.get("limit", 25))
            return await self._api("GET", f"{base}/files", account, params={
                "q": q, "pageSize": limit, "fields": "files(id,name,mimeType,size,modifiedTime,parents)"
            })
        if action == "create_folder":
            meta: dict = {"name": params["name"], "mimeType": "application/vnd.google-apps.folder"}
            if params.get("parent_id"):
                meta["parents"] = [params["parent_id"]]
            return await self._api("POST", f"{base}/files", account, json=meta)
        if action == "upload_file":
            local_path = params["local_path"]
            if not os.path.isfile(local_path):
                raise IntegrationError(f"File not found: {local_path}")
            name = params.get("name") or os.path.basename(local_path)
            meta = {"name": name}
            if params.get("parent_id"):
                meta["parents"] = [params["parent_id"]]
            token = await self._access_token(account)
            boundary = "avelin_drive_boundary"
            body = (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + open(local_path, "rb").read() + f"\r\n--{boundary}--".encode("utf-8")
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.post(
                    "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                    headers={"Authorization": f"Bearer {token}", "Content-Type": f"multipart/related; boundary={boundary}"},
                    content=body,
                )
                if r.status_code >= 400:
                    raise IntegrationError(f"Drive upload failed HTTP {r.status_code}: {r.text[:500]}")
                return r.json()
        if action == "download_file":
            fid = params["file_id"]
            dest = params["destination"]
            token = await self._access_token(account)
            async with httpx.AsyncClient(timeout=120.0) as client:
                r = await client.get(f"{base}/files/{fid}?alt=media", headers={"Authorization": f"Bearer {token}"})
                if r.status_code >= 400:
                    raise IntegrationError(f"Drive download failed HTTP {r.status_code}: {r.text[:400]}")
                os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(r.content)
            return {"downloaded_to": dest, "bytes": len(r.content)}
        if action == "move_file":
            fid = params["file_id"]
            add_p = params["new_parent_id"]
            rem_p = params.get("old_parent_id", "")
            q = {"addParents": add_p}
            if rem_p:
                q["removeParents"] = rem_p
            return await self._api("PATCH", f"{base}/files/{fid}", account, params=q)
        raise IntegrationError(f"Unknown Google Drive action: {action}")


class GoogleWorkspacePlugin(_GoogleBasePlugin):
    id = "gworkspace"
    name = "Google Workspace (Docs / Sheets / Slides)"
    category = "Google Workspace"
    description = "Create & edit Google Docs, read/write Google Sheets, and manage Google Slides."
    available_scopes = [
        ("https://www.googleapis.com/auth/documents", "Create & edit Google Docs"),
        ("https://www.googleapis.com/auth/spreadsheets", "Read & edit Google Sheets"),
        ("https://www.googleapis.com/auth/presentations", "Create & edit Google Slides"),
    ]

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        if action == "create_doc":
            return await self._api("POST", "https://docs.googleapis.com/v1/documents", account,
                                   json={"title": params.get("title", "Untitled Document")})
        if action == "get_doc":
            return await self._api("GET", f"https://docs.googleapis.com/v1/documents/{params['document_id']}", account)
        if action == "append_doc":
            did = params["document_id"]
            text = params["text"]
            return await self._api("POST", f"https://docs.googleapis.com/v1/documents/{did}:batchUpdate", account,
                                   json={"requests": [{"insertText": {"endOfSegmentLocation": {}, "text": text}}]})
        if action == "get_sheet":
            sid = params["spreadsheet_id"]
            rng = params.get("range", "Sheet1!A1:Z50")
            return await self._api("GET", f"https://sheets.googleapis.com/v4/spreadsheets/{sid}/values/{rng}", account)
        if action == "update_sheet":
            sid = params["spreadsheet_id"]
            rng = params["range"]
            values = params["values"]
            return await self._api("PUT", f"https://sheets.googleapis.com/v4/spreadsheets/{sid}/values/{rng}", account,
                                   params={"valueInputOption": "USER_ENTERED"}, json={"values": values})
        if action == "create_presentation":
            return await self._api("POST", "https://slides.googleapis.com/v1/presentations", account,
                                   json={"title": params.get("title", "Untitled Presentation")})
        if action == "get_presentation":
            return await self._api("GET", f"https://slides.googleapis.com/v1/presentations/{params['presentation_id']}", account)
        raise IntegrationError(f"Unknown Google Workspace action: {action}")


class YouTubeMusicPlugin(_GoogleBasePlugin):
    id = "youtube_music"
    name = "YouTube Music (Official API)"
    category = "Media"
    description = "Access playlists, liked music, and catalog search via the official YouTube Data API v3."
    available_scopes = [
        ("https://www.googleapis.com/auth/youtube.readonly", "Read playlists & liked music"),
        ("https://www.googleapis.com/auth/youtube", "Manage playlists"),
    ]
    limitations_note = (
        "Official Google API limitation: YouTube Data API v3 supports playlists, liked items, and search. "
        "Direct audio streaming playback and private YouTube Music library actions are not exposed by Google's official API."
    )

    async def execute(self, action: str, params: dict, account: IntegrationAccount) -> Any:
        base = "https://www.googleapis.com/youtube/v3"
        if action == "list_playlists":
            return await self._api("GET", f"{base}/playlists", account,
                                   params={"part": "snippet,contentDetails", "mine": "true", "maxResults": int(params.get("limit", 25))})
        if action == "list_playlist_items":
            return await self._api("GET", f"{base}/playlistItems", account,
                                   params={"part": "snippet", "playlistId": params["playlist_id"], "maxResults": int(params.get("limit", 25))})
        if action == "search_music":
            return await self._api("GET", f"{base}/search", account,
                                   params={"part": "snippet", "q": params["query"], "type": "video",
                                           "videoCategoryId": "10", "maxResults": int(params.get("limit", 15))})
        if action == "list_liked":
            return await self._api("GET", f"{base}/videos", account,
                                   params={"part": "snippet", "myRating": "like", "maxResults": int(params.get("limit", 20))})
        raise IntegrationError(f"Unknown YouTube Music action: {action}")
