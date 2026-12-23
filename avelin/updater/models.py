"""Data models and strict validation for update manifests and download state."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class UpdateVerificationError(RuntimeError):
    """Raised when update metadata, checksum, or signature verification fails."""


def validate_download_url(url: str, *, allow_localhost_http: bool = False) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme == "https" and parsed.netloc:
        return url.strip()
    if allow_localhost_http and parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"):
        return url.strip()
    raise UpdateVerificationError(f"Insecure or invalid download URL: {url!r}")


def validate_sha256(digest: str) -> str:
    d = (digest or "").strip().lower()
    if not _SHA256_RE.match(d):
        raise UpdateVerificationError(f"Invalid SHA-256 checksum in manifest: {digest!r}")
    return d


@dataclass
class PlatformAsset:
    download_url: str
    sha256: str
    filename: str = ""
    size_bytes: int = 0
    version_code: int = 0

    @classmethod
    def from_dict(cls, raw: dict, *, allow_localhost_http: bool = False) -> "PlatformAsset":
        url = validate_download_url(raw.get("download_url", ""), allow_localhost_http=allow_localhost_http)
        sha = validate_sha256(raw.get("sha256", ""))
        fname = str(raw.get("filename") or PathNameFromUrl(url)).strip()
        return cls(
            download_url=url,
            sha256=sha,
            filename=fname,
            size_bytes=int(raw.get("size_bytes") or 0),
            version_code=int(raw.get("version_code") or 0),
        )


def PathNameFromUrl(url: str) -> str:
    p = urlparse(url).path.rstrip("/")
    return p.rsplit("/", 1)[-1] if "/" in p else "AvelinCode_Setup.exe"


@dataclass
class UpdateManifest:
    version: str
    release_date: str = ""
    channel: str = "stable"
    min_supported_version: str = "1.0.0"
    changelog: list[str] = field(default_factory=list)
    windows: Optional[PlatformAsset] = None
    android: Optional[PlatformAsset] = None
    tag: str = ""

    @classmethod
    def from_dict(cls, data: dict, *, allow_localhost_http: bool = False) -> "UpdateManifest":
        if not isinstance(data, dict) or not data.get("version"):
            raise UpdateVerificationError("Update manifest is missing 'version'.")
        ver = str(data["version"]).strip().lstrip("v")
        win = (
            PlatformAsset.from_dict(data["windows"], allow_localhost_http=allow_localhost_http)
            if isinstance(data.get("windows"), dict) and data["windows"].get("download_url")
            else None
        )
        and_ = (
            PlatformAsset.from_dict(data["android"], allow_localhost_http=allow_localhost_http)
            if isinstance(data.get("android"), dict) and data["android"].get("download_url")
            else None
        )
        raw_cl = data.get("changelog") or []
        if isinstance(raw_cl, str):
            cl = [ln.strip() for ln in raw_cl.splitlines() if ln.strip()]
        else:
            cl = [str(item).strip() for item in raw_cl if str(item).strip()]
        return cls(
            version=ver,
            release_date=str(data.get("release_date") or ""),
            channel=str(data.get("channel") or ("beta" if "-" in ver else "stable")).lower(),
            min_supported_version=str(data.get("min_supported_version") or "1.0.0"),
            changelog=cl,
            windows=win,
            android=and_,
            tag=str(data.get("tag") or f"v{ver}"),
        )


@dataclass
class UpdateCheckResult:
    status: str  # up_to_date | update_available | unsupported | error
    current_version: str
    latest_version: str = ""
    manifest: Optional[UpdateManifest] = None
    checked_at: str = ""
    message: str = ""


@dataclass
class DownloadProgress:
    downloaded_bytes: int
    total_bytes: int
    speed_bps: float = 0.0

    @property
    def percent(self) -> int:
        if self.total_bytes <= 0:
            return 0
        return min(100, int((self.downloaded_bytes * 100) / self.total_bytes))
