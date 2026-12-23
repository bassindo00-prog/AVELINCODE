"""Git integration through the git CLI."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Optional

CREATE_NO_WINDOW = 0x08000000


class GitError(Exception):
    pass


@dataclass
class FileStatus:
    path: str
    index: str
    worktree: str
    orig_path: str = ""

    @property
    def staged(self) -> bool:
        return self.index not in (" ", "?", "!")

    @property
    def conflicted(self) -> bool:
        return "U" in (self.index + self.worktree) or (self.index + self.worktree) in ("AA", "DD")

    @property
    def label(self) -> str:
        code = (self.index + self.worktree).strip() or "?"
        return {"M": "Modified", "A": "Added", "D": "Deleted", "R": "Renamed", "C": "Copied",
                "??": "Untracked", "U": "Conflict"}.get(code[0] if code != "??" else "??", code)


@dataclass
class RepoStatus:
    branch: str = ""
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    files: list[FileStatus] = field(default_factory=list)

    @property
    def conflicts(self) -> list[FileStatus]:
        return [f for f in self.files if f.conflicted]


class GitManager:
    def __init__(self):
        self.git = shutil.which("git")

    @property
    def available(self) -> bool:
        return self.git is not None

    def run(self, cwd: str, *args: str, check: bool = True, timeout: int = 300, input_text: str | None = None
            ) -> subprocess.CompletedProcess:
        if not self.git:
            raise GitError("git executable not found in PATH. Install Git for Windows.")
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env.setdefault("GIT_PAGER", "cat")
        proc = subprocess.run([self.git, *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=env, creationflags=CREATE_NO_WINDOW,
                              input=input_text)
        if check and proc.returncode != 0:
            raise GitError((proc.stderr or proc.stdout).strip() or f"git {' '.join(args)} failed")
        return proc

    def out(self, cwd: str, *args: str, **kw) -> str:
        return self.run(cwd, *args, **kw).stdout

    # -------------------------------------------------------------- repo
    def repo_root(self, path: str) -> Optional[str]:
        if not self.git or not os.path.isdir(path):
            return None
        p = self.run(path, "rev-parse", "--show-toplevel", check=False)
        return os.path.normpath(p.stdout.strip()) if p.returncode == 0 else None

    def init(self, path: str) -> str:
        return self.out(path, "init")

    def clone(self, url: str, dest_parent: str, name: str = "") -> str:
        args = ["clone", url] + ([name] if name else [])
        p = self.run(dest_parent, *args, timeout=1800)
        return (p.stdout + p.stderr).strip()

    def status(self, cwd: str) -> RepoStatus:
        raw = self.out(cwd, "status", "--porcelain=v1", "-b", "-z", "--untracked-files=all")
        st = RepoStatus()
        parts = raw.split("\0")
        i = 0
        while i < len(parts):
            entry = parts[i]
            i += 1
            if not entry:
                continue
            if entry.startswith("## "):
                head = entry[3:]
                if "..." in head:
                    br, rest = head.split("...", 1)
                    st.branch = br
                    up = rest.split(" ", 1)
                    st.upstream = up[0]
                    if len(up) > 1:
                        info = up[1].strip("[]")
                        for item in info.split(","):
                            item = item.strip()
                            if item.startswith("ahead "):
                                st.ahead = int(item[6:])
                            elif item.startswith("behind "):
                                st.behind = int(item[7:])
                else:
                    st.branch = head.split(" ")[0].replace("No commits yet on ", "")
                    if head.startswith("No commits yet on "):
                        st.branch = head[len("No commits yet on "):]
                continue
            x, y, path = entry[0], entry[1], entry[3:]
            fs = FileStatus(path, x, y)
            if x in ("R", "C") and i < len(parts):
                fs.orig_path = parts[i]
                i += 1
            st.files.append(fs)
        return st

    def add(self, cwd: str, paths: list[str] | None = None) -> None:
        self.run(cwd, "add", "--", *(paths or ["."]))

    def unstage(self, cwd: str, paths: list[str]) -> None:
        p = self.run(cwd, "restore", "--staged", "--", *paths, check=False)
        if p.returncode != 0:
            self.run(cwd, "reset", "-q", "HEAD", "--", *paths)

    def discard(self, cwd: str, paths: list[str]) -> None:
        self.run(cwd, "checkout", "--", *paths)

    def commit(self, cwd: str, message: str, all_changes: bool = False) -> str:
        args = ["commit", "-m", message] + (["-a"] if all_changes else [])
        return self.out(cwd, *args).strip()

    def push(self, cwd: str, set_upstream: bool = False) -> str:
        if set_upstream:
            br = self.current_branch(cwd)
            p = self.run(cwd, "push", "-u", "origin", br, timeout=600)
        else:
            p = self.run(cwd, "push", timeout=600)
        return (p.stdout + p.stderr).strip()

    def pull(self, cwd: str) -> str:
        p = self.run(cwd, "pull", timeout=600)
        return (p.stdout + p.stderr).strip()

    def fetch(self, cwd: str) -> str:
        p = self.run(cwd, "fetch", "--all", "--prune", timeout=600)
        return (p.stdout + p.stderr).strip() or "Fetched."

    def current_branch(self, cwd: str) -> str:
        return self.out(cwd, "rev-parse", "--abbrev-ref", "HEAD", check=False).strip()

    def branches(self, cwd: str, remote: bool = False) -> list[str]:
        args = ["branch", "--format=%(refname:short)"] + (["-r"] if remote else [])
        return [b.strip() for b in self.out(cwd, *args).splitlines() if b.strip()]

    def checkout(self, cwd: str, branch: str, create: bool = False) -> str:
        p = self.run(cwd, *(["checkout", "-b", branch] if create else ["checkout", branch]))
        return (p.stdout + p.stderr).strip()

    def delete_branch(self, cwd: str, branch: str, force: bool = False) -> str:
        return self.out(cwd, "branch", "-D" if force else "-d", branch).strip()

    def merge(self, cwd: str, branch: str) -> str:
        p = self.run(cwd, "merge", "--no-edit", branch, check=False)
        text = (p.stdout + p.stderr).strip()
        if p.returncode != 0:
            conflicts = self.conflicts(cwd)
            if conflicts:
                raise GitError("Merge conflicts in:\n" + "\n".join(conflicts) + "\n\n" + text)
            raise GitError(text)
        return text

    def merge_abort(self, cwd: str) -> str:
        return self.out(cwd, "merge", "--abort").strip()

    def conflicts(self, cwd: str) -> list[str]:
        return [l for l in self.out(cwd, "diff", "--name-only", "--diff-filter=U", check=False).splitlines() if l]

    def diff(self, cwd: str, path: str | None = None, staged: bool = False) -> str:
        args = ["diff"] + (["--cached"] if staged else []) + (["--", path] if path else [])
        return self.out(cwd, *args, check=False)

    def show_head(self, cwd: str, path: str) -> str:
        p = self.run(cwd, "show", f"HEAD:{path.replace(os.sep, '/')}", check=False)
        return p.stdout if p.returncode == 0 else ""

    def log(self, cwd: str, limit: int = 100) -> list[dict]:
        sep = "\x1f"
        raw = self.out(cwd, "log", f"-n{limit}", f"--pretty=format:%H{sep}%h{sep}%an{sep}%ar{sep}%s{sep}%D",
                       check=False)
        out = []
        for line in raw.splitlines():
            f = line.split(sep)
            if len(f) >= 5:
                out.append({"hash": f[0], "short": f[1], "author": f[2], "date": f[3], "subject": f[4],
                            "refs": f[5] if len(f) > 5 else ""})
        return out

    def show_commit(self, cwd: str, sha: str) -> str:
        return self.out(cwd, "show", "--stat", "--patch", sha, check=False)

    def remotes(self, cwd: str) -> list[str]:
        return self.out(cwd, "remote", "-v", check=False).splitlines()
