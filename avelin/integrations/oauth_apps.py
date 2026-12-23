"""App-level OAuth 2.0 Client configuration for 1-click user login.

HOW TO ENABLE 1-CLICK LOGIN FOR ALL END-USERS BEFORE DISTRIBUTING AVELIN CODE:
1. Google (Gmail, Drive, Docs/Sheets/Slides, YouTube Music):
   - Open https://console.cloud.google.com/apis/credentials
   - Create an OAuth 2.0 Client ID -> Application type: "Desktop app"
   - Enable APIs: Gmail API, Google Drive API, Google Docs API, Google Sheets API,
     Google Slides API, YouTube Data API v3.
   - Paste your Client ID (and optional Client Secret) below OR set environment variables
     AVELIN_GOOGLE_CLIENT_ID / AVELIN_GOOGLE_CLIENT_SECRET before building AvelinCode_Setup.exe.
2. Canva:
   - Open https://www.canva.com/developers/ -> Create Canva Connect Integration
   - Add redirect URI: http://127.0.0.1/oauth/callback
   - Paste your Client ID / Client Secret below OR set AVELIN_CANVA_CLIENT_ID / AVELIN_CANVA_CLIENT_SECRET.

Once configured here and rebuilt, end-users simply click "Connect" -> browser opens -> pick account -> done!
"""
from __future__ import annotations

import os

# Publisher-configured OAuth Desktop App credentials (leave blank until registered by app owner)
GOOGLE_CLIENT_ID = os.environ.get("AVELIN_GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("AVELIN_GOOGLE_CLIENT_SECRET", "").strip()

CANVA_CLIENT_ID = os.environ.get("AVELIN_CANVA_CLIENT_ID", "").strip()
CANVA_CLIENT_SECRET = os.environ.get("AVELIN_CANVA_CLIENT_SECRET", "").strip()

GOOGLE_PLUGIN_IDS = {"gmail", "gdrive", "gworkspace", "youtube_music"}


def get_builtin_oauth(plugin_id: str) -> tuple[str, str]:
    """Returns (client_id, client_secret) bundled by the app publisher, if configured."""
    if plugin_id in GOOGLE_PLUGIN_IDS:
        return GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET
    if plugin_id == "canva":
        return CANVA_CLIENT_ID, CANVA_CLIENT_SECRET
    return "", ""
