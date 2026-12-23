"""Tabbed Monaco Code Editor & Diff Viewer with Cursor-style empty state."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, QObject, Signal, Slot
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QTabBar, QVBoxLayout, QWidget,
)

from avelin.app.config import ASSETS_DIR
from avelin.files import file_manager as fm
from avelin.ui.theme import palette
from avelin.ui.web_bridge import create_web_view


@dataclass
class EditorTab:
    key: str               # file path or "diff:<id>"
    title: str
    kind: str              # "code" | "diff"
    path: str
    content: str = ""
    saved_content: str = ""
    diff_original: str = ""
    diff_modified: str = ""
    dirty: bool = False


class _MonacoBridge(QObject):
    ready = Signal()
    content_changed = Signal(str)
    cursor_changed = Signal(int, int)
    save_requested = Signal()

    @Slot()
    def onReady(self) -> None:
        self.ready.emit()

    @Slot(str)
    def onContentChanged(self, text: str) -> None:
        self.content_changed.emit(text)

    @Slot(int, int)
    def onCursorChanged(self, line: int, col: int) -> None:
        self.cursor_changed.emit(line, col)

    @Slot()
    def onSaveRequested(self) -> None:
        self.save_requested.emit()


class EditorPanel(QWidget):
    cursor_moved = Signal(int, int)
    file_saved = Signal(str)
    open_project_requested = Signal()
    new_project_requested = Signal()
    open_file_dialog_requested = Signal()
    recent_project_clicked = Signal(str)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._tabs: dict[str, EditorTab] = {}
        self._order: list[str] = []
        self._active_key: Optional[str] = None
        self._ready = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tab_header = QWidget()
        top = QHBoxLayout(self.tab_header)
        top.setContentsMargins(6, 4, 6, 4)
        self.tab_bar = QTabBar()
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.currentChanged.connect(self._on_tab_selected)
        self.tab_bar.tabCloseRequested.connect(self._on_tab_close)
        top.addWidget(self.tab_bar, 1)

        self.save_btn = QPushButton("Save")
        self.save_btn.setToolTip("Save active file (Ctrl+S)")
        self.save_btn.clicked.connect(self.save_active)
        self.save_btn.setEnabled(False)
        top.addWidget(self.save_btn)
        self.tab_header.hide()
        layout.addWidget(self.tab_header)

        # Elegant Cursor-style Empty State
        self.empty_widget = self._build_empty_state()
        layout.addWidget(self.empty_widget, 1)

        self.bridge = _MonacoBridge(self)
        self.bridge.ready.connect(self._on_monaco_ready)
        self.bridge.content_changed.connect(self._on_content_changed)
        self.bridge.cursor_changed.connect(self.cursor_moved.emit)
        self.bridge.save_requested.connect(self.save_active)

        bg = palette(services.settings.get("theme", "dark"))["bg"]
        self.web, self._channel = create_web_view("monaco.html", self.bridge, self, bg_color=bg)
        self.web.hide()
        layout.addWidget(self.web, 1)

        self.refresh_recent_projects()

    def _build_empty_state(self) -> QWidget:
        wrap = QWidget()
        outer = QVBoxLayout(wrap)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        box = QWidget()
        cl = QVBoxLayout(box)
        cl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.setSpacing(10)

        logo_png = ASSETS_DIR / "avelin_logo.png"
        if logo_png.exists():
            pic = QLabel()
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pic.setPixmap(QPixmap(str(logo_png)).scaled(
                52, 52, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            ))
            cl.addWidget(pic)

        title = QLabel("AVELIN CODE")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 18px; font-weight: 700; letter-spacing: 1px; color: #8e8e93;")
        cl.addWidget(title)

        sub = QLabel("Select a file from Explorer to view or edit code.")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet("color: #6b7280; font-size: 12.5px;")
        cl.addWidget(sub)

        outer.addWidget(box)
        return wrap

    def refresh_recent_projects(self) -> None:
        pass

    def apply_theme(self, theme: str, font_size: int) -> None:
        bg = palette(theme)["bg"]
        self.web.page().setBackgroundColor(QColor(bg))
        self._js(f"window.avelinEditor.setTheme({json.dumps(theme)});")
        self._js(f"window.avelinEditor.setFontSize({int(font_size)});")
        opts = {
            "fontFamily": self.services.settings.get("editor_font", "Cascadia Code, Consolas, monospace"),
            "minimap": {"enabled": bool(self.services.settings.get("editor.minimap", True))},
            "wordWrap": self.services.settings.get("editor.word_wrap", "off"),
            "tabSize": int(self.services.settings.get("editor.tab_size", 4)),
        }
        self._js(f"window.avelinEditor.setOptions({json.dumps(opts)});")

    def _js(self, code: str) -> None:
        self.web.page().runJavaScript(code)

    def _on_monaco_ready(self) -> None:
        self._ready = True
        self.apply_theme(self.services.settings.get("theme", "dark"),
                         self.services.settings.get("font_size", 13))
        if self._active_key and self._active_key in self._tabs:
            self._render_tab(self._tabs[self._active_key])

    def _render_tab(self, tab: EditorTab) -> None:
        self.setVisible(True)
        self.empty_widget.hide()
        self.tab_header.show()
        self.web.show()
        if not self._ready:
            return
        if tab.kind == "diff":
            self._js(f"window.avelinEditor.openDiff({json.dumps(tab.path)}, "
                     f"{json.dumps(tab.diff_original)}, {json.dumps(tab.diff_modified)});")
            self.save_btn.setEnabled(False)
        else:
            self._js(f"window.avelinEditor.openCode({json.dumps(tab.path)}, {json.dumps(tab.content)});")
            self.save_btn.setEnabled(tab.dirty)

    def open_file(self, path: str) -> None:
        norm = os.path.normpath(os.path.abspath(path))
        if norm in self._tabs:
            idx = self._order.index(norm)
            self.tab_bar.setCurrentIndex(idx)
            t = self._tabs[norm]
            if not t.dirty and os.path.isfile(norm) and not fm.is_binary(norm):
                try:
                    txt = fm.read_text(norm)
                    if txt != t.content:
                        t.content = t.saved_content = txt
                        self._render_tab(t)
                except Exception:
                    pass
            return
        if not os.path.isfile(norm):
            return
        if fm.is_binary(norm):
            QMessageBox.information(self, "Binary File", f"Cannot open binary file in text editor:\n{norm}")
            return
        try:
            content = fm.read_text(norm)
        except Exception as exc:
            QMessageBox.warning(self, "Open File Failed", str(exc))
            return
        tab = EditorTab(key=norm, title=os.path.basename(norm), kind="code", path=norm,
                        content=content, saved_content=content)
        self._add_tab(tab)

    def open_diff(self, key: str, title: str, path: str, original: str, modified: str) -> None:
        if key in self._tabs:
            tab = self._tabs[key]
            tab.diff_original = original
            tab.diff_modified = modified
            idx = self._order.index(key)
            self.tab_bar.setCurrentIndex(idx)
            self._render_tab(tab)
            return
        tab = EditorTab(key=key, title=title, kind="diff", path=path,
                        diff_original=original, diff_modified=modified)
        self._add_tab(tab)

    def _add_tab(self, tab: EditorTab) -> None:
        self._tabs[tab.key] = tab
        self._order.append(tab.key)
        idx = self.tab_bar.addTab(tab.title)
        self.tab_bar.setTabToolTip(idx, tab.path)
        self.tab_bar.setCurrentIndex(idx)
        self._active_key = tab.key
        self._render_tab(tab)

    def _on_tab_selected(self, idx: int) -> None:
        if 0 <= idx < len(self._order):
            key = self._order[idx]
            self._active_key = key
            self._render_tab(self._tabs[key])

    def _on_tab_close(self, idx: int) -> None:
        if not (0 <= idx < len(self._order)):
            return
        key = self._order[idx]
        tab = self._tabs[key]
        if tab.dirty:
            ans = QMessageBox.question(
                self, "Unsaved Changes",
                f"Save changes to {tab.title} before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return
            if ans == QMessageBox.StandardButton.Save:
                self.save_tab(key)
        self._order.pop(idx)
        self._tabs.pop(key, None)
        self.tab_bar.removeTab(idx)
        if not self._order:
            self._active_key = None
            self.web.hide()
            self.tab_header.hide()
            self.empty_widget.show()
            self.save_btn.setEnabled(False)

    def _on_content_changed(self, text: str) -> None:
        if not self._active_key or self._active_key not in self._tabs:
            return
        tab = self._tabs[self._active_key]
        if tab.kind != "code":
            return
        tab.content = text
        dirty = (text != tab.saved_content)
        if dirty != tab.dirty:
            tab.dirty = dirty
            idx = self._order.index(tab.key)
            self.tab_bar.setTabText(idx, ("● " if dirty else "") + tab.title)
            self.save_btn.setEnabled(dirty)

    def save_active(self) -> None:
        if self._active_key:
            self.save_tab(self._active_key)

    def save_all(self) -> None:
        for key in list(self._order):
            if self._tabs[key].dirty:
                self.save_tab(key)

    def save_tab(self, key: str) -> None:
        tab = self._tabs.get(key)
        if not tab or tab.kind != "code":
            return
        try:
            fm.write_text(tab.path, tab.content)
            tab.saved_content = tab.content
            tab.dirty = False
            idx = self._order.index(key)
            self.tab_bar.setTabText(idx, tab.title)
            if key == self._active_key:
                self.save_btn.setEnabled(False)
            self.file_saved.emit(tab.path)
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))

    def refresh_open_file(self, path: str) -> None:
        norm = os.path.normpath(os.path.abspath(path))
        tab = self._tabs.get(norm)
        if tab and not tab.dirty and os.path.isfile(norm):
            try:
                txt = fm.read_text(norm)
                tab.content = tab.saved_content = txt
                if self._active_key == norm:
                    self._render_tab(tab)
            except Exception:
                pass

    # Edit menu hooks
    def undo(self) -> None: self._js("window.avelinEditor.undo();")
    def redo(self) -> None: self._js("window.avelinEditor.redo();")
    def find(self) -> None: self._js("window.avelinEditor.find();")
    def replace(self) -> None: self._js("window.avelinEditor.replace();")
