"""User data backup & restore before update/migration (Data Protection)."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from avelin.app.config import BACKUPS_DIR, DB_PATH, SECRETS_FALLBACK_PATH, SETTINGS_PATH
from avelin.app.version import APP_VERSION

log = logging.getLogger(__name__)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class DataBackupManager:
    """Backs up SQLite database, settings.json, and secrets.bin without touching user projects."""

    def __init__(
        self,
        backups_dir: Path = BACKUPS_DIR,
        db_path: Path = DB_PATH,
        settings_path: Path = SETTINGS_PATH,
        secrets_path: Path = SECRETS_FALLBACK_PATH,
        keep_latest: int = 5,
    ):
        self.backups_dir = backups_dir
        self.db_path = db_path
        self.settings_path = settings_path
        self.secrets_path = secrets_path
        self.keep_latest = keep_latest
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def create_backup(self, reason: str = "pre-update", version: str = APP_VERSION) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dest = self.backups_dir / f"v{version}_{stamp}"
        dest.mkdir(parents=True, exist_ok=True)

        files_meta: dict[str, str] = {}

        # Safe online SQLite backup (handles WAL mode cleanly)
        if self.db_path.exists():
            dst_db = dest / "avelin.db"
            src_conn = sqlite3.connect(str(self.db_path))
            dst_conn = sqlite3.connect(str(dst_db))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
            files_meta["avelin.db"] = _sha256(dst_db)

        for src, name in (
            (self.settings_path, "settings.json"),
            (self.secrets_path, "secrets.bin"),
        ):
            if src.exists():
                dst = dest / name
                shutil.copy2(src, dst)
                files_meta[name] = _sha256(dst)

        meta = {
            "version": version,
            "reason": reason,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "files": files_meta,
        }
        (dest / "backup.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        log.info("Created user data backup: %s (%d files)", dest, len(files_meta))
        self._prune_old_backups()
        return dest

    def list_backups(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.backups_dir.exists():
            return out
        for entry in sorted(self.backups_dir.iterdir(), reverse=True):
            meta_file = entry / "backup.json"
            if entry.is_dir() and meta_file.exists():
                try:
                    info = json.loads(meta_file.read_text(encoding="utf-8"))
                    info["path"] = str(entry)
                    out.append(info)
                except Exception:
                    continue
        return out

    def restore_backup(self, backup_dir: Path) -> list[str]:
        meta_file = backup_dir / "backup.json"
        if not meta_file.exists():
            raise FileNotFoundError(f"Backup metadata not found: {meta_file}")
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        files: dict[str, str] = meta.get("files") or {}

        # Verify all backup files before overwriting live data
        for name, expected_sha in files.items():
            f = backup_dir / name
            if not f.exists() or _sha256(f) != expected_sha:
                raise RuntimeError(f"Backup file integrity check failed: {name}")

        restored: list[str] = []
        mapping = {
            "avelin.db": self.db_path,
            "settings.json": self.settings_path,
            "secrets.bin": self.secrets_path,
        }
        for name, target in mapping.items():
            if name in files:
                src = backup_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if name == "avelin.db":
                    # Clean stale WAL/SHM before restoring SQLite file
                    for suffix in ("-wal", "-shm"):
                        sidecar = Path(str(target) + suffix)
                        if sidecar.exists():
                            try:
                                sidecar.unlink()
                            except OSError:
                                pass
                shutil.copy2(src, target)
                restored.append(name)

        log.info("Restored user data backup from %s: %s", backup_dir, restored)
        return restored

    def _prune_old_backups(self) -> None:
        dirs = [d for d in sorted(self.backups_dir.iterdir(), reverse=True) if d.is_dir()]
        for old in dirs[self.keep_latest :]:
            shutil.rmtree(old, ignore_errors=True)
