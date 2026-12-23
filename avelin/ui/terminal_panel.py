"""Integrated Windows ConPTY Terminal Panel (multi-tab, PowerShell / CMD / Git Bash)."""
from __future__ import annotations

import json
import os
from typing import Optional

from PySide6.QtCore import Qt, QObject, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QStackedWidget, QTabBar,
    QVBoxLayout, QWidget,
)

from avelin.terminal.pty_session import TerminalSession, available_shells
from avelin.ui.theme import palette
from avelin.ui.web_bridge import create_web_view


class _TermBridge(QObject):
    output_arrived = Signal(str)
    exited = Signal(object)

    def __init__(self, session: TerminalSession, parent=None):
        super().__init__(parent)
        self.session = session
        self.ready = False

    @Slot(int, int)
    def onReady(self, cols: int, rows: int) -> None:
        self.ready = True
        self.session.resize(cols, rows)
        self.session.attach(self.output_arrived.emit, self.exited.emit)

    @Slot(str)
    def sendInput(self, data: str) -> None:
        self.session.write(data)

    @Slot(int, int)
    def onResize(self, cols: int, rows: int) -> None:
        self.session.resize(cols, rows)


class _TerminalTab(QWidget):
    def __init__(self, session: TerminalSession, theme: str, parent=None):
        super().__init__(parent)
        self.session = session
        self._theme = theme
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.bridge = _TermBridge(session, self)
        bg = palette(theme)["bg"]
        self.view, self._channel = create_web_view("terminal.html", self.bridge, self, bg_color=bg)
        self.view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout.addWidget(self.view)

        self.bridge.output_arrived.connect(self._write_to_xterm)
        self.bridge.exited.connect(self._on_exit)
        self.view.loadFinished.connect(lambda _ok: self.apply_theme(self._theme))

    def _write_to_xterm(self, text: str) -> None:
        self.view.page().runJavaScript(f"window.avelinTerm && window.avelinTerm.write({json.dumps(text)});")

    def _on_exit(self, code: Optional[int]) -> None:
        msg = f"\r\n\x1b[90m[Process exited with code {code}]\x1b[0m\r\n"
        self._write_to_xterm(msg)

    def clear(self) -> None:
        self.view.page().runJavaScript("window.avelinTerm && window.avelinTerm.clear();")

    def focus_terminal(self) -> None:
        self.view.setFocus()
        self.view.page().runJavaScript("window.avelinTerm && window.avelinTerm.focus();")

    def apply_theme(self, theme: str, font_size: int = 13) -> None:
        self._theme = theme
        bg = palette(theme)["bg"]
        self.view.page().setBackgroundColor(QColor(bg))
        self.view.page().runJavaScript(f"window.avelinTerm && window.avelinTerm.setTheme({json.dumps(theme)});")
        self.view.page().runJavaScript(f"window.avelinTerm && window.avelinTerm.setFontSize({int(font_size)});")


class TerminalPanel(QWidget):
    _agent_session_created = Signal(object)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._cwd = services.settings.get("last_project") or os.path.expanduser("~")
        self._tabs: list[_TerminalTab] = []
        self._agent_session_created.connect(self._attach_agent_session, Qt.ConnectionType.QueuedConnection)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(6)

        self.tab_bar = QTabBar()
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.currentChanged.connect(self._on_tab_changed)
        self.tab_bar.tabCloseRequested.connect(self._close_tab)
        bar.addWidget(self.tab_bar, 1)

        self.proc_status = QLabel("Terminal ready")
        self.proc_status.setStyleSheet("color: #8e8e93; font-size: 11px; padding: 0 8px;")
        bar.addWidget(self.proc_status)

        self.shell_combo = QComboBox()
        self.refresh_shells()
        bar.addWidget(self.shell_combo)

        self.cwd_btn = QPushButton(f"📁 {os.path.basename(self._cwd) or self._cwd}")
        self.cwd_btn.setToolTip(f"Working dir: {self._cwd} (click to change)")
        self.cwd_btn.clicked.connect(self._pick_cwd)
        bar.addWidget(self.cwd_btn)

        new_btn = QPushButton("+ New")
        new_btn.clicked.connect(lambda: self.new_terminal())
        bar.addWidget(new_btn)

        ctrl_c_btn = QPushButton("Ctrl+C")
        ctrl_c_btn.setToolTip("Send interrupt signal")
        ctrl_c_btn.clicked.connect(self._interrupt_current)
        bar.addWidget(ctrl_c_btn)

        kill_btn = QPushButton("Kill")
        kill_btn.setProperty("danger", "true")
        kill_btn.setToolTip("Terminate active terminal process")
        kill_btn.clicked.connect(self._kill_current)
        bar.addWidget(kill_btn)

        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self._clear_current)
        bar.addWidget(clear_btn)

        layout.addLayout(bar)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        # Listen for agent-created background processes so user can inspect them live
        self.services.terminals.on_created.append(self._on_agent_terminal)

    def refresh_shells(self) -> None:
        cur = self.shell_combo.currentText()
        self.shell_combo.clear()
        shells = available_shells(self.services.settings.get("git_bash_path", ""))
        self.shell_combo.addItems(shells)
        default = self.services.settings.get("default_shell", "powershell")
        if cur in shells:
            self.shell_combo.setCurrentText(cur)
        elif default in shells:
            self.shell_combo.setCurrentText(default)

    def set_cwd(self, cwd: str, cd_active: bool = False) -> None:
        if cwd and os.path.isdir(cwd):
            self._cwd = os.path.normpath(cwd)
            self.cwd_btn.setText(f"📁 {os.path.basename(self._cwd) or self._cwd}")
            self.cwd_btn.setToolTip(f"Working dir: {self._cwd} (click to change)")
            if cd_active:
                cur = self._current()
                if cur and cur.session.owner == "user" and cur.session.alive:
                    sh = (cur.session.shell or "powershell").lower()
                    if sh in ("powershell", "pwsh"):
                        safe = self._cwd.replace("'", "''")
                        cur.session.write(f"Set-Location -LiteralPath '{safe}'\r")
                    elif sh == "cmd":
                        cur.session.write(f'cd /d "{self._cwd}"\r')
                    else:
                        unix_p = self._cwd.replace("\\", "/")
                        cur.session.write(f'cd "{unix_p}"\r')
                elif not self._tabs:
                    self.new_terminal(cwd=self._cwd)

    def _pick_cwd(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Terminal Working Directory", self._cwd)
        if d:
            self.set_cwd(d)

    def new_terminal(self, shell: str | None = None, cwd: str | None = None) -> None:
        sh = shell or self.shell_combo.currentText() or "powershell"
        target_cwd = cwd or self._cwd
        try:
            sess = self.services.terminals.create(sh, target_cwd, 120, 28, None, "user", sh)
        except Exception as exc:
            QMessageBox.critical(self, "Terminal Error", str(exc))
            return
        self._attach_session(sess)

    def _on_agent_terminal(self, sess: TerminalSession) -> None:
        # Thread-safe Qt QueuedConnection signal from asyncio worker thread
        self._agent_session_created.emit(sess)

    def _attach_agent_session(self, sess: TerminalSession) -> None:
        self.show()
        self._attach_session(sess, switch=True)

    def echo_agent_output(self, text: str) -> None:
        """Mirror live agent run_command commands & output directly into the active Integrated Terminal."""
        if not text:
            return
        if not self.isVisible():
            self.show()
        if not self._tabs:
            self.new_terminal(cwd=self._cwd)
        cur = self._current()
        if cur:
            # Normalize bare LF to CRLF for xterm.js rendering
            norm = text.replace("\r\n", "\n").replace("\n", "\r\n")
            cur._write_to_xterm(norm)

    def _attach_session(self, sess: TerminalSession, switch: bool = True) -> None:
        theme = self.services.settings.get("theme", "dark")
        w = _TerminalTab(sess, theme, self)
        self._tabs.append(w)
        self.stack.addWidget(w)
        label = f"{sess.title}" if sess.owner == "user" else f"[Agent] {sess.title}"
        idx = self.tab_bar.addTab(label)
        self.tab_bar.setTabToolTip(idx, f"{sess.shell} — {sess.cwd} (PID {sess.pid})")
        w.bridge.exited.connect(lambda _c, tab=w: self._refresh_status_if_current(tab))
        if switch:
            self.tab_bar.setCurrentIndex(idx)

    def _refresh_status_if_current(self, tab: _TerminalTab) -> None:
        if self._current() is tab:
            st = "running" if tab.session.alive else f"exited ({tab.session.exit_code})"
            self.proc_status.setText(f"{tab.session.shell} • PID {tab.session.pid} • {st}")

    def _on_tab_changed(self, idx: int) -> None:
        if 0 <= idx < len(self._tabs):
            w = self._tabs[idx]
            self.stack.setCurrentWidget(w)
            st = "running" if w.session.alive else f"exited ({w.session.exit_code})"
            self.proc_status.setText(f"{w.session.shell} • PID {w.session.pid} • {st}")
            w.focus_terminal()

    def _close_tab(self, idx: int) -> None:
        if not (0 <= idx < len(self._tabs)):
            return
        w = self._tabs.pop(idx)
        self.services.terminals.close(w.session.id)
        self.stack.removeWidget(w)
        w.deleteLater()
        self.tab_bar.removeTab(idx)
        if not self._tabs:
            self.proc_status.setText("No active terminal")

    def _current(self) -> Optional[_TerminalTab]:
        idx = self.tab_bar.currentIndex()
        return self._tabs[idx] if 0 <= idx < len(self._tabs) else None

    def _interrupt_current(self) -> None:
        cur = self._current()
        if cur:
            cur.session.interrupt()

    def _kill_current(self) -> None:
        cur = self._current()
        if cur:
            cur.session.terminate()

    def _clear_current(self) -> None:
        cur = self._current()
        if cur:
            cur.clear()

    def focus_terminal(self) -> None:
        self.view.setFocus()
        self.view.page().runJavaScript("window.avelinTerm && window.avelinTerm.focus();")

    def apply_theme(self, theme: str, font_size: int = 13) -> None:
        for t in self._tabs:
            t.apply_theme(theme, font_size)
