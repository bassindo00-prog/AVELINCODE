"""Real Windows pseudo-console sessions (ConPTY via pywinpty)."""
from __future__ import annotations

import logging
import os
import shutil
import threading
import uuid
from typing import Callable, Optional

log = logging.getLogger(__name__)

try:
    from winpty import PtyProcess
    try:
        from winpty import Backend
    except ImportError:  # older pywinpty
        Backend = None  # type: ignore
except Exception as exc:  # pragma: no cover
    PtyProcess = None  # type: ignore
    Backend = None  # type: ignore
    log.error("pywinpty unavailable: %s", exc)


def find_git_bash(configured: str = "") -> Optional[str]:
    candidates = [configured] if configured else []
    git = shutil.which("git")
    if git:
        root = os.path.dirname(os.path.dirname(git))
        candidates.append(os.path.join(root, "bin", "bash.exe"))
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        candidates.append(os.path.join(base, "Git", "bin", "bash.exe"))
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def shell_argv(shell: str, git_bash_path: str = "") -> list[str]:
    shell = (shell or "powershell").lower()
    if shell == "cmd":
        return [os.environ.get("ComSpec", "cmd.exe")]
    if shell == "pwsh":
        exe = shutil.which("pwsh")
        if exe:
            return [exe, "-NoLogo"]
        shell = "powershell"
    if shell in ("bash", "gitbash", "git-bash"):
        bash = find_git_bash(git_bash_path)
        if not bash:
            raise FileNotFoundError("Git Bash not found. Install Git for Windows or set its path in Settings.")
        return [bash, "--login", "-i"]
    return [shutil.which("powershell") or "powershell.exe", "-NoLogo"]


def available_shells(git_bash_path: str = "") -> list[str]:
    out = ["powershell", "cmd"]
    if shutil.which("pwsh"):
        out.append("pwsh")
    if find_git_bash(git_bash_path):
        out.append("bash")
    return out


class TerminalSession:
    def __init__(self, shell: str, cwd: str, cols: int = 120, rows: int = 30,
                 env: Optional[dict] = None, git_bash_path: str = ""):
        if PtyProcess is None:
            raise RuntimeError("pywinpty is not installed")
        self.id = uuid.uuid4().hex[:8]
        self.shell = shell
        self.title = shell
        self.owner = "user"          # "user" or "agent"
        self.cwd = cwd if os.path.isdir(cwd) else os.path.expanduser("~")
        self._listeners: list[tuple[Callable[[str], None], Optional[Callable[[int | None], None]]]] = []
        self._lock = threading.Lock()
        self.history: list[str] = []
        self._history_size = 0
        self.exit_code: Optional[int] = None
        argv = shell_argv(shell, git_bash_path)
        full_env = dict(os.environ)
        full_env["TERM"] = "xterm-256color"
        full_env["COLORTERM"] = "truecolor"
        if env:
            full_env.update(env)
        kwargs = dict(cwd=self.cwd, env=full_env, dimensions=(rows, cols))
        if Backend is not None and hasattr(Backend, "ConPTY"):
            kwargs["backend"] = Backend.ConPTY
        try:
            self.proc = PtyProcess.spawn(argv, **kwargs)
        except TypeError:
            kwargs.pop("backend", None)
            self.proc = PtyProcess.spawn(argv, **kwargs)
        self._alive = True
        self._thread = threading.Thread(target=self._reader, daemon=True, name=f"pty-{self.id}")
        self._thread.start()

    def _reader(self) -> None:
        while True:
            try:
                data = self.proc.read(65536)
            except EOFError:
                break
            except Exception as exc:
                log.debug("pty read error: %s", exc)
                if not self.proc.isalive():
                    break
                continue
            if data:
                with self._lock:
                    self.history.append(data)
                    self._history_size += len(data)
                    while self._history_size > 400_000 and len(self.history) > 1:
                        self._history_size -= len(self.history.pop(0))
                    listeners = list(self._listeners)
                for cb, _ in listeners:
                    try:
                        cb(data)
                    except Exception:
                        log.exception("terminal listener failed")
            elif not self.proc.isalive():
                break
        self._alive = False
        try:
            self.exit_code = self.proc.exitstatus
        except Exception:
            pass
        with self._lock:
            listeners = list(self._listeners)
        for _, on_exit in listeners:
            if on_exit:
                try:
                    on_exit(self.exit_code)
                except Exception:
                    log.exception("terminal exit listener failed")

    def attach(self, on_output: Callable[[str], None], on_exit: Optional[Callable[[int | None], None]] = None,
               replay: bool = True) -> None:
        with self._lock:
            self._listeners.append((on_output, on_exit))
            backlog = "".join(self.history) if replay else ""
        if backlog:
            on_output(backlog)
        if not self._alive and on_exit:
            on_exit(self.exit_code)

    def detach(self, on_output: Callable[[str], None]) -> None:
        with self._lock:
            self._listeners = [l for l in self._listeners if l[0] is not on_output]

    def text(self, max_chars: int = 20000) -> str:
        with self._lock:
            raw = "".join(self.history)
        return raw[-max_chars * 3:]

    @property
    def alive(self) -> bool:
        return self._alive and self.proc.isalive()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def write(self, data: str) -> None:
        if self.alive:
            self.proc.write(data)

    def resize(self, cols: int, rows: int) -> None:
        try:
            if self.alive and cols > 0 and rows > 0:
                self.proc.setwinsize(rows, cols)
        except Exception as exc:
            log.debug("resize failed: %s", exc)

    def interrupt(self) -> None:
        self.write("\x03")

    def terminate(self) -> None:
        try:
            if self.proc.isalive():
                self.proc.terminate(force=True)
        except Exception as exc:
            log.debug("terminate failed: %s", exc)
        self._alive = False


class TerminalManager:
    def __init__(self, settings):
        self.settings = settings
        self.sessions: dict[str, TerminalSession] = {}
        self.on_created: list[Callable[[TerminalSession], None]] = []

    def create(self, shell: str | None, cwd: str, cols: int = 120, rows: int = 30,
               env: Optional[dict] = None, owner: str = "user", title: str = "") -> TerminalSession:
        s = TerminalSession(shell or self.settings.get("default_shell", "powershell"), cwd, cols, rows, env,
                            self.settings.get("git_bash_path", ""))
        s.owner = owner
        s.title = title or s.shell
        self.sessions[s.id] = s
        if owner != "user":
            for cb in list(self.on_created):
                try:
                    cb(s)
                except Exception:
                    log.exception("terminal created listener failed")
        return s

    def close(self, sid: str) -> None:
        s = self.sessions.pop(sid, None)
        if s:
            s.terminate()

    def close_all(self) -> None:
        for sid in list(self.sessions):
            self.close(sid)
