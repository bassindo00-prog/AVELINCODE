"""Folder attachment file-selector dialog and Create New Project dialog."""
from __future__ import annotations

import os
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
)

from avelin.agent.attachments import describe_attachment
from avelin.files import file_manager as fm


class FolderFilesDialog(QDialog):
    """Lets the user select specific files from a folder to attach to AI context."""

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.folder = os.path.normpath(folder)
        self.selected_files: list[str] = []
        self.setWindowTitle(f"Select Files from {os.path.basename(self.folder) or self.folder}")
        self.resize(640, 480)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Folder: {self.folder}\nChoose which files to attach to the AI context:"))

        top = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by filename or extension (e.g. .py, config)…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter_edit, 1)

        sel_all = QPushButton("Select Visible")
        sel_all.clicked.connect(lambda: self._set_visible_checked(True))
        top.addWidget(sel_all)
        clr_all = QPushButton("Clear")
        clr_all.clicked.connect(lambda: self._set_visible_checked(False))
        top.addWidget(clr_all)
        layout.addLayout(top)

        self.list = QListWidget()
        layout.addWidget(self.list, 1)

        count = 0
        for dirpath, _dirs, files in fm.walk(self.folder, max_depth=6):
            for fname in files:
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, self.folder)
                info = describe_attachment(full)
                it = QListWidgetItem(f"{rel}   ({info.kind}, {info.size_label})")
                it.setData(Qt.ItemDataRole.UserRole, full)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
                self.list.addItem(it)
                count += 1
                if count >= 600:
                    break
            if count >= 600:
                break

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        attach = QPushButton("Attach Selected")
        attach.setProperty("primary", "true")
        attach.clicked.connect(self._accept)
        btns.addWidget(attach)
        layout.addLayout(btns)

    def _apply_filter(self, q: str) -> None:
        q = q.strip().lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    def _set_visible_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.list.count()):
            it = self.list.item(i)
            if not it.isHidden():
                it.setCheckState(state)

    def _accept(self) -> None:
        self.selected_files = [
            self.list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not self.selected_files:
            QMessageBox.information(self, "No Files Selected", "Select at least one file to attach.")
            return
        self.accept()


class NewProjectDialog(QDialog):
    """Dialog to create a new project folder and optionally initialize Git."""

    def __init__(self, default_parent: str, parent=None):
        super().__init__(parent)
        self.created_path: str = ""
        self.init_git: bool = True
        self.setWindowTitle("Create New Project")
        self.resize(520, 210)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        row = QHBoxLayout()
        self.parent_edit = QLineEdit(default_parent)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._pick_parent)
        row.addWidget(self.parent_edit, 1)
        row.addWidget(browse)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. my-app")
        self.git_check = QCheckBox("Initialize Git repository (git init)")
        self.git_check.setChecked(True)

        form.addRow("Location:", row)
        form.addRow("Project Name:", self.name_edit)
        form.addRow("", self.git_check)
        layout.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        create = QPushButton("Create & Open")
        create.setProperty("primary", "true")
        create.clicked.connect(self._create)
        btns.addWidget(create)
        layout.addLayout(btns)

    def _pick_parent(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Parent Folder", self.parent_edit.text())
        if d:
            self.parent_edit.setText(d)

    def _create(self) -> None:
        parent_dir = self.parent_edit.text().strip()
        name = self.name_edit.text().strip()
        if not parent_dir or not name:
            QMessageBox.warning(self, "Invalid Input", "Provide both location and project name.")
            return
        target = os.path.normpath(os.path.join(parent_dir, name))
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as exc:
            QMessageBox.critical(self, "Create Project Failed", str(exc))
            return
        self.created_path = target
        self.init_git = self.git_check.isChecked()
        self.accept()
