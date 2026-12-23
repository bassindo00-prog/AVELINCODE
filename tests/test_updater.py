"""Comprehensive automated tests for AVELIN CODE Universal Auto Update System."""
from __future__ import annotations

import asyncio
import hashlib
import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from avelin.app.settings import Settings
from avelin.app.version import is_newer_version, parse_semver
from avelin.updater.backup import DataBackupManager
from avelin.updater.checker import UpdateChecker
from avelin.updater.downloader import UpdateDownloader, compute_sha256
from avelin.updater.manager import UpdateManager
from avelin.updater.models import UpdateManifest, UpdateVerificationError


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class TestUniversalAutoUpdater(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="avelin_updater_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_semver_ordering(self):
        self.assertTrue(is_newer_version("1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("1.1.0", "1.0.9"))
        self.assertTrue(is_newer_version("2.0.0", "1.9.9"))
        self.assertTrue(is_newer_version("1.1.0", "1.1.0-beta.1"))
        self.assertTrue(is_newer_version("1.1.0-beta.2", "1.1.0-beta.1"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("1.0.0", "1.1.0"))
        self.assertGreater(parse_semver("1.1.0"), parse_semver("1.1.0-beta.1"))

    def test_manifest_security_validation(self):
        valid_sha = "a" * 64
        with self.assertRaises(UpdateVerificationError):
            UpdateManifest.from_dict({
                "version": "1.1.0",
                "windows": {"download_url": "http://insecure.example.com/setup.exe", "sha256": valid_sha},
            })
        with self.assertRaises(UpdateVerificationError):
            UpdateManifest.from_dict({
                "version": "1.1.0",
                "windows": {"download_url": "https://example.com/setup.exe", "sha256": "not-a-sha"},
            })

    def test_end_to_end_check_download_verify_and_tamper_rejection(self):
        serve_dir = self.tmp / "server"
        serve_dir.mkdir()

        payload = b"AVELIN CODE v1.1.0 INSTALLER PAYLOAD" * 4096
        installer_file = serve_dir / "AvelinCode_Setup.exe"
        installer_file.write_bytes(payload)
        real_sha = hashlib.sha256(payload).hexdigest()

        handler = lambda *a, **kw: _QuietHandler(*a, directory=str(serve_dir), **kw)
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        try:
            manifest_data = {
                "version": "1.1.0",
                "release_date": "2026-12-23T13:00:00Z",
                "min_supported_version": "1.0.0",
                "windows": {
                    "filename": "AvelinCode_Setup.exe",
                    "download_url": f"http://127.0.0.1:{port}/AvelinCode_Setup.exe",
                    "sha256": real_sha,
                    "size_bytes": len(payload),
                },
                "changelog": ["Improved AI streaming", "Added auto updater"],
            }
            (serve_dir / "update-manifest.json").write_text(json.dumps(manifest_data), encoding="utf-8")

            settings = Settings(self.tmp / "settings.json")
            checker = UpdateChecker(
                manifest_url=f"http://127.0.0.1:{port}/update-manifest.json",
                current_version="1.0.0",
                allow_localhost_http=True,
            )
            downloader = UpdateDownloader(self.tmp / "updates")
            backup = DataBackupManager(
                backups_dir=self.tmp / "backups",
                db_path=self.tmp / "avelin.db",
                settings_path=self.tmp / "settings.json",
                secrets_path=self.tmp / "secrets.bin",
            )
            mgr = UpdateManager(settings, checker=checker, downloader=downloader, backup=backup)

            # 1. Detect update v1.0.0 -> v1.1.0
            res = asyncio.run(mgr.check_for_updates("stable"))
            self.assertEqual(res.status, "update_available")
            self.assertEqual(res.latest_version, "1.1.0")
            self.assertEqual(len(res.manifest.changelog), 2)

            # 2. Download in background with progress + SHA-256 verification
            percents = []
            dl_path, _sig = asyncio.run(mgr.download_update(res.manifest, on_progress=lambda p: percents.append(p.percent)))
            self.assertTrue(dl_path.exists())
            self.assertEqual(compute_sha256(dl_path), real_sha)
            self.assertTrue(mgr.has_pending_restart_update())
            self.assertIn(100, percents)

            # 3. Prepare external updater launch (dry_run creates backup & validates SHA-256)
            cmd = mgr.launch_external_updater(dry_run=True)
            self.assertIn("-ExpectedSha256", cmd)
            self.assertGreaterEqual(len(mgr.list_backups()), 1)

            # 4. Tampered SHA-256 MUST be rejected and deleted
            bad_manifest = UpdateManifest.from_dict({
                **manifest_data,
                "version": "1.1.1",
                "windows": {**manifest_data["windows"], "sha256": "0" * 64},
            }, allow_localhost_http=True)
            with self.assertRaises(UpdateVerificationError):
                asyncio.run(mgr.download_update(bad_manifest))
            self.assertFalse((self.tmp / "updates" / "v1.1.1" / "AvelinCode_Setup.exe").exists())

            # 5. Same version reports up_to_date
            checker_same = UpdateChecker(
                manifest_url=f"http://127.0.0.1:{port}/update-manifest.json",
                current_version="1.1.0",
                allow_localhost_http=True,
            )
            res_same = asyncio.run(checker_same.check("stable"))
            self.assertEqual(res_same.status, "up_to_date")

            # 6. 404 (no published release yet) reports up_to_date gracefully
            checker_404 = UpdateChecker(
                manifest_url=f"http://127.0.0.1:{port}/missing.json",
                current_version="1.0.0",
                allow_localhost_http=True,
            )
            res_404 = asyncio.run(checker_404.check("stable"))
            self.assertEqual(res_404.status, "up_to_date")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_data_backup_and_restore_preserves_db_and_settings(self):
        db_path = self.tmp / "avelin.db"
        settings_path = self.tmp / "settings.json"
        secrets_path = self.tmp / "secrets.bin"

        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO notes (body) VALUES ('important user chat history')")
        conn.commit()
        conn.close()
        settings_path.write_text('{"theme": "dark", "vps": "ok"}', encoding="utf-8")
        secrets_path.write_bytes(b"encrypted-api-keys")

        bm = DataBackupManager(self.tmp / "backups", db_path, settings_path, secrets_path)
        bdir = bm.create_backup(reason="pre-update", version="1.0.0")

        # Simulate failed migration corrupting DB & settings
        db_path.write_bytes(b"CORRUPTED")
        settings_path.write_text("{}", encoding="utf-8")

        restored = bm.restore_backup(bdir)
        self.assertIn("avelin.db", restored)
        self.assertIn("settings.json", restored)

        conn2 = sqlite3.connect(str(db_path))
        row = conn2.execute("SELECT body FROM notes").fetchone()
        conn2.close()
        self.assertEqual(row[0], "important user chat history")
        self.assertIn("vps", settings_path.read_text(encoding="utf-8"))

    @unittest.skipUnless(sys.platform == "win32", "Windows-only external PowerShell rollback test")
    def test_external_updater_rollback_on_failed_installer(self):
        install_dir = self.tmp / "Program"
        install_dir.mkdir()
        app_exe = install_dir / "AvelinCode.exe"
        app_exe.write_text("ORIGINAL_V1_BINARY", encoding="utf-8")

        # Failing dummy installer script (.cmd exits with code 5 after tampering with install_dir)
        failing_installer = self.tmp / "bad_installer.cmd"
        failing_installer.write_text(
            f'@echo off\r\necho BROKEN > "{app_exe}"\r\nexit /b 5\r\n',
            encoding="utf-8",
        )
        sha = compute_sha256(failing_installer)
        log_path = self.tmp / "updater.log"

        script = ROOT / "avelin" / "updater" / "apply_update.ps1"
        proc = subprocess.run(
            [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(script),
                "-InstallerPath", str(failing_installer),
                "-ExpectedSha256", sha,
                "-AppPid", "999999",  # non-existent PID -> immediate proceed
                "-AppExePath", str(app_exe),
                "-InstallDir", str(install_dir),
                "-LogPath", str(log_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            5,
            f"Unexpected returncode {proc.returncode}; stdout={proc.stdout!r}; stderr={proc.stderr!r}; log={log_path.read_text(encoding='utf-8') if log_path.exists() else ''}",
        )
        # Verify rollback restored original v1 binary!
        self.assertEqual(app_exe.read_text(encoding="utf-8"), "ORIGINAL_V1_BINARY")
        self.assertIn("Rollback completed successfully", log_path.read_text(encoding="utf-8"))

    def test_generate_manifest_script(self):
        win = self.tmp / "AvelinCode_Setup.exe"
        apk = self.tmp / "AvelinCode.apk"
        win.write_bytes(b"WIN_EXE_BYTES")
        apk.write_bytes(b"ANDROID_APK_BYTES")
        out = self.tmp / "update-manifest.json"
        subprocess.run(
            [
                sys.executable, str(ROOT / "scripts" / "generate_manifest.py"),
                "--version", "1.1.0",
                "--tag", "v1.1.0",
                "--repo", "bassindo00-prog/AVELINCODE",
                "--windows-asset", str(win),
                "--android-asset", str(apk),
                "--android-version-code", "10001",
                "--output", str(out),
            ],
            check=True,
        )
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], "1.1.0")
        self.assertEqual(data["windows"]["sha256"], compute_sha256(win))
        self.assertEqual(data["android"]["sha256"], compute_sha256(apk))
        self.assertEqual(data["android"]["version_code"], 10001)
        self.assertTrue(data["windows"]["download_url"].startswith("https://github.com/bassindo00-prog/AVELINCODE/releases/download/v1.1.0/"))


if __name__ == "__main__":
    unittest.main()
