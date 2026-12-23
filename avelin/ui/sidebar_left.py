"""Antigravity-style Activity Bar + Primary Sidebar (Explorer, Search, Git, Chat History)."""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal, QDir, QModelIndex, QSize
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QPushButton, QStackedWidget, QToolButton, QTreeView, QVBoxLayout, QWidget,
)
from PySide6.QtWidgets import QFileSystemModel

from avelin.files import file_manager as fm
from avelin.git.git_manager import GitError
from avelin.ui.icons import lucide_icon
from avelin.ui.theme import palette


class ExplorerTab(QWidget):
    open_file_requested = Signal(str)
    open_in_terminal_requested = Signal(str)
    set_project_requested = Signal(str)
    attach_to_chat_requested = Signal(str)
    open_project_dialog_requested = Signal()
    new_project_requested = Signal()
    close_project_requested = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._current_root = services.settings.get("last_project") or os.path.expanduser("~")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # Project Switcher bar
        pbar = QHBoxLayout()
        self.proj_label = QLabel("EXPLORER")
        self.proj_label.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.6px; color: #8e8e93;")
        pbar.addWidget(self.proj_label, 1)

        self.switch_btn = QPushButton("Project ▾")
        self.switch_btn.setStyleSheet("padding: 2px 8px; font-size: 11.5px;")
        self.switch_btn.clicked.connect(self._show_project_menu)
        pbar.addWidget(self.switch_btn)
        layout.addLayout(pbar)

        # Drive + quick nav
        nav = QHBoxLayout()
        self.drive_combo = QComboBox()
        for d in fm.list_drives():
            self.drive_combo.addItem(d, d)
        self.drive_combo.currentTextChanged.connect(self._on_drive_selected)
        nav.addWidget(self.drive_combo)

        proj_btn = QPushButton("Root")
        proj_btn.setToolTip("Jump to active project root")
        proj_btn.clicked.connect(self._jump_project)
        nav.addWidget(proj_btn)

        refresh_btn = QPushButton("↻")
        refresh_btn.setFixedWidth(28)
        refresh_btn.clicked.connect(self.refresh)
        nav.addWidget(refresh_btn)
        layout.addLayout(nav)

        # Tree
        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot | QDir.Filter.Hidden)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        for col in (1, 2, 3):
            self.tree.hideColumn(col)
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.clicked.connect(self._on_double_click)
        self.tree.doubleClicked.connect(self._on_double_click)
        layout.addWidget(self.tree, 1)

        self.set_root(self._current_root)

    def _show_project_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Open Existing Project…", self.open_project_dialog_requested.emit)
        menu.addAction("Create New Project…", self.new_project_requested.emit)
        menu.addAction("Close Project", self.close_project_requested.emit)
        recents = self.services.settings.get("recent_projects", []) or []
        if recents:
            menu.addSeparator()
            for p in recents[:10]:
                label = f"{os.path.basename(p) or p}  ({p})"
                menu.addAction(label, lambda path=p: self.set_project_requested.emit(path))
        menu.exec(self.switch_btn.mapToGlobal(self.switch_btn.rect().bottomLeft()))

    def set_root(self, path: str | None) -> None:
        if not path or not os.path.isdir(path):
            self.proj_label.setText("NO PROJECT")
            return
        self._current_root = os.path.normpath(path)
        self.proj_label.setText((os.path.basename(self._current_root) or self._current_root).upper())
        idx = self.model.setRootPath(self._current_root)
        self.tree.setRootIndex(idx)
        drive = os.path.splitdrive(self._current_root)[0] + "\\"
        didx = self.drive_combo.findText(drive, Qt.MatchFlag.MatchFixedString)
        if didx >= 0:
            self.drive_combo.blockSignals(True)
            self.drive_combo.setCurrentIndex(didx)
            self.drive_combo.blockSignals(False)

    def _on_drive_selected(self, drive: str) -> None:
        if os.path.isdir(drive):
            self.set_root(drive)

    def _jump_project(self) -> None:
        p = self.services.settings.get("last_project")
        if p and os.path.isdir(p):
            self.set_root(p)

    def refresh(self) -> None:
        self.set_root(self._current_root)

    def _on_double_click(self, index: QModelIndex) -> None:
        path = self.model.filePath(index)
        if os.path.isfile(path):
            self.open_file_requested.emit(path)

    def _context_menu(self, pos) -> None:
        idx = self.tree.indexAt(pos)
        path = self.model.filePath(idx) if idx.isValid() else self._current_root
        is_dir = os.path.isdir(path)
        parent_dir = path if is_dir else os.path.dirname(path)

        menu = QMenu(self)
        if not is_dir:
            menu.addAction("Open in Editor", lambda: self.open_file_requested.emit(path))
            menu.addAction("Attach to Chat", lambda: self.attach_to_chat_requested.emit(path))
        else:
            menu.addAction("Set as Project Root", lambda: self.set_project_requested.emit(path))
            menu.addAction("Attach Files from Folder…", lambda: self.attach_to_chat_requested.emit(path))
            menu.addAction("Open in Terminal", lambda: self.open_in_terminal_requested.emit(path))
        menu.addSeparator()
        menu.addAction("New File…", lambda: self._new_file(parent_dir))
        menu.addAction("New Folder…", lambda: self._new_folder(parent_dir))
        if idx.isValid():
            menu.addAction("Rename…", lambda: self._rename(path))
            menu.addAction("Move to…", lambda: self._move(path))
            menu.addAction("Delete", lambda: self._delete(path))
            menu.addSeparator()
            menu.addAction("Copy Path", lambda: QGuiApplication.clipboard().setText(path))
            menu.addAction("Properties / Metadata", lambda: self._info(path))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _new_file(self, folder: str) -> None:
        name, ok = QInputDialog.getText(self, "New File", f"Create file in {folder}:")
        if ok and name.strip():
            target = os.path.join(folder, name.strip())
            try:
                fm.write_text(target, "")
                self.open_file_requested.emit(target)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _new_folder(self, folder: str) -> None:
        name, ok = QInputDialog.getText(self, "New Folder", f"Create folder in {folder}:")
        if ok and name.strip():
            try:
                os.makedirs(os.path.join(folder, name.strip()), exist_ok=True)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _rename(self, path: str) -> None:
        new_name, ok = QInputDialog.getText(self, "Rename", "New name:", text=os.path.basename(path))
        if ok and new_name.strip():
            dst = os.path.join(os.path.dirname(path), new_name.strip())
            try:
                fm.move_path(path, dst)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _move(self, path: str) -> None:
        dst = QFileDialog.getExistingDirectory(self, "Move to Folder", os.path.dirname(path))
        if dst:
            try:
                fm.move_path(path, dst)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _delete(self, path: str) -> None:
        ans = QMessageBox.question(self, "Delete", f"Move to Recycle Bin / delete?\n{path}")
        if ans == QMessageBox.StandardButton.Yes:
            try:
                fm.delete_path(path, True)
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _info(self, path: str) -> None:
        try:
            meta = fm.metadata(path)
            QMessageBox.information(self, "File Metadata", "\n".join(f"{k}: {v}" for k, v in meta.items()))
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))


class SearchTab(QWidget):
    open_file_requested = Signal(str)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._cwd = services.settings.get("last_project") or os.path.expanduser("~")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        hdr = QLabel("SEARCH IN PROJECT")
        hdr.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.6px; color: #8e8e93;")
        layout.addWidget(hdr)

        self.query = QLineEdit()
        self.query.setPlaceholderText("Search text (regex) or filename…")
        self.query.returnPressed.connect(self._run)
        layout.addWidget(self.query)

        row = QHBoxLayout()
        self.glob_edit = QLineEdit("*")
        self.glob_edit.setPlaceholderText("File filter e.g. *.py")
        row.addWidget(self.glob_edit, 1)
        btn = QPushButton("Search")
        btn.setProperty("primary", "true")
        btn.clicked.connect(self._run)
        row.addWidget(btn)
        layout.addLayout(row)

        self.results = QListWidget()
        self.results.itemClicked.connect(self._on_clicked)
        layout.addWidget(self.results, 1)

    def set_cwd(self, cwd: str) -> None:
        if cwd and os.path.isdir(cwd):
            self._cwd = cwd

    def _run(self) -> None:
        q = self.query.text().strip()
        if not q or not os.path.isdir(self._cwd):
            return
        self.results.clear()
        try:
            hits = fm.grep(self._cwd, q, self.glob_edit.text().strip() or "*", limit=150)
        except Exception as exc:
            self.results.addItem(f"Regex error: {exc}")
            return
        for h in hits:
            rel = os.path.relpath(h["path"], self._cwd)
            it = QListWidgetItem(f"{rel}:{h['line']} — {h['text'][:80]}")
            it.setData(Qt.ItemDataRole.UserRole, h["path"])
            it.setToolTip(f"{h['path']}:{h['line']}\n{h['text']}")
            self.results.addItem(it)
        if not hits:
            self.results.addItem("(No matches)")

    def _on_clicked(self, item: QListWidgetItem) -> None:
        p = item.data(Qt.ItemDataRole.UserRole)
        if p and os.path.isfile(p):
            self.open_file_requested.emit(p)


class HistoryTab(QWidget):
    conversation_selected = Signal(int)
    new_chat_requested = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._cwd = services.settings.get("last_project") or ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        hbar = QHBoxLayout()
        hdr = QLabel("CHAT SESSIONS")
        hdr.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.6px; color: #8e8e93;")
        hbar.addWidget(hdr, 1)
        nb = QPushButton("+ New")
        nb.setStyleSheet("padding: 2px 8px; font-size: 11.5px;")
        nb.clicked.connect(self.new_chat_requested.emit)
        hbar.addWidget(nb)
        layout.addLayout(hbar)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter past chats…")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)

        self.only_proj = QCheckBox("Only active project")
        self.only_proj.setChecked(True)
        self.only_proj.toggled.connect(lambda _v: self.refresh())
        layout.addWidget(self.only_proj)

        self.list = QListWidget()
        self.list.itemClicked.connect(lambda it: self.conversation_selected.emit(it.data(Qt.ItemDataRole.UserRole)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.list, 1)
        self.refresh()

    def set_cwd(self, cwd: str) -> None:
        self._cwd = cwd or ""
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        proj_filter = self._cwd if (self.only_proj.isChecked() and self._cwd) else None
        rows = self.services.db.list_conversations(200, self.search.text().strip(), project=proj_filter)
        for c in rows:
            proj = os.path.basename(c.get("project") or "") or ""
            label = c["title"] if proj_filter else (f"{c['title']}  [{proj}]" if proj else c["title"])
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, c["id"])
            it.setToolTip(c.get("project") or "")
            self.list.addItem(it)

    def _menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if not it:
            return
        cid = it.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("Rename…", lambda: self._rename(cid, it.text()))
        menu.addAction("Delete", lambda: self._delete(cid))
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _rename(self, cid: int, old: str) -> None:
        title, ok = QInputDialog.getText(self, "Rename Chat", "Title:", text=old)
        if ok and title.strip():
            self.services.db.rename_conversation(cid, title.strip())
            self.refresh()

    def _delete(self, cid: int) -> None:
        if QMessageBox.question(self, "Delete Chat", "Delete this conversation?") == QMessageBox.StandardButton.Yes:
            self.services.db.delete_conversation(cid)
            self.refresh()


class GitTab(QWidget):
    open_diff_requested = Signal(str, str, str, str, str)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._cwd = services.settings.get("last_project") or os.path.expanduser("~")
        self._root: Optional[str] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        hdr = QLabel("SOURCE CONTROL")
        hdr.setStyleSheet("font-weight: 700; font-size: 11px; letter-spacing: 0.6px; color: #8e8e93;")
        layout.addWidget(hdr)

        bbar = QHBoxLayout()
        self.branch_combo = QComboBox()
        self.branch_combo.activated.connect(self._switch_branch)
        bbar.addWidget(self.branch_combo, 1)
        new_br = QPushButton("+Br")
        new_br.setToolTip("Create new branch")
        new_br.clicked.connect(self._new_branch)
        bbar.addWidget(new_br)
        merge_br = QPushButton("Merge")
        merge_br.clicked.connect(self._merge_branch)
        bbar.addWidget(merge_br)
        ref_btn = QPushButton("↻")
        ref_btn.setFixedWidth(28)
        ref_btn.clicked.connect(self.refresh)
        bbar.addWidget(ref_btn)
        layout.addLayout(bbar)

        self.no_repo_box = QWidget()
        nr_l = QVBoxLayout(self.no_repo_box)
        nr_l.addWidget(QLabel("Current folder is not a Git repository."))
        init_btn = QPushButton("Initialize Repository (git init)")
        init_btn.clicked.connect(self._git_init)
        nr_l.addWidget(init_btn)
        clone_btn = QPushButton("Clone Repository…")
        clone_btn.clicked.connect(self._git_clone)
        nr_l.addWidget(clone_btn)
        layout.addWidget(self.no_repo_box)

        self.repo_box = QWidget()
        rl = QVBoxLayout(self.repo_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #8e8e93; font-size: 11.5px;")
        rl.addWidget(self.status_lbl)

        self.conflict_bar = QPushButton("⚠ Merge Conflicts — Abort Merge")
        self.conflict_bar.setProperty("danger", "true")
        self.conflict_bar.setVisible(False)
        self.conflict_bar.clicked.connect(self._abort_merge)
        rl.addWidget(self.conflict_bar)

        self.commit_msg = QLineEdit()
        self.commit_msg.setPlaceholderText("Commit message…")
        rl.addWidget(self.commit_msg)

        cbtns = QHBoxLayout()
        stage_all = QPushButton("Stage All")
        stage_all.clicked.connect(self._stage_all)
        cbtns.addWidget(stage_all)
        commit_btn = QPushButton("Commit")
        commit_btn.setProperty("primary", "true")
        commit_btn.clicked.connect(self._commit)
        cbtns.addWidget(commit_btn)
        rl.addLayout(cbtns)

        sbtns = QHBoxLayout()
        for label, fn in (("Pull", self._pull), ("Push", self._push), ("Fetch", self._fetch)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            sbtns.addWidget(b)
        rl.addLayout(sbtns)

        rl.addWidget(QLabel("Changes:"))
        self.changes_list = QListWidget()
        self.changes_list.itemClicked.connect(self._open_file_diff)
        self.changes_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.changes_list.customContextMenuRequested.connect(self._change_menu)
        rl.addWidget(self.changes_list, 1)

        rl.addWidget(QLabel("Recent Commits:"))
        self.commits_list = QListWidget()
        self.commits_list.setMaximumHeight(140)
        self.commits_list.itemClicked.connect(self._show_commit)
        rl.addWidget(self.commits_list)

        layout.addWidget(self.repo_box, 1)
        self.refresh()

    def set_cwd(self, cwd: str) -> None:
        self._cwd = cwd
        self.refresh()

    def refresh(self) -> None:
        git = self.services.git
        if not git.available or not self._cwd or not os.path.isdir(self._cwd):
            self.no_repo_box.show()
            self.repo_box.hide()
            return
        self._root = git.repo_root(self._cwd)
        if not self._root:
            self.no_repo_box.show()
            self.repo_box.hide()
            self.branch_combo.clear()
            return
        self.no_repo_box.hide()
        self.repo_box.show()
        try:
            st = git.status(self._root)
            branches = git.branches(self._root)
            self.branch_combo.blockSignals(True)
            self.branch_combo.clear()
            self.branch_combo.addItems(branches)
            if st.branch:
                self.branch_combo.setCurrentText(st.branch)
            self.branch_combo.blockSignals(False)

            sync_info = f"↑{st.ahead} ↓{st.behind}" if st.upstream else "no upstream"
            self.status_lbl.setText(f"{st.branch} ({sync_info}) • {len(st.files)} change(s)")
            self.conflict_bar.setVisible(bool(st.conflicts))

            self.changes_list.clear()
            for f in st.files:
                prefix = "● " if f.staged else "  "
                flag = "⚠ " if f.conflicted else ""
                it = QListWidgetItem(f"{prefix}{flag}[{f.label}] {f.path}")
                it.setData(Qt.ItemDataRole.UserRole, f)
                self.changes_list.addItem(it)

            self.commits_list.clear()
            for c in git.log(self._root, 25):
                it = QListWidgetItem(f"{c['short']} — {c['subject']} ({c['author']})")
                it.setData(Qt.ItemDataRole.UserRole, c["hash"])
                self.commits_list.addItem(it)
        except GitError as exc:
            self.status_lbl.setText(f"Git error: {exc}")

    def _run_git(self, fn) -> None:
        try:
            out = fn()
            if out:
                QMessageBox.information(self, "Git", out[:1200])
        except GitError as exc:
            QMessageBox.warning(self, "Git Error", str(exc))
        self.refresh()

    def _git_init(self) -> None: self._run_git(lambda: self.services.git.init(self._cwd))

    def _git_clone(self) -> None:
        url, ok = QInputDialog.getText(self, "Git Clone", "Repository URL:")
        if not ok or not url.strip():
            return
        dest = QFileDialog.getExistingDirectory(self, "Clone into Folder", self._cwd or os.path.expanduser("~"))
        if dest:
            self._run_git(lambda: self.services.git.clone(url.strip(), dest))

    def _stage_all(self) -> None:
        if self._root:
            self._run_git(lambda: (self.services.git.add(self._root), "")[1])

    def _commit(self) -> None:
        if not self._root:
            return
        msg = self.commit_msg.text().strip()
        if not msg:
            QMessageBox.warning(self, "Commit", "Enter a commit message.")
            return
        self._run_git(lambda: self.services.git.commit(self._root, msg))
        self.commit_msg.clear()

    def _pull(self) -> None:
        if self._root: self._run_git(lambda: self.services.git.pull(self._root))
    def _push(self) -> None:
        if self._root: self._run_git(lambda: self.services.git.push(self._root))
    def _fetch(self) -> None:
        if self._root: self._run_git(lambda: self.services.git.fetch(self._root))

    def _switch_branch(self, idx: int) -> None:
        if self._root and idx >= 0:
            br = self.branch_combo.itemText(idx)
            self._run_git(lambda: self.services.git.checkout(self._root, br))

    def _new_branch(self) -> None:
        if not self._root: return
        br, ok = QInputDialog.getText(self, "New Branch", "Branch name:")
        if ok and br.strip():
            self._run_git(lambda: self.services.git.checkout(self._root, br.strip(), create=True))

    def _merge_branch(self) -> None:
        if not self._root: return
        branches = self.services.git.branches(self._root)
        br, ok = QInputDialog.getItem(self, "Merge Branch", "Merge branch into current:", branches, 0, False)
        if ok and br:
            self._run_git(lambda: self.services.git.merge(self._root, br))

    def _abort_merge(self) -> None:
        if self._root: self._run_git(lambda: self.services.git.merge_abort(self._root))

    def _open_file_diff(self, item: QListWidgetItem) -> None:
        if not self._root: return
        fs = item.data(Qt.ItemDataRole.UserRole)
        full = os.path.join(self._root, fs.path)
        orig = self.services.git.show_head(self._root, fs.path)
        mod = fm.read_text(full) if os.path.isfile(full) and not fm.is_binary(full) else ""
        self.open_diff_requested.emit(f"gitdiff:{fs.path}", f"Diff: {os.path.basename(fs.path)}", full, orig, mod)

    def _change_menu(self, pos) -> None:
        it = self.changes_list.itemAt(pos)
        if not it or not self._root: return
        fs = it.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        if fs.staged:
            menu.addAction("Unstage", lambda: self._run_git(lambda: (self.services.git.unstage(self._root, [fs.path]), "")[1]))
        else:
            menu.addAction("Stage", lambda: self._run_git(lambda: (self.services.git.add(self._root, [fs.path]), "")[1]))
        menu.addAction("Discard Changes", lambda: self._discard(fs.path))
        menu.exec(self.changes_list.viewport().mapToGlobal(pos))

    def _discard(self, rel_path: str) -> None:
        if QMessageBox.question(self, "Discard Changes", f"Discard changes to {rel_path}?") == QMessageBox.StandardButton.Yes:
            self._run_git(lambda: (self.services.git.discard(self._root, [rel_path]), "")[1])

    def _show_commit(self, item: QListWidgetItem) -> None:
        if not self._root: return
        sha = item.data(Qt.ItemDataRole.UserRole)
        QMessageBox.information(self, f"Commit {sha[:8]}", self.services.git.show_commit(self._root, sha)[:4000])


class LeftSidebar(QWidget):
    """Far-left Activity Bar (44px) + Primary Sidebar stack."""
    open_settings_requested = Signal()
    open_integrations_requested = Signal()
    open_build_studio_requested = Signal()
    explorer_activated = Signal()

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Activity Bar
        self.act_bar = QFrame()
        self.act_bar.setFixedWidth(44)
        self.act_bar.setStyleSheet("border-right: 1px solid #2a2a2e;")
        al = QVBoxLayout(self.act_bar)
        al.setContentsMargins(4, 8, 4, 8)
        al.setSpacing(6)

        self._btn_group = QButtonGroup(self)
        self._btn_group.setExclusive(True)
        self._act_buttons: list[tuple[QToolButton, str]] = []

        for idx, (ico, tip) in enumerate((
            ("folder", "Explorer"),
            ("search", "Search in Project"),
            ("git-branch", "Source Control (Git)"),
            ("history", "Chat Sessions"),
        )):
            btn = QToolButton()
            btn.setObjectName("IconBtn")
            btn.setIconSize(QSize(18, 18))
            btn.setFixedSize(34, 34)
            btn.setToolTip(tip)
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _=False, i=idx: self.show_panel(i))
            self._btn_group.addButton(btn, idx)
            self._act_buttons.append((btn, ico))
            al.addWidget(btn)

        al.addSpacing(8)
        self.integrations_btn = QToolButton()
        self.integrations_btn.setObjectName("IconBtn")
        self.integrations_btn.setIconSize(QSize(18, 18))
        self.integrations_btn.setFixedSize(34, 34)
        self.integrations_btn.setToolTip("Integrations (Gmail, Drive, Hostinger, Canva, YouTube)")
        self.integrations_btn.clicked.connect(self.open_integrations_requested.emit)
        al.addWidget(self.integrations_btn)

        self.build_btn = QToolButton()
        self.build_btn.setObjectName("IconBtn")
        self.build_btn.setIconSize(QSize(18, 18))
        self.build_btn.setFixedSize(34, 34)
        self.build_btn.setToolTip("Build Studio (Android APK/AAB & Windows EXE/Setup)")
        self.build_btn.clicked.connect(self.open_build_studio_requested.emit)
        al.addWidget(self.build_btn)

        al.addStretch(1)
        self.settings_btn = QToolButton()
        self.settings_btn.setObjectName("IconBtn")
        self.settings_btn.setIconSize(QSize(18, 18))
        self.settings_btn.setFixedSize(34, 34)
        self.settings_btn.setToolTip("Settings (Ctrl+,)")
        self.settings_btn.clicked.connect(self.open_settings_requested.emit)
        al.addWidget(self.settings_btn)
        root.addWidget(self.act_bar)

        # Stacked content
        self.stack = QStackedWidget()
        self.explorer = ExplorerTab(services, self)
        self.search = SearchTab(services, self)
        self.git = GitTab(services, self)
        self.history = HistoryTab(services, self)
        self.stack.addWidget(self.explorer)
        self.stack.addWidget(self.search)
        self.stack.addWidget(self.git)
        self.stack.addWidget(self.history)
        root.addWidget(self.stack, 1)

        self.apply_theme(services.settings.get("theme", "dark"))

    def show_panel(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        btn = self._btn_group.button(index)
        if btn:
            btn.setChecked(True)
        if index == 0:
            self.explorer_activated.emit()
        if index == 3:
            self.history.refresh()

    def apply_theme(self, theme: str) -> None:
        col = palette(theme)["text"]
        for btn, ico in self._act_buttons:
            btn.setIcon(lucide_icon(ico, col, 18))
        self.integrations_btn.setIcon(lucide_icon("plug", col, 18))
        self.build_btn.setIcon(lucide_icon("package", col, 18))
        self.settings_btn.setIcon(lucide_icon("settings", col, 18))
