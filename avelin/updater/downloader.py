"""Background streaming downloader with SHA-256 and Windows Authenticode verification."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import httpx

from avelin.app.config import UPDATES_DIR
from avelin.app.version import APP_VERSION
from avelin.updater.models import DownloadProgress, PlatformAsset, UpdateVerificationError

log = logging.getLogger(__name__)


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def verify_authenticode_signature(path: Path) -> tuple[bool, str]:
    """Verify Windows Authenticode digital signature if present.

    Returns (ok, status_detail):
      - Valid signature -> (True, "Valid (<signer>)")
      - Unsigned installer (community/open build) -> (True, "NotSigned (verified via SHA-256)")
      - Tampered/invalid signature -> (False, "<status>")
    """
    if sys.platform != "win32":
        return True, "Non-Windows platform"
    ps_cmd = (
        f"$sig = Get-AuthenticodeSignature -LiteralPath '{str(path).replace(chr(39), chr(39)*2)}'; "
        "$out = @{ Status = [string]$sig.Status; Signer = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { '' } }; "
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return True, "Signature check unavailable (verified via SHA-256)"
        info = json.loads(proc.stdout.strip())
        status = str(info.get("Status") or "")
        signer = str(info.get("Signer") or "")
        if status == "Valid":
            return True, f"Valid ({signer})"
        if status == "NotSigned" or (status == "UnknownError" and not signer):
            return True, "NotSigned (verified via SHA-256)"
        return False, f"Invalid digital signature: {status}"
    except Exception as exc:
        log.warning("Authenticode check skipped: %s", exc)
        return True, "Signature check skipped (verified via SHA-256)"


class UpdateDownloader:
    """Streams an update asset to disk, verifies SHA-256 and Authenticode signature."""

    def __init__(self, updates_dir: Path = UPDATES_DIR):
        self.updates_dir = updates_dir
        self.updates_dir.mkdir(parents=True, exist_ok=True)

    async def download(
        self,
        version: str,
        asset: PlatformAsset,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> tuple[Path, str]:
        target_dir = self.updates_dir / f"v{version}"
        target_dir.mkdir(parents=True, exist_ok=True)
        final_path = target_dir / (asset.filename or "AvelinCode_Setup.exe")
        part_path = final_path.with_suffix(final_path.suffix + ".part")

        # Reuse already-downloaded file if SHA-256 already matches
        if final_path.exists():
            if compute_sha256(final_path) == asset.sha256.lower():
                sig_ok, sig_msg = verify_authenticode_signature(final_path)
                if not sig_ok:
                    final_path.unlink(missing_ok=True)
                    raise UpdateVerificationError(sig_msg)
                if on_progress:
                    sz = final_path.stat().st_size
                    on_progress(DownloadProgress(sz, sz, 0.0))
                return final_path, sig_msg
            final_path.unlink(missing_ok=True)

        headers = {"User-Agent": f"AvelinCode-Updater/{APP_VERSION}"}
        hasher = hashlib.sha256()
        downloaded = 0
        t0 = time.perf_counter()
        last_emit = 0.0

        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=10.0),
                headers=headers,
            ) as client:
                async with client.stream("GET", asset.download_url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or asset.size_bytes or 0)
                    with part_path.open("wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=131072):
                            if cancel_event and cancel_event.is_set():
                                raise asyncio.CancelledError("Download cancelled by user")
                            f.write(chunk)
                            hasher.update(chunk)
                            downloaded += len(chunk)
                            now = time.perf_counter()
                            if on_progress and (now - last_emit >= 0.08 or (total and downloaded >= total)):
                                elapsed = max(0.001, now - t0)
                                on_progress(DownloadProgress(downloaded, total, downloaded / elapsed))
                                last_emit = now
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

        actual_sha = hasher.hexdigest().lower()
        if actual_sha != asset.sha256.lower():
            part_path.unlink(missing_ok=True)
            raise UpdateVerificationError(
                f"SHA-256 mismatch! Expected {asset.sha256[:16]}…, got {actual_sha[:16]}…. "
                "Downloaded file was rejected and deleted."
            )

        part_path.replace(final_path)

        sig_ok, sig_msg = verify_authenticode_signature(final_path)
        if not sig_ok:
            final_path.unlink(missing_ok=True)
            raise UpdateVerificationError(sig_msg)

        log.info("Verified update package: %s (sha256=%s, sig=%s)", final_path, actual_sha[:12], sig_msg)
        return final_path, sig_msg
