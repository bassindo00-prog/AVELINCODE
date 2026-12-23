"""Build Studio Page: Android (APK/AAB), Windows (EXE/Setup), Build History, and Build Environment."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from avelin.builder.android_builder import create_keystore, run_android_build, scaffold_android_project
from avelin.builder.env_check import inspect_environment
from avelin.builder.windows_builder import detect_windows_project_type, run_windows_build


class _NewAndroidDialog(QDialog):
    def __init__(self, default_parent: str, parent=None):
        super().__init__(parent)
        self.created_dir = ""
        self.setWindowTitle("Create Android Project (Gradle)")
        self.resize(500, 230)
        l = QVBoxLayout(self)
        f = QFormLayout()
        self.parent_edit = QLineEdit(default_parent)
        self.name_edit = QLineEdit("MyAndroidApp")
        self.pkg_edit = QLineEdit("com.avelincode.myapp")
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(["kotlin", "java"])
        f.addRow("Parent Folder:", self.parent_edit)
        f.addRow("App Name:", self.name_edit)
        f.addRow("Package ID:", self.pkg_edit)
        f.addRow("Language:", self.lang_combo)
        l.addLayout(f)

        btns = QHBoxLayout()
        btns.addStretch(1)
        c = QPushButton("Cancel"); c.clicked.connect(self.reject); btns.addWidget(c)
        ok = QPushButton("Create Project"); ok.setProperty("primary", "true"); ok.clicked.connect(self._go); btns.addWidget(ok)
        l.addLayout(btns)

    def _go(self) -> None:
        target = os.path.join(self.parent_edit.text().strip(), self.name_edit.text().strip())
        try:
            self.created_dir = scaffold_android_project(
                target, self.name_edit.text().strip(), self.pkg_edit.text().strip(), self.lang_combo.currentText()
            )
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))


class _KeystoreDialog(QDialog):
    def __init__(self, services, default_dir: str, parent=None):
        super().__init__(parent)
        self.services = services
        self.setWindowTitle("Android Release Keystore")
        self.resize(500, 260)
        l = QVBoxLayout(self)
        l.addWidget(QLabel("Passwords are stored securely in Windows Credential Manager and never written to logs."))
        f = QFormLayout()
        self.ks_path = QLineEdit(os.path.join(default_dir, "release.jks"))
        self.alias = QLineEdit("release")
        self.store_pass = QLineEdit(); self.store_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_pass = QLineEdit(); self.key_pass.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Keystore Path:", self.ks_path)
        f.addRow("Key Alias:", self.alias)
        f.addRow("Store Password:", self.store_pass)
        f.addRow("Key Password:", self.key_pass)
        l.addLayout(f)

        btns = QHBoxLayout()
        btns.addStretch(1)
        c = QPushButton("Cancel"); c.clicked.connect(self.reject); btns.addWidget(c)
        gen = QPushButton("Create Keystore"); gen.setProperty("primary", "true"); gen.clicked.connect(self._create); btns.addWidget(gen)
        l.addLayout(btns)

    def _create(self) -> None:
        if len(self.store_pass.text()) < 6 or len(self.key_pass.text()) < 6:
            QMessageBox.warning(self, "Weak Password", "Keystore and key passwords must be at least 6 characters.")
            return
        ans = QMessageBox.question(self, "Confirm Keystore Creation",
                                   f"Create a new Android release keystore at:\n{self.ks_path.text()}?")
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            create_keystore(self.ks_path.text().strip(), self.alias.text().strip(),
                            self.store_pass.text(), self.key_pass.text())
            self.services.secrets.set("android:keystore_path", self.ks_path.text().strip())
            self.services.secrets.set("android:keystore_alias", self.alias.text().strip())
            self.services.secrets.set("android:keystore_pass", self.store_pass.text())
            self.services.secrets.set("android:key_pass", self.key_pass.text())
            QMessageBox.information(self, "Keystore Created", "Release keystore created and credentials saved securely.")
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Keystore Error", str(exc))


class BuildStudioPanel(QWidget):
    project_created = Signal(str)
    log_line = Signal(str, str)  # tab ("android" | "windows"), line

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self._cwd = services.settings.get("last_project") or os.getcwd()
        self.log_line.connect(self._append_log)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        t = QLabel("Build Studio — Android & Windows")
        t.setStyleSheet("font-size: 18px; font-weight: 700;")
        root.addWidget(t)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_android_tab(), "Android")
        self.tabs.addTab(self._build_windows_tab(), "Windows")
        self.tabs.addTab(self._build_history_tab(), "Build History")
        self.tabs.addTab(self._build_env_tab(), "Build Environment")
        root.addWidget(self.tabs, 1)

        self.refresh_history()
        self.refresh_env()

    def set_cwd(self, cwd: str) -> None:
        if cwd and os.path.isdir(cwd):
            self._cwd = cwd
            self.and_dir.setText(cwd)
            self.win_dir.setText(cwd)
            self.win_name.setText(os.path.basename(cwd) or "App")
            ptype = detect_windows_project_type(cwd)
            self.win_type_lbl.setText(f"Detected project type: {ptype}")

    # -------------------------------------------------------- Android Tab
    def _build_android_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setSpacing(8)

        prow = QHBoxLayout()
        prow.addWidget(QLabel("Android Project:"))
        self.and_dir = QLineEdit(self._cwd)
        prow.addWidget(self.and_dir, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: self._pick_dir(self.and_dir))
        prow.addWidget(b)
        new_p = QPushButton("+ New Android Project")
        new_p.clicked.connect(self._new_android_project)
        prow.addWidget(new_p)
        ks_btn = QPushButton("Keystore…")
        ks_btn.clicked.connect(lambda: _KeystoreDialog(self.services, self.and_dir.text(), self).exec())
        prow.addWidget(ks_btn)
        l.addLayout(prow)

        acts = QHBoxLayout()
        for label, task, primary in (
            ("Build APK (Debug)", "assembleDebug", True),
            ("Build APK (Release)", "assembleRelease", False),
            ("Build AAB (Release)", "bundleRelease", False),
            ("Clean", "clean", False),
            ("Rebuild", "clean assembleDebug", False),
            ("Run Tests", "testDebugUnitTest", False),
        ):
            btn = QPushButton(label)
            if primary:
                btn.setProperty("primary", "true")
            btn.clicked.connect(lambda _=False, tk=task: self._run_android(tk))
            acts.addWidget(btn)
        acts.addStretch(1)
        l.addLayout(acts)

        self.and_status = QLabel("Ready")
        self.and_status.setStyleSheet("color: #8e8e93;")
        l.addWidget(self.and_status)

        self.and_log = QPlainTextEdit()
        self.and_log.setReadOnly(True)
        self.and_log.setStyleSheet("font-family: Cascadia Code, Consolas, monospace; font-size: 12px;")
        l.addWidget(self.and_log, 1)

        out_row = QHBoxLayout()
        self.and_out_lbl = QLabel("Output: —")
        out_row.addWidget(self.and_out_lbl, 1)
        open_out = QPushButton("Open Output Folder")
        open_out.clicked.connect(lambda: self._open_folder(os.path.join(self.and_dir.text(), "app", "build", "outputs")))
        out_row.addWidget(open_out)
        l.addLayout(out_row)
        return w

    def _new_android_project(self) -> None:
        dlg = _NewAndroidDialog(os.path.dirname(self._cwd) or os.path.expanduser("~"), self)
        if dlg.exec() and dlg.created_dir:
            self.and_dir.setText(dlg.created_dir)
            self.project_created.emit(dlg.created_dir)

    def _run_android(self, task: str) -> None:
        proj = self.and_dir.text().strip()
        if not os.path.isdir(proj):
            QMessageBox.warning(self, "Invalid Folder", "Select a valid Android project folder.")
            return
        self.and_log.clear()
        self.and_status.setText(f"Running Gradle task: {task}…")
        signing_env = {}
        if "Release" in task:
            kp = self.services.secrets.get("android:keystore_path")
            if kp:
                signing_env = {
                    "ANDROID_KEYSTORE_PATH": kp,
                    "ANDROID_KEY_ALIAS": self.services.secrets.get("android:keystore_alias") or "",
                    "ANDROID_STORE_PASSWORD": self.services.secrets.get("android:keystore_pass") or "",
                    "ANDROID_KEY_PASSWORD": self.services.secrets.get("android:key_pass") or "",
                }
        fut = self.services.async_loop.submit(
            run_android_build(proj, task, on_log=lambda ln: self.log_line.emit("android", ln), signing_env=signing_env or None)
        )

        def poll():
            if not fut.done():
                QTimer.singleShot(150, poll)
                return
            res = fut.result()
            out_path = res.outputs[0] if res.outputs else ""
            self.services.db.add_build("android", proj, task, "success" if res.ok else "failed",
                                       res.duration, out_path, "; ".join(res.errors[:2]), res.log)
            self.and_status.setText(
                f"{'✓ Build Succeeded' if res.ok else '✗ Build Failed'} ({res.duration:.1f}s) • "
                f"{len(res.errors)} error(s), {len(res.warnings)} warning(s)"
            )
            self.and_out_lbl.setText(f"Output: {out_path or '(none)'}")
            self.refresh_history()
        QTimer.singleShot(150, poll)

    # -------------------------------------------------------- Windows Tab
    def _build_windows_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setSpacing(8)

        f = QFormLayout()
        drow = QHBoxLayout()
        self.win_dir = QLineEdit(self._cwd)
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: self._pick_dir(self.win_dir))
        drow.addWidget(self.win_dir, 1); drow.addWidget(b)
        self.win_name = QLineEdit(os.path.basename(self._cwd) or "App")
        self.win_entry = QLineEdit("run.py")
        self.win_windowed = QCheckBox("Windowed GUI app (hide console window)")
        self.win_windowed.setChecked(True)
        self.win_type_lbl = QLabel(f"Detected project type: {detect_windows_project_type(self._cwd)}")
        self.win_type_lbl.setStyleSheet("color: #8e8e93;")
        f.addRow("Project Folder:", drow)
        f.addRow("App Name:", self.win_name)
        f.addRow("Entry Script (Python):", self.win_entry)
        f.addRow("", self.win_windowed)
        f.addRow("", self.win_type_lbl)
        l.addLayout(f)

        acts = QHBoxLayout()
        for label, mode, primary in (
            ("Build Application (.exe)", "build_app", True),
            ("Create Installer (Setup.exe)", "create_installer", False),
            ("Package / Install Dependencies", "install_deps", False),
        ):
            btn = QPushButton(label)
            if primary:
                btn.setProperty("primary", "true")
            btn.clicked.connect(lambda _=False, m=mode: self._run_windows(m))
            acts.addWidget(btn)
        acts.addStretch(1)
        l.addLayout(acts)

        self.win_status = QLabel("Ready")
        self.win_status.setStyleSheet("color: #8e8e93;")
        l.addWidget(self.win_status)

        self.win_log = QPlainTextEdit()
        self.win_log.setReadOnly(True)
        self.win_log.setStyleSheet("font-family: Cascadia Code, Consolas, monospace; font-size: 12px;")
        l.addWidget(self.win_log, 1)

        out_row = QHBoxLayout()
        self.win_out_lbl = QLabel("Output: —")
        out_row.addWidget(self.win_out_lbl, 1)
        open_out = QPushButton("Open Output Folder")
        open_out.clicked.connect(lambda: self._open_folder(os.path.join(self.win_dir.text(), "dist")))
        out_row.addWidget(open_out)
        l.addLayout(out_row)
        return w

    def _run_windows(self, mode: str) -> None:
        proj = self.win_dir.text().strip()
        if not os.path.isdir(proj):
            QMessageBox.warning(self, "Invalid Folder", "Select a valid project folder.")
            return
        self.win_log.clear()
        self.win_status.setText(f"Running Windows build ({mode})…")
        fut = self.services.async_loop.submit(
            run_windows_build(
                proj, mode=mode, entry_file=self.win_entry.text(),
                app_name=self.win_name.text(), windowed=self.win_windowed.isChecked(),
                on_log=lambda ln: self.log_line.emit("windows", ln),
            )
        )

        def poll():
            if not fut.done():
                QTimer.singleShot(150, poll)
                return
            res = fut.result()
            out_path = res.outputs[0] if res.outputs else ""
            self.services.db.add_build("windows", proj, res.task, "success" if res.ok else "failed",
                                       res.duration, out_path, "; ".join(res.errors[:2]), res.log)
            self.win_status.setText(
                f"{'✓ Build Succeeded' if res.ok else '✗ Build Failed'} ({res.duration:.1f}s) • "
                f"{len(res.errors)} error(s), {len(res.warnings)} warning(s)"
            )
            self.win_out_lbl.setText(f"Output: {out_path or '(none)'}")
            self.refresh_history()
        QTimer.singleShot(150, poll)

    # -------------------------------------------------------- Build History Tab
    def _build_history_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        top = QHBoxLayout()
        ref = QPushButton("Refresh History")
        ref.clicked.connect(self.refresh_history)
        top.addWidget(ref)
        top.addStretch(1)
        l.addLayout(top)

        self.hist_table = QTableWidget(0, 6)
        self.hist_table.setHorizontalHeaderLabels(["Time", "Platform", "Task", "Status", "Duration", "Output"])
        self.hist_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        l.addWidget(self.hist_table, 1)
        return w

    def refresh_history(self) -> None:
        rows = self.services.db.list_builds(50)
        self.hist_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"]))
            vals = [ts, r["platform"], r["task"], r["status"], f"{r['duration']:.1f}s", r.get("output_path") or "—"]
            for c, v in enumerate(vals):
                self.hist_table.setItem(i, c, QTableWidgetItem(str(v)))

    # -------------------------------------------------------- Build Env Tab
    def _build_env_tab(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Detected Local Build Tools & Compilers:"))
        top.addStretch(1)
        scan = QPushButton("Re-Scan Environment")
        scan.setProperty("primary", "true")
        scan.clicked.connect(self.refresh_env)
        top.addWidget(scan)
        l.addLayout(top)

        self.env_table = QTableWidget(0, 5)
        self.env_table.setHorizontalHeaderLabels(["Tool", "Required", "Status", "Detected Version / Path", "Action"])
        self.env_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        l.addWidget(self.env_table, 1)
        return w

    def refresh_env(self) -> None:
        items = inspect_environment()
        self.env_table.setRowCount(len(items))
        for i, it in enumerate(items):
            self.env_table.setItem(i, 0, QTableWidgetItem(it.name))
            self.env_table.setItem(i, 1, QTableWidgetItem(it.required_version))
            st_item = QTableWidgetItem("✓ Installed" if it.installed else "✗ Missing")
            self.env_table.setItem(i, 2, st_item)
            self.env_table.setItem(i, 3, QTableWidgetItem(it.version or it.path or it.install_hint))
            if not it.installed and it.install_cmd:
                btn = QPushButton("Install…")
                btn.clicked.connect(lambda _=False, tool=it: self._guided_install(tool))
                self.env_table.setCellWidget(i, 4, btn)
            else:
                self.env_table.setItem(i, 4, QTableWidgetItem("Ready" if it.installed else "Manual"))

    def _guided_install(self, tool) -> None:
        ans = QMessageBox.question(
            self, f"Install {tool.name}",
            f"{tool.name} ({tool.required_version}) is missing.\n\n"
            f"Run the following installation command with your permission?\n\n{tool.install_cmd}",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        sess = self.services.terminals.create("powershell", self._cwd, name=f"Install {tool.name}")
        sess.write(tool.install_cmd + "\r\n")
        QMessageBox.information(
            self, "Installation Started",
            f"Running in Integrated Terminal tab 'Install {tool.name}'.\n"
            "After installation finishes, click 'Re-Scan Environment'.",
        )

    # Helpers ---------------------------------------------------------------
    def _append_log(self, target: str, line: str) -> None:
        box = self.and_log if target == "android" else self.win_log
        box.moveCursor(box.textCursor().MoveOperation.End)
        box.insertPlainText(line)

    def _pick_dir(self, edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Project Folder", edit.text() or self._cwd)
        if d:
            edit.setText(os.path.normpath(d))

    def _open_folder(self, path: str) -> None:
        if os.path.isdir(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QMessageBox.information(self, "Output Folder", f"Folder does not exist yet:\n{path}")
