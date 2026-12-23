"""Antigravity-style Unified AI Agent Panel (Chat, Inline Approvals, Progress, Diffs & Composer)."""
from __future__ import annotations

import difflib
import json
import os
import time

from PySide6.QtCore import Qt, QMimeData, QObject, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QGuiApplication, QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QPlainTextEdit, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from avelin.app.config import DATA_DIR
from avelin.agent.attachments import build_attachment_context, describe_attachment
from avelin.core.permissions import PermissionRequest
from avelin.ui.folder_picker import FolderFilesDialog
from avelin.ui.icons import lucide_icon
from avelin.ui.theme import palette
from avelin.ui.web_bridge import create_web_view


class _ChatBridge(QObject):
    permission_resolved = Signal(str, str)
    diff_requested = Signal(int)
    retry_requested = Signal()

    @Slot(str)
    def copyText(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    @Slot(str, str)
    def resolvePermission(self, req_id: str, choice: str) -> None:
        self.permission_resolved.emit(req_id, choice)

    @Slot(int)
    def openFileChangeDiff(self, change_id: int) -> None:
        self.diff_requested.emit(change_id)

    @Slot()
    def retryLast(self) -> None:
        self.retry_requested.emit()


class _PromptInput(QPlainTextEdit):
    submit_requested = Signal()
    files_dropped = Signal(list)
    image_pasted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        return source.hasImage() or source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        if source.hasImage():
            img = source.imageData()
            if img is not None:
                clip_dir = DATA_DIR / "clipboard_images"
                clip_dir.mkdir(parents=True, exist_ok=True)
                path = clip_dir / f"paste_{int(time.time() * 1000)}.png"
                QPixmap.fromImage(img).save(str(path), "PNG")
                self.image_pasted.emit(str(path))
                return
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
                return
        super().insertFromMimeData(source)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class _ModelPickerDialog(QDialog):
    """Unified searchable Model Switcher across user API providers + built-in Free Models."""

    def __init__(self, entries: list[tuple[str, str, str]], current_pid: str, current_model: str, parent=None):
        super().__init__(parent)
        self.selected_provider = current_pid
        self.selected_model = current_model
        self._entries = entries  # list of (provider_id, provider_label, model_id)
        self.setWindowTitle(f"Switch Model ({len(entries)} available)")
        self.resize(460, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {len(entries)} models or provider (e.g. gemini, gpt, claude, free)…")
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.itemClicked.connect(self._pick)
        self.list.itemDoubleClicked.connect(self._pick)
        layout.addWidget(self.list, 1)

        self._populate("")
        self.search.setFocus()

    def _populate(self, query: str) -> None:
        self.list.clear()
        q = query.strip().lower()
        last_group = None
        for pid, plabel, m in self._entries:
            if q and (q not in m.lower() and q not in plabel.lower() and q not in pid.lower()):
                continue
            if plabel != last_group:
                hdr = QListWidgetItem(f"── {plabel} ──")
                hdr.setFlags(Qt.ItemFlag.NoItemFlags)
                hdr.setForeground(QColor("#38bdf8"))
                self.list.addItem(hdr)
                last_group = plabel
            active = (pid == self.selected_provider and m == self.selected_model)
            it = QListWidgetItem(("✓  " if active else "    ") + m)
            it.setData(Qt.ItemDataRole.UserRole, (pid, m))
            self.list.addItem(it)
            if active:
                self.list.setCurrentItem(it)

    def _filter(self, q: str) -> None:
        self._populate(q)

    def _pick(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not data:
            return
        self.selected_provider, self.selected_model = data
        self.accept()


class ChatPanel(QWidget):
    send_message = Signal(str, str, list)          # display_text, full_prompt, images
    stop_requested = Signal()
    new_chat_requested = Signal()
    conversation_selected = Signal(int)
    open_settings_requested = Signal()
    open_project_requested = Signal()
    focus_mode_toggled = Signal()
    permission_resolved = Signal(str, str)         # req_id, choice
    open_file_change_diff = Signal(int)            # change_id
    retry_requested = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._busy = False
        self._ready = False
        self._pending_js: list[str] = []
        self._cwd = services.settings.get("last_project") or os.getcwd()
        self._attachments: list[str] = []
        # 60fps delta batching buffers (prevents Qt->Chromium IPC flood during fast token streams)
        self._buf_text: dict[str, str] = {}
        self._buf_reason: dict[str, str] = {}
        self._buf_tool_arg: dict[tuple[str, int, str], str] = {}
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(16)
        self._flush_timer.timeout.connect(self._flush_deltas)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Compact Antigravity Agent Header
        hdr = QFrame()
        hdr.setStyleSheet("border-bottom: 1px solid #2a2a2e;")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(10, 6, 8, 6)
        hl.setSpacing(6)

        title = QLabel("Agent")
        title.setStyleSheet("font-weight: 700; font-size: 13px;")
        hl.addWidget(title)

        self.conn_btn = QPushButton("● Ready")
        self.conn_btn.setToolTip("Click to test active AI model connection")
        self.conn_btn.setStyleSheet("font-size: 11px; padding: 2px 7px; border-radius: 10px;")
        self.conn_btn.clicked.connect(self._test_active_connection)
        hl.addWidget(self.conn_btn)
        hl.addStretch(1)

        self.btn_new_chat = QToolButton()
        self.btn_new_chat.setObjectName("IconBtn")
        self.btn_new_chat.setIconSize(QSize(15, 15))
        self.btn_new_chat.setToolTip("New Chat (Ctrl+L)")
        self.btn_new_chat.clicked.connect(self.new_chat_requested.emit)
        hl.addWidget(self.btn_new_chat)

        self.btn_history = QToolButton()
        self.btn_history.setObjectName("IconBtn")
        self.btn_history.setIconSize(QSize(15, 15))
        self.btn_history.setToolTip("Past Chats in this Project")
        self.btn_history.clicked.connect(self._show_history_menu)
        hl.addWidget(self.btn_history)

        self.btn_focus = QToolButton()
        self.btn_focus.setObjectName("IconBtn")
        self.btn_focus.setIconSize(QSize(15, 15))
        self.btn_focus.setToolTip("Toggle Agent Focus Mode (Expand / Split)")
        self.btn_focus.clicked.connect(self.focus_mode_toggled.emit)
        hl.addWidget(self.btn_focus)

        self.btn_settings = QToolButton()
        self.btn_settings.setObjectName("IconBtn")
        self.btn_settings.setIconSize(QSize(15, 15))
        self.btn_settings.setToolTip("AI Provider & Model Settings")
        self.btn_settings.clicked.connect(self.open_settings_requested.emit)
        hl.addWidget(self.btn_settings)

        layout.addWidget(hdr)

        # Chat WebEngineView
        theme = self.services.settings.get("theme", "dark")
        bg = palette(theme)["bg"]
        self.bridge = _ChatBridge(self)
        self.bridge.permission_resolved.connect(self.permission_resolved.emit)
        self.bridge.diff_requested.connect(self.open_file_change_diff.emit)
        self.bridge.retry_requested.connect(self.retry_requested.emit)
        self.web, self._channel = create_web_view("chat.html", self.bridge, self, bg_color=bg)
        self.web.loadFinished.connect(self._on_loaded)
        layout.addWidget(self.web, 1)

        # Bottom Composer Card (Antigravity-style)
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(8, 6, 8, 8)
        ol.setSpacing(0)

        card = QFrame()
        card.setStyleSheet("QFrame#ComposerCard { border: 1px solid #2a2a2e; border-radius: 10px; }")
        card.setObjectName("ComposerCard")
        bottom = QVBoxLayout(card)
        bottom.setContentsMargins(8, 6, 8, 8)
        bottom.setSpacing(6)

        # Top row of composer: workspace badge + attachment chips
        ctx_bar = QHBoxLayout()
        ctx_bar.setSpacing(6)

        self.workspace_btn = QPushButton(os.path.basename(self._cwd) or self._cwd)
        self.workspace_btn.setStyleSheet("font-size: 11.5px; padding: 2px 8px;")
        self.workspace_btn.setToolTip(f"Active project: {self._cwd}\nClick to switch project folder")
        self.workspace_btn.clicked.connect(self.open_project_requested.emit)
        ctx_bar.addWidget(self.workspace_btn)

        self.attach_btn = QPushButton("Attach ▾")
        self.attach_btn.setStyleSheet("font-size: 11.5px; padding: 2px 8px;")
        self.attach_btn.setToolTip("Attach files, PDFs, images, or pick files from a folder")
        self.attach_btn.clicked.connect(self._show_attach_menu)
        ctx_bar.addWidget(self.attach_btn)

        ctx_bar.addStretch(1)
        bottom.addLayout(ctx_bar)

        # Attachment preview strip
        self.chips_scroll = QScrollArea()
        self.chips_scroll.setWidgetResizable(True)
        self.chips_scroll.setMaximumHeight(48)
        self.chips_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chips_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chips_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chips_widget = QWidget()
        self.chips_layout = QHBoxLayout(self.chips_widget)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_layout.setSpacing(6)
        self.chips_scroll.setWidget(self.chips_widget)
        self.chips_scroll.hide()
        bottom.addWidget(self.chips_scroll)

        self.input = _PromptInput()
        self.input.setPlaceholderText("Ask anything, drop files, or Ctrl+V image… (Enter to send)")
        self.input.setMinimumHeight(66)
        self.input.setMaximumHeight(115)
        self.input.setStyleSheet("border: none; padding: 2px;")
        self.input.submit_requested.connect(self._submit)
        self.input.files_dropped.connect(self.add_paths)
        self.input.image_pasted.connect(lambda p: self.add_paths([p]))
        bottom.addWidget(self.input)

        # Bottom controls row: Clickable Model Picker button (all models) + Refresh + Send/Stop
        act = QHBoxLayout()
        act.setSpacing(6)

        self.model_btn = QPushButton("auto  ▾")
        self.model_btn.setStyleSheet("text-align: left; padding: 5px 10px;")
        self.model_btn.setToolTip("Click to choose from all available models")
        self.model_btn.clicked.connect(self._open_model_picker)
        act.addWidget(self.model_btn, 1)

        self.btn_refresh_models = QToolButton()
        self.btn_refresh_models.setObjectName("IconBtn")
        self.btn_refresh_models.setIconSize(QSize(14, 14))
        self.btn_refresh_models.setToolTip("Fetch latest models from active provider")
        self.btn_refresh_models.clicked.connect(lambda: self._fetch_models_async(silent=False))
        act.addWidget(self.btn_refresh_models)

        self.send_btn = QPushButton("Send")
        self.send_btn.setProperty("primary", "true")
        self.send_btn.clicked.connect(self._submit)
        act.addWidget(self.send_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setProperty("danger", "true")
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        act.addWidget(self.stop_btn)
        bottom.addLayout(act)

        ol.addWidget(card)
        layout.addWidget(outer)

        self._models_cache: list[str] = []
        self._active_model: str = ""
        self.refresh_providers()
        # Automatically load full live model catalog (e.g. all 368 VPS LLM models)
        QTimer.singleShot(400, self._auto_fetch_models_if_needed)

    # Drag & drop ------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.add_paths(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    # Past Chats quick menu --------------------------------------------
    def _show_history_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("+ New Chat", self.new_chat_requested.emit)
        rows = self.services.db.list_conversations(25, project=self._cwd or None)
        if rows:
            menu.addSeparator()
            for r in rows:
                menu.addAction(r["title"][:55], lambda cid=r["id"]: self.conversation_selected.emit(cid))
        else:
            empty = menu.addAction("(No past chats in this project)")
            empty.setEnabled(False)
        menu.exec(self.btn_history.mapToGlobal(self.btn_history.rect().bottomLeft()))

    def _show_attach_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Attach File(s) (Code, Text, PDF, Image)…", self._pick_attach_files)
        menu.addAction("Attach Files from Folder…", self._pick_attach_folder)
        menu.exec(self.attach_btn.mapToGlobal(self.attach_btn.rect().topLeft()))

    # Workspace & Attachments ------------------------------------------
    def set_workspace(self, path: str | None) -> None:
        if not path:
            self._cwd = ""
            self.workspace_btn.setText("No Project")
            self.workspace_btn.setToolTip("Click to open a project folder")
            return
        self._cwd = path
        name = os.path.basename(path) or path
        self.workspace_btn.setText(name)
        self.workspace_btn.setToolTip(f"Active project: {path}\nClick to change project folder")

    def add_paths(self, paths: list[str]) -> None:
        for raw in paths:
            p = os.path.normpath(raw)
            if os.path.isdir(p):
                dlg = FolderFilesDialog(p, self)
                if dlg.exec():
                    for f in dlg.selected_files:
                        if f not in self._attachments:
                            self._attachments.append(f)
            elif os.path.isfile(p):
                if p not in self._attachments:
                    self._attachments.append(p)
        self._rebuild_chips()

    def _pick_attach_files(self) -> None:
        flt = "Supported Files (*.txt *.md *.pdf *.py *.js *.ts *.jsx *.tsx *.html *.css *.json *.xml *.yaml *.yml *.toml *.csv *.png *.jpg *.jpeg *.webp);;All Files (*.*)"
        files, _ = QFileDialog.getOpenFileNames(self, "Attach Files", self._cwd or os.path.expanduser("~"), flt)
        if files:
            self.add_paths(files)

    def _pick_attach_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose Folder to Pick Files From", self._cwd or os.path.expanduser("~"))
        if d:
            self.add_paths([d])

    def _remove_attachment(self, path: str) -> None:
        self._attachments = [a for a in self._attachments if a != path]
        self._rebuild_chips()

    def _rebuild_chips(self) -> None:
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self._attachments:
            self.chips_scroll.hide()
            return
        for p in self._attachments:
            info = describe_attachment(p)
            chip = QFrame()
            chip.setStyleSheet("border: 1px solid #2a2a2e; border-radius: 6px; padding: 1px 5px;")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(4, 2, 4, 2)
            cl.setSpacing(5)
            if info.kind == "image":
                pm = QPixmap(info.path)
                if not pm.isNull():
                    lbl_img = QLabel()
                    lbl_img.setPixmap(pm.scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                    cl.addWidget(lbl_img)
            txt = QLabel(f"{info.name} ({info.size_label})")
            txt.setStyleSheet("font-size: 11px; border: none;")
            txt.setToolTip(f"{info.path} ({info.kind}, {info.size_label})")
            cl.addWidget(txt)
            rm = QPushButton("×")
            rm.setFixedSize(16, 16)
            rm.setStyleSheet("border: none; padding: 0; font-weight: 700;")
            rm.clicked.connect(lambda _=False, path=p: self._remove_attachment(path))
            cl.addWidget(rm)
            self.chips_layout.addWidget(chip)
        self.chips_layout.addStretch(1)
        self.chips_scroll.show()

    # Inline Permission Approval Card (NO modal popup!) ----------------
    def show_inline_permission(self, req: PermissionRequest) -> None:
        diff_txt = ""
        if req.old_text is not None or req.new_text is not None:
            lines = list(difflib.unified_diff(
                (req.old_text or "").splitlines(),
                (req.new_text or "").splitlines(),
                fromfile="before", tofile="after", lineterm="", n=2,
            ))
            diff_txt = "\n".join(lines)[:6000] if lines else (req.new_text or "")[:3000]
        payload = {
            "id": req.id,
            "kind": req.kind,
            "title": req.title,
            "detail": req.detail,
            "target": req.target,
            "risk": req.risk,
            "reasons": req.reasons,
            "diff": diff_txt,
        }
        self._js(f"window.avelinChat && window.avelinChat.addPermissionRequest({json.dumps(payload)});")

    # Theme & Providers ------------------------------------------------
    def _on_loaded(self, _ok: bool) -> None:
        self._ready = True
        self.apply_theme(self.services.settings.get("theme", "dark"))
        for code in self._pending_js:
            self.web.page().runJavaScript(code)
        self._pending_js.clear()

    def _js(self, code: str) -> None:
        if self._ready:
            self.web.page().runJavaScript(code)
        else:
            self._pending_js.append(code)

    def apply_theme(self, theme: str) -> None:
        c = palette(theme)
        self.web.page().setBackgroundColor(QColor(c["bg"]))
        self._js(f"window.avelinChat && window.avelinChat.setTheme({json.dumps(theme)});")
        col = c["text"]
        self.btn_new_chat.setIcon(lucide_icon("plus", col, 15))
        self.btn_history.setIcon(lucide_icon("history", col, 15))
        self.btn_focus.setIcon(lucide_icon("maximize", col, 15))
        self.btn_settings.setIcon(lucide_icon("settings", col, 15))
        self.workspace_btn.setIcon(lucide_icon("folder", col, 14))
        self.attach_btn.setIcon(lucide_icon("paperclip", col, 14))
        self.btn_refresh_models.setIcon(lucide_icon("refresh", col, 14))
        self.send_btn.setIcon(lucide_icon("send", "#ffffff", 14))
        self.stop_btn.setIcon(lucide_icon("square", "#ffffff", 14))

    def set_multi_agent(self, enabled: bool) -> None:
        pass

    def _active_provider_id(self) -> str:
        pid = self.services.settings.get("agent.active_provider", "")
        if pid and self.services.providers.get(pid):
            return pid
        provs = [p for p in self.services.providers.list() if p.enabled]
        if provs:
            self.services.settings.set("agent.active_provider", provs[0].id)
            return provs[0].id
        return ""

    def refresh_providers(self) -> None:
        self._populate_models()
        self._update_conn_badge()

    def _all_switchable_models(self) -> list[tuple[str, str, str]]:
        """Collects (provider_id, group_label, model_id) across configured user providers + built-in Free Models."""
        featured = [
            "auto", "fusion", "claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5",
            "gemini-3.8-flash", "gemini-flash", "qwen3.8-flash-next", "deepseek-v4.1-flash-1017",
        ]
        user_entries: list[tuple[str, str, str]] = []
        free_entries: list[tuple[str, str, str]] = []
        for cfg in self.services.providers.list():
            if not cfg.enabled:
                continue
            has_key = (not cfg.requires_key) or bool(self.services.providers.get_key(cfg.id))
            if not has_key:
                continue
            models = list(cfg.models or [])
            if cfg.default_model and cfg.default_model not in models:
                models.insert(0, cfg.default_model)
            if not models:
                continue
            if cfg.id == "vps-llm":
                ordered = [m for m in featured if m in models] + [m for m in models if m not in featured]
                for m in ordered:
                    free_entries.append((cfg.id, "★ AVELIN Free Models (Built-in)", m))
            else:
                for m in models:
                    user_entries.append((cfg.id, cfg.name, m))
        return user_entries + free_entries

    def _populate_models(self) -> None:
        pid = self._active_provider_id()
        cfg = self.services.providers.get(pid) if pid else None
        all_entries = self._all_switchable_models()
        self._models_cache = [m for _p, _lbl, m in all_entries]
        if cfg:
            active_m = self.services.settings.get("agent.active_model", "") or cfg.default_model or (cfg.models[0] if cfg.models else "")
            self._active_model = active_m
            tag = "Free" if cfg.id == "vps-llm" else cfg.name.split()[0]
            cnt = len(all_entries)
            self.model_btn.setText(f"{tag} • {active_m}  ({cnt})  ▾" if cnt > 1 else f"{tag} • {active_m}  ▾")
        else:
            self._active_model = ""
            self.model_btn.setText("No Model  ▾")

    def _open_model_picker(self) -> None:
        entries = self._all_switchable_models()
        if not entries:
            self._fetch_models_async(silent=False)
            return
        cur_pid = self._active_provider_id()
        dlg = _ModelPickerDialog(entries, cur_pid, self._active_model, self)
        if dlg.exec() and dlg.selected_model and dlg.selected_provider:
            self.services.settings.set("agent.active_provider", dlg.selected_provider, save=False)
            self.services.settings.set("agent.active_model", dlg.selected_model, save=True)
            self._populate_models()
            self._update_conn_badge()

    def _auto_fetch_models_if_needed(self) -> None:
        pid = self._active_provider_id()
        cfg = self.services.providers.get(pid) if pid else None
        if cfg and len(cfg.models or []) < 20:
            self._fetch_models_async(silent=True)

    def _fetch_models_async(self, silent: bool = False) -> None:
        pid = self._active_provider_id()
        if not pid:
            return
        if not silent:
            self.conn_btn.setText("● Loading models…")
        fut = self.services.async_loop.submit(self.services.providers.list_models(pid))

        def check():
            if not fut.done():
                QTimer.singleShot(150, check)
                return
            try:
                models = fut.result()
                if models:
                    self._populate_models()
                self._update_conn_badge()
            except Exception:
                self._update_conn_badge()
        QTimer.singleShot(150, check)

    def _update_conn_badge(self) -> None:
        pid = self._active_provider_id()
        cfg = self.services.providers.get(pid) if pid else None
        if not cfg:
            self.conn_btn.setText("● No Provider")
            self.conn_btn.setStyleSheet("color: #ef4444; font-size: 11px; padding: 2px 7px; border-radius: 10px;")
            return
        if cfg.requires_key and not self.services.providers.get_key(cfg.id):
            self.conn_btn.setText("● Missing Key")
            self.conn_btn.setStyleSheet("color: #eab308; font-size: 11px; padding: 2px 7px; border-radius: 10px;")
            return
        cnt = len(cfg.models or [])
        self.conn_btn.setText(f"● Ready ({cnt})" if cnt > 1 else "● Ready")
        self.conn_btn.setStyleSheet("color: #22c55e; font-size: 11px; padding: 2px 7px; border-radius: 10px;")

    def _test_active_connection(self) -> None:
        pid = self._active_provider_id()
        model = self._active_model
        if not pid or not model:
            self.open_settings_requested.emit()
            return
        self.conn_btn.setText("● Testing…")
        self.conn_btn.setStyleSheet("color: #eab308; font-size: 11px; padding: 2px 7px; border-radius: 10px;")
        fut = self.services.async_loop.submit(self.services.providers.test(pid, model))

        def check():
            if not fut.done():
                QTimer.singleShot(100, check)
                return
            try:
                fut.result()
                self.conn_btn.setText("● Connected")
                self.conn_btn.setStyleSheet("color: #22c55e; font-size: 11px; padding: 2px 7px; border-radius: 10px;")
            except Exception as exc:
                self.conn_btn.setText("● Error")
                self.conn_btn.setStyleSheet("color: #ef4444; font-size: 11px; padding: 2px 7px; border-radius: 10px;")
                self.conn_btn.setToolTip(str(exc))
        QTimer.singleShot(100, check)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.send_btn.setVisible(not busy)
        self.stop_btn.setVisible(busy)

    def _submit(self) -> None:
        if self._busy:
            return
        user_text = self.input.toPlainText().strip()
        if not user_text and not self._attachments:
            return
        display_text = user_text
        full_prompt = user_text
        images: list[dict] = []
        if self._attachments:
            max_kb = int(self.services.settings.get("agent.max_attachment_kb", 256))
            text_blocks, images = build_attachment_context(self._attachments, max_kb=max_kb)
            names = ", ".join(os.path.basename(p) for p in self._attachments)
            display_text = (user_text + (f"\n\n*Attached: {names}*" if names else "")).strip()
            full_prompt = (user_text + "\n\n" + "\n\n".join(text_blocks)).strip()
            self._attachments.clear()
            self._rebuild_chips()
        self.input.clear()
        self.send_message.emit(display_text, full_prompt, images)

    # Chat feed helpers ---------------------------------------------------
    def clear_feed(self) -> None:
        self._js("window.avelinChat && window.avelinChat.clear();")

    def add_user_message(self, text: str) -> None:
        self._js(f"window.avelinChat && window.avelinChat.addUser({json.dumps(text)});")

    def _flush_deltas(self) -> None:
        if not (self._buf_text or self._buf_reason or self._buf_tool_arg):
            return
        stmts: list[str] = []
        for mid, txt in self._buf_text.items():
            stmts.append(f"window.avelinChat.appendText({json.dumps(mid)}, {json.dumps(txt)});")
        self._buf_text.clear()
        for mid, txt in self._buf_reason.items():
            stmts.append(f"window.avelinChat.appendReasoning({json.dumps(mid)}, {json.dumps(txt)});")
        self._buf_reason.clear()
        for (mid, idx, name), txt in self._buf_tool_arg.items():
            stmts.append(f"window.avelinChat.appendToolArgDelta({json.dumps(mid)}, {idx}, {json.dumps(name)}, {json.dumps(txt)});")
        self._buf_tool_arg.clear()
        if stmts:
            self._js("\n".join(stmts))

    def handle_agent_event(self, kind: str, data: dict) -> None:
        if kind == "text_delta":
            mid = data["msg_id"]
            self._buf_text[mid] = self._buf_text.get(mid, "") + data["text"]
            if not self._flush_timer.isActive():
                self._flush_timer.start()
            return
        if kind == "reasoning_delta":
            mid = data["msg_id"]
            self._buf_reason[mid] = self._buf_reason.get(mid, "") + data["text"]
            if not self._flush_timer.isActive():
                self._flush_timer.start()
            return
        if kind == "tool_arg_delta":
            key = (data["msg_id"], int(data.get("index", 0)), data.get("name", ""))
            self._buf_tool_arg[key] = self._buf_tool_arg.get(key, "") + data.get("text", "")
            if not self._flush_timer.isActive():
                self._flush_timer.start()
            return

        # Flush any buffered deltas before structural events so order is strictly preserved
        self._flush_deltas()

        if kind == "assistant_start":
            self._js(f"window.avelinChat.startAssistant({json.dumps(data['msg_id'])}, "
                     f"{json.dumps(data.get('agent', 'agent'))}, {json.dumps(data.get('model', ''))});")
        elif kind == "agent_state":
            self._js(f"window.avelinChat.setAgentState({json.dumps(data['msg_id'])}, "
                     f"{json.dumps(data.get('state', ''))}, {json.dumps(data.get('label', ''))});")
        elif kind == "ttft":
            self._js(f"window.avelinChat.setTTFT({json.dumps(data['msg_id'])}, "
                     f"{int(data.get('ttft_ms', 0))}, {json.dumps(data.get('model', ''))});")
        elif kind == "assistant_end":
            self._js(f"window.avelinChat.endAssistant({json.dumps(data['msg_id'])}, "
                     f"{json.dumps(data.get('model', ''))}, {json.dumps(data.get('ttft_ms'))}, "
                     f"{json.dumps(data.get('total_ms'))}, {json.dumps(bool(data.get('interrupted')))});")
        elif kind == "tool_start":
            self._js(f"window.avelinChat.addToolStart({json.dumps(data['call_id'])}, "
                     f"{json.dumps(data['name'])}, {json.dumps(data.get('args', {}))}, "
                     f"{json.dumps(data.get('msg_id', ''))});")
        elif kind == "tool_output":
            self._js(f"window.avelinChat.appendToolOutput({json.dumps(data['call_id'])}, {json.dumps(data['text'])});")
        elif kind == "tool_end":
            self._js(f"window.avelinChat.finishTool({json.dumps(data['call_id'])}, "
                     f"{json.dumps(data.get('result', ''))}, {json.dumps(bool(data.get('is_error')))});")
        elif kind == "plan":
            self._js(f"window.avelinChat && window.avelinChat.updatePlan({json.dumps(data.get('steps', []))});")
        elif kind == "file_changed":
            self._js(f"window.avelinChat && window.avelinChat.addFileChange({json.dumps(data)});")
        elif kind == "notice":
            self._js(f"window.avelinChat.addNotice({json.dumps(data['text'])}, "
                     f"{json.dumps(data.get('level', ''))}, {json.dumps(bool(data.get('retry')))});")

    def load_conversation_messages(self, rows: list[dict]) -> None:
        self.clear_feed()
        for i, row in enumerate(rows):
            msg = row["content"] if isinstance(row.get("content"), dict) else {"role": row["role"], "content": str(row.get("content", ""))}
            role = msg.get("role", row["role"])
            if role == "user":
                txt = msg.get("content", "")
                if msg.get("images"):
                    txt += f"\n\n*[{len(msg['images'])} image(s) attached]*"
                self.add_user_message(txt)
            elif role == "assistant":
                mid = f"hist_{i}"
                self.handle_agent_event("assistant_start", {"msg_id": mid, "agent": msg.get("agent", "agent"), "model": ""})
                if msg.get("content"):
                    self._js(f"window.avelinChat && window.avelinChat.setAssistantTextInstant({json.dumps(mid)}, {json.dumps(msg['content'])});")
                for tc in msg.get("tool_calls") or []:
                    self.handle_agent_event("tool_start", {
                        "call_id": tc["id"], "name": tc["name"], "args": tc.get("arguments", {}), "msg_id": mid
                    })
                self.handle_agent_event("assistant_end", {"msg_id": mid, "model": ""})
            elif role == "tool":
                self.handle_agent_event("tool_end", {
                    "call_id": msg.get("tool_call_id", ""), "result": msg.get("content", ""),
                    "is_error": bool(msg.get("is_error")),
                })
