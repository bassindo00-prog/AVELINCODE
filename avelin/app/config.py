"""Static application configuration and filesystem locations."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "AVELIN CODE"
APP_ID = "AvelinCode"
KEYRING_SERVICE = "AvelinCode"


def _base_dir() -> Path:
    """Directory that contains the `avelin` package resources (works frozen too)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "avelin"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


PACKAGE_DIR = _base_dir()
WEB_DIR = PACKAGE_DIR / "ui" / "web"
ASSETS_DIR = PACKAGE_DIR / "assets"


def data_dir() -> Path:
    root = os.environ.get("AVELIN_DATA_DIR") or os.path.join(
        os.environ.get("APPDATA", str(Path.home())), APP_ID
    )
    p = Path(root)
    p.mkdir(parents=True, exist_ok=True)
    return p


DATA_DIR = data_dir()
DB_PATH = DATA_DIR / "avelin.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
LOG_DIR = DATA_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
UPDATES_DIR = DATA_DIR / "updates"
UPDATES_DIR.mkdir(parents=True, exist_ok=True)
BACKUPS_DIR = DATA_DIR / "backups"
BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
SECRETS_FALLBACK_PATH = DATA_DIR / "secrets.bin"

# Paths that are considered "system" and always require confirmation to modify.
PROTECTED_PATHS = [
    os.environ.get("SystemRoot", r"C:\Windows"),
    os.environ.get("ProgramFiles", r"C:\Program Files"),
    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    os.environ.get("ProgramData", r"C:\ProgramData"),
    r"C:\$Recycle.Bin",
    r"C:\System Volume Information",
    r"C:\Recovery",
    r"C:\Boot",
    r"C:\bootmgr",
    r"C:\pagefile.sys",
    r"C:\hiberfile.sys",
]

# Directories skipped while indexing / searching projects.
IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache",
    ".pytest_cache", "dist", "build", ".next", ".nuxt", ".idea", ".vscode", "target",
    ".gradle", "bin", "obj", ".tox", ".cache", "coverage", ".turbo", ".parcel-cache",
}

BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".pdf", ".zip", ".7z", ".rar",
    ".gz", ".tar", ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyd", ".class", ".jar",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".mkv", ".ttf", ".otf", ".woff", ".woff2", ".db",
    ".sqlite", ".lib", ".obj", ".o", ".a", ".iso", ".msi", ".psd",
}
