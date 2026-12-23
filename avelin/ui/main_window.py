"""AVELIN CODE main desktop window — 3-column Antigravity IDE layout with inline Agent approvals."""
from __future__ import annotations

import asyncio
import os
import traceback
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
    QMessageBox, QPushButton, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from avelin import __app_name__, __version__
from avelin.app.config import ASSETS_DIR
from avelin.agent.engine import AgentCancelled
from avelin.agent.orchestrator import AgentOrchestrator
from avelin.core.permissions import PermissionRequest
from avelin.files import file_manager as fm
from avelin.ui.build_studio_panel import BuildStudioPanel
from avelin.ui.chat_panel import ChatPanel
from avelin.ui.dialogs import SettingsDialog
from avelin.ui.editor_panel import EditorPanel
from avelin.ui.folder_picker import NewProjectDialog
from avelin.ui.icons import lucide_icon
from avelin.ui.integrations_panel import IntegrationsPanel
from avelin.ui.sidebar_left import LeftSidebar
from avelin.ui.terminal_panel import TerminalPanel
from avelin.ui.theme import build_qss, build_qt_palette, palette


class MainWindow(QMainWindow):
    agent_event = Signal(str, dict)
    permission_requested = Signal(object, object)  # PermissionRequest, asyncio.Future
    agent_finished = Signal(str)                   # error message or ""
    update_check_done = Signal(object)             # UpdateCheckResult

    def __init__(self, services):
        super().__init__()
        self.services = services
        startup = services.settings.get("startup_behavior", "last_project")
        self._cwd = (services.settings.get("last_project") if startup == "last_project" else "") or os.getcwd()
        if not os.path.isdir(self._cwd):
            self._cwd = os.path.expanduser("~")
        self._conv_id: Optional[int] = None
        self._orchestrator: Optional[AgentOrchestrator] = None
        self._agent_future = None
        self._last_request: Optional[tuple[str, str, list]] = None
        self._pending_permissions: dict[str, asyncio.Future] = {}
        self._agent_focus_mode = False
        self._session_tokens = 0
        self._session_cost = 0.0

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1460, 880)

        self.agent_event.connect(self._handle_agent_event)
        self.permission_requested.connect(self._handle_permission_request)
        self.agent_finished.connect(self._handle_agent_finished)
        self.update_check_done.connect(self._on_auto_update_result)
        self.services.permissions.confirm_callback = self._confirm_from_agent

        self._build_ui()
        self._build_menu_bar()
        self._apply_theme()
        self._restore_geometry()

        self.open_project(self._cwd, init_terminal=True)
        if self.services.settings.get("updates.auto_check", True):
            QTimer.singleShot(3000, self._auto_check_updates)

    # ----------------------------------------------------------------- layout
    def _build_ui(self) -> None:
        container = QWidget()
        root_vbox = QVBoxLayout(container)
        root_vbox.setContentsMargins(0, 0, 0, 0)
        root_vbox.setSpacing(0)

        # Compact Antigravity-style top header bar
        header = QWidget()
        header.setObjectName("HeaderBar")
        header.setFixedHeight(38)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(10, 4, 10, 4)
        hl.setSpacing(8)

        logo_lbl = QLabel()
        logo_png = ASSETS_DIR / "avelin_logo.png"
        if logo_png.exists():
            logo_lbl.setPixmap(QPixmap(str(logo_png)).scaled(
                22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            ))
        hl.addWidget(logo_lbl)

        self.header_title = QLabel(f"{__app_name__}")
        self.header_title.setStyleSheet("font-weight: 700; font-size: 12.5px;")
        hl.addWidget(self.header_title)

        hl.addStretch(1)
        self.search_btn = QPushButton("Search files in project…  (Ctrl+P)")
        self.search_btn.setObjectName("HeaderSearchBtn")
        self.search_btn.setMinimumWidth(320)
        self.search_btn.setMaximumWidth(460)
        self.search_btn.clicked.connect(self._quick_open_file)
        hl.addWidget(self.search_btn)
        hl.addStretch(1)

        self.btn_toggle_left = QToolButton()
        self.btn_toggle_left.setObjectName("IconBtn")
        self.btn_toggle_left.setToolTip("Toggle Left Sidebar (Ctrl+B)")
        self.btn_toggle_left.setCheckable(True)
        self.btn_toggle_left.setChecked(True)
        self.btn_toggle_left.clicked.connect(self._toggle_left_sidebar)
        hl.addWidget(self.btn_toggle_left)

        self.btn_toggle_term = QToolButton()
        self.btn_toggle_term.setObjectName("IconBtn")
        self.btn_toggle_term.setToolTip("Toggle Terminal (Ctrl+`)")
        self.btn_toggle_term.setCheckable(True)
        self.btn_toggle_term.setChecked(True)
        self.btn_toggle_term.clicked.connect(self._toggle_terminal)
        hl.addWidget(self.btn_toggle_term)

        self.btn_toggle_agent = QToolButton()
        self.btn_toggle_agent.setObjectName("IconBtn")
        self.btn_toggle_agent.setToolTip("Toggle Agent Panel (Ctrl+Shift+B)")
        self.btn_toggle_agent.setCheckable(True)
        self.btn_toggle_agent.setChecked(True)
        self.btn_toggle_agent.clicked.connect(self._toggle_agent_panel)
        hl.addWidget(self.btn_toggle_agent)

        self.btn_settings = QToolButton()
        self.btn_settings.setObjectName("IconBtn")
        self.btn_settings.setToolTip("Settings (Ctrl+,)")
        self.btn_settings.clicked.connect(lambda: self.open_settings(0))
        hl.addWidget(self.btn_settings)

        root_vbox.addWidget(header)

        # 3-Column Antigravity IDE Layout:
        # [Activity Bar + Left Sidebar] | [Editor / Integrations / Build Studio + Terminal] | [Unified AI Agent Panel]
        self.left_sidebar = LeftSidebar(self.services, self)
        self.editor_panel = EditorPanel(self.services, self)
        self.integrations_panel = IntegrationsPanel(self.services, self)
        self.build_studio_panel = BuildStudioPanel(self.services, self)
        self.center_pages = QStackedWidget()
        self.center_pages.addWidget(self.editor_panel)
        self.center_pages.addWidget(self.integrations_panel)
        self.center_pages.addWidget(self.build_studio_panel)

        self.terminal_panel = TerminalPanel(self.services, self)
        self.chat_panel = ChatPanel(self.services, self)

        self.center_split = QSplitter(Qt.Orientation.Vertical)
        self.center_split.addWidget(self.center_pages)
        self.center_split.addWidget(self.terminal_panel)
        self.center_split.setCollapsible(0, False)
        self.center_split.setCollapsible(1, True)
        self.center_split.setSizes([580, 240])

        self.root_split = QSplitter(Qt.Orientation.Horizontal)
        self.root_split.addWidget(self.left_sidebar)
        self.root_split.addWidget(self.center_split)
        self.root_split.addWidget(self.chat_panel)
        self.root_split.setCollapsible(0, True)
        self.root_split.setCollapsible(1, True)
        self.root_split.setCollapsible(2, True)
        self.root_split.setSizes([260, 740, 460])

        root_vbox.addWidget(self.root_split, 1)
        self.setCentralWidget(container)

        # Status bar
        sb = self.statusBar()
        self.sb_project = QLabel()
        self.sb_update = QPushButton()
        self.sb_update.setFlat(True)
        self.sb_update.setVisible(False)
        self.sb_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sb_update.setStyleSheet(
            "QPushButton { color: #38bdf8; font-weight: 600; padding: 0 8px; border: none; }"
            "QPushButton:hover { text-decoration: underline; }"
        )
        self.sb_update.clicked.connect(lambda: self.open_settings(10))
        self.sb_agent = QLabel("Agent: idle")
        self.sb_cursor = QLabel("Ln 1, Col 1")
        self.sb_usage = QLabel("Tokens: 0")
        sb.addWidget(self.sb_project, 1)
        sb.addPermanentWidget(self.sb_update)
        sb.addPermanentWidget(self.sb_agent)
        sb.addPermanentWidget(self.sb_cursor)
        sb.addPermanentWidget(self.sb_usage)

        # Connect Left Sidebar signals
        self.left_sidebar.open_settings_requested.connect(lambda: self.open_settings(0))
        self.left_sidebar.open_integrations_requested.connect(self._show_integrations)
        self.left_sidebar.open_build_studio_requested.connect(self._show_build_studio)
        self.left_sidebar.explorer_activated.connect(lambda: self.center_pages.setCurrentIndex(0))
        self.build_studio_panel.project_created.connect(lambda p: self.open_project(p, False))
        self.left_sidebar.explorer.open_file_requested.connect(self._open_file_in_editor)
        self.left_sidebar.explorer.attach_to_chat_requested.connect(lambda p: self.chat_panel.add_paths([p]))
        self.left_sidebar.explorer.open_in_terminal_requested.connect(
            lambda p: self.terminal_panel.new_terminal(cwd=p)
        )
        self.left_sidebar.explorer.set_project_requested.connect(lambda p: self.open_project(p, False))
        self.left_sidebar.explorer.open_project_dialog_requested.connect(self._pick_project)
        self.left_sidebar.explorer.new_project_requested.connect(self._create_new_project)
        self.left_sidebar.explorer.close_project_requested.connect(self._close_project)
        self.left_sidebar.search.open_file_requested.connect(self._open_file_in_editor)
        self.left_sidebar.history.conversation_selected.connect(self._load_conversation)
        self.left_sidebar.history.new_chat_requested.connect(self.new_chat)
        self.left_sidebar.git.open_diff_requested.connect(self._open_diff_in_editor)

        # Connect Editor signals
        self.editor_panel.cursor_moved.connect(lambda l, c: self.sb_cursor.setText(f"Ln {l}, Col {c}"))
        self.editor_panel.file_saved.connect(lambda _p: self.left_sidebar.git.refresh())
        self.editor_panel.open_project_requested.connect(self._pick_project)
        self.editor_panel.new_project_requested.connect(self._create_new_project)
        self.editor_panel.open_file_dialog_requested.connect(self._pick_file)
        self.editor_panel.recent_project_clicked.connect(lambda p: self.open_project(p, False))

        # Connect Unified Agent Panel signals
        self.chat_panel.send_message.connect(self._start_agent)
        self.chat_panel.stop_requested.connect(self._stop_agent)
        self.chat_panel.new_chat_requested.connect(self.new_chat)
        self.chat_panel.conversation_selected.connect(self._load_conversation)
        self.chat_panel.open_settings_requested.connect(lambda: self.open_settings(2))
        self.chat_panel.open_project_requested.connect(self._pick_project)
        self.chat_panel.focus_mode_toggled.connect(self._toggle_agent_focus_mode)
        self.chat_panel.permission_resolved.connect(self._on_permission_resolved)
        self.chat_panel.open_file_change_diff.connect(self._open_db_change_diff)
        self.chat_panel.retry_requested.connect(self._retry_last)

    def _build_menu_bar(self) -> None:
        mb = self.menuBar()

        # FILE
        m_file = mb.addMenu("&File")
        a_open_proj = QAction("Open Project…", self)
        a_open_proj.setShortcut(QKeySequence("Ctrl+O"))
        a_open_proj.triggered.connect(self._pick_project)
        m_file.addAction(a_open_proj)

        a_new_proj = QAction("Create New Project…", self)
        a_new_proj.triggered.connect(self._create_new_project)
        m_file.addAction(a_new_proj)

        a_close_proj = QAction("Close Project", self)
        a_close_proj.triggered.connect(self._close_project)
        m_file.addAction(a_close_proj)

        a_open_file = QAction("Open File…", self)
        a_open_file.setShortcut(QKeySequence("Ctrl+Shift+O"))
        a_open_file.triggered.connect(self._pick_file)
        m_file.addAction(a_open_file)

        a_quick = QAction("Quick Open File…", self)
        a_quick.setShortcut(QKeySequence("Ctrl+P"))
        a_quick.triggered.connect(self._quick_open_file)
        m_file.addAction(a_quick)

        m_file.addSeparator()
        a_save = QAction("Save", self)
        a_save.setShortcut(QKeySequence("Ctrl+S"))
        a_save.triggered.connect(self.editor_panel.save_active)
        m_file.addAction(a_save)

        a_save_all = QAction("Save All", self)
        a_save_all.setShortcut(QKeySequence("Ctrl+Shift+S"))
        a_save_all.triggered.connect(self.editor_panel.save_all)
        m_file.addAction(a_save_all)

        self.recent_menu = m_file.addMenu("Recent Projects")
        self._rebuild_recent_menu()

        m_file.addSeparator()
        a_settings = QAction("Settings…", self)
        a_settings.setShortcut(QKeySequence("Ctrl+,"))
        a_settings.triggered.connect(lambda: self.open_settings(0))
        m_file.addAction(a_settings)

        a_exit = QAction("Exit", self)
        a_exit.triggered.connect(self.close)
        m_file.addAction(a_exit)

        # EDIT
        m_edit = mb.addMenu("&Edit")
        a_undo = QAction("Undo", self); a_undo.setShortcut(QKeySequence("Ctrl+Z"))
        a_undo.triggered.connect(self.editor_panel.undo); m_edit.addAction(a_undo)
        a_redo = QAction("Redo", self); a_redo.setShortcut(QKeySequence("Ctrl+Y"))
        a_redo.triggered.connect(self.editor_panel.redo); m_edit.addAction(a_redo)
        m_edit.addSeparator()
        a_find = QAction("Find", self); a_find.setShortcut(QKeySequence("Ctrl+F"))
        a_find.triggered.connect(self.editor_panel.find); m_edit.addAction(a_find)
        a_replace = QAction("Replace", self); a_replace.setShortcut(QKeySequence("Ctrl+H"))
        a_replace.triggered.connect(self.editor_panel.replace); m_edit.addAction(a_replace)

        # VIEW
        m_view = mb.addMenu("&View")
        a_exp = QAction("Toggle Explorer", self); a_exp.setShortcut(QKeySequence("Ctrl+B"))
        a_exp.triggered.connect(self._toggle_left_sidebar); m_view.addAction(a_exp)
        a_term = QAction("Toggle Terminal", self); a_term.setShortcut(QKeySequence("Ctrl+`"))
        a_term.triggered.connect(self._toggle_terminal); m_view.addAction(a_term)
        a_ag = QAction("Toggle Agent Panel", self); a_ag.setShortcut(QKeySequence("Ctrl+Shift+B"))
        a_ag.triggered.connect(self._toggle_agent_panel); m_view.addAction(a_ag)
        a_focus = QAction("Toggle Agent Focus Mode", self)
        a_focus.triggered.connect(self._toggle_agent_focus_mode); m_view.addAction(a_focus)
        m_view.addSeparator()
        a_int = QAction("Integrations", self)
        a_int.triggered.connect(self._show_integrations); m_view.addAction(a_int)
        a_bs = QAction("Build Studio (Android & Windows)", self)
        a_bs.triggered.connect(self._show_build_studio); m_view.addAction(a_bs)
        a_edv = QAction("Code Editor", self)
        a_edv.triggered.connect(lambda: self.center_pages.setCurrentIndex(0)); m_view.addAction(a_edv)
        m_view.addSeparator()
        a_theme = QAction("Toggle Dark / Light Theme", self)
        a_theme.triggered.connect(self._toggle_theme); m_view.addAction(a_theme)

        # AGENT
        m_agent = mb.addMenu("&Agent")
        a_new_chat = QAction("New Chat", self); a_new_chat.setShortcut(QKeySequence("Ctrl+L"))
        a_new_chat.triggered.connect(self.new_chat); m_agent.addAction(a_new_chat)

        self.act_multi_agent = QAction("Multi-Agent", self)
        self.act_multi_agent.setCheckable(True)
        self.act_multi_agent.setChecked(bool(self.services.settings.get("agent.multi_agent", False)))
        self.act_multi_agent.toggled.connect(self._on_multi_menu_toggled)
        m_agent.addAction(self.act_multi_agent)

        a_hist = QAction("Chat Sessions (History)", self)
        a_hist.triggered.connect(lambda: (self.left_sidebar.show(), self.left_sidebar.show_panel(3)))
        m_agent.addAction(a_hist)

        a_perms = QAction("Agent Permissions…", self)
        a_perms.triggered.connect(lambda: self.open_settings(8))
        m_agent.addAction(a_perms)

        # HELP
        m_help = mb.addMenu("&Help")
        a_upd = QAction("Check for Updates…", self)
        a_upd.triggered.connect(lambda: self.open_settings(10))
        m_help.addAction(a_upd)
        m_help.addSeparator()
        a_docs = QAction("Documentation", self); a_docs.triggered.connect(self._show_docs); m_help.addAction(a_docs)
        a_about = QAction("About AVELIN CODE", self); a_about.triggered.connect(self._show_about); m_help.addAction(a_about)

    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        recents = self.services.settings.get("recent_projects", []) or []
        if not recents:
            empty = self.recent_menu.addAction("(No recent projects)")
            empty.setEnabled(False)
            return
        for p in recents[:12]:
            self.recent_menu.addAction(p, lambda path=p: self.open_project(path, False))

    # ------------------------------------------------------------ toggles
    def _toggle_left_sidebar(self) -> None:
        vis = not self.left_sidebar.isVisible()
        self.left_sidebar.setVisible(vis)
        self.btn_toggle_left.setChecked(vis)

    def _toggle_agent_panel(self) -> None:
        vis = not self.chat_panel.isVisible()
        self.chat_panel.setVisible(vis)
        self.btn_toggle_agent.setChecked(vis)

    def _toggle_terminal(self) -> None:
        vis = not self.terminal_panel.isVisible()
        self.terminal_panel.setVisible(vis)
        self.btn_toggle_term.setChecked(vis)

    def _toggle_agent_focus_mode(self) -> None:
        self._agent_focus_mode = not self._agent_focus_mode
        self.center_split.setVisible(not self._agent_focus_mode)
        if not self.chat_panel.isVisible():
            self.chat_panel.show()
            self.btn_toggle_agent.setChecked(True)

    def _on_multi_menu_toggled(self, val: bool) -> None:
        self.services.settings.set("agent.multi_agent", val)
        self.chat_panel.set_multi_agent(val)

    # ------------------------------------------------------------ theme & state
    def _apply_theme(self) -> None:
        s = self.services.settings
        theme = s.get("theme", "dark")
        accent = s.get("accent_color", "#3b82f6")
        density = s.get("ui_density", "comfortable")
        font_size = int(s.get("font_size", 13))
        term_font = int(s.get("terminal_font_size", 13))

        app = QApplication.instance()
        app.setPalette(build_qt_palette(theme, accent))
        app.setStyleSheet(build_qss(theme, max(11, font_size - 1), accent, density))
        self.left_sidebar.apply_theme(theme)
        self.editor_panel.apply_theme(theme, font_size)
        self.terminal_panel.apply_theme(theme, term_font)
        self.chat_panel.apply_theme(theme)

        ic = palette(theme, accent)["text"]
        self.search_btn.setIcon(lucide_icon("search", ic, 14))
        self.btn_toggle_left.setIcon(lucide_icon("panel-left", ic))
        self.btn_toggle_term.setIcon(lucide_icon("panel-bottom", ic))
        self.btn_toggle_agent.setIcon(lucide_icon("panel-right", ic))
        self.btn_settings.setIcon(lucide_icon("settings", ic))

    def _toggle_theme(self) -> None:
        cur = self.services.settings.get("theme", "dark")
        self.services.settings.set("theme", "light" if cur == "dark" else "dark")
        self._apply_theme()

    def _restore_geometry(self) -> None:
        win = self.services.settings.get("window", {}) or {}
        if win.get("maximized"):
            self.showMaximized()
        elif win.get("width") and win.get("height"):
            self.resize(int(win["width"]), int(win["height"]))

    def closeEvent(self, event) -> None:
        self.services.settings.set("window", {
            "maximized": self.isMaximized(),
            "width": self.width(),
            "height": self.height(),
        })
        self._deny_all_pending_permissions()
        if self._orchestrator:
            self._orchestrator.cancel()
        self.services.updater.apply_pending_on_exit()
        self.services.shutdown()
        super().closeEvent(event)

    # ------------------------------------------------------------ project & files
    def _pick_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Open Project Folder", self._cwd or os.path.expanduser("~"))
        if d:
            self.open_project(os.path.normpath(d), False)

    def _create_new_project(self) -> None:
        dlg = NewProjectDialog(self._cwd or os.path.expanduser("~"), self)
        if not dlg.exec() or not dlg.created_path:
            return
        if dlg.init_git and self.services.git.available:
            try:
                self.services.git.init(dlg.created_path)
            except Exception:
                pass
        self.open_project(dlg.created_path, False)

    def _close_project(self) -> None:
        self._cwd = ""
        self.services.settings.set("last_project", "")
        self.left_sidebar.explorer.set_root(None)
        self.left_sidebar.history.set_cwd("")
        self.chat_panel.set_workspace(None)
        self.header_title.setText(f"  {__app_name__}")
        self.sb_project.setText("No project open")
        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.new_chat()

    def _pick_file(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Open File", self._cwd or os.path.expanduser("~"))
        if f:
            self._open_file_in_editor(f)

    def _quick_open_file(self) -> None:
        if not self._cwd or not os.path.isdir(self._cwd):
            self._pick_project()
            return
        q, ok = QInputDialog.getText(self, "Quick Open File", f"Search file in {self._cwd} (name or glob):")
        if not ok or not q.strip():
            return
        matches = fm.search_files(self._cwd, q.strip(), 50)
        if not matches:
            QMessageBox.information(self, "Quick Open", "No matching files found.")
            return
        if len(matches) == 1 and os.path.isfile(matches[0]):
            self._open_file_in_editor(matches[0])
            return
        rels = [os.path.relpath(m, self._cwd) for m in matches if os.path.isfile(m)]
        if not rels:
            return
        pick, ok = QInputDialog.getItem(self, "Quick Open File", "Select file:", rels, 0, False)
        if ok and pick:
            self._open_file_in_editor(os.path.join(self._cwd, pick))

    def _show_integrations(self) -> None:
        if self._agent_focus_mode:
            self._toggle_agent_focus_mode()
        self.integrations_panel.refresh()
        self.center_pages.setCurrentIndex(1)

    def _show_build_studio(self) -> None:
        if self._agent_focus_mode:
            self._toggle_agent_focus_mode()
        self.build_studio_panel.set_cwd(self._cwd)
        self.build_studio_panel.refresh_history()
        self.center_pages.setCurrentIndex(2)

    def _open_file_in_editor(self, path: str) -> None:
        if self._agent_focus_mode:
            self._toggle_agent_focus_mode()
        self.center_pages.setCurrentIndex(0)
        self.editor_panel.open_file(path)

    def _open_diff_in_editor(self, key: str, title: str, path: str, orig: str, mod: str) -> None:
        if self._agent_focus_mode:
            self._toggle_agent_focus_mode()
        self.center_pages.setCurrentIndex(0)
        self.editor_panel.open_diff(key, title, path, orig, mod)

    def open_project(self, path: str, init_terminal: bool = False) -> None:
        if not path or not os.path.isdir(path):
            return
        new_cwd = os.path.normpath(path)
        changed = (os.path.normcase(new_cwd) != os.path.normcase(self._cwd)) or init_terminal
        self._cwd = new_cwd
        self.services.settings.add_recent_project(self._cwd)
        self._rebuild_recent_menu()
        self.left_sidebar.explorer.set_root(self._cwd)
        self.left_sidebar.search.set_cwd(self._cwd)
        self.left_sidebar.git.set_cwd(self._cwd)
        self.left_sidebar.history.set_cwd(self._cwd)
        self.editor_panel.refresh_recent_projects()
        self.build_studio_panel.set_cwd(self._cwd)
        self.chat_panel.set_workspace(self._cwd)
        term_cwd = self.services.settings.get("terminal_cwd", "") or self._cwd
        target_term_cwd = term_cwd if os.path.isdir(term_cwd) else self._cwd
        self.terminal_panel.set_cwd(target_term_cwd, cd_active=(changed and not init_terminal))
        proj_name = os.path.basename(self._cwd) or self._cwd
        self.header_title.setText(f"  {__app_name__}  •  {proj_name}")
        self.sb_project.setText(f"Project: {self._cwd}")
        self.setWindowTitle(f"{__app_name__} — {proj_name}")
        if changed:
            if init_terminal:
                # Start on a clean New Chat on app launch (do not auto-load old chat history)
                self.new_chat()
            else:
                latest = self.services.db.get_latest_conversation_for_project(self._cwd)
                if latest:
                    self._load_conversation(latest["id"])
                else:
                    self.new_chat()
                    self.chat_panel.handle_agent_event("notice", {
                        "text": f"Workspace active: {self._cwd} (new chat started)",
                        "level": "",
                    })
        if init_terminal and not self.terminal_panel._tabs:
            self.terminal_panel.new_terminal(cwd=self._cwd)

    def new_chat(self) -> None:
        self._conv_id = None
        self.chat_panel.clear_feed()

    def _load_conversation(self, conv_id: int) -> None:
        conv = self.services.db.get_conversation(conv_id)
        if not conv:
            return
        self._conv_id = conv_id
        proj = conv.get("project")
        if proj and os.path.isdir(proj) and os.path.normcase(proj) != os.path.normcase(self._cwd):
            # Switch workspace silently without overwriting the chosen conversation
            self._cwd = os.path.normpath(proj)
            self.left_sidebar.explorer.set_root(self._cwd)
            self.left_sidebar.search.set_cwd(self._cwd)
            self.left_sidebar.git.set_cwd(self._cwd)
            self.left_sidebar.history.set_cwd(self._cwd)
            self.chat_panel.set_workspace(self._cwd)
            self.terminal_panel.set_cwd(self._cwd, cd_active=True)
            proj_name = os.path.basename(self._cwd) or self._cwd
            self.header_title.setText(f"  {__app_name__}  •  {proj_name}")
            self.sb_project.setText(f"Project: {self._cwd}")
        rows = self.services.db.get_messages(conv_id)
        self.chat_panel.load_conversation_messages(rows)

    def open_settings(self, category: int = 0) -> None:
        dlg = SettingsDialog(self.services, on_applied=self._on_settings_applied,
                             initial_category=category, parent=self)
        dlg.exec()

    def _on_settings_applied(self) -> None:
        self._apply_theme()
        self.chat_panel.refresh_providers()
        multi = bool(self.services.settings.get("agent.multi_agent", False))
        self.chat_panel.set_multi_agent(multi)
        self.act_multi_agent.setChecked(multi)
        self.terminal_panel.refresh_shells()

    # ------------------------------------------------------------ help
    def _show_docs(self) -> None:
        QMessageBox.information(
            self, "AVELIN CODE — Documentation",
            "Shortcuts:\n"
            "• Ctrl+O : Open Project Folder\n"
            "• Ctrl+P : Quick Open File\n"
            "• Ctrl+S / Ctrl+Shift+S : Save / Save All\n"
            "• Ctrl+B / Ctrl+Shift+B / Ctrl+` : Toggle Left / Agent / Terminal\n"
            "• Ctrl+L : New Chat   |   Ctrl+, : Settings\n\n"
            "Approvals appear inline inside the Agent chat panel — no disruptive popups."
        )

    def _show_about(self) -> None:
        QMessageBox.about(
            self, f"About {__app_name__}",
            f"<b>{__app_name__}</b> v{__version__}<br><br>"
            "Universal AI Coding Agent for Windows.<br>"
            "PySide6 • Monaco Editor • Windows ConPTY • Multi-Provider • Multi-Agent."
        )

    # ------------------------------------------------------------ agent runner
    def _start_agent(self, display_text: str, full_prompt: str, images: list) -> None:
        if not self.services.model_chain():
            QMessageBox.information(
                self, "No AI Provider Configured",
                "Please add an AI provider and API key (or local Ollama/LM Studio) in Settings first.",
            )
            self.open_settings(2)
            return

        if not self._cwd or not os.path.isdir(self._cwd):
            QMessageBox.information(self, "No Project Open", "Please open or create a project folder first.")
            self._pick_project()
            if not self._cwd or not os.path.isdir(self._cwd):
                return

        if self._conv_id is None:
            title = (display_text or "New Chat").splitlines()[0][:60]
            self._conv_id = self.services.db.create_conversation(title, self._cwd)
            self.left_sidebar.history.refresh()

        self._last_request = (display_text, full_prompt, images)
        self.chat_panel.add_user_message(display_text)
        self.chat_panel.set_busy(True)
        self.sb_agent.setText("Agent: Connecting…")

        orch = AgentOrchestrator(self.services, lambda k, d: self.agent_event.emit(k, d))
        self._orchestrator = orch
        conv_id = self._conv_id
        cwd = self._cwd

        async def runner():
            try:
                await orch.run(conv_id, full_prompt, cwd, images=images or None)
                return ""
            except (AgentCancelled, asyncio.CancelledError):
                return "__cancelled__"
            except Exception as exc:
                traceback.print_exc()
                return str(exc)

        fut = self.services.async_loop.submit(runner())
        self._agent_future = fut

        def _done(f):
            if f.cancelled():
                self.agent_finished.emit("__cancelled__")
            else:
                try:
                    self.agent_finished.emit(f.result())
                except Exception as exc:
                    self.agent_finished.emit(str(exc))

        fut.add_done_callback(_done)

    def _retry_last(self) -> None:
        if self._orchestrator or not self._last_request:
            return
        d, fp, imgs = self._last_request
        self._start_agent(d, fp, imgs)

    def _stop_agent(self) -> None:
        self._deny_all_pending_permissions()
        if self._orchestrator:
            self._orchestrator.cancel()
        if self._agent_future and not self._agent_future.done():
            self._agent_future.cancel()

    def _handle_agent_event(self, kind: str, data: dict) -> None:
        if kind in ("assistant_start", "text_delta", "reasoning_delta", "tool_arg_delta", "assistant_end",
                    "tool_start", "tool_output", "tool_end", "plan", "notice", "agent_state", "ttft"):
            self.chat_panel.handle_agent_event(kind, data)
            if kind == "agent_state":
                self.sb_agent.setText(f"Agent: {data.get('label', data.get('state', 'working'))}")
            elif kind == "ttft":
                self.sb_agent.setText(f"Streaming (TTFT {data.get('ttft_ms', 0) / 1000:.2f}s)")
        elif kind == "agent_status":
            role = data.get("agent", "agent")
            st = data.get("status", "idle")
            det = data.get("detail", "")
            self.sb_agent.setText(f"{role.capitalize()}: {st}" + (f" ({det[:40]})" if det else ""))
        elif kind == "file_changed":
            self.chat_panel.handle_agent_event(kind, data)
            p = data.get("path")
            if p and os.path.isfile(p):
                if not self._agent_focus_mode:
                    self.editor_panel.open_file(p)
                else:
                    self.editor_panel.refresh_open_file(p)
            self.left_sidebar.git.refresh()
        elif kind == "git_changed":
            self.left_sidebar.git.refresh()
        elif kind == "terminal_echo":
            if not self.terminal_panel.isVisible():
                self.terminal_panel.show()
                self.btn_toggle_term.setChecked(True)
            self.terminal_panel.echo_agent_output(data.get("text", ""))
        elif kind == "usage":
            self._session_tokens += int(data.get("input", 0)) + int(data.get("output", 0))
            if isinstance(data.get("cost"), (int, float)):
                self._session_cost += float(data["cost"])
            self.sb_usage.setText(f"Tokens: {self._session_tokens:,} (${self._session_cost:.4f})")

    def _handle_agent_finished(self, err: str) -> None:
        self.chat_panel.set_busy(False)
        self._orchestrator = None
        self._agent_future = None
        self.sb_agent.setText("Agent: idle")
        if err == "__cancelled__":
            self.chat_panel.handle_agent_event("notice", {"text": "Response stopped by user.", "level": "", "retry": True})
        elif err:
            self.chat_panel.handle_agent_event("notice", {"text": f"Error: {err}", "level": "error", "retry": True})
        self.left_sidebar.history.refresh()

    # Inline Permission Approvals (NO modal popups!) --------------------
    async def _confirm_from_agent(self, req: PermissionRequest) -> str:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.permission_requested.emit(req, fut)
        return await fut

    def _handle_permission_request(self, req: PermissionRequest, fut) -> None:
        self._pending_permissions[req.id] = fut
        if not self.chat_panel.isVisible():
            self.chat_panel.show()
            self.btn_toggle_agent.setChecked(True)
        self.chat_panel.show_inline_permission(req)

    def _on_permission_resolved(self, req_id: str, choice: str) -> None:
        fut = self._pending_permissions.pop(req_id, None)
        if fut and not fut.done():
            fut.get_loop().call_soon_threadsafe(fut.set_result, choice)

    def _deny_all_pending_permissions(self) -> None:
        for req_id in list(self._pending_permissions):
            self._on_permission_resolved(req_id, "deny")

    def _open_db_change_diff(self, change_id: int) -> None:
        row = self.services.db.get_file_change(change_id)
        if not row:
            return
        p = row["path"]
        self._open_diff_in_editor(
            f"change:{change_id}",
            f"Change: {os.path.basename(p)}",
            p,
            row.get("before") or "",
            row.get("after") or "",
        )

    # Automatic background update check (zero GitHub login) --------------
    def _auto_check_updates(self) -> None:
        async def _run():
            try:
                res = await self.services.updater.check_for_updates()
                self.update_check_done.emit(res)
            except Exception:
                pass

        self.services.async_loop.submit(_run())

    def _on_auto_update_result(self, res) -> None:
        if getattr(res, "status", "") != "update_available" or not getattr(res, "manifest", None):
            return
        ver = res.manifest.version
        self.sb_update.setText(f"⬆ Update v{ver} available")
        self.sb_update.setToolTip(f"AVELIN CODE v{ver} is ready. Click to open Update Center.")
        self.sb_update.setVisible(True)
        if self.services.settings.get("updates.auto_download", False) and res.manifest.windows:
            async def _dl():
                try:
                    await self.services.updater.download_update(res.manifest)
                    QTimer.singleShot(0, lambda: self.sb_update.setText(f"⬇ Restart to install v{ver}"))
                except Exception:
                    pass
            self.services.async_loop.submit(_dl())
