"""Integrations Page: 1-click browser OAuth & clean service cards (no text clipping)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from avelin.integrations.base import IntegrationPlugin

SERVICE_BADGES = {
    "gmail": ("M", "#ea4335"),
    "gdrive": ("D", "#34a853"),
    "gworkspace": ("W", "#4285f4"),
    "hostinger": ("H", "#673de6"),
    "canva": ("C", "#00c4cc"),
    "youtube_music": ("YT", "#ff0033"),
}


class _PermissionsDialog(QDialog):
    """Manage scopes or configure one-time app OAuth credentials (only if not bundled)."""

    def __init__(self, services, plugin: IntegrationPlugin, require_oauth_setup: bool = False, parent=None):
        super().__init__(parent)
        self.services = services
        self.plugin = plugin
        self.require_oauth_setup = require_oauth_setup
        self.setWindowTitle(f"Connect {plugin.name}")
        self.resize(500, 360)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        desc = QLabel(plugin.description)
        desc.setWordWrap(True)
        layout.addWidget(desc)

        form = QFormLayout()
        if plugin.auth_type == "oauth2":
            cid, csec = services.integrations.resolved_oauth_app(plugin.id)
            if require_oauth_setup or not cid:
                notice = QLabel(
                    "One-time App OAuth Setup: To enable 1-click browser sign-in for all users without asking "
                    "for Client IDs, register a Desktop OAuth App once (Google Cloud Console / Canva Developers) "
                    "and enter it below or bundle it in avelin/integrations/oauth_apps.py before building Setup.exe."
                )
                notice.setWordWrap(True)
                notice.setStyleSheet("color: #eab308; font-size: 11.5px;")
                layout.addWidget(notice)
            self.client_id = QLineEdit(cid)
            self.client_id.setPlaceholderText("App OAuth 2.0 Client ID")
            self.client_secret = QLineEdit(csec)
            self.client_secret.setEchoMode(QLineEdit.EchoMode.Password)
            self.client_secret.setPlaceholderText("Optional Client Secret")
            if require_oauth_setup or not cid:
                form.addRow("App Client ID:", self.client_id)
                form.addRow("App Client Secret:", self.client_secret)
        else:
            if plugin.oauth_setup_hint:
                hint = QLabel(plugin.oauth_setup_hint)
                hint.setWordWrap(True)
                hint.setStyleSheet("color: #8e8e93; font-size: 12px;")
                layout.addWidget(hint)
            self.label_edit = QLineEdit(f"{plugin.name} Account")
            self.api_key_edit = QLineEdit()
            self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.api_key_edit.setPlaceholderText("Paste official API Token")
            form.addRow("Account Label:", self.label_edit)
            form.addRow("API Token:", self.api_key_edit)
        layout.addLayout(form)

        layout.addWidget(QLabel("Permissions:"))
        self._scope_checks: list[tuple[str, QCheckBox]] = []
        for sid, slabel in plugin.available_scopes:
            cb = QCheckBox(f"{slabel}")
            cb.setToolTip(sid)
            cb.setChecked(True)
            layout.addWidget(cb)
            self._scope_checks.append((sid, cb))

        if plugin.limitations_note:
            lim = QLabel(f"Note: {plugin.limitations_note}")
            lim.setWordWrap(True)
            lim.setStyleSheet("color: #8e8e93; font-size: 11px;")
            layout.addWidget(lim)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #3b82f6;")
        layout.addWidget(self.status_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self.connect_btn = QPushButton("Continue in Browser →" if plugin.auth_type == "oauth2" else "Verify & Connect")
        self.connect_btn.setProperty("primary", "true")
        self.connect_btn.clicked.connect(self._do_connect)
        btns.addWidget(self.connect_btn)
        layout.addLayout(btns)

    def _do_connect(self) -> None:
        scopes = [sid for sid, cb in self._scope_checks if cb.isChecked()]
        if not scopes:
            QMessageBox.warning(self, "Permissions Required", "Select at least one permission.")
            return
        self.connect_btn.setEnabled(False)
        self.status_lbl.setText(
            "Opening your browser to sign in…" if self.plugin.auth_type == "oauth2"
            else "Verifying API token…"
        )
        if self.plugin.auth_type == "oauth2":
            coro = self.services.integrations.connect_oauth(
                self.plugin.id, self.client_id.text(), self.client_secret.text(), scopes
            )
        else:
            coro = self.services.integrations.connect_api_key(
                self.plugin.id, self.api_key_edit.text(), self.label_edit.text(), scopes
            )
        fut = self.services.async_loop.submit(coro)

        def poll():
            if not fut.done():
                QTimer.singleShot(150, poll)
                return
            self.connect_btn.setEnabled(True)
            try:
                acc = fut.result()
                QMessageBox.information(self, "Connected", f"{self.plugin.name} connected as {acc.email or acc.label}.")
                self.accept()
            except Exception as exc:
                self.status_lbl.setText("")
                QMessageBox.critical(self, "Connection Failed", str(exc))
        QTimer.singleShot(150, poll)


class IntegrationsPanel(QWidget):
    """Full-size Integrations dashboard with 1-click browser Connect."""

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        t = QLabel("Integrations & Plugins")
        t.setStyleSheet("font-size: 18px; font-weight: 700;")
        sub = QLabel("Click Connect to sign in directly in your browser. Credentials are stored securely in Windows Credential Manager.")
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #8e8e93; font-size: 12px;")
        title_box.addWidget(t)
        title_box.addWidget(sub)
        hdr.addLayout(title_box, 1)

        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self.refresh)
        hdr.addWidget(ref_btn)
        root.addLayout(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(10)
        self.scroll.setWidget(self.list_host)
        root.addWidget(self.scroll, 1)

        self.refresh()

    def refresh(self) -> None:
        while self.list_layout.count():
            it = self.list_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        for plugin in self.services.integrations.list_plugins():
            self.list_layout.addWidget(self._build_card(plugin))
        self.list_layout.addStretch(1)

    def _build_card(self, plugin: IntegrationPlugin) -> QFrame:
        mgr = self.services.integrations
        connected = mgr.is_connected(plugin.id)
        accounts = mgr.accounts(plugin.id)
        active = mgr.active_account(plugin.id)

        card = QFrame()
        card.setStyleSheet("QFrame#IntCard { border: 1px solid #2a2a2e; border-radius: 10px; padding: 12px; }")
        card.setObjectName("IntCard")
        cl = QVBoxLayout(card)
        cl.setSpacing(8)

        top = QHBoxLayout()
        letter, color = SERVICE_BADGES.get(plugin.id, (plugin.name[:1].upper(), "#3b82f6"))
        badge = QLabel(letter)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(36, 36)
        badge.setStyleSheet(f"background-color: {color}; color: #ffffff; font-weight: 700; border-radius: 8px; font-size: 13px;")
        top.addWidget(badge)

        nt = QVBoxLayout()
        nm = QLabel(plugin.name)
        nm.setStyleSheet("font-weight: 700; font-size: 13.5px;")
        cat = QLabel(plugin.category)
        cat.setStyleSheet("color: #8e8e93; font-size: 11px;")
        nt.addWidget(nm)
        nt.addWidget(cat)
        top.addLayout(nt, 1)

        st = QLabel("● Connected" if connected else "○ Disconnected")
        st.setStyleSheet(f"color: {'#22c55e' if connected else '#8e8e93'}; font-size: 11.5px; font-weight: 600;")
        top.addWidget(st)
        cl.addLayout(top)

        desc = QLabel(plugin.description)
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #a1a1aa; font-size: 12px;")
        cl.addWidget(desc)

        if plugin.limitations_note:
            lim = QLabel(plugin.limitations_note)
            lim.setWordWrap(True)
            lim.setStyleSheet("color: #eab308; font-size: 11px;")
            cl.addWidget(lim)

        if accounts:
            arow = QHBoxLayout()
            arow.addWidget(QLabel("Account:"))
            ac = QComboBox()
            for a in accounts:
                ac.addItem(a.email or a.label, a.id)
            if active:
                idx = ac.findData(active.id)
                if idx >= 0:
                    ac.setCurrentIndex(idx)
            ac.currentIndexChanged.connect(lambda _i, c=ac, pid=plugin.id: mgr.set_active_account(pid, c.currentData()))
            arow.addWidget(ac, 1)
            cl.addLayout(arow)

        btns = QHBoxLayout()
        if not connected:
            cbtn = QPushButton("Connect in Browser" if plugin.auth_type == "oauth2" else "Connect")
            cbtn.setProperty("primary", "true")
            cbtn.clicked.connect(lambda _=False, p=plugin: self._connect_one_click(p))
            btns.addWidget(cbtn)
        else:
            tbtn = QPushButton("Test Connection")
            tbtn.clicked.connect(lambda _=False, p=plugin: self._test(p))
            btns.addWidget(tbtn)

            pbtn = QPushButton("Manage Permissions")
            pbtn.clicked.connect(lambda _=False, p=plugin: self._open_dialog(p, False))
            btns.addWidget(pbtn)

            dbtn = QPushButton("Disconnect")
            dbtn.setProperty("danger", "true")
            dbtn.clicked.connect(lambda _=False, p=plugin: self._disconnect(p))
            btns.addWidget(dbtn)
        btns.addStretch(1)
        cl.addLayout(btns)
        return card

    def _connect_one_click(self, plugin: IntegrationPlugin) -> None:
        if plugin.auth_type != "oauth2":
            self._open_dialog(plugin, False)
            return
        cid, csec = self.services.integrations.resolved_oauth_app(plugin.id)
        if not cid:
            # No publisher OAuth Client ID bundled yet -> open one-time setup dialog
            self._open_dialog(plugin, True)
            return
        # 1-Click Direct Browser Login! (No Client ID form shown)
        scopes = [s for s, _ in plugin.available_scopes]
        fut = self.services.async_loop.submit(
            self.services.integrations.connect_oauth(plugin.id, cid, csec, scopes)
        )

        def poll():
            if not fut.done():
                QTimer.singleShot(150, poll)
                return
            try:
                acc = fut.result()
                QMessageBox.information(self, "Connected", f"{plugin.name} connected as {acc.email or acc.label}.")
                self.refresh()
            except Exception as exc:
                QMessageBox.critical(self, "Connection Failed", str(exc))
        QTimer.singleShot(150, poll)

    def _open_dialog(self, plugin: IntegrationPlugin, require_oauth_setup: bool) -> None:
        dlg = _PermissionsDialog(self.services, plugin, require_oauth_setup=require_oauth_setup, parent=self)
        if dlg.exec():
            self.refresh()

    def _disconnect(self, plugin: IntegrationPlugin) -> None:
        if QMessageBox.question(self, "Disconnect", f"Revoke and disconnect {plugin.name}?") != QMessageBox.StandardButton.Yes:
            return
        fut = self.services.async_loop.submit(self.services.integrations.disconnect(plugin.id))

        def poll():
            if not fut.done():
                QTimer.singleShot(100, poll)
                return
            self.refresh()
        QTimer.singleShot(100, poll)

    def _test(self, plugin: IntegrationPlugin) -> None:
        fut = self.services.async_loop.submit(self.services.integrations.test(plugin.id))

        def poll():
            if not fut.done():
                QTimer.singleShot(100, poll)
                return
            try:
                msg = fut.result()
                QMessageBox.information(self, f"{plugin.name} OK", msg)
            except Exception as exc:
                QMessageBox.critical(self, f"{plugin.name} Failed", str(exc))
        QTimer.singleShot(100, poll)
