"""Checks GitHub Releases update-manifest.json over public HTTPS (zero GitHub login)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import httpx

from avelin.app.version import (
    APP_VERSION,
    GITHUB_RELEASES_API_URL,
    STABLE_MANIFEST_URL,
    is_newer_version,
    parse_semver,
)
from avelin.updater.models import UpdateCheckResult, UpdateManifest, UpdateVerificationError

log = logging.getLogger(__name__)


class UpdateChecker:
    """Fetches and validates the latest AVELIN CODE update manifest."""

    def __init__(
        self,
        manifest_url: str = STABLE_MANIFEST_URL,
        releases_api_url: str = GITHUB_RELEASES_API_URL,
        current_version: str = APP_VERSION,
        allow_localhost_http: bool = False,
    ):
        self.manifest_url = manifest_url
        self.releases_api_url = releases_api_url
        self.current_version = current_version
        self.allow_localhost_http = allow_localhost_http

    async def check(self, channel: str = "stable", timeout: float = 20.0) -> UpdateCheckResult:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        channel = (channel or "stable").strip().lower()
        headers = {
            "User-Agent": f"AvelinCode-Updater/{self.current_version}",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=headers) as client:
                manifest = await self._fetch_manifest(client, channel)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return UpdateCheckResult(
                    status="up_to_date",
                    current_version=self.current_version,
                    latest_version=self.current_version,
                    checked_at=now,
                    message="You are on the latest available version (no newer release published yet).",
                )
            return UpdateCheckResult(
                status="error",
                current_version=self.current_version,
                checked_at=now,
                message=f"Update server returned HTTP {exc.response.status_code}.",
            )
        except (httpx.HTTPError, UpdateVerificationError) as exc:
            log.warning("Update check failed: %s", exc)
            return UpdateCheckResult(
                status="error",
                current_version=self.current_version,
                checked_at=now,
                message=str(exc),
            )

        if manifest is None:
            return UpdateCheckResult(
                status="up_to_date",
                current_version=self.current_version,
                latest_version=self.current_version,
                checked_at=now,
                message="You are up to date.",
            )

        if is_newer_version(manifest.version, self.current_version):
            min_ver = manifest.min_supported_version or "1.0.0"
            if parse_semver(self.current_version) < parse_semver(min_ver):
                return UpdateCheckResult(
                    status="unsupported",
                    current_version=self.current_version,
                    latest_version=manifest.version,
                    manifest=manifest,
                    checked_at=now,
                    message=(
                        f"Version {manifest.version} requires at least v{min_ver}. "
                        "Please download the latest full installer."
                    ),
                )
            return UpdateCheckResult(
                status="update_available",
                current_version=self.current_version,
                latest_version=manifest.version,
                manifest=manifest,
                checked_at=now,
                message=f"AVELIN CODE v{manifest.version} is available.",
            )

        return UpdateCheckResult(
            status="up_to_date",
            current_version=self.current_version,
            latest_version=manifest.version,
            manifest=manifest,
            checked_at=now,
            message=f"AVELIN CODE v{self.current_version} is up to date.",
        )

    async def _fetch_manifest(self, client: httpx.AsyncClient, channel: str) -> Optional[UpdateManifest]:
        if channel != "beta":
            resp = await client.get(self.manifest_url)
            resp.raise_for_status()
            return UpdateManifest.from_dict(
                resp.json(), allow_localhost_http=self.allow_localhost_http
            )

        # Beta channel: query public GitHub Releases list (includes prereleases), pick newest with manifest
        resp = await client.get(self.releases_api_url, params={"per_page": 10})
        resp.raise_for_status()
        releases = resp.json()
        if not isinstance(releases, list) or not releases:
            return None

        best_manifest: Optional[UpdateManifest] = None
        for rel in releases:
            if rel.get("draft"):
                continue
            assets = rel.get("assets") or []
            manifest_asset = next(
                (a for a in assets if a.get("name") == "update-manifest.json"),
                None,
            )
            if not manifest_asset or not manifest_asset.get("browser_download_url"):
                continue
            m_resp = await client.get(manifest_asset["browser_download_url"])
            m_resp.raise_for_status()
            candidate = UpdateManifest.from_dict(
                m_resp.json(), allow_localhost_http=self.allow_localhost_http
            )
            if best_manifest is None or is_newer_version(candidate.version, best_manifest.version):
                best_manifest = candidate
        return best_manifest
