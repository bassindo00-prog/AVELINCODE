"""File-system operations shared by the UI and the agent tools."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import fnmatch
import os
import re
import shutil
import string
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

from avelin.app.config import BINARY_EXTS, IGNORED_DIRS

MAX_READ_BYTES = 2_000_000


@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    size: int
    modified: float


def list_drives() -> list[str]:
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    return [f"{letter}:\\" for i, letter in enumerate(string.ascii_uppercase) if bitmask & (1 << i)]


def abspath(path: str, base: Optional[str] = None) -> str:
    p = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
    if not os.path.isabs(p) and base:
        p = os.path.join(base, p)
    return os.path.normpath(os.path.abspath(p))


def is_binary(path: str) -> bool:
    if Path(path).suffix.lower() in BINARY_EXTS:
        return True
    try:
        with open(path, "rb") as f:
            chunk = f.read(4096)
        return b"\x00" in chunk
    except OSError:
        return False


def list_dir(path: str, show_hidden: bool = True) -> list[Entry]:
    out: list[Entry] = []
    with os.scandir(path) as it:
        for e in it:
            if not show_hidden and e.name.startswith("."):
                continue
            try:
                st = e.stat(follow_symlinks=False)
                is_dir = e.is_dir()
                out.append(Entry(e.name, e.path, is_dir, 0 if is_dir else st.st_size, st.st_mtime))
            except OSError:
                continue
    out.sort(key=lambda x: (not x.is_dir, x.name.lower()))
    return out


def read_text(path: str, max_bytes: int = MAX_READ_BYTES) -> str:
    size = os.path.getsize(path)
    if size > max_bytes:
        raise ValueError(f"File is too large to read fully ({size} bytes > {max_bytes})")
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    newline = None
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                head = f.read(65536)
            newline = "\r\n" if b"\r\n" in head else "\n"
        except OSError:
            pass
    text = content.replace("\r\n", "\n")
    if newline == "\r\n":
        text = text.replace("\n", "\r\n")
    tmp = path + ".avelin.tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


# --- Recycle bin delete via SHFileOperationW -------------------------------------
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]


def delete_path(path: str, to_recycle_bin: bool = True) -> str:
    if not os.path.lexists(path):
        raise FileNotFoundError(path)
    if to_recycle_bin:
        FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
        op = _SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                              FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc == 0 and not os.path.lexists(path):
            return "moved to Recycle Bin"
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)
    return "permanently deleted"


def move_path(src: str, dst: str) -> None:
    if os.path.exists(dst) and os.path.isdir(dst):
        dst = os.path.join(dst, os.path.basename(src))
    if os.path.exists(dst):
        raise FileExistsError(dst)
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    shutil.move(src, dst)


def copy_path(src: str, dst: str) -> None:
    if os.path.isdir(src):
        shutil.copytree(src, dst)
    else:
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        shutil.copy2(src, dst)


def metadata(path: str) -> dict:
    st = os.stat(path)
    return {
        "path": path,
        "type": "directory" if os.path.isdir(path) else "file",
        "size": st.st_size,
        "created": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_ctime)),
        "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
        "accessed": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_atime)),
        "readonly": not os.access(path, os.W_OK),
        "hidden": bool(getattr(st, "st_file_attributes", 0) & 2),
        "binary": (not os.path.isdir(path)) and is_binary(path),
    }


def walk(root: str, max_depth: int = 50, include_ignored: bool = False) -> Iterator[tuple[str, list[str], list[str]]]:
    root_depth = root.rstrip("\\/").count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root):
        if not include_ignored:
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".") or d == ".github"]
        if dirpath.count(os.sep) - root_depth >= max_depth:
            dirnames[:] = []
        dirnames.sort(key=str.lower)
        yield dirpath, dirnames, sorted(filenames, key=str.lower)


def search_files(root: str, pattern: str, limit: int = 500) -> list[str]:
    """Glob-like filename search (supports *, ?, and ** style substrings)."""
    pat = pattern.lower()
    if not any(c in pat for c in "*?["):
        pat = f"*{pat}*"
    out = []
    for dirpath, dirnames, filenames in walk(root):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).lower().replace("\\", "/")
            if fnmatch.fnmatch(name.lower(), pat) or fnmatch.fnmatch(rel, pat):
                out.append(full)
                if len(out) >= limit:
                    return out
    return out


def grep(root: str, regex: str, file_glob: str = "*", limit: int = 300, ignore_case: bool = True) -> list[dict]:
    rx = re.compile(regex, re.IGNORECASE if ignore_case else 0)
    results = []
    paths: list[str]
    if os.path.isfile(root):
        paths = [root]
    else:
        paths = []
        for dirpath, _d, filenames in walk(root):
            for name in filenames:
                if fnmatch.fnmatch(name.lower(), file_glob.lower()):
                    paths.append(os.path.join(dirpath, name))
    for p in paths:
        if is_binary(p):
            continue
        try:
            if os.path.getsize(p) > MAX_READ_BYTES:
                continue
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if rx.search(line):
                        results.append({"path": p, "line": i, "text": line.rstrip()[:300]})
                        if len(results) >= limit:
                            return results
        except OSError:
            continue
    return results


def tree(root: str, max_depth: int = 3, max_entries: int = 400) -> str:
    lines = [os.path.basename(root.rstrip("\\/")) or root]
    count = 0

    def rec(path: str, prefix: str, depth: int):
        nonlocal count
        if depth > max_depth or count >= max_entries:
            return
        try:
            entries = [e for e in list_dir(path) if not (e.is_dir and (e.name in IGNORED_DIRS))]
        except OSError:
            return
        for i, e in enumerate(entries):
            if count >= max_entries:
                lines.append(prefix + "└── … (truncated)")
                return
            last = i == len(entries) - 1
            lines.append(prefix + ("└── " if last else "├── ") + e.name + ("/" if e.is_dir else ""))
            count += 1
            if e.is_dir:
                rec(e.path, prefix + ("    " if last else "│   "), depth + 1)

    rec(root, "", 1)
    return "\n".join(lines)
