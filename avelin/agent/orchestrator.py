"""Single-agent and Multi-Agent (Manager, Coder, Debugger, Reviewer) orchestrator."""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Callable, Optional

from avelin.agent import prompts
from avelin.agent.engine import AgentCancelled, AgentEngine, build_system_prompt
from avelin.agent.tools import READ_ONLY_TOOLS, FileLocks, ToolContext
from avelin.providers.base import ProviderError

JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json(text: str) -> Optional[dict]:
    for m in reversed(JSON_BLOCK_RE.findall(text)):
        try:
            v = json.loads(m)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            continue
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            v = json.loads(text[start:end + 1])
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    return None


def _norm_files(files: list[str], cwd: str) -> set[str]:
    out = set()
    for f in files or []:
        if f:
            out.add(os.path.normcase(os.path.abspath(os.path.join(cwd, f))))
    return out


class AgentOrchestrator:
    def __init__(self, services, emit: Callable[[str, dict], None]):
        self.services = services
        self.emit = emit
        self.engine = AgentEngine(services, emit)
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        self.engine.cancel()

    async def run(self, conv_id: int, user_text: str, cwd: str, images: Optional[list[dict]] = None) -> str:
        db = self.services.db
        history = db.get_messages(conv_id)
        custom = self.services.settings.get("agent.custom_instructions", "")
        multi = bool(self.services.settings.get("agent.multi_agent", False))

        def persist(msg: dict) -> None:
            db.add_message(conv_id, msg["role"], msg)

        user_msg: dict = {"role": "user", "content": user_text}
        if images:
            user_msg["images"] = images
        persist(user_msg)

        if not multi:
            return await self._run_single(history + [user_msg], cwd, custom, persist, conv_id)
        return await self._run_multi(history, user_text, cwd, custom, persist, conv_id)

    async def _run_single(self, prior_and_user: list[dict], cwd: str, custom: str,
                          persist: Callable[[dict], None], conv_id: int) -> str:
        self.emit("agent_status", {"agent": "coder", "status": "working", "detail": "Processing request"})
        sys_msg = {"role": "system", "content": build_system_prompt(cwd, "coder", custom)}
        msgs = [sys_msg] + [dict(m["content"]) if "content" in m and isinstance(m["content"], dict) else dict(m)
                            for m in prior_and_user]
        ctx = ToolContext(self.services, cwd, conv_id, self.emit, agent_name="coder")
        try:
            res = await self.engine.run_loop(
                messages=msgs,
                chain=self.services.model_chain("coder"),
                ctx=ctx,
                tool_names=None,
                persist=persist,
                agent_label="coder",
            )
            self.emit("agent_status", {"agent": "coder", "status": "done", "detail": "Completed"})
            return res
        except AgentCancelled:
            self.emit("agent_status", {"agent": "coder", "status": "cancelled", "detail": "Cancelled"})
            raise
        except Exception as exc:
            self.emit("agent_status", {"agent": "coder", "status": "error", "detail": str(exc)[:120]})
            raise

    async def _run_multi(self, prior: list[dict], user_text: str, cwd: str, custom: str,
                         persist: Callable[[dict], None], conv_id: int) -> str:
        locks = FileLocks()
        max_steps = int(self.services.settings.get("agent.max_steps", 40))

        # 1. Manager Agent: analyze and decompose
        self.emit("agent_status", {"agent": "manager", "status": "working", "detail": "Analyzing & planning tasks"})
        mgr_sys = build_system_prompt(cwd, "manager", custom, prompts.MANAGER_PLAN_FORMAT)
        recent_context = ""
        if prior:
            tail = [m["content"] if isinstance(m.get("content"), dict) else m for m in prior[-6:]]
            snippets = [f"{m.get('role')}: {str(m.get('content', ''))[:400]}" for m in tail if m.get("content")]
            if snippets:
                recent_context = "Recent conversation:\n" + "\n".join(snippets) + "\n\n"
        mgr_msgs = [
            {"role": "system", "content": mgr_sys},
            {"role": "user", "content": f"{recent_context}User request:\n{user_text}"},
        ]
        mgr_ctx = ToolContext(self.services, cwd, conv_id, self.emit, agent_name="manager",
                              file_locks=locks, read_only=True)
        mgr_out = await self.engine.run_loop(
            messages=mgr_msgs,
            chain=self.services.model_chain("manager"),
            ctx=mgr_ctx,
            tool_names=READ_ONLY_TOOLS,
            persist=lambda _m: None,
            max_steps=min(12, max_steps),
            agent_label="manager",
        )
        plan = _extract_json(mgr_out) or {}
        tasks = plan.get("tasks") or []
        if not tasks:
            # Fallback to single coder if manager didn't produce structured tasks
            self.emit("agent_status", {"agent": "manager", "status": "done", "detail": "Direct execution"})
            return await self._run_single(prior + [{"role": "user", "content": user_text}], cwd, custom, persist, conv_id)

        self.emit("agent_status", {"agent": "manager", "status": "done", "detail": f"{len(tasks)} task(s) planned"})
        plan_steps = [{"title": f"[{t.get('role', 'coder')}] {t.get('title', 'Task')}", "status": "pending"}
                      for t in tasks] + [{"title": "[reviewer] Review & validate", "status": "pending"}]
        self.emit("plan", {"agent": "manager", "steps": plan_steps})

        # 2. Execute tasks respecting dependencies and file-conflict avoidance
        completed: dict[int, str] = {}
        pending = list(tasks)
        parallel_ok = bool(self.services.settings.get("agent.parallel_tasks", False))

        async def run_task(idx: int, task: dict) -> tuple[int, str]:
            role = task.get("role", "coder")
            if role not in ("coder", "debugger"):
                role = "coder"
            tid = task.get("id", idx + 1)
            title = task.get("title", f"Task {tid}")
            plan_steps[idx]["status"] = "in_progress"
            self.emit("plan", {"agent": "manager", "steps": list(plan_steps)})
            self.emit("agent_status", {"agent": role, "status": "working", "detail": title})
            dep_notes = "\n".join(
                f"Output from task #{d}:\n{completed.get(d, '')[:2000]}"
                for d in (task.get("depends_on") or []) if d in completed
            )
            prompt_text = (
                f"Overall goal: {user_text}\n"
                f"Plan summary: {plan.get('summary', '')}\n\n"
                f"Your assigned task (#{tid}: {title}):\n{task.get('instructions', '')}\n"
                + (f"\n{dep_notes}" if dep_notes else "")
            )
            ctx = ToolContext(self.services, cwd, conv_id, self.emit, agent_name=role, file_locks=locks)
            try:
                out = await self.engine.run_loop(
                    messages=[{"role": "system", "content": build_system_prompt(cwd, role, custom)},
                              {"role": "user", "content": prompt_text}],
                    chain=self.services.model_chain(role),
                    ctx=ctx,
                    tool_names=None,
                    persist=persist,
                    max_steps=max_steps,
                    agent_label=role,
                )
                plan_steps[idx]["status"] = "done"
                self.emit("plan", {"agent": "manager", "steps": list(plan_steps)})
                self.emit("agent_status", {"agent": role, "status": "done", "detail": title})
                return tid, out
            except Exception as exc:
                plan_steps[idx]["status"] = "failed"
                self.emit("plan", {"agent": "manager", "steps": list(plan_steps)})
                self.emit("agent_status", {"agent": role, "status": "error", "detail": str(exc)[:100]})
                raise

        idx_map = {t.get("id", i + 1): i for i, t in enumerate(tasks)}
        while pending:
            if self.cancelled:
                raise AgentCancelled()
            ready = [t for t in pending if all(d in completed for d in (t.get("depends_on") or []))]
            if not ready:
                ready = [pending[0]]

            if not parallel_ok or len(ready) == 1:
                t = ready[0]
                pending.remove(t)
                tid, out = await run_task(idx_map[t.get("id", 0)], t)
                completed[tid] = out
            else:
                # Pick a non-overlapping batch on target files
                batch = []
                used_files: set[str] = set()
                for t in ready:
                    tf = _norm_files(t.get("files") or [], cwd)
                    if not tf or not (tf & used_files):
                        batch.append(t)
                        used_files |= tf
                        if not tf:
                            break  # unknown files -> run solo to avoid conflict
                for t in batch:
                    pending.remove(t)
                results = await asyncio.gather(*(run_task(idx_map[t.get("id", 0)], t) for t in batch))
                for tid, out in results:
                    completed[tid] = out

        # 3. Reviewer Agent: verify quality, security, and completeness
        rev_idx = len(plan_steps) - 1
        plan_steps[rev_idx]["status"] = "in_progress"
        self.emit("plan", {"agent": "manager", "steps": list(plan_steps)})
        self.emit("agent_status", {"agent": "reviewer", "status": "working", "detail": "Reviewing changes"})

        summary_text = "\n\n".join(f"### Task #{tid}\n{out[:2500]}" for tid, out in completed.items())
        rev_ctx = ToolContext(self.services, cwd, conv_id, self.emit, agent_name="reviewer",
                              file_locks=locks, read_only=True)
        rev_out = await self.engine.run_loop(
            messages=[
                {"role": "system", "content": build_system_prompt(cwd, "reviewer", custom)},
                {"role": "user", "content": f"User request:\n{user_text}\n\nWork completed:\n{summary_text}\n\n"
                                            "Inspect the modified files, run tests if applicable, and verify."},
            ],
            chain=self.services.model_chain("reviewer"),
            ctx=rev_ctx,
            tool_names=READ_ONLY_TOOLS | {"run_command", "git"},
            persist=lambda _m: None,
            max_steps=min(15, max_steps),
            agent_label="reviewer",
        )
        verdict = _extract_json(rev_out) or {}
        if verdict.get("approved") is False and verdict.get("issues"):
            plan_steps[rev_idx]["status"] = "done"
            self.emit("agent_status", {"agent": "debugger", "status": "working", "detail": "Fixing review issues"})
            fix_ctx = ToolContext(self.services, cwd, conv_id, self.emit, agent_name="debugger", file_locks=locks)
            fix_out = await self.engine.run_loop(
                messages=[
                    {"role": "system", "content": build_system_prompt(cwd, "debugger", custom)},
                    {"role": "user", "content": f"User request:\n{user_text}\n\nReviewer found issues:\n"
                                                + "\n".join(f"- {i}" for i in verdict["issues"])
                                                + "\n\nFix these issues and re-verify."},
                ],
                chain=self.services.model_chain("debugger"),
                ctx=fix_ctx,
                tool_names=None,
                persist=persist,
                max_steps=min(20, max_steps),
                agent_label="debugger",
            )
            self.emit("agent_status", {"agent": "debugger", "status": "done", "detail": "Issues resolved"})
            completed[999] = fix_out

        plan_steps[rev_idx]["status"] = "done"
        self.emit("plan", {"agent": "manager", "steps": list(plan_steps)})
        self.emit("agent_status", {"agent": "reviewer", "status": "done", "detail": "Approved" if verdict.get("approved", True) else "Reviewed"})

        final = (
            f"### Multi-Agent Summary\n{plan.get('summary', '')}\n\n"
            + "\n\n".join(f"**Task #{tid}:**\n{out}" for tid, out in completed.items())
            + f"\n\n### Review\n{rev_out}"
        )
        persist({"role": "assistant", "content": final, "agent": "manager"})
        return final
