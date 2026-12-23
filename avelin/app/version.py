"""Centralized application version & embedded public GitHub Release update endpoints.

End users NEVER need to log in to GitHub or configure any repository URL or token.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from avelin.app.config import PACKAGE_DIR

# Embedded public GitHub repository (update infrastructure only — zero user login or tokens)
GITHUB_OWNER = "bassindo00-prog"
GITHUB_REPO = "AVELINCODE"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"

# Public HTTPS endpoints for update discovery (no authentication required for public releases)
STABLE_MANIFEST_URL = (
    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest/download/update-manifest.json"
)
GITHUB_RELEASES_API_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
)

# Fallback defaults if version.json is not found alongside package
DEFAULT_VERSION = "1.0.0"
DEFAULT_ANDROID_VERSION_CODE = 10000


def _load_version_file() -> dict:
    candidates = [
        PACKAGE_DIR / "version.json",
        PACKAGE_DIR.parent / "version.json",
        Path(__file__).resolve().parent.parent.parent / "version.json",
    ]
    for p in candidates:
        try:
            if p.exists():
                return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


_META = _load_version_file()
APP_VERSION: str = str(_META.get("version") or DEFAULT_VERSION).strip()
ANDROID_VERSION_CODE: int = int(_META.get("android_version_code") or DEFAULT_ANDROID_VERSION_CODE)
DEFAULT_CHANNEL: str = str(_META.get("channel") or "stable").strip().lower()


_SEMVER_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<pre>[0-9A-Za-z.-]+))?$"
)


def parse_semver(version: str) -> tuple[int, int, int, int, str]:
    """Parse Semantic Version into a sortable tuple.

    Stable releases (no prerelease tag) sort higher than prereleases of the same X.Y.Z:
    (1, 1, 0, 1, '') > (1, 1, 0, 0, 'beta.1')
    """
    m = _SEMVER_RE.match((version or "").strip())
    if not m:
        return (0, 0, 0, 0, "")
    major = int(m.group("major"))
    minor = int(m.group("minor"))
    patch = int(m.group("patch"))
    pre = m.group("pre") or ""
    is_stable = 1 if not pre else 0
    return (major, minor, patch, is_stable, pre)


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True if candidate version is strictly newer than current."""
    return parse_semver(candidate) > parse_semver(current)


def is_prerelease(version: str) -> bool:
    return parse_semver(version)[3] == 0
