"""Lightweight project indexing: tree, stack detection, memory files."""
from __future__ import annotations

import json
import os

from avelin.files import file_manager as fm

STACK_MARKERS = {
    "package.json": "Node.js / JavaScript", "tsconfig.json": "TypeScript", "requirements.txt": "Python (pip)",
    "pyproject.toml": "Python (pyproject)", "setup.py": "Python (setuptools)", "Pipfile": "Python (pipenv)",
    "Cargo.toml": "Rust", "go.mod": "Go", "pom.xml": "Java (Maven)", "build.gradle": "Java/Kotlin (Gradle)",
    "composer.json": "PHP (Composer)", "Gemfile": "Ruby", "pubspec.yaml": "Dart/Flutter",
    "CMakeLists.txt": "C/C++ (CMake)", "Makefile": "Make", "docker-compose.yml": "Docker Compose",
    "Dockerfile": "Docker", "vite.config.ts": "Vite", "vite.config.js": "Vite", "next.config.js": "Next.js",
    "next.config.mjs": "Next.js", "angular.json": "Angular", "deno.json": "Deno",
}
MEMORY_FILES = ("AVELIN.md", "AGENTS.md", "CLAUDE.md", ".cursorrules")


def detect_stack(root: str) -> list[str]:
    found = []
    try:
        names = set(os.listdir(root))
    except OSError:
        return found
    for marker, label in STACK_MARKERS.items():
        if marker in names and label not in found:
            found.append(label)
    if any(n.endswith((".sln", ".csproj")) for n in names):
        found.append(".NET")
    return found


def package_scripts(root: str) -> dict:
    p = os.path.join(root, "package.json")
    if os.path.isfile(p):
        try:
            return json.loads(fm.read_text(p)).get("scripts", {}) or {}
        except Exception:
            return {}
    return {}


def memory_text(root: str, limit: int = 12000) -> str:
    for name in MEMORY_FILES:
        p = os.path.join(root, name)
        if os.path.isfile(p):
            try:
                return f"# Project instructions ({name})\n" + fm.read_text(p)[:limit]
            except Exception:
                pass
    return ""


def project_summary(root: str, depth: int = 3) -> str:
    if not os.path.isdir(root):
        return f"(no project folder: {root})"
    parts = [f"Project root: {root}"]
    stack = detect_stack(root)
    if stack:
        parts.append("Detected stack: " + ", ".join(stack))
    scripts = package_scripts(root)
    if scripts:
        parts.append("npm scripts: " + ", ".join(f"{k}=`{v}`" for k, v in list(scripts.items())[:15]))
    if os.path.isdir(os.path.join(root, ".git")):
        parts.append("Git repository: yes")
    parts.append("Directory tree:\n" + fm.tree(root, depth, 250))
    return "\n".join(parts)
