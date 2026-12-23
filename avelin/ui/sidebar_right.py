"""Right sidebar: Agent status, task plan, file changes (click for diff), and execution log."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)


class RightSidebar(QWidget):
    open_file_change_diff = Signal(int)  # change_id

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._agent_labels: dict[str, QLabel] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        # Agent status box
        ag_box = QGroupBox("Agent Status")
        agl = QVBoxLayout(ag_box)
        for role in ("manager", "coder", "debugger", "reviewer"):
            row = QHBoxLayout()
            name_lbl = QLabel(role.capitalize())
            name_lbl.setFixedWidth(72)
            name_lbl.setStyleSheet("font-weight: 600;")
            st_lbl = QLabel("idle")
            st_lbl.setStyleSheet("color: #8b949e;")
            st_lbl.setWordWrap(True)
            row.addWidget(name_lbl)
            row.addWidget(st_lbl, 1)
            agl.addLayout(row)
            self._agent_labels[role] = st_lbl
        layout.addWidget(ag_box)

        tabs = QTabWidget()

        # Tab 1: Plan & File Changes
        work_tab = QWidget()
        wl = QVBoxLayout(work_tab)
        wl.setContentsMargins(4, 4, 4, 4)
        wl.addWidget(QLabel("Task Progress:"))
        self.plan_list = QListWidget()
        self.plan_list.setMaximumHeight(190)
        wl.addWidget(self.plan_list)

        wl.addWidget(QLabel("File Changes (click to inspect diff):"))
        self.changes_list = QListWidget()
        self.changes_list.itemClicked.connect(self._on_change_clicked)
        wl.addWidget(self.changes_list, 1)
        tabs.addTab(work_tab, "Progress")

        # Tab 2: Execution Log & Usage
        log_tab = QWidget()
        ll = QVBoxLayout(log_tab)
        ll.setContentsMargins(4, 4, 4, 4)
        lbar = QHBoxLayout()
        ref = QPushButton("Refresh")
        ref.clicked.connect(self.refresh_log)
        lbar.addWidget(ref)
        clr = QPushButton("Clear")
        clr.clicked.connect(self._clear_log)
        lbar.addWidget(clr)
        ll.addLayout(lbar)
        self.log_list = QListWidget()
        ll.addWidget(self.log_list, 1)
        self.usage_lbl = QLabel("")
        self.usage_lbl.setWordWrap(True)
        self.usage_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        ll.addWidget(self.usage_lbl)
        tabs.addTab(log_tab, "Log & Usage")

        layout.addWidget(tabs, 1)
        self.refresh_log()

    def set_agent_status(self, role: str, status: str, detail: str = "") -> None:
        lbl = self._agent_labels.get(role)
        if not lbl:
            return
        color = {"working": "#58a6ff", "done": "#3fb950", "error": "#f85149", "cancelled": "#d29922"}.get(status, "#8b949e")
        txt = f"{status}" + (f" — {detail}" if detail else "")
        lbl.setText(txt)
        lbl.setStyleSheet(f"color: {color};")

    def reset_agents(self) -> None:
        for role in self._agent_labels:
            self.set_agent_status(role, "idle")

    def update_plan(self, steps: list[dict]) -> None:
        self.plan_list.clear()
        icons = {"pending": "○", "in_progress": "◐", "done": "✓", "failed": "✗"}
        for s in steps:
            st = s.get("status", "pending")
            it = QListWidgetItem(f"{icons.get(st, '•')} {s.get('title', '')}")
            self.plan_list.addItem(it)

    def add_file_change(self, data: dict) -> None:
        path = data.get("path", "")
        action = data.get("action", "")
        add, rem = data.get("added", 0), data.get("removed", 0)
        stats = f" (+{add} -{rem})" if (add or rem) else ""
        it = QListWidgetItem(f"[{action}] {os.path.basename(path)}{stats}")
        it.setToolTip(path)
        it.setData(Qt.ItemDataRole.UserRole, data.get("change_id"))
        self.changes_list.addItem(it)
        self.changes_list.scrollToBottom()

    def clear_session_changes(self) -> None:
        self.plan_list.clear()
        self.changes_list.clear()

    def _on_change_clicked(self, item: QListWidgetItem) -> None:
        cid = item.data(Qt.ItemDataRole.UserRole)
        if cid:
            self.open_file_change_diff.emit(int(cid))

    def refresh_log(self) -> None:
        self.log_list.clear()
        for row in self.services.db.get_log(100):
            ts = time.strftime("%H:%M:%S", time.localtime(row["ts"]))
            it = QListWidgetItem(f"[{ts}] {row['action']} ({row['status']}) — {row['detail'][:80]}")
            it.setToolTip(row["detail"])
            self.log_list.addItem(it)
        summary = self.services.db.usage_summary()
        if summary:
            lines = [f"{r['provider']}/{r['model']}: {r['input_tokens']}+{r['output_tokens']} tok (${r['cost']:.4f})"
                     for r in summary[:5]]
            self.usage_lbl.setText("Usage:\n" + "\n".join(lines))
        else:
            self.usage_lbl.setText("No token usage recorded yet.")

    def _clear_log(self) -> None:
        self.services.db.clear_log()
        self.refresh_log()
