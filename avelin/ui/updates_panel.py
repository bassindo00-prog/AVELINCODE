"""Update Center UI widget (Settings -> Updates) for Windows Auto Updater."""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from avelin.updater.models import DownloadProgress, UpdateCheckResult

log = logging.getLogger(__name__)


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class UpdatesPanel(QWidget):
    """Settings -> Updates page: version info, changelog, background download, install & rollback."""

    _check_done = Signal(object)       # UpdateCheckResult
    _progress = Signal(object)         # DownloadProgress
    _download_done = Signal(str, str)  # (path_or_empty, error_or_sig)
    install_requested = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._updater = services.updater
        self._busy_download = False

        self._check_done.connect(self._on_check_done)
        self._progress.connect(self._on_progress)
        self._download_done.connect(self._on_download_done)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # 1. Version & Status overview
        status_box = QGroupBox("AVELIN CODE Update Center")
        sf = QFormLayout(status_box)
        self.lbl_current = QLabel(f"<b>v{self._updater.current_version}</b>")
        self.lbl_latest = QLabel("—")
        self.lbl_status = QLabel("Ready to check for updates")
        self.lbl_status.setWordWrap(True)
        self.lbl_release_date = QLabel("—")
        self.lbl_last_checked = QLabel(self.services.settings.get("updates.last_checked", "") or "Never")
        self.lbl_verify = QLabel("SHA-256 + Digital Signature (HTTPS, no GitHub login required)")
        self.lbl_verify.setStyleSheet("color: #8e8e93;")

        sf.addRow("Current Version:", self.lbl_current)
        sf.addRow("Latest Version:", self.lbl_latest)
        sf.addRow("Update Status:", self.lbl_status)
        sf.addRow("Release Date:", self.lbl_release_date)
        sf.addRow("Last Checked:", self.lbl_last_checked)
        sf.addRow("Security:", self.lbl_verify)
        layout.addWidget(status_box)

        # 2. Actions + Download Progress
        act_row = QHBoxLayout()
        self.btn_check = QPushButton("Check for Updates")
        self.btn_check.setProperty("primary", "true")
        self.btn_check.clicked.connect(self.check_now)
        act_row.addWidget(self.btn_check)

        self.btn_download = QPushButton("Download Update")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self.download_now)
        act_row.addWidget(self.btn_download)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_download)
        act_row.addWidget(self.btn_cancel)

        self.btn_install = QPushButton("Install & Restart Now")
        self.btn_install.setProperty("primary", "true")
        self.btn_install.setVisible(False)
        self.btn_install.clicked.connect(self._install_now)
        act_row.addWidget(self.btn_install)

        act_row.addStretch(1)

        self.btn_restore = QPushButton("Restore Backup…")
        self.btn_restore.setToolTip("Restore user database & settings from a pre-update backup")
        self.btn_restore.clicked.connect(self._restore_backup)
        act_row.addWidget(self.btn_restore)
        layout.addLayout(act_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setStyleSheet("color: #8e8e93; font-size: 11px;")
        self.lbl_progress.setVisible(False)
        layout.addWidget(self.lbl_progress)

        # 3. Changelog
        cl_box = QGroupBox("Changelog")
        cl_l = QVBoxLayout(cl_box)
        self.changelog_view = QPlainTextEdit()
        self.changelog_view.setReadOnly(True)
        self.changelog_view.setMaximumHeight(130)
        self.changelog_view.setPlaceholderText("Check for updates to view the latest release notes.")
        cl_l.addWidget(self.changelog_view)
        layout.addWidget(cl_box)

        # 4. Update Preferences
        pref_box = QGroupBox("Update Preferences")
        pf = QFormLayout(pref_box)
        s = self.services.settings
        self.chk_auto_check = QCheckBox("Automatically Check for Updates on startup")
        self.chk_auto_check.setChecked(bool(s.get("updates.auto_check", True)))
        self.chk_auto_dl = QCheckBox("Automatically Download Updates in background")
        self.chk_auto_dl.setChecked(bool(s.get("updates.auto_download", False)))
        self.chk_notify = QCheckBox("Notify Before Installing")
        self.chk_notify.setChecked(bool(s.get("updates.notify_before_install", True)))
        self.chk_restart = QCheckBox("Install on Restart (Windows)")
        self.chk_restart.setChecked(bool(s.get("updates.install_on_restart", True)))
        self.cmb_channel = QComboBox()
        self.cmb_channel.addItem("Stable Channel (Recommended)", "stable")
        self.cmb_channel.addItem("Beta Channel (Early Pre-releases)", "beta")
        cur_ch = str(s.get("updates.channel", "stable") or "stable").lower()
        idx = self.cmb_channel.findData(cur_ch)
        if idx >= 0:
            self.cmb_channel.setCurrentIndex(idx)

        pf.addRow("", self.chk_auto_check)
        pf.addRow("", self.chk_auto_dl)
        pf.addRow("", self.chk_notify)
        pf.addRow("", self.chk_restart)
        pf.addRow("Release Channel:", self.cmb_channel)
        layout.addWidget(pref_box)
        layout.addStretch(1)

        # Hydrate from any previous check/staged download
        if self._updater.last_result:
            self._on_check_done(self._updater.last_result)
        elif self._updater.has_pending_restart_update():
            ver = self._updater.downloaded_version or self.services.settings.get("updates.pending_version", "")
            self.lbl_latest.setText(f"<b>v{ver}</b>")
            self.lbl_status.setText(f"Update v{ver} downloaded & verified — ready to install on restart.")
            self.btn_install.setVisible(True)

    def save_preferences(self) -> None:
        s = self.services.settings
        s.set("updates.auto_check", self.chk_auto_check.isChecked(), save=False)
        s.set("updates.auto_download", self.chk_auto_dl.isChecked(), save=False)
        s.set("updates.notify_before_install", self.chk_notify.isChecked(), save=False)
        s.set("updates.install_on_restart", self.chk_restart.isChecked(), save=False)
        s.set("updates.channel", self.cmb_channel.currentData() or "stable", save=False)

    def check_now(self) -> None:
        self.btn_check.setEnabled(False)
        self.btn_download.setEnabled(False)
        self.lbl_status.setText("Checking for updates…")
        ch = self.cmb_channel.currentData() or "stable"

        async def _run():
            res = await self._updater.check_for_updates(channel=ch)
            self._check_done.emit(res)

        self.services.async_loop.submit(_run())

    def _on_check_done(self, res: UpdateCheckResult) -> None:
        self.btn_check.setEnabled(True)
        self.lbl_last_checked.setText(res.checked_at or "Just now")
        self.lbl_latest.setText(f"<b>v{res.latest_version}</b>" if res.latest_version else "—")
        self.lbl_status.setText(res.message)

        if res.manifest:
            self.lbl_release_date.setText(res.manifest.release_date or "—")
            if res.manifest.changelog:
                self.changelog_view.setPlainText("\n".join(f"• {c}" for c in res.manifest.changelog))
            else:
                self.changelog_view.setPlainText("(No changelog provided)")
        else:
            self.lbl_release_date.setText("—")

        if res.status == "update_available" and res.manifest and res.manifest.windows:
            self.lbl_status.setStyleSheet("color: #38bdf8; font-weight: 600;")
            if (
                self._updater.downloaded_path
                and self._updater.downloaded_version == res.manifest.version
                and self._updater.downloaded_path.exists()
            ):
                self.btn_install.setVisible(True)
                self.btn_download.setEnabled(False)
            else:
                self.btn_download.setEnabled(True)
        elif res.status == "error":
            self.lbl_status.setStyleSheet("color: #ef4444;")
        else:
            self.lbl_status.setStyleSheet("color: #22c55e;")

    def download_now(self) -> None:
        if self._busy_download:
            return
        self._busy_download = True
        self.btn_download.setEnabled(False)
        self.btn_check.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.lbl_progress.setText("Starting background download…")
        self.lbl_progress.setVisible(True)

        async def _run():
            try:
                path, sig = await self._updater.download_update(
                    on_progress=lambda p: self._progress.emit(p)
                )
                self._download_done.emit(str(path), sig)
            except Exception as exc:
                self._download_done.emit("", str(exc))

        self.services.async_loop.submit(_run())

    def _cancel_download(self) -> None:
        self._updater.cancel_download()

    def _on_progress(self, prog: DownloadProgress) -> None:
        self.progress_bar.setValue(prog.percent)
        speed = f"{_fmt_bytes(int(prog.speed_bps))}/s" if prog.speed_bps > 0 else ""
        total_str = _fmt_bytes(prog.total_bytes) if prog.total_bytes > 0 else "?"
        self.lbl_progress.setText(
            f"Downloading… {_fmt_bytes(prog.downloaded_bytes)} / {total_str} ({prog.percent}%) {speed}"
        )

    def _on_download_done(self, path: str, detail: str) -> None:
        self._busy_download = False
        self.btn_check.setEnabled(True)
        self.btn_cancel.setVisible(False)
        if not path:
            self.btn_download.setEnabled(True)
            self.lbl_status.setStyleSheet("color: #ef4444;")
            self.lbl_status.setText(f"Download/Verification failed: {detail}")
            self.lbl_progress.setText("")
            return

        self.progress_bar.setValue(100)
        self.lbl_progress.setText(f"Verified SHA-256 • Signature: {detail}")
        self.lbl_status.setStyleSheet("color: #22c55e; font-weight: 600;")
        self.lbl_status.setText(
            f"Update v{self._updater.downloaded_version} verified & ready. "
            "Click 'Install & Restart Now' or close AVELIN CODE to install on restart."
        )
        self.btn_install.setVisible(True)

    def _install_now(self) -> None:
        if self.chk_notify.isChecked():
            ans = QMessageBox.question(
                self,
                "Install Update & Restart",
                f"Install AVELIN CODE v{self._updater.downloaded_version} now?\n\n"
                "Your projects, chat history, API keys, settings, and SQLite database "
                "will be backed up automatically and preserved.",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        try:
            self._updater.launch_external_updater()
        except Exception as exc:
            QMessageBox.critical(self, "Update Failed", str(exc))
            return
        self.install_requested.emit()
        # Close main application so external updater can replace binaries cleanly
        QTimer.singleShot(150, self._quit_app)

    def _quit_app(self) -> None:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.quit()

    def _restore_backup(self) -> None:
        backups = self._updater.list_backups()
        if not backups:
            QMessageBox.information(
                self, "No Backups Found",
                "No pre-update user data backups exist yet. A backup is created automatically before every update.",
            )
            return
        latest = backups[0]
        ans = QMessageBox.question(
            self,
            "Restore User Data Backup",
            f"Restore database & settings from backup:\n"
            f"• Version: v{latest.get('version', '?')}\n"
            f"• Created: {latest.get('created_at', '?')}\n"
            f"• Reason: {latest.get('reason', '?')}\n\n"
            "Proceed?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            restored = self._updater.restore_backup(latest["path"])
            QMessageBox.information(
                self, "Backup Restored",
                f"Successfully restored: {', '.join(restored)}.\nPlease restart AVELIN CODE.",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Restore Failed", str(exc))
