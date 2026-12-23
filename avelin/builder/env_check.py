"""Build Environment Manager: real detection of JDK, Android SDK, Gradle, Python, Node, Git, Inno Setup, etc."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

CREATE_NO_WINDOW = 0x08000000


@dataclass
class EnvToolStatus:
    name: str
    required_version: str
    installed: bool
    version: str = ""
    path: str = ""
    install_hint: str = ""
    install_cmd: str = ""


def _run_ver(argv: list[str], timeout: int = 8) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
        txt = (p.stdout + "\n" + p.stderr).strip()
        for line in txt.splitlines():
            if line.strip():
                return line.strip()[:120]
    except Exception:
        pass
    return ""


def find_android_sdk() -> Optional[str]:
    candidates = [
        os.environ.get("ANDROID_HOME", ""),
        os.environ.get("ANDROID_SDK_ROOT", ""),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk"),
        r"C:\Android\Sdk",
    ]
    for c in candidates:
        if c and os.path.isdir(c):
            return os.path.normpath(c)
    return None


def find_inno_setup() -> Optional[str]:
    exe = shutil.which("ISCC")
    if exe:
        return exe
    for p in (
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ):
        if os.path.isfile(p):
            return p
    return None


def find_java_home() -> Optional[str]:
    jh = os.environ.get("JAVA_HOME", "")
    if jh and os.path.isdir(jh):
        return jh
    java = shutil.which("java")
    if java:
        return str(Path(java).resolve().parent.parent)
    return None


def inspect_environment() -> list[EnvToolStatus]:
    results: list[EnvToolStatus] = []

    # 1. Java JDK
    javac = shutil.which("javac")
    if not javac and find_java_home():
        cand = os.path.join(find_java_home() or "", "bin", "javac.exe")
        if os.path.isfile(cand):
            javac = cand
    ver = _run_ver([javac, "-version"]) if javac else ""
    results.append(EnvToolStatus(
        "Java JDK", "JDK 17+", bool(javac), ver, javac or "",
        "Install Microsoft OpenJDK 17+",
        "winget install --id Microsoft.OpenJDK.17 --accept-source-agreements --accept-package-agreements",
    ))

    # 2. Android SDK
    sdk = find_android_sdk()
    platforms = []
    build_tools = []
    if sdk:
        pdir = Path(sdk) / "platforms"
        if pdir.is_dir():
            platforms = sorted(x.name for x in pdir.iterdir() if x.is_dir())
        btdir = Path(sdk) / "build-tools"
        if btdir.is_dir():
            build_tools = sorted(x.name for x in btdir.iterdir() if x.is_dir())
    results.append(EnvToolStatus(
        "Android SDK", "API 33+", bool(sdk),
        f"Platforms: {', '.join(platforms[-3:])}" if platforms else ("SDK folder found" if sdk else ""),
        sdk or "",
        "Install Android Studio or Android Command-Line Tools",
        "winget install --id Google.AndroidStudio --accept-source-agreements --accept-package-agreements",
    ))

    # 3. Android Build Tools
    results.append(EnvToolStatus(
        "Android Build Tools", "33.0.0+", bool(build_tools),
        ", ".join(build_tools[-3:]) if build_tools else "",
        str(Path(sdk) / "build-tools") if (sdk and build_tools) else "",
        "Install via Android Studio SDK Manager or sdkmanager 'build-tools;34.0.0'",
        "",
    ))

    # 4. Gradle
    gradle = shutil.which("gradle")
    gver = ""
    if gradle:
        out = _run_ver([gradle, "--version"], timeout=12)
        m = re.search(r"Gradle\s+[\d.]+", out)
        gver = m.group(0) if m else out
    results.append(EnvToolStatus(
        "Gradle", "8.0+ (or gradlew)", bool(gradle), gver, gradle or "",
        "Install Gradle (or use project's gradlew.bat wrapper)",
        "winget install --id Gradle.Gradle --accept-source-agreements --accept-package-agreements",
    ))

    # 5. Python
    py_exe = sys.executable if not getattr(sys, "frozen", False) else (shutil.which("python") or shutil.which("py") or "")
    pver = _run_ver([py_exe, "--version"]) if py_exe else ""
    results.append(EnvToolStatus(
        "Python", "3.10+", bool(py_exe and pver), pver, py_exe,
        "Install Python 3.11+",
        "winget install --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements",
    ))

    # 6. PyInstaller
    pyi = shutil.which("pyinstaller")
    pyi_ver = _run_ver([pyi, "--version"]) if pyi else ""
    if not pyi and py_exe and not getattr(sys, "frozen", False):
        pyi_ver = _run_ver([py_exe, "-m", "PyInstaller", "--version"])
        if pyi_ver and pyi_ver[0].isdigit():
            pyi = f"{py_exe} -m PyInstaller"
    results.append(EnvToolStatus(
        "PyInstaller", "6.0+", bool(pyi and pyi_ver), pyi_ver, pyi or "",
        "Install via pip install pyinstaller",
        "pip install pyinstaller",
    ))

    # 7. Inno Setup
    iscc = find_inno_setup()
    results.append(EnvToolStatus(
        "Inno Setup (ISCC)", "6.0+", bool(iscc), "Inno Setup 6" if iscc else "", iscc or "",
        "Install Inno Setup 6 for Windows Setup .exe installers",
        "winget install --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements",
    ))

    # 8. Node.js & npm
    node = shutil.which("node")
    results.append(EnvToolStatus(
        "Node.js", "18+", bool(node), _run_ver([node, "--version"]) if node else "", node or "",
        "Install Node.js LTS",
        "winget install --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements",
    ))
    npm = shutil.which("npm")
    results.append(EnvToolStatus(
        "npm", "9+", bool(npm), _run_ver([npm, "--version"]) if npm else "", npm or "",
        "Bundled with Node.js", "",
    ))

    # 9. Git
    git = shutil.which("git")
    results.append(EnvToolStatus(
        "Git", "2.30+", bool(git), _run_ver([git, "--version"]) if git else "", git or "",
        "Install Git for Windows",
        "winget install --id Git.Git --accept-source-agreements --accept-package-agreements",
    ))

    # 10. .NET SDK / CMake (optional compilers)
    dotnet = shutil.which("dotnet")
    results.append(EnvToolStatus(
        ".NET SDK (C#)", "8.0+ (optional)", bool(dotnet), _run_ver([dotnet, "--version"]) if dotnet else "", dotnet or "",
        "Optional: needed for C# / .NET Windows apps",
        "winget install --id Microsoft.DotNet.SDK.8 --accept-source-agreements --accept-package-agreements",
    ))
    cmake = shutil.which("cmake")
    results.append(EnvToolStatus(
        "CMake (C/C++)", "3.20+ (optional)", bool(cmake), _run_ver([cmake, "--version"]) if cmake else "", cmake or "",
        "Optional: needed for C/C++ Windows apps",
        "winget install --id Kitware.CMake --accept-source-agreements --accept-package-agreements",
    ))

    return results
