"""Windows Application Builder: Python (PyInstaller), Inno Setup, .NET, CMake, Node."""
from __future__ import annotations

import asyncio
import glob
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from avelin.builder.android_builder import BuildResult
from avelin.builder.env_check import find_inno_setup

CREATE_NO_WINDOW = 0x08000000


def detect_windows_project_type(project_dir: str) -> str:
    p = Path(project_dir)
    if not p.is_dir():
        return "unknown"
    if list(p.glob("*.csproj")) or list(p.glob("*.sln")):
        return "dotnet"
    if (p / "CMakeLists.txt").is_file():
        return "cmake"
    if (p / "requirements.txt").is_file() or (p / "pyproject.toml").is_file() or (p / "run.py").is_file() or (p / "main.py").is_file():
        return "python"
    if (p / "package.json").is_file():
        return "node"
    return "unknown"


def _python_exe(project_dir: str) -> str:
    venv_py = os.path.join(project_dir, ".venv", "Scripts", "python.exe")
    if os.path.isfile(venv_py):
        return venv_py
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or "python"


async def _exec_stream(argv: list[str], cwd: str, on_log: Optional[Callable[[str], None]]) -> tuple[int, str, list[str], list[str]]:
    if on_log:
        on_log(f"$ {' '.join(argv)}\n")
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW,
    )
    lines: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    assert proc.stdout
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace")
        lines.append(line)
        if on_log:
            on_log(line)
        low = line.lower()
        if "error" in low and ("traceback" in low or "error:" in low or "fatal" in low):
            errors.append(line.strip()[:240])
        elif "warning:" in low:
            warnings.append(line.strip()[:240])
    code = await proc.wait()
    return code, "".join(lines), errors[:50], warnings[:50]


async def run_windows_build(
    project_dir: str,
    mode: str = "build_app",  # build_app | create_installer | install_deps
    entry_file: str = "",
    app_name: str = "",
    windowed: bool = True,
    on_log: Optional[Callable[[str], None]] = None,
) -> BuildResult:
    start = time.time()
    ptype = detect_windows_project_type(project_dir)
    name = app_name.strip() or os.path.basename(project_dir.rstrip("\\/")) or "App"

    if mode == "install_deps":
        if ptype == "python" and os.path.isfile(os.path.join(project_dir, "requirements.txt")):
            argv = [_python_exe(project_dir), "-m", "pip", "install", "-r", "requirements.txt"]
        elif ptype == "node":
            argv = [shutil.which("npm") or "npm", "install"]
        elif ptype == "dotnet":
            argv = [shutil.which("dotnet") or "dotnet", "restore"]
        else:
            msg = f"No automatic dependency manifest detected in {project_dir}"
            return BuildResult(False, -1, 0.0, mode, errors=[msg], log=msg)
        code, log, errs, warns = await _exec_stream(argv, project_dir, on_log)
        return BuildResult(code == 0, code, time.time() - start, mode, [], errs, warns, log)

    if mode == "create_installer":
        iscc = find_inno_setup()
        if not iscc:
            msg = "Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 in Build Environment."
            if on_log: on_log(msg + "\n")
            return BuildResult(False, -1, 0.0, mode, errors=[msg], log=msg)
        iss_files = list(Path(project_dir).glob("*.iss"))
        if iss_files:
            iss_path = str(iss_files[0])
        else:
            # Generate a clean installer.iss targeting dist/<name>
            dist_app = Path(project_dir) / "dist" / name
            if not dist_app.is_dir():
                msg = f"Build the application first so dist\\{name} exists, or add an .iss script."
                if on_log: on_log(msg + "\n")
                return BuildResult(False, -1, 0.0, mode, errors=[msg], log=msg)
            iss_path = str(Path(project_dir) / f"{name}_installer.iss")
            Path(iss_path).write_text(
                f'[Setup]\nAppName={name}\nAppVersion=1.0.0\nDefaultDirName={{localappdata}}\\Programs\\{name}\n'
                f'PrivilegesRequired=lowest\nOutputDir=dist\nOutputBaseFilename={name}_Setup\n'
                f'Compression=lzma2\nSolidCompression=yes\nWizardStyle=modern\n\n'
                f'[Files]\nSource: "dist\\{name}\\*"; DestDir: "{{app}}"; Flags: ignoreversion recursesubdirs createallsubdirs\n\n'
                f'[Icons]\nName: "{{group}}\\{name}"; Filename: "{{app}}\\{name}.exe"\n',
                encoding="utf-8",
            )
        code, log, errs, warns = await _exec_stream([iscc, iss_path], project_dir, on_log)
        outputs = sorted(glob.glob(os.path.join(project_dir, "dist", "*Setup*.exe")))
        return BuildResult(code == 0, code, time.time() - start, mode, outputs, errs, warns, log)

    # mode == "build_app"
    if ptype == "python":
        entry = entry_file.strip()
        if not entry:
            for cand in ("run.py", "main.py", "app.py"):
                if os.path.isfile(os.path.join(project_dir, cand)):
                    entry = cand
                    break
        if not entry:
            msg = "Specify a Python entry file (e.g. main.py or run.py)."
            return BuildResult(False, -1, 0.0, mode, errors=[msg], log=msg)
        argv = [_python_exe(project_dir), "-m", "PyInstaller", "--noconfirm", "--name", name]
        if windowed:
            argv.append("--windowed")
        argv.append(entry)
    elif ptype == "dotnet":
        argv = [shutil.which("dotnet") or "dotnet", "publish", "-c", "Release", "-r", "win-x64", "--self-contained", "false"]
    elif ptype == "cmake":
        cmake = shutil.which("cmake") or "cmake"
        c1, l1, e1, w1 = await _exec_stream([cmake, "-B", "build"], project_dir, on_log)
        if c1 != 0:
            return BuildResult(False, c1, time.time() - start, mode, [], e1, w1, l1)
        argv = [cmake, "--build", "build", "--config", "Release"]
    elif ptype == "node":
        argv = [shutil.which("npm") or "npm", "run", "build"]
    else:
        msg = f"Unsupported or undetected Windows project type in {project_dir}."
        return BuildResult(False, -1, 0.0, mode, errors=[msg], log=msg)

    code, log, errs, warns = await _exec_stream(argv, project_dir, on_log)
    outputs: list[str] = []
    for pat in ("dist/**/*.exe", "dist/*.exe", "build/**/*.exe", "bin/Release/**/*.exe"):
        outputs.extend(glob.glob(os.path.join(project_dir, pat), recursive=True))
    return BuildResult(code == 0, code, time.time() - start, f"windows:{ptype}", sorted(set(outputs)), errs, warns, log)
