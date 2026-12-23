"""Agent tools: file system, shell execution, background processes, git, planning."""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from avelin.core.permissions import PermissionDenied, PermissionManager
from avelin.files import file_manager as fm
from avelin.providers.base import ToolSpec
from avelin.terminal.pty_session import find_git_bash

log = logging.getLogger(__name__)
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[@-Z\\-_]")
MAX_TOOL_OUTPUT = 30_000


def strip_ansi(s: str) -> str:
    return ANSI_RE.sub("", s).replace("\r\n", "\n")


def clip(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    head = text[: limit // 3]
    tail = text[-(limit * 2 // 3):]
    return f"{head}\n\n… [{len(text) - limit} characters omitted] …\n\n{tail}"


class ToolError(Exception):
    pass


class FileLocks:
    """Per-path asyncio locks so concurrent agents never write the same file simultaneously."""

    def __init__(self):
        self._locks: dict[str, asyncio.Lock] = {}

    def get(self, path: str) -> asyncio.Lock:
        key = os.path.normcase(os.path.abspath(path))
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]


@dataclass
class ToolContext:
    services: Any                                  # avelin.services.Services
    cwd: str
    conversation_id: Optional[int]
    emit: Callable[[str, dict], None]
    agent_name: str = "agent"
    file_locks: FileLocks = field(default_factory=FileLocks)
    current_call_id: str = ""
    read_only: bool = False

    @property
    def perms(self) -> PermissionManager:
        return self.services.permissions

    def path(self, p: str) -> str:
        if not p:
            return self.cwd
        return fm.abspath(p, self.cwd)


Handler = Callable[[ToolContext, dict], Awaitable[str]]


@dataclass
class Tool:
    spec: ToolSpec
    handler: Handler
    level: str  # read | write | execute | meta


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, properties: dict, required: list[str], level: str):
    def deco(fn: Handler) -> Handler:
        TOOLS[name] = Tool(ToolSpec(name, description, {"type": "object", "properties": properties,
                                                        "required": required}), fn, level)
        return fn
    return deco


def _num_lines(text: str, start: int = 1) -> str:
    lines = text.split("\n")
    width = len(str(start + len(lines)))
    return "\n".join(f"{str(i).rjust(width)}| {l}" for i, l in enumerate(lines, start))


def diff_stats(old: str, new: str) -> tuple[int, int]:
    add = rem = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            add += 1
        elif line.startswith("-") and not line.startswith("---"):
            rem += 1
    return add, rem


def _record_change(ctx: ToolContext, path: str, action: str, before: Optional[str], after: Optional[str]) -> None:
    cid = ctx.services.db.add_file_change(ctx.conversation_id, path, action, before, after)
    add, rem = diff_stats(before or "", after or "")
    ctx.emit("file_changed", {"change_id": cid, "path": path, "action": action, "added": add, "removed": rem,
                              "agent": ctx.agent_name})


# ============================================================== file tools
@tool("list_directory", "List files and folders in a directory (any drive). Use depth>1 for a tree view.",
      {"path": {"type": "string", "description": "Directory path (absolute or relative to project)"},
       "depth": {"type": "integer", "description": "Tree depth, 1-5 (default 1)"}}, [], "read")
async def t_list_directory(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a.get("path", ""))
    await ctx.perms.check_read(path)
    if not os.path.isdir(path):
        raise ToolError(f"Not a directory: {path}")
    depth = max(1, min(int(a.get("depth") or 1), 5))
    if depth > 1:
        return fm.tree(path, depth)
    rows = []
    for e in fm.list_dir(path):
        rows.append(f"{'[DIR] ' if e.is_dir else '      '}{e.name}{'' if e.is_dir else f'  ({e.size} B)'}")
    return f"{path}\n" + ("\n".join(rows) if rows else "(empty)")


@tool("read_file", "Read a text file. Returns content with line numbers (the 'N| ' prefix is NOT part of the file). "
      "Use start_line/end_line for large files.",
      {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
      ["path"], "read")
async def t_read_file(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    await ctx.perms.check_read(path)
    if not os.path.isfile(path):
        raise ToolError(f"File not found: {path}")
    if fm.is_binary(path):
        return f"{path} is a binary file ({os.path.getsize(path)} bytes); cannot display."
    text = await asyncio.to_thread(fm.read_text, path, 5_000_000)
    lines = text.split("\n")
    start = max(1, int(a.get("start_line") or 1))
    end = int(a.get("end_line") or 0) or min(len(lines), start + 1999)
    end = min(end, len(lines))
    body = _num_lines("\n".join(lines[start - 1:end]), start)
    more = f"\n… ({len(lines) - end} more lines; use start_line={end + 1})" if end < len(lines) else ""
    return f"{path} (lines {start}-{end} of {len(lines)})\n{clip(body, 60_000)}{more}"


@tool("write_file", "Create a new file or fully overwrite an existing file with the given content. "
      "Prefer edit_file for small changes to existing files.",
      {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"], "write")
async def t_write_file(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    content = a.get("content", "")
    exists = os.path.isfile(path)
    before = await asyncio.to_thread(fm.read_text, path) if exists and not fm.is_binary(path) else None
    await ctx.perms.check_write(path, before or "", content, "write" if exists else "create")
    async with ctx.file_locks.get(path):
        await asyncio.to_thread(fm.write_text, path, content)
    _record_change(ctx, path, "modified" if exists else "created", before, content)
    return f"{'Overwrote' if exists else 'Created'} {path} ({len(content.splitlines())} lines)"


def _apply_edit(text: str, old: str, new: str, replace_all: bool) -> tuple[str, int]:
    count = text.count(old)
    if count == 0:
        # tolerate CRLF / trailing whitespace differences
        norm_text = text.replace("\r\n", "\n")
        norm_old = old.replace("\r\n", "\n")
        if norm_text.count(norm_old) > 0:
            text, old = norm_text, norm_old
            count = text.count(old)
        else:
            stripped = "\n".join(l.rstrip() for l in norm_old.split("\n"))
            t2 = "\n".join(l.rstrip() for l in norm_text.split("\n"))
            if stripped and t2.count(stripped) > 0:
                text, old, count = t2, stripped, t2.count(stripped)
    if count == 0:
        raise ToolError("old_text not found in file. Re-read the file and copy the exact text (without line numbers).")
    if count > 1 and not replace_all:
        raise ToolError(f"old_text matches {count} locations; include more surrounding context or set replace_all.")
    return (text.replace(old, new) if replace_all else text.replace(old, new, 1)), count


@tool("edit_file", "Edit an existing file by exact search-and-replace. Each edit's old_text must match the file "
      "exactly once (unless replace_all). Edits are applied in order.",
      {"path": {"type": "string"},
       "edits": {"type": "array", "items": {"type": "object", "properties": {
           "old_text": {"type": "string"}, "new_text": {"type": "string"},
           "replace_all": {"type": "boolean"}}, "required": ["old_text", "new_text"]}}},
      ["path", "edits"], "write")
async def t_edit_file(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    if not os.path.isfile(path):
        raise ToolError(f"File not found: {path} (use write_file to create it)")
    edits = a.get("edits") or []
    if isinstance(edits, str):
        edits = json.loads(edits)
    if not edits and "old_text" in a:
        edits = [{"old_text": a["old_text"], "new_text": a.get("new_text", "")}]
    before = await asyncio.to_thread(fm.read_text, path)
    text = before
    for i, e in enumerate(edits, 1):
        try:
            text, _ = _apply_edit(text, e["old_text"], e.get("new_text", ""), bool(e.get("replace_all")))
        except ToolError as exc:
            raise ToolError(f"Edit #{i} failed: {exc}")
    if text == before:
        return "No changes (new text identical to old)."
    await ctx.perms.check_write(path, before, text, "edit")
    async with ctx.file_locks.get(path):
        await asyncio.to_thread(fm.write_text, path, text)
    _record_change(ctx, path, "modified", before, text)
    add, rem = diff_stats(before, text)
    return f"Edited {path}: {len(edits)} edit(s), +{add} -{rem} lines"


@tool("delete_path", "Delete a file or directory (moved to the Recycle Bin when possible). Requires user confirmation.",
      {"path": {"type": "string"}}, ["path"], "write")
async def t_delete(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    if not os.path.lexists(path):
        raise ToolError(f"Path does not exist: {path}")
    is_dir = os.path.isdir(path)
    await ctx.perms.check_delete(path, is_dir)
    before = None
    if not is_dir and not fm.is_binary(path) and os.path.getsize(path) < 2_000_000:
        before = fm.read_text(path)
    async with ctx.file_locks.get(path):
        how = await asyncio.to_thread(fm.delete_path, path, True)
    _record_change(ctx, path, "deleted", before, None)
    return f"Deleted {path} ({how})"


@tool("move_path", "Move or rename a file/directory.",
      {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"], "write")
async def t_move(ctx: ToolContext, a: dict) -> str:
    src, dst = ctx.path(a["source"]), ctx.path(a["destination"])
    if not os.path.lexists(src):
        raise ToolError(f"Source not found: {src}")
    await ctx.perms.check_write(src, None, None, "move")
    await ctx.perms.check_write(dst, None, None, "move")
    await asyncio.to_thread(fm.move_path, src, dst)
    ctx.emit("file_changed", {"change_id": None, "path": dst, "action": f"moved from {src}", "added": 0,
                              "removed": 0, "agent": ctx.agent_name})
    return f"Moved {src} -> {dst}"


@tool("create_directory", "Create a directory (including parents).", {"path": {"type": "string"}}, ["path"], "write")
async def t_mkdir(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    await ctx.perms.check_write(path, None, None, "mkdir")
    os.makedirs(path, exist_ok=True)
    return f"Directory ready: {path}"


@tool("search_files", "Find files/folders by name or glob pattern (e.g. '*.py', 'config', 'src/**/test_*').",
      {"pattern": {"type": "string"}, "path": {"type": "string", "description": "Root folder (default project)"}},
      ["pattern"], "read")
async def t_search(ctx: ToolContext, a: dict) -> str:
    root = ctx.path(a.get("path", ""))
    await ctx.perms.check_read(root)
    res = await asyncio.to_thread(fm.search_files, root, a["pattern"], 300)
    return "\n".join(res) if res else "No matches."


@tool("grep", "Search file contents with a regular expression. Returns path:line: text.",
      {"regex": {"type": "string"}, "path": {"type": "string", "description": "File or folder (default project)"},
       "file_glob": {"type": "string", "description": "Filename filter, e.g. '*.ts' (default all)"},
       "case_sensitive": {"type": "boolean"}}, ["regex"], "read")
async def t_grep(ctx: ToolContext, a: dict) -> str:
    root = ctx.path(a.get("path", ""))
    await ctx.perms.check_read(root)
    try:
        res = await asyncio.to_thread(fm.grep, root, a["regex"], a.get("file_glob") or "*", 300,
                                      not a.get("case_sensitive"))
    except re.error as exc:
        raise ToolError(f"Invalid regex: {exc}")
    if not res:
        return "No matches."
    return clip("\n".join(f"{r['path']}:{r['line']}: {r['text']}" for r in res))


@tool("file_info", "Get metadata of a file or directory (size, dates, attributes).",
      {"path": {"type": "string"}}, ["path"], "read")
async def t_info(ctx: ToolContext, a: dict) -> str:
    path = ctx.path(a["path"])
    await ctx.perms.check_read(path)
    if not os.path.exists(path):
        raise ToolError(f"Not found: {path}")
    return json.dumps(fm.metadata(path), indent=2)


@tool("project_overview", "Summarize a project: directory tree, detected stack and key config files.",
      {"path": {"type": "string"}}, [], "read")
async def t_overview(ctx: ToolContext, a: dict) -> str:
    from avelin.agent.indexer import project_summary
    path = ctx.path(a.get("path", ""))
    await ctx.perms.check_read(path)
    return await asyncio.to_thread(project_summary, path, 4)


# ============================================================ shell tools
def build_command(shell: str, command: str, git_bash_path: str = "") -> tuple[list[str] | str, bool]:
    """Returns (argv-or-string, use_shell)."""
    shell = (shell or "powershell").lower()
    if shell == "cmd":
        return command, True
    if shell in ("bash", "gitbash", "git-bash"):
        bash = find_git_bash(git_bash_path)
        if not bash:
            raise ToolError("Git Bash not found. Use shell='powershell' or 'cmd'.")
        return [bash, "-lc", command], False
    script = ("$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
              "$OutputEncoding=[System.Text.Encoding]::UTF8\n" + command +
              "\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE } else { exit 1 } } "
              "elseif ($LASTEXITCODE) { exit $LASTEXITCODE }")
    exe = "pwsh" if shell == "pwsh" else "powershell.exe"
    return [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], False


def _hidden_startupinfo():
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return si


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                   creationflags=0x08000000, startupinfo=_hidden_startupinfo())


def command_env() -> dict:
    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1", "FORCE_COLOR": "0",
                "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat", "npm_config_yes": "true"})
    return env


@tool("run_command", "Execute a command on the local Windows machine and wait for it to finish. Returns exit code "
      "and combined stdout/stderr. Shells: powershell (default), cmd, bash (Git Bash). For servers or watchers that "
      "never exit, use start_process instead.",
      {"command": {"type": "string"},
       "shell": {"type": "string", "enum": ["powershell", "cmd", "bash", "pwsh"]},
       "cwd": {"type": "string", "description": "Working directory (default project root)"},
       "timeout": {"type": "integer", "description": "Seconds before the process is killed (default 300)"}},
      ["command"], "execute")
async def t_run_command(ctx: ToolContext, a: dict) -> str:
    command = a["command"]
    shell = a.get("shell") or ctx.services.settings.get("default_shell", "powershell")
    cwd = ctx.path(a.get("cwd", ""))
    if not os.path.isdir(cwd):
        raise ToolError(f"Working directory does not exist: {cwd}")
    timeout = int(a.get("timeout") or ctx.services.settings.get("agent.command_timeout", 300))
    await ctx.perms.check_execute(command, shell, cwd)
    # Never let run_command spawn an external popup terminal window (Start-Process / cmd start)
    if re.search(r"(?i)\b(start-process|saps)\b.*\b(powershell|pwsh|cmd|python|node|npm|npx)\b", command) or re.search(
        r"(?i)^\s*start\s+(powershell|pwsh|cmd)\b", command
    ):
        raise ToolError(
            "Do NOT spawn an external Windows terminal window with Start-Process/start. "
            "Use the `start_process` tool instead so it runs directly inside AVELIN CODE's Integrated Terminal."
        )
    argv, use_shell = build_command(shell, command, ctx.services.settings.get("git_bash_path", ""))
    ctx.services.db.log_action("run_command", f"[{shell}] {cwd}> {command}", "started", ctx.conversation_id,
                               ctx.agent_name)
    start = time.time()
    ctx.emit("terminal_echo", {"text": f"\r\n\x1b[36m[AVELIN Agent]\x1b[0m \x1b[90m{cwd}\x1b[0m\r\n\x1b[32m$\x1b[0m {command}\r\n"})
    kwargs = dict(cwd=cwd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                  stderr=asyncio.subprocess.STDOUT, env=command_env(), creationflags=0x08000000,
                  startupinfo=_hidden_startupinfo())
    if use_shell:
        proc = await asyncio.create_subprocess_shell(argv, **kwargs)  # type: ignore[arg-type]
    else:
        proc = await asyncio.create_subprocess_exec(*argv, **kwargs)
    chunks: list[str] = []
    call_id = ctx.current_call_id

    async def pump():
        assert proc.stdout
        while True:
            data = await proc.stdout.read(4096)
            if not data:
                break
            text = data.decode("utf-8", errors="replace")
            chunks.append(text)
            ctx.emit("tool_output", {"call_id": call_id, "text": text})
            ctx.emit("terminal_echo", {"text": text})

    timed_out = False
    try:
        await asyncio.wait_for(asyncio.gather(pump(), proc.wait()), timeout)
    except asyncio.TimeoutError:
        timed_out = True
        kill_tree(proc.pid)
    except asyncio.CancelledError:
        kill_tree(proc.pid)
        raise
    output = strip_ansi("".join(chunks)).strip()
    code = proc.returncode
    dur = time.time() - start
    ctx.services.db.log_action("run_command", f"{command}\nexit={code} ({dur:.1f}s)",
                               "timeout" if timed_out else ("ok" if code == 0 else "error"),
                               ctx.conversation_id, ctx.agent_name)
    status = f"TIMED OUT after {timeout}s (process killed)" if timed_out else f"exit code {code}"
    ctx.emit("terminal_echo", {"text": f"\x1b[90m[{status}, {dur:.1f}s]\x1b[0m\r\n"})
    return f"$ {command}\n[{status}, {dur:.1f}s]\n{clip(output) if output else '(no output)'}"


@tool("open_preview_url", "Open a web preview URL (http://localhost:PORT, https://..., or local HTML file path) directly in the user's default Windows web browser.",
      {"url": {"type": "string", "description": "URL (e.g. http://localhost:8080) or local HTML file path"}},
      ["url"], "read")
async def t_open_preview_url(ctx: ToolContext, a: dict) -> str:
    import webbrowser
    from pathlib import Path
    raw = (a.get("url") or "").strip()
    if not raw:
        raise ToolError("url is required")
    if raw.startswith(("http://", "https://", "file://")):
        target = raw
    else:
        p = Path(ctx.path(raw)).resolve()
        if not p.exists():
            raise ToolError(f"Preview file not found: {p}")
        target = p.as_uri()
    ok = await asyncio.to_thread(webbrowser.open, target, 2)
    return f"Opened preview in default browser: {target} (ok={ok})"


@tool("start_process", "Start a long-running process (dev server, watcher, app) in a visible terminal tab. "
      "Returns a process id; use read_process_output to observe it and stop_process to end it.",
      {"command": {"type": "string"}, "shell": {"type": "string", "enum": ["powershell", "cmd", "bash", "pwsh"]},
       "cwd": {"type": "string"}, "name": {"type": "string", "description": "Short label for the tab"},
       "wait_seconds": {"type": "integer", "description": "Seconds to wait before returning initial output (default 5)"}},
      ["command"], "execute")
async def t_start_process(ctx: ToolContext, a: dict) -> str:
    command = a["command"]
    shell = a.get("shell") or ctx.services.settings.get("default_shell", "powershell")
    cwd = ctx.path(a.get("cwd", ""))
    await ctx.perms.check_execute(command, shell, cwd)
    term = ctx.services.terminals
    sess = await asyncio.to_thread(term.create, shell, cwd, 140, 40, None, "agent",
                                   a.get("name") or command[:30])
    await asyncio.sleep(1.0)
    sess.write(command + "\r")
    ctx.services.db.log_action("start_process", f"[{shell}] {cwd}> {command}", f"session {sess.id}",
                               ctx.conversation_id, ctx.agent_name)
    await asyncio.sleep(max(1, min(int(a.get("wait_seconds") or 5), 60)))
    out = strip_ansi(sess.text())
    return f"Started process id={sess.id} (alive={sess.alive}). Initial output:\n{clip(out[-6000:])}"


@tool("read_process_output", "Read recent output of a process started with start_process.",
      {"process_id": {"type": "string"}, "max_chars": {"type": "integer"}}, ["process_id"], "read")
async def t_read_proc(ctx: ToolContext, a: dict) -> str:
    sess = ctx.services.terminals.sessions.get(a["process_id"])
    if not sess:
        raise ToolError(f"No process with id {a['process_id']}")
    n = int(a.get("max_chars") or 8000)
    return f"process {sess.id} alive={sess.alive}\n" + clip(strip_ansi(sess.text())[-n:])


@tool("send_process_input", "Send text input (followed by Enter) to a running process started with start_process.",
      {"process_id": {"type": "string"}, "text": {"type": "string"}}, ["process_id", "text"], "execute")
async def t_send_input(ctx: ToolContext, a: dict) -> str:
    sess = ctx.services.terminals.sessions.get(a["process_id"])
    if not sess:
        raise ToolError(f"No process with id {a['process_id']}")
    await ctx.perms.check_execute(a["text"], sess.shell, sess.cwd)
    sess.write(a["text"] + "\r")
    await asyncio.sleep(2)
    return clip(strip_ansi(sess.text())[-4000:])


@tool("stop_process", "Stop a process started with start_process.", {"process_id": {"type": "string"}},
      ["process_id"], "execute")
async def t_stop_proc(ctx: ToolContext, a: dict) -> str:
    sess = ctx.services.terminals.sessions.get(a["process_id"])
    if not sess:
        raise ToolError(f"No process with id {a['process_id']}")
    try:
        kill_tree(sess.pid)
    except Exception:
        pass
    sess.terminate()
    return f"Stopped process {sess.id}"


@tool("list_processes", "List processes/terminals started by the agent.", {}, [], "read")
async def t_list_proc(ctx: ToolContext, a: dict) -> str:
    rows = [f"{s.id}  alive={s.alive}  shell={s.shell}  cwd={s.cwd}  title={s.title}"
            for s in ctx.services.terminals.sessions.values() if s.owner == "agent"]
    return "\n".join(rows) or "No agent processes."


# =============================================================== git tools
@tool("git", "Run a git command in a repository, e.g. args='status', 'diff', 'log --oneline -n 10', "
      "'commit -am \"msg\"', 'checkout -b feature'.",
      {"args": {"type": "string"}, "cwd": {"type": "string"}}, ["args"], "execute")
async def t_git(ctx: ToolContext, a: dict) -> str:
    import shlex
    cwd = ctx.path(a.get("cwd", ""))
    args = a["args"].strip()
    if args.startswith("git "):
        args = args[4:]
    parts = shlex.split(args, posix=True)
    readonly = parts and parts[0] in ("status", "diff", "log", "show", "branch", "remote", "rev-parse", "ls-files",
                                      "blame") and not any(p in ("-d", "-D", "-m", "-M", "--delete") for p in parts)
    if readonly:
        await ctx.perms.check_read(cwd)
    else:
        await ctx.perms.check_execute("git " + args, "git", cwd)
    proc = await asyncio.to_thread(ctx.services.git.run, cwd, *parts, check=False)
    out = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
    ctx.services.db.log_action("git", f"{cwd}> git {args}", f"exit={proc.returncode}", ctx.conversation_id,
                               ctx.agent_name)
    if not readonly:
        ctx.emit("git_changed", {"cwd": cwd})
    return f"git {args}\n[exit code {proc.returncode}]\n{clip(out) or '(no output)'}"


# ====================================================== integrations & build
@tool("integrations_status", "List all online integrations (Gmail, Drive, Google Workspace, Hostinger, Canva, YouTube Music) and their connection status.", {}, [], "read")
async def t_integrations_status(ctx: ToolContext, a: dict) -> str:
    return json.dumps(ctx.services.integrations.status_summary(), indent=2)


@tool("integration_call", "Execute an action on a connected online integration. "
      "Services & actions: gmail (list_messages, get_message, create_draft, send_email, reply_email), "
      "gdrive (list_files, create_folder, upload_file, download_file, move_file), "
      "gworkspace (create_doc, get_doc, append_doc, get_sheet, update_sheet, create_presentation, get_presentation), "
      "hostinger (list_subscriptions, list_domains, list_vps, list_dns_records), "
      "canva (list_designs, get_design, create_design, export_design, get_export_job), "
      "youtube_music (list_playlists, list_playlist_items, search_music, list_liked).",
      {"service": {"type": "string", "enum": ["gmail", "gdrive", "gworkspace", "hostinger", "canva", "youtube_music"]},
       "action": {"type": "string"},
       "params": {"type": "object", "description": "Action-specific parameters"}},
      ["service", "action"], "execute")
async def t_integration_call(ctx: ToolContext, a: dict) -> str:
    svc = a["service"]
    act = a["action"]
    params = a.get("params") or {}
    # Require explicit approval for outbound/mutating/upload actions
    mutating = act in ("send_email", "reply_email", "create_draft", "upload_file", "move_file",
                       "create_folder", "create_doc", "append_doc", "update_sheet",
                       "create_presentation", "create_design", "export_design")
    if mutating:
        await ctx.perms.check_execute(f"integration:{svc}.{act} {json.dumps(params)[:300]}", svc, ctx.cwd)
    res = await ctx.services.integrations.execute(svc, act, params)
    return clip(json.dumps(res, indent=2, ensure_ascii=False))


@tool("build_env_check", "Inspect local Windows & Android build environment (JDK, Android SDK, Gradle, Python, PyInstaller, Inno Setup, Node, Git).", {}, [], "read")
async def t_build_env_check(ctx: ToolContext, a: dict) -> str:
    from avelin.builder.env_check import inspect_environment
    items = await asyncio.to_thread(inspect_environment)
    return json.dumps([dict(i.__dict__) for i in items], indent=2)


@tool("android_build", "Run an Android Gradle build task (assembleDebug, assembleRelease, bundleRelease, clean, testDebugUnitTest) in the project.",
      {"task": {"type": "string", "description": "Gradle task e.g. assembleDebug, bundleRelease, testDebugUnitTest"},
       "project_dir": {"type": "string", "description": "Android project folder (default active project)"}},
      ["task"], "execute")
async def t_android_build(ctx: ToolContext, a: dict) -> str:
    from avelin.builder.android_builder import run_android_build
    proj = ctx.path(a.get("project_dir", ""))
    task = a["task"].strip()
    await ctx.perms.check_execute(f"gradlew {task}", "gradle", proj)
    call_id = ctx.current_call_id
    res = await run_android_build(proj, task, on_log=lambda ln: ctx.emit("tool_output", {"call_id": call_id, "text": ln}))
    out_path = res.outputs[0] if res.outputs else ""
    ctx.services.db.add_build("android", proj, task, "success" if res.ok else "failed",
                              res.duration, out_path, "; ".join(res.errors[:3]), res.log)
    return json.dumps({
        "ok": res.ok, "exit_code": res.exit_code, "duration_sec": round(res.duration, 1),
        "outputs": res.outputs, "errors": res.errors[:10], "warnings": res.warnings[:10],
        "log_tail": clip(res.log[-6000:]),
    }, indent=2)


@tool("windows_build", "Build a Windows application (.exe) or Setup installer (.exe) in the project.",
      {"mode": {"type": "string", "enum": ["build_app", "create_installer", "install_deps"]},
       "project_dir": {"type": "string"},
       "entry_file": {"type": "string", "description": "Python entry script e.g. run.py or main.py"},
       "app_name": {"type": "string"}},
      ["mode"], "execute")
async def t_windows_build(ctx: ToolContext, a: dict) -> str:
    from avelin.builder.windows_builder import run_windows_build
    proj = ctx.path(a.get("project_dir", ""))
    mode = a["mode"]
    await ctx.perms.check_execute(f"windows_build {mode}", "builder", proj)
    call_id = ctx.current_call_id
    res = await run_windows_build(
        proj, mode=mode, entry_file=a.get("entry_file", ""), app_name=a.get("app_name", ""),
        on_log=lambda ln: ctx.emit("tool_output", {"call_id": call_id, "text": ln}),
    )
    out_path = res.outputs[0] if res.outputs else ""
    ctx.services.db.add_build("windows", proj, res.task, "success" if res.ok else "failed",
                              res.duration, out_path, "; ".join(res.errors[:3]), res.log)
    return json.dumps({
        "ok": res.ok, "exit_code": res.exit_code, "duration_sec": round(res.duration, 1),
        "outputs": res.outputs, "errors": res.errors[:10], "warnings": res.warnings[:10],
        "log_tail": clip(res.log[-6000:]),
    }, indent=2)


# ============================================================= meta tools
@tool("update_plan", "Create or update your task plan shown to the user. Call at the start of multi-step work "
      "and whenever a step's status changes.",
      {"steps": {"type": "array", "items": {"type": "object", "properties": {
          "title": {"type": "string"},
          "status": {"type": "string", "enum": ["pending", "in_progress", "done", "failed"]}},
          "required": ["title", "status"]}}}, ["steps"], "meta")
async def t_plan(ctx: ToolContext, a: dict) -> str:
    steps = a.get("steps") or []
    if isinstance(steps, str):
        steps = json.loads(steps)
    ctx.emit("plan", {"agent": ctx.agent_name, "steps": steps})
    return "Plan updated."


READ_ONLY_TOOLS = {n for n, t in TOOLS.items() if t.level in ("read", "meta")}


def tool_specs(names: Optional[set[str]] = None) -> list[ToolSpec]:
    return [t.spec for n, t in TOOLS.items() if names is None or n in names]


async def execute_tool(ctx: ToolContext, name: str, args: dict) -> tuple[str, bool]:
    """Runs a tool. Returns (result_text, is_error)."""
    t = TOOLS.get(name)
    if not t:
        return f"Error: unknown tool '{name}'. Available: {', '.join(TOOLS)}", True
    if ctx.read_only and t.level in ("write",):
        return f"Error: tool '{name}' is not available to the {ctx.agent_name} agent (read-only role).", True
    if "__raw__" in args:
        return f"Error: tool arguments were not valid JSON: {args['__raw__'][:500]}", True
    try:
        result = await t.handler(ctx, args)
        ctx.services.db.log_action(f"tool:{name}", json.dumps(args)[:2000], "ok", ctx.conversation_id, ctx.agent_name)
        return result, False
    except PermissionDenied as exc:
        ctx.services.db.log_action(f"tool:{name}", json.dumps(args)[:2000], "denied", ctx.conversation_id,
                                   ctx.agent_name)
        return f"Permission denied: {exc}. Do not retry the same action; ask the user or choose another approach.", True
    except (ToolError, OSError, ValueError, KeyError, TypeError) as exc:
        ctx.services.db.log_action(f"tool:{name}", f"{json.dumps(args)[:2000]}\n{exc}", "error",
                                   ctx.conversation_id, ctx.agent_name)
        return f"Error: {type(exc).__name__}: {exc}", True
