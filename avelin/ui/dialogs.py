"""Dialogs: Permission Confirmation (with diff) and Unified Settings with Sidebar Categories."""
from __future__ import annotations

import difflib
import json
import logging
import os
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from avelin.app.config import DATA_DIR, DB_PATH, LOG_DIR
from avelin.core.permissions import PermissionRequest
from avelin.providers.base import ProviderConfig
from avelin.providers.registry import PRESETS


class PermissionDialog(QDialog):
    """Modal confirmation dialog for READ / WRITE / DELETE / EXECUTE operations."""

    def __init__(self, req: PermissionRequest, parent=None):
        super().__init__(parent)
        self.req = req
        self.choice = "deny"
        self.setWindowTitle(f"Permission Required — {req.title}")
        self.resize(680, 440 if req.old_text is not None or req.new_text is not None else 300)

        layout = QVBoxLayout(self)
        risk_color = {"high": "#ef4444", "medium": "#eab308", "low": "#3b82f6"}.get(req.risk, "#3b82f6")
        header = QLabel(f"<b>{req.title}</b> &nbsp; <span style='color:{risk_color};'>[{req.risk.upper()} RISK]</span>")
        layout.addWidget(header)

        if req.detail:
            d = QLabel(req.detail)
            d.setWordWrap(True)
            d.setStyleSheet("color: #8e8e93;")
            layout.addWidget(d)

        if req.target:
            t = QPlainTextEdit(req.target)
            t.setReadOnly(True)
            t.setMaximumHeight(90)
            t.setStyleSheet("font-family: Cascadia Code, Consolas, monospace;")
            layout.addWidget(t)

        if req.reasons:
            r = QLabel("Reasons:\n" + "\n".join(f"• {x}" for x in req.reasons))
            r.setWordWrap(True)
            r.setStyleSheet(f"color: {risk_color};")
            layout.addWidget(r)

        if req.old_text is not None or req.new_text is not None:
            diff_lines = list(difflib.unified_diff(
                (req.old_text or "").splitlines(),
                (req.new_text or "").splitlines(),
                fromfile="before", tofile="after", lineterm="", n=3,
            ))
            diff_box = QPlainTextEdit("\n".join(diff_lines) if diff_lines else (req.new_text or "")[:8000])
            diff_box.setReadOnly(True)
            diff_box.setStyleSheet("font-family: Cascadia Code, Consolas, monospace; font-size: 12px;")
            layout.addWidget(diff_box, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        deny = QPushButton("Deny")
        deny.setProperty("danger", "true")
        deny.clicked.connect(lambda: self._pick("deny"))
        btns.addWidget(deny)

        if req.risk == "low":
            sess = QPushButton("Allow for Session")
            sess.clicked.connect(lambda: self._pick("allow_session"))
            btns.addWidget(sess)

        allow = QPushButton("Allow Once")
        allow.setProperty("primary", "true")
        allow.clicked.connect(lambda: self._pick("allow"))
        btns.addWidget(allow)
        layout.addLayout(btns)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class SettingsDialog(QDialog):
    """Unified Settings dialog with left category sidebar."""

    def __init__(self, services, on_applied=None, initial_category: int = 0, parent=None):
        super().__init__(parent)
        self.services = services
        self._on_applied = on_applied
        self._selected_pid: Optional[str] = None
        self.setWindowTitle("AVELIN CODE — Settings")
        self.resize(980, 660)

        root = QVBoxLayout(self)
        body = QHBoxLayout()
        body.setSpacing(12)

        # Left category sidebar
        self.nav_list = QListWidget()
        self.nav_list.setFixedWidth(185)
        categories = [
            "General",
            "Appearance",
            "AI Providers",
            "Models",
            "Agent",
            "Integrations",
            "Build Environment",
            "Terminal",
            "Permissions",
            "Storage",
            "Updates",
            "Advanced",
        ]
        for cat in categories:
            self.nav_list.addItem(cat)
        body.addWidget(self.nav_list)

        # Right stacked pages
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_general_tab())
        self.stack.addWidget(self._build_appearance_tab())
        self.stack.addWidget(self._build_providers_tab())
        self.stack.addWidget(self._build_model_tab())
        self.stack.addWidget(self._build_agent_tab())
        self.stack.addWidget(self._build_integrations_tab())
        self.stack.addWidget(self._build_env_tab())
        self.stack.addWidget(self._build_terminal_tab())
        self.stack.addWidget(self._build_perms_tab())
        self.stack.addWidget(self._build_storage_tab())
        self.updates_panel = self._build_updates_tab()
        self.stack.addWidget(self.updates_panel)
        self.stack.addWidget(self._build_advanced_tab())
        body.addWidget(self.stack, 1)

        self.nav_list.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav_list.setCurrentRow(max(0, min(initial_category, len(categories) - 1)))
        root.addLayout(body, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(cancel_btn)
        save_btn = QPushButton("Save & Apply")
        save_btn.setProperty("primary", "true")
        save_btn.clicked.connect(self._save_and_close)
        bottom.addWidget(save_btn)
        root.addLayout(bottom)

        self._reload_provider_list()

    # ------------------------------------------------------ 1. General
    def _build_general_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        s = self.services.settings
        g = QGroupBox("General")
        f = QFormLayout(g)
        self.gen_lang = QComboBox(); self.gen_lang.addItems(["en", "id"])
        self.gen_lang.setCurrentText(s.get("language", "en"))
        self.gen_startup = QComboBox(); self.gen_startup.addItems(["last_project", "empty"])
        self.gen_startup.setCurrentText(s.get("startup_behavior", "last_project"))
        self.gen_autosave = QCheckBox("Auto-save modified files")
        self.gen_autosave.setChecked(bool(s.get("auto_save", False)))
        f.addRow("Language:", self.gen_lang)
        f.addRow("On Startup:", self.gen_startup)
        f.addRow("", self.gen_autosave)
        l.addWidget(g)
        l.addStretch(1)
        return w

    # ------------------------------------------------------ 2. Appearance
    def _build_appearance_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        s = self.services.settings

        g1 = QGroupBox("Theme & UI")
        f1 = QFormLayout(g1)
        self.app_theme = QComboBox(); self.app_theme.addItems(["dark", "light"])
        self.app_theme.setCurrentText(s.get("theme", "dark"))
        self.app_accent = QComboBox(); self.app_accent.setEditable(True)
        self.app_accent.addItems(["#3b82f6", "#58a6ff", "#8b5cf6", "#10b981", "#f59e0b", "#ef4444"])
        self.app_accent.setCurrentText(s.get("accent_color", "#3b82f6"))
        self.app_density = QComboBox(); self.app_density.addItems(["comfortable", "compact"])
        self.app_density.setCurrentText(s.get("ui_density", "comfortable"))
        self.app_font = QSpinBox(); self.app_font.setRange(10, 24); self.app_font.setValue(int(s.get("font_size", 13)))
        f1.addRow("Theme:", self.app_theme)
        f1.addRow("Accent Color:", self.app_accent)
        f1.addRow("UI Density:", self.app_density)
        f1.addRow("Font Size:", self.app_font)
        l.addWidget(g1)

        g2 = QGroupBox("Editor Appearance")
        f2 = QFormLayout(g2)
        self.ed_font = QLineEdit(s.get("editor_font", "Cascadia Code, Consolas, 'Courier New', monospace"))
        self.ed_wrap = QComboBox(); self.ed_wrap.addItems(["off", "on"])
        self.ed_wrap.setCurrentText(s.get("editor.word_wrap", "off"))
        self.ed_minimap = QCheckBox("Show Minimap")
        self.ed_minimap.setChecked(bool(s.get("editor.minimap", True)))
        self.ed_tab = QSpinBox(); self.ed_tab.setRange(2, 8); self.ed_tab.setValue(int(s.get("editor.tab_size", 4)))
        f2.addRow("Editor Font:", self.ed_font)
        f2.addRow("Word Wrap:", self.ed_wrap)
        f2.addRow("Tab Size:", self.ed_tab)
        f2.addRow("", self.ed_minimap)
        l.addWidget(g2)
        l.addStretch(1)
        return w

    # ------------------------------------------------------ 3. AI Providers
    def _build_providers_tab(self) -> QWidget:
        w = QWidget()
        root = QHBoxLayout(w)

        left = QVBoxLayout()
        left.addWidget(QLabel("Configured Providers:"))
        self.prov_list = QListWidget()
        self.prov_list.currentItemChanged.connect(self._on_prov_selected)
        left.addWidget(self.prov_list, 1)

        add_row = QHBoxLayout()
        self.preset_combo = QComboBox()
        for pid, pdata in PRESETS.items():
            self.preset_combo.addItem(pdata["name"], pid)
        add_row.addWidget(self.preset_combo, 1)
        add_btn = QPushButton("+ Add")
        add_btn.clicked.connect(self._add_provider)
        add_row.addWidget(add_btn)
        left.addLayout(add_row)

        del_btn = QPushButton("Remove Selected")
        del_btn.setProperty("danger", "true")
        del_btn.clicked.connect(self._del_provider)
        left.addWidget(del_btn)
        root.addLayout(left, 1)

        right = QVBoxLayout()
        form = QFormLayout()
        self.p_name = QLineEdit()
        self.p_enabled = QCheckBox("Enabled")

        # API Key Only quick connect row (primary UX for official providers like Gemini, OpenAI, Claude)
        key_row = QHBoxLayout()
        self.p_quick_key = QLineEdit()
        self.p_quick_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.p_quick_key.setPlaceholderText("Paste API Key (saved in Windows Credential Manager)")
        self.p_connect_btn = QPushButton("Connect & Fetch Models")
        self.p_connect_btn.setProperty("primary", "true")
        self.p_connect_btn.clicked.connect(self._quick_connect_provider)
        key_row.addWidget(self.p_quick_key, 1)
        key_row.addWidget(self.p_connect_btn)

        self.p_model = QComboBox(); self.p_model.setEditable(True)
        self.p_model.currentTextChanged.connect(self._update_model_info_label)
        self.p_model_info = QLabel("")
        self.p_model_info.setWordWrap(True)
        self.p_model_info.setStyleSheet("color: #8e8e93; font-size: 11.5px;")

        form.addRow("Provider Name:", self.p_name)
        form.addRow("", self.p_enabled)
        form.addRow("API Key:", key_row)
        form.addRow("Active Model:", self.p_model)
        form.addRow("Model Info:", self.p_model_info)
        right.addLayout(form)

        # Collapsible Advanced Settings (Base URL, Tool Mode, Extra Headers) — hidden by default for official providers
        self.adv_toggle = QCheckBox("Show Advanced Settings (Custom Base URL, Tool Mode, Headers)")
        self.adv_toggle.toggled.connect(lambda v: self.adv_box.setVisible(v))
        right.addWidget(self.adv_toggle)

        self.adv_box = QGroupBox("Advanced Endpoint Settings")
        af = QFormLayout(self.adv_box)
        self.p_base = QLineEdit()
        self.p_tool_mode = QComboBox(); self.p_tool_mode.addItems(["native", "prompt"])
        self.p_headers = QLineEdit()
        self.p_headers.setPlaceholderText('Optional JSON, e.g. {"X-Custom": "val"}')
        af.addRow("Base URL:", self.p_base)
        af.addRow("Tool Mode:", self.p_tool_mode)
        af.addRow("Extra Headers:", self.p_headers)
        self.adv_box.setVisible(False)
        right.addWidget(self.adv_box)

        self.custom_box = QGroupBox("Custom HTTP Endpoint Settings")
        cf = QFormLayout(self.custom_box)
        self.c_url = QLineEdit()
        self.c_method = QComboBox(); self.c_method.addItems(["POST", "PUT"])
        self.c_headers = QLineEdit()
        self.c_body = QPlainTextEdit(); self.c_body.setMaximumHeight(64)
        self.c_resp_path = QLineEdit()
        self.c_models_url = QLineEdit()
        self.c_models_path = QLineEdit()
        cf.addRow("Endpoint URL:", self.c_url)
        cf.addRow("Method:", self.c_method)
        cf.addRow("Headers JSON:", self.c_headers)
        cf.addRow("Body Template:", self.c_body)
        cf.addRow("Response Path:", self.c_resp_path)
        cf.addRow("Models URL:", self.c_models_url)
        cf.addRow("Models Path:", self.c_models_path)
        self.custom_box.setVisible(False)
        right.addWidget(self.custom_box)

        acts = QHBoxLayout()
        save_p = QPushButton("Save Provider")
        save_p.clicked.connect(self._save_current_provider)
        acts.addWidget(save_p)
        fetch_btn = QPushButton("Refresh Models"); fetch_btn.clicked.connect(self._fetch_models)
        acts.addWidget(fetch_btn)
        test_btn = QPushButton("Test Connection"); test_btn.clicked.connect(self._test_connection)
        acts.addWidget(test_btn)
        right.addLayout(acts)

        kbox = QGroupBox(f"API Keys ({self.services.secrets.backend_name})")
        kl = QVBoxLayout(kbox)
        self.keys_list = QListWidget(); self.keys_list.setMaximumHeight(90)
        kl.addWidget(self.keys_list)
        kbtns = QHBoxLayout()
        add_k = QPushButton("+ Add Key"); add_k.clicked.connect(self._add_key); kbtns.addWidget(add_k)
        act_k = QPushButton("Set Active"); act_k.clicked.connect(self._activate_key); kbtns.addWidget(act_k)
        del_k = QPushButton("Delete Key"); del_k.clicked.connect(self._delete_key); kbtns.addWidget(del_k)
        kl.addLayout(kbtns)
        right.addWidget(kbox)

        fbox = QGroupBox("Provider Fallback Chain")
        fl = QVBoxLayout(fbox)
        self.fb_list = QListWidget(); self.fb_list.setMaximumHeight(85)
        fl.addWidget(self.fb_list)
        fb_btns = QHBoxLayout()
        add_fb = QPushButton("+ Add Fallback"); add_fb.clicked.connect(self._add_fallback); fb_btns.addWidget(add_fb)
        rem_fb = QPushButton("Remove Selected"); rem_fb.clicked.connect(self._remove_fallback); fb_btns.addWidget(rem_fb)
        fl.addLayout(fb_btns)
        right.addWidget(fbox)

        root.addLayout(right, 2)
        self._refresh_fallbacks()
        return w

    # ------------------------------------------------------ 4. Model Settings
    def _build_model_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        s = self.services.settings
        g = QGroupBox("Active Model & Generation Parameters")
        f = QFormLayout(g)

        self.mod_provider = QComboBox()
        for p in self.services.providers.list():
            self.mod_provider.addItem(p.name, p.id)
        idx = self.mod_provider.findData(s.get("agent.active_provider", ""))
        if idx >= 0:
            self.mod_provider.setCurrentIndex(idx)
        self.mod_model = QLineEdit(s.get("agent.active_model", ""))
        self.ag_temp = QDoubleSpinBox(); self.ag_temp.setRange(0.0, 2.0); self.ag_temp.setSingleStep(0.1)
        self.ag_temp.setValue(float(s.get("agent.temperature", 0.2)))
        self.ag_tokens = QSpinBox(); self.ag_tokens.setRange(256, 65536)
        self.ag_tokens.setValue(int(s.get("agent.max_output_tokens", 8192)))
        self.ag_ctx = QSpinBox(); self.ag_ctx.setRange(20_000, 2_000_000); self.ag_ctx.setSingleStep(20_000)
        self.ag_ctx.setValue(int(s.get("agent.context_char_budget", 400_000)))
        self.ag_attach_kb = QSpinBox(); self.ag_attach_kb.setRange(16, 4096); self.ag_attach_kb.setSingleStep(32)
        self.ag_attach_kb.setValue(int(s.get("agent.max_attachment_kb", 256)))

        f.addRow("Default Provider:", self.mod_provider)
        f.addRow("Default Model ID:", self.mod_model)
        f.addRow("Temperature:", self.ag_temp)
        f.addRow("Max Output Tokens:", self.ag_tokens)
        f.addRow("Context Window (chars):", self.ag_ctx)
        f.addRow("Max Attachment Size (KB):", self.ag_attach_kb)
        l.addWidget(g)
        l.addStretch(1)
        return w

    # ------------------------------------------------------ 5. Agent
    def _build_agent_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        s = self.services.settings

        f = QFormLayout()
        self.ag_multi = QCheckBox("Enable Multi-Agent System (Manager, Coder, Debugger, Reviewer)")
        self.ag_multi.setChecked(bool(s.get("agent.multi_agent", False)))
        self.ag_parallel = QCheckBox("Run non-conflicting tasks in parallel (different files only)")
        self.ag_parallel.setChecked(bool(s.get("agent.parallel_tasks", False)))
        self.ag_auto_verify = QCheckBox("Automatic verification after code changes")
        self.ag_auto_verify.setChecked(bool(s.get("agent.auto_verify", True)))
        self.ag_steps = QSpinBox(); self.ag_steps.setRange(5, 200); self.ag_steps.setValue(int(s.get("agent.max_steps", 40)))
        f.addRow("", self.ag_multi)
        f.addRow("", self.ag_parallel)
        f.addRow("", self.ag_auto_verify)
        f.addRow("Max Steps per Run:", self.ag_steps)
        layout.addLayout(f)

        rbox = QGroupBox("Agent Role Model Overrides (optional)")
        rf = QFormLayout(rbox)
        self._role_inputs: dict[str, tuple[QComboBox, QLineEdit]] = {}
        provs = [("", "(Use Active Default)")] + [(p.id, p.name) for p in self.services.providers.list()]
        for role in ("manager", "coder", "debugger", "reviewer"):
            row = QHBoxLayout()
            pc = QComboBox()
            for pid, pname in provs:
                pc.addItem(pname, pid)
            cur_pid = s.get(f"agent.roles.{role}.provider", "")
            idx = pc.findData(cur_pid)
            if idx >= 0:
                pc.setCurrentIndex(idx)
            me = QLineEdit(s.get(f"agent.roles.{role}.model", ""))
            me.setPlaceholderText("Model ID (optional)")
            row.addWidget(pc, 1); row.addWidget(me, 1)
            rf.addRow(f"{role.capitalize()}:", row)
            self._role_inputs[role] = (pc, me)
        layout.addWidget(rbox)

        layout.addWidget(QLabel("Custom System Instructions / Task Planning Rules:"))
        self.ag_custom = QPlainTextEdit(s.get("agent.custom_instructions", ""))
        layout.addWidget(self.ag_custom, 1)
        return w

    # ------------------------------------------------------ 6. Integrations (summary)
    def _build_integrations_tab(self) -> QWidget:
        from avelin.ui.integrations_panel import IntegrationsPanel
        return IntegrationsPanel(self.services, self)

    # ------------------------------------------------------ 7. Build Environment (summary)
    def _build_env_tab(self) -> QWidget:
        from avelin.ui.build_studio_panel import BuildStudioPanel
        bs = BuildStudioPanel(self.services, self)
        bs.tabs.setCurrentIndex(3)
        return bs

    # ------------------------------------------------------ 8. Terminal
    def _build_terminal_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        s = self.services.settings
        g = QGroupBox("Integrated Windows Terminal (ConPTY)")
        f = QFormLayout(g)
        self.app_shell = QComboBox(); self.app_shell.addItems(["powershell", "cmd", "pwsh", "bash"])
        self.app_shell.setCurrentText(s.get("default_shell", "powershell"))
        self.term_font = QSpinBox(); self.term_font.setRange(9, 24)
        self.term_font.setValue(int(s.get("terminal_font_size", 13)))
        self.term_cwd = QLineEdit(s.get("terminal_cwd", ""))
        self.term_cwd.setPlaceholderText("Leave blank to use active project folder")
        self.app_bash = QLineEdit(s.get("git_bash_path", ""))
        self.app_bash.setPlaceholderText("Optional: C:\\Program Files\\Git\\bin\\bash.exe")
        self.ag_timeout = QSpinBox(); self.ag_timeout.setRange(10, 3600)
        self.ag_timeout.setValue(int(s.get("agent.command_timeout", 300)))

        f.addRow("Default Shell:", self.app_shell)
        f.addRow("Terminal Font Size:", self.term_font)
        f.addRow("Default Working Directory:", self.term_cwd)
        f.addRow("Git Bash Path:", self.app_bash)
        f.addRow("Agent Command Timeout (s):", self.ag_timeout)
        l.addWidget(g)
        l.addStretch(1)
        return w

    # ------------------------------------------------------ 7. Permissions
    def _build_perms_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        s = self.services.settings

        f = QFormLayout()
        self.perm_read = QComboBox(); self.perm_read.addItems(["allow", "ask", "deny"])
        self.perm_read.setCurrentText(s.get("permissions.read", "allow"))
        self.perm_write = QComboBox(); self.perm_write.addItems(["allow", "ask", "deny"])
        self.perm_write.setCurrentText(s.get("permissions.write", "ask"))
        self.perm_exec = QComboBox(); self.perm_exec.addItems(["allow", "ask", "deny"])
        self.perm_exec.setCurrentText(s.get("permissions.execute", "ask"))
        f.addRow("File Read:", self.perm_read)
        f.addRow("File Write:", self.perm_write)
        f.addRow("Terminal Execution:", self.perm_exec)
        layout.addLayout(f)

        self.perm_del = QCheckBox("Always confirm file/directory deletion")
        self.perm_del.setChecked(bool(s.get("permissions.always_confirm_delete", True)))
        self.perm_prot = QCheckBox("Always confirm modifying protected Windows system paths")
        self.perm_prot.setChecked(bool(s.get("permissions.always_confirm_protected", True)))
        self.perm_dang = QCheckBox("Always confirm dangerous/administrative/registry commands")
        self.perm_dang.setChecked(bool(s.get("permissions.always_confirm_dangerous", True)))
        layout.addWidget(self.perm_del)
        layout.addWidget(self.perm_prot)
        layout.addWidget(self.perm_dang)

        layout.addWidget(QLabel("Allowed Roots (empty = full access to all Windows drives):"))
        self.roots_list = QListWidget()
        for r in s.get("permissions.allowed_roots", []) or []:
            self.roots_list.addItem(r)
        layout.addWidget(self.roots_list, 1)

        rbtns = QHBoxLayout()
        add_r = QPushButton("+ Add Folder"); add_r.clicked.connect(self._add_root); rbtns.addWidget(add_r)
        rem_r = QPushButton("Remove Selected")
        rem_r.clicked.connect(lambda: self.roots_list.takeItem(self.roots_list.currentRow()))
        rbtns.addWidget(rem_r)
        rst = QPushButton("Reset Session Approvals")
        rst.clicked.connect(self.services.permissions.reset_session)
        rbtns.addWidget(rst)
        layout.addLayout(rbtns)
        return w

    # ------------------------------------------------------ 8. Storage
    def _build_storage_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        g = QGroupBox("Local Storage & Database")
        f = QFormLayout(g)
        stats = self.services.db.stats()
        db_size = os.path.getsize(DB_PATH) if DB_PATH.exists() else 0
        f.addRow("Data Directory:", QLabel(str(DATA_DIR)))
        f.addRow("SQLite Database:", QLabel(f"{DB_PATH} ({db_size / 1024:.1f} KB)"))
        f.addRow("Conversations:", QLabel(str(stats["conversations"])))
        f.addRow("Messages:", QLabel(str(stats["messages"])))
        f.addRow("File Changes:", QLabel(str(stats["file_changes"])))
        f.addRow("Execution Logs:", QLabel(str(stats["logs"])))
        l.addWidget(g)

        btns = QHBoxLayout()
        open_data = QPushButton("Open Data Folder")
        open_data.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR))))
        btns.addWidget(open_data)

        clr_clip = QPushButton("Clear Pasted Image Cache")
        clr_clip.clicked.connect(self._clear_clipboard_cache)
        btns.addWidget(clr_clip)
        btns.addStretch(1)
        l.addLayout(btns)
        l.addStretch(1)
        return w

    def _clear_clipboard_cache(self) -> None:
        clip_dir = DATA_DIR / "clipboard_images"
        removed = 0
        if clip_dir.exists():
            for p in clip_dir.iterdir():
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        QMessageBox.information(self, "Cache Cleared", f"Removed {removed} cached clipboard image(s).")

    # ------------------------------------------------------ 11. Updates
    def _build_updates_tab(self) -> QWidget:
        from avelin.ui.updates_panel import UpdatesPanel
        p = UpdatesPanel(self.services, self)
        p.install_requested.connect(self.accept)
        return p

    # ------------------------------------------------------ 12. Advanced
    def _build_advanced_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        s = self.services.settings

        g = QGroupBox("Diagnostics, Storage & Debug")
        f = QFormLayout(g)
        self.adv_debug = QCheckBox("Enable Debug Mode (verbose logging)")
        self.adv_debug.setChecked(bool(s.get("debug_mode", False)))
        f.addRow("", self.adv_debug)
        f.addRow("Data Directory:", QLabel(str(DATA_DIR)))
        f.addRow("SQLite Database:", QLabel(str(DB_PATH)))
        f.addRow("Logs Directory:", QLabel(str(LOG_DIR)))
        l.addWidget(g)

        btns = QHBoxLayout()
        open_logs = QPushButton("Open Logs Folder")
        open_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_DIR))))
        btns.addWidget(open_logs)

        clr_logs = QPushButton("Clear Execution Logs")
        clr_logs.clicked.connect(lambda: (self.services.db.clear_log(), QMessageBox.information(self, "Logs", "Execution logs cleared.")))
        btns.addWidget(clr_logs)
        btns.addStretch(1)
        l.addLayout(btns)
        l.addStretch(1)
        return w

    # ------------------------------------------------------ Provider helpers
    def _reload_provider_list(self) -> None:
        self.prov_list.clear()
        for p in self.services.providers.list():
            if p.id == "vps-llm":
                continue  # Built-in free models stay hidden from Settings; selectable in chat Model Switcher
            status = "✓" if (not p.requires_key or self.services.providers.get_key(p.id)) else "!"
            it = QListWidgetItem(f"[{status}] {p.name} ({p.protocol})")
            it.setData(Qt.ItemDataRole.UserRole, p.id)
            self.prov_list.addItem(it)
            if p.id == self._selected_pid:
                self.prov_list.setCurrentItem(it)
        if self.prov_list.count() > 0 and self.prov_list.currentRow() < 0:
            self.prov_list.setCurrentRow(0)

    def _on_prov_selected(self, cur, _prev) -> None:
        if not cur:
            self._selected_pid = None
            return
        pid = cur.data(Qt.ItemDataRole.UserRole)
        self._selected_pid = pid
        cfg = self.services.providers.get(pid)
        if not cfg:
            return
        self.p_name.setText(cfg.name)
        self.p_enabled.setChecked(cfg.enabled)
        self.p_base.setText(cfg.base_url)
        existing_key = self.services.providers.get_key(cfg.id) or ""
        self.p_quick_key.setText("")
        self.p_quick_key.setPlaceholderText(
            f"Saved ({self.services.providers.mask(existing_key)}) — paste new key to replace"
            if existing_key else "Paste API Key (saved securely in Windows Credential Manager)"
        )
        preset_info = PRESETS.get(cfg.preset, {})
        is_official = bool(preset_info.get("official_endpoint", False))
        self.adv_toggle.setChecked(not is_official)
        self.adv_box.setVisible(not is_official)

        self.p_model.blockSignals(True)
        self.p_model.clear()
        self.p_model.addItems(cfg.models or [])
        self.p_model.setCurrentText(cfg.default_model)
        self.p_model.blockSignals(False)
        self._update_model_info_label(cfg.default_model)
        self.p_tool_mode.setCurrentText(cfg.tool_mode)
        self.p_headers.setText(json.dumps(cfg.extra_headers) if cfg.extra_headers else "")

        is_custom = cfg.protocol == "custom_http"
        self.custom_box.setVisible(is_custom)
        if is_custom:
            c = cfg.custom or {}
            self.c_url.setText(c.get("url", cfg.base_url))
            self.c_method.setCurrentText(c.get("method", "POST"))
            self.c_headers.setText(c.get("headers", '{"Content-Type": "application/json", "Authorization": "Bearer {{api_key}}"}'))
            self.c_body.setPlainText(c.get("body_template", ""))
            self.c_resp_path.setText(c.get("response_path", "choices.0.message.content"))
            self.c_models_url.setText(c.get("models_url", ""))
            self.c_models_path.setText(c.get("models_path", "data"))
        self._refresh_keys(cfg)

    def _refresh_keys(self, cfg: ProviderConfig) -> None:
        self.keys_list.clear()
        for lbl in cfg.key_labels:
            val = self.services.providers.get_key(cfg.id, lbl)
            masked = self.services.providers.mask(val)
            mark = "★ " if lbl == cfg.active_key else "  "
            it = QListWidgetItem(f"{mark}{lbl}: {masked}")
            it.setData(Qt.ItemDataRole.UserRole, lbl)
            self.keys_list.addItem(it)

    def _add_provider(self) -> None:
        preset = self.preset_combo.currentData()
        cfg = self.services.providers.create_from_preset(preset)
        self._selected_pid = cfg.id
        self._reload_provider_list()

    def _del_provider(self) -> None:
        if not self._selected_pid:
            return
        if QMessageBox.question(self, "Remove Provider", "Delete this provider and its API keys?") == QMessageBox.StandardButton.Yes:
            self.services.providers.delete(self._selected_pid)
            self._selected_pid = None
            self._reload_provider_list()

    def _save_current_provider(self) -> Optional[ProviderConfig]:
        if not self._selected_pid:
            return None
        cfg = self.services.providers.get(self._selected_pid)
        if not cfg:
            return None
        cfg.name = self.p_name.text().strip() or cfg.name
        cfg.enabled = self.p_enabled.isChecked()
        cfg.base_url = self.p_base.text().strip()
        cfg.default_model = self.p_model.currentText().strip()
        if cfg.default_model and cfg.default_model not in cfg.models:
            cfg.models.insert(0, cfg.default_model)
        cfg.tool_mode = self.p_tool_mode.currentText()
        hdr_txt = self.p_headers.text().strip()
        if hdr_txt:
            try:
                cfg.extra_headers = json.loads(hdr_txt)
            except json.JSONDecodeError as exc:
                QMessageBox.warning(self, "Invalid JSON", f"Extra headers JSON is invalid: {exc}")
                return None
        else:
            cfg.extra_headers = {}
        if cfg.protocol == "custom_http":
            cfg.custom = {
                "url": self.c_url.text().strip(),
                "method": self.c_method.currentText(),
                "headers": self.c_headers.text().strip(),
                "body_template": self.c_body.toPlainText().strip(),
                "response_path": self.c_resp_path.text().strip(),
                "models_url": self.c_models_url.text().strip(),
                "models_path": self.c_models_path.text().strip(),
            }
        self.services.providers.update(cfg)
        qkey = self.p_quick_key.text().strip()
        if qkey:
            self.services.providers.set_key(cfg.id, "default", qkey, make_active=True)
            self.p_quick_key.clear()
        self._reload_provider_list()
        return cfg

    def _add_key(self) -> None:
        if not self._selected_pid:
            return
        label, ok = QInputDialog.getText(self, "API Key Label", "Label (e.g. default, work):", text="default")
        if not ok or not label.strip():
            return
        val, ok = QInputDialog.getText(self, "API Key Value", f"Enter API key for '{label.strip()}':",
                                       QLineEdit.EchoMode.Password)
        if ok and val.strip():
            self.services.providers.set_key(self._selected_pid, label.strip(), val.strip(), make_active=True)
            cfg = self.services.providers.get(self._selected_pid)
            if cfg:
                self._refresh_keys(cfg)
            self._reload_provider_list()

    def _activate_key(self) -> None:
        it = self.keys_list.currentItem()
        if not it or not self._selected_pid:
            return
        cfg = self.services.providers.get(self._selected_pid)
        if cfg:
            cfg.active_key = it.data(Qt.ItemDataRole.UserRole)
            self.services.providers.update(cfg)
            self._refresh_keys(cfg)

    def _delete_key(self) -> None:
        it = self.keys_list.currentItem()
        if not it or not self._selected_pid:
            return
        self.services.providers.remove_key(self._selected_pid, it.data(Qt.ItemDataRole.UserRole))
        cfg = self.services.providers.get(self._selected_pid)
        if cfg:
            self._refresh_keys(cfg)
        self._reload_provider_list()

    def _update_model_info_label(self, model_id: str) -> None:
        if not self._selected_pid:
            self.p_model_info.setText("")
            return
        cfg = self.services.providers.get(self._selected_pid)
        if not cfg:
            return
        det = (cfg.model_details or {}).get(model_id.strip())
        if not det:
            self.p_model_info.setText(f"{len(cfg.models or [])} model(s) cached. Click 'Refresh Models' for live discovery.")
            return
        caps = []
        if det.get("supports_text"): caps.append("Text")
        if det.get("supports_vision"): caps.append("Vision")
        if det.get("supports_tools"): caps.append("Tools")
        lim = f" • In:{det['input_limit']:,} Out:{det['output_limit']:,}" if det.get("input_limit") else ""
        avail = "Available" if det.get("available", True) else "Unavailable"
        self.p_model_info.setText(f"{det.get('display_name', model_id)} • {', '.join(caps)}{lim} • {avail}")

    def _quick_connect_provider(self) -> None:
        if not self._selected_pid:
            return
        key_val = self.p_quick_key.text().strip()
        if key_val:
            self.services.providers.set_key(self._selected_pid, "default", key_val, make_active=True)
            self.p_quick_key.clear()
            self._newly_connected_pid = self._selected_pid
        self._fetch_models()

    def _fetch_models(self) -> None:
        cfg = self._save_current_provider()
        if not cfg:
            return
        fut = self.services.async_loop.submit(self.services.providers.list_models_detailed(cfg.id))

        def check():
            if not fut.done():
                QTimer.singleShot(100, check)
                return
            try:
                infos = fut.result()
                models = [m.id for m in infos]
                self.p_model.clear()
                self.p_model.addItems(models)
                if cfg.default_model:
                    self.p_model.setCurrentText(cfg.default_model)
                elif models:
                    self.p_model.setCurrentText(models[0])
                chosen = self.p_model.currentText().strip() or (models[0] if models else "")
                if chosen:
                    self.services.settings.set("agent.active_provider", cfg.id, save=False)
                    self.services.settings.set("agent.active_model", chosen, save=True)
                    idx = self.mod_provider.findData(cfg.id)
                    if idx >= 0:
                        self.mod_provider.setCurrentIndex(idx)
                    self.mod_model.setText(chosen)
                self._update_model_info_label(self.p_model.currentText())
                self._refresh_keys(cfg)
                self._reload_provider_list()
                QMessageBox.information(self, "Models Discovered", f"Connected & activated {cfg.name} ({len(models)} models discovered).")
            except Exception as exc:
                QMessageBox.warning(self, "Fetch Models Failed", str(exc))
        QTimer.singleShot(100, check)

    def _test_connection(self) -> None:
        cfg = self._save_current_provider()
        if not cfg:
            return
        model = self.p_model.currentText().strip() or cfg.default_model
        fut = self.services.async_loop.submit(self.services.providers.test(cfg.id, model))

        def check():
            if not fut.done():
                QTimer.singleShot(100, check)
                return
            try:
                reply = fut.result()
                QMessageBox.information(self, "Connection OK", f"{cfg.name} ({model}) replied:\n{reply}")
            except Exception as exc:
                QMessageBox.critical(self, "Connection Failed", str(exc))
        QTimer.singleShot(100, check)

    def _refresh_fallbacks(self) -> None:
        self.fb_list.clear()
        for fb in self.services.settings.get("agent.fallback_providers", []) or []:
            pid = fb.get("provider", "")
            cfg = self.services.providers.get(pid)
            pname = cfg.name if cfg else pid
            it = QListWidgetItem(f"{pname} / {fb.get('model', '')}")
            it.setData(Qt.ItemDataRole.UserRole, fb)
            self.fb_list.addItem(it)

    def _add_fallback(self) -> None:
        provs = self.services.providers.list()
        if not provs:
            return
        names = [f"{p.name} ({p.id})" for p in provs]
        choice, ok = QInputDialog.getItem(self, "Fallback Provider", "Select provider:", names, 0, False)
        if not ok:
            return
        p = provs[names.index(choice)]
        model, ok = QInputDialog.getText(self, "Fallback Model", "Model ID:", text=p.default_model)
        if ok and model.strip():
            fbs = self.services.settings.get("agent.fallback_providers", []) or []
            fbs.append({"provider": p.id, "model": model.strip()})
            self.services.settings.set("agent.fallback_providers", fbs)
            self._refresh_fallbacks()

    def _remove_fallback(self) -> None:
        row = self.fb_list.currentRow()
        if row < 0:
            return
        fbs = self.services.settings.get("agent.fallback_providers", []) or []
        if row < len(fbs):
            fbs.pop(row)
            self.services.settings.set("agent.fallback_providers", fbs)
            self._refresh_fallbacks()

    def _add_root(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Add Allowed Root Folder")
        if d:
            self.roots_list.addItem(d)

    def _save_and_close(self) -> None:
        key_just_entered = bool(self._selected_pid and self.p_quick_key.text().strip())
        saved_cfg = self._save_current_provider()
        s = self.services.settings
        if key_just_entered and saved_cfg:
            chosen_m = saved_cfg.default_model or (saved_cfg.models[0] if saved_cfg.models else "")
            s.set("agent.active_provider", saved_cfg.id, save=False)
            if chosen_m:
                s.set("agent.active_model", chosen_m, save=False)
            idx = self.mod_provider.findData(saved_cfg.id)
            if idx >= 0:
                self.mod_provider.setCurrentIndex(idx)
            if chosen_m:
                self.mod_model.setText(chosen_m)
        s.set("language", self.gen_lang.currentText(), save=False)
        s.set("startup_behavior", self.gen_startup.currentText(), save=False)
        s.set("auto_save", self.gen_autosave.isChecked(), save=False)

        s.set("theme", self.app_theme.currentText(), save=False)
        s.set("accent_color", self.app_accent.currentText().strip() or "#3b82f6", save=False)
        s.set("ui_density", self.app_density.currentText(), save=False)
        s.set("font_size", self.app_font.value(), save=False)
        s.set("editor_font", self.ed_font.text().strip(), save=False)
        s.set("editor", {
            "word_wrap": self.ed_wrap.currentText(),
            "minimap": self.ed_minimap.isChecked(),
            "tab_size": self.ed_tab.value(),
        }, save=False)

        if self.mod_provider.currentData():
            s.set("agent.active_provider", self.mod_provider.currentData(), save=False)
        if self.mod_model.text().strip():
            s.set("agent.active_model", self.mod_model.text().strip(), save=False)
        s.set("agent.temperature", self.ag_temp.value(), save=False)
        s.set("agent.max_output_tokens", self.ag_tokens.value(), save=False)
        s.set("agent.context_char_budget", self.ag_ctx.value(), save=False)
        s.set("agent.max_attachment_kb", self.ag_attach_kb.value(), save=False)

        s.set("agent.multi_agent", self.ag_multi.isChecked(), save=False)
        s.set("agent.parallel_tasks", self.ag_parallel.isChecked(), save=False)
        s.set("agent.auto_verify", self.ag_auto_verify.isChecked(), save=False)
        s.set("agent.max_steps", self.ag_steps.value(), save=False)
        s.set("agent.custom_instructions", self.ag_custom.toPlainText(), save=False)
        for role, (pc, me) in self._role_inputs.items():
            s.set(f"agent.roles.{role}", {"provider": pc.currentData() or "", "model": me.text().strip()}, save=False)

        s.set("default_shell", self.app_shell.currentText(), save=False)
        s.set("terminal_font_size", self.term_font.value(), save=False)
        s.set("terminal_cwd", self.term_cwd.text().strip(), save=False)
        s.set("git_bash_path", self.app_bash.text().strip(), save=False)
        s.set("agent.command_timeout", self.ag_timeout.value(), save=False)

        s.set("permissions.read", self.perm_read.currentText(), save=False)
        s.set("permissions.write", self.perm_write.currentText(), save=False)
        s.set("permissions.execute", self.perm_exec.currentText(), save=False)
        s.set("permissions.always_confirm_delete", self.perm_del.isChecked(), save=False)
        s.set("permissions.always_confirm_protected", self.perm_prot.isChecked(), save=False)
        s.set("permissions.always_confirm_dangerous", self.perm_dang.isChecked(), save=False)
        roots = [self.roots_list.item(i).text() for i in range(self.roots_list.count())]
        s.set("permissions.allowed_roots", roots, save=False)

        self.updates_panel.save_preferences()
        debug = self.adv_debug.isChecked()
        s.set("debug_mode", debug, save=True)
        logging.getLogger().setLevel(logging.DEBUG if debug else logging.INFO)

        if self._on_applied:
            self._on_applied()
        self.accept()
