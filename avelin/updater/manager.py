"""High-level UpdateManager coordinating check, download, verification, backup, and external install."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from avelin.app.config import LOG_DIR, PACKAGE_DIR, UPDATES_DIR
from avelin.app.settings import Settings
from avelin.app.version import APP_VERSION
from avelin.updater.backup import DataBackupManager
from avelin.updater.checker import UpdateChecker
from avelin.updater.downloader import UpdateDownloader, compute_sha256
from avelin.updater.models import (
    DownloadProgress,
    UpdateCheckResult,
    UpdateManifest,
    UpdateVerificationError,
)

log = logging.getLogger(__name__)


def _resolve_updater_script() -> Path:
    candidates = [
        PACKAGE_DIR / "updater" / "apply_update.ps1",
        Path(__file__).resolve().parent / "apply_update.ps1",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise FileNotFoundError("External updater script apply_update.ps1 not found.")


class UpdateManager:
    """Orchestrates automatic and manual updates for AVELIN CODE on Windows."""

    def __init__(
        self,
        settings: Settings,
        checker: Optional[UpdateChecker] = None,
        downloader: Optional[UpdateDownloader] = None,
        backup: Optional[DataBackupManager] = None,
    ):
        self.settings = settings
        self.checker = checker or UpdateChecker(current_version=APP_VERSION)
        self.downloader = downloader or UpdateDownloader(UPDATES_DIR)
        self.backup = backup or DataBackupManager()

        self.last_result: Optional[UpdateCheckResult] = None
        self.downloaded_path: Optional[Path] = None
        self.downloaded_sha256: str = ""
        self.downloaded_version: str = ""
        self.signature_status: str = ""
        self._cancel_event: Optional[asyncio.Event] = None

        # Restore previously staged pending update if still intact on disk
        pending_file = self.settings.get("updates.pending_installer", "")
        pending_sha = self.settings.get("updates.pending_sha256", "")
        pending_ver = self.settings.get("updates.pending_version", "")
        if pending_file and pending_sha and Path(pending_file).exists():
            if compute_sha256(Path(pending_file)) == pending_sha.lower():
                self.downloaded_path = Path(pending_file)
                self.downloaded_sha256 = pending_sha.lower()
                self.downloaded_version = pending_ver
            else:
                self.clear_pending()

    @property
    def current_version(self) -> str:
        return self.checker.current_version

    def channel(self) -> str:
        return str(self.settings.get("updates.channel", "stable") or "stable").lower()

    async def check_for_updates(self, channel: Optional[str] = None) -> UpdateCheckResult:
        ch = (channel or self.channel()).lower()
        res = await self.checker.check(channel=ch)
        self.last_result = res
        self.settings.set("updates.last_checked", res.checked_at)
        return res

    async def download_update(
        self,
        manifest: Optional[UpdateManifest] = None,
        on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> tuple[Path, str]:
        m = manifest or (self.last_result.manifest if self.last_result else None)
        if not m or not m.windows:
            raise UpdateVerificationError("No Windows update package available in release manifest.")
        self._cancel_event = asyncio.Event()
        path, sig_msg = await self.downloader.download(
            m.version, m.windows, on_progress=on_progress, cancel_event=self._cancel_event
        )
        self.downloaded_path = path
        self.downloaded_sha256 = m.windows.sha256.lower()
        self.downloaded_version = m.version
        self.signature_status = sig_msg
        if self.settings.get("updates.install_on_restart", True):
            self.stage_for_restart(path, m.version, m.windows.sha256)
        return path, sig_msg

    def cancel_download(self) -> None:
        if self._cancel_event:
            self._cancel_event.set()

    def stage_for_restart(self, installer_path: Path, version: str, sha256: str) -> None:
        self.settings.set("updates.pending_installer", str(installer_path), save=False)
        self.settings.set("updates.pending_version", version, save=False)
        self.settings.set("updates.pending_sha256", sha256.lower(), save=True)

    def clear_pending(self) -> None:
        self.settings.set("updates.pending_installer", "", save=False)
        self.settings.set("updates.pending_version", "", save=False)
        self.settings.set("updates.pending_sha256", "", save=True)

    def has_pending_restart_update(self) -> bool:
        p = self.settings.get("updates.pending_installer", "")
        sha = self.settings.get("updates.pending_sha256", "")
        return bool(p and sha and Path(p).exists())

    def launch_external_updater(
        self,
        installer_path: Optional[Path] = None,
        expected_sha256: Optional[str] = None,
        *,
        app_exe_path: Optional[Path] = None,
        install_dir: Optional[Path] = None,
        dry_run: bool = False,
    ) -> list[str]:
        """Back up user data, verify installer SHA-256, and spawn detached PowerShell updater.

        Returns the launched command argument list. When `dry_run=True` (used in tests),
        validates everything and creates backup without spawning the detached installer.
        """
        inst = installer_path or self.downloaded_path
        sha = (expected_sha256 or self.downloaded_sha256 or "").lower()
        if not inst or not inst.exists():
            raise UpdateVerificationError("Downloaded installer file not found.")
        if not sha or compute_sha256(inst) != sha:
            raise UpdateVerificationError("Installer SHA-256 verification failed before launch.")

        # 1. Protect user data (DB, settings, secrets) before replacing binaries
        self.backup.create_backup(reason=f"pre-update-to-{self.downloaded_version or 'new'}")

        # 2. Copy apply_update.ps1 outside the install directory so it stays intact during replace
        src_script = _resolve_updater_script()
        staged_script = UPDATES_DIR / "apply_update.ps1"
        shutil.copy2(src_script, staged_script)

        exe = app_exe_path or (
            Path(sys.executable)
            if getattr(sys, "frozen", False)
            else Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
            / "Programs"
            / "AvelinCode"
            / "AvelinCode.exe"
        )
        inst_dir = install_dir or exe.parent
        log_path = LOG_DIR / "updater.log"

        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(staged_script),
            "-InstallerPath",
            str(inst),
            "-ExpectedSha256",
            sha,
            "-AppPid",
            str(os.getpid()),
            "-AppExePath",
            str(exe),
            "-InstallDir",
            str(inst_dir),
            "-LogPath",
            str(log_path),
        ]

        self.clear_pending()
        if not dry_run:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(cmd, creationflags=flags, close_fds=True)
            log.info("Spawned external updater process for %s", inst)
        return cmd

    def apply_pending_on_exit(self) -> bool:
        """Called during MainWindow.closeEvent if an Install-on-Restart update is staged."""
        if not self.settings.get("updates.install_on_restart", True):
            return False
        if not self.has_pending_restart_update():
            return False
        try:
            inst = Path(self.settings.get("updates.pending_installer", ""))
            sha = self.settings.get("updates.pending_sha256", "")
            self.launch_external_updater(inst, sha)
            return True
        except Exception as exc:
            log.error("Failed to launch pending update on exit: %s", exc)
            return False

    def list_backups(self) -> list[dict]:
        return self.backup.list_backups()

    def restore_backup(self, backup_dir: str) -> list[str]:
        return self.backup.restore_backup(Path(backup_dir))
