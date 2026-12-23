"""The agent loop: ANALYZE → PLAN → TOOL CALL → EXECUTE → OBSERVE → FIX → VERIFY → RESPOND."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Callable, Optional

from avelin.agent import prompts
from avelin.agent.indexer import memory_text, project_summary
from avelin.agent.tools import ToolContext, execute_tool, tool_specs
from avelin.providers.base import (
    DoneEvent, ProviderError, ReasoningDelta, TextDelta, ToolCall, ToolCallArgDelta, ToolCallsEvent,
    UsageEvent, new_call_id, parse_json_args,
)
from avelin.providers.manager import ModelRef

log = logging.getLogger(__name__)
TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


class AgentCancelled(Exception):
    pass


def build_system_prompt(cwd: str, role: str, custom: str = "", extra: str = "", include_index: bool = True) -> str:
    parts = [prompts.BASE, prompts.ROLE_PROMPTS.get(role, ""), prompts.environment_block(cwd)]
    if include_index:
        try:
            parts.append("\n# Project snapshot\n" + project_summary(cwd, 2))
        except Exception as exc:
            log.debug("project summary failed: %s", exc)
        mem = memory_text(cwd)
        if mem:
            parts.append("\n" + mem)
    if custom:
        parts.append("\n# User custom instructions\n" + custom)
    if extra:
        parts.append("\n" + extra)
    return "\n".join(parts)


def to_prompt_mode(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            calls = "".join(f"\n<tool_call>{json.dumps({'name': c['name'], 'arguments': c.get('arguments', {})})}"
                            f"</tool_call>" for c in m["tool_calls"])
            out.append({"role": "assistant", "content": (m.get("content") or "") + calls})
        elif m["role"] == "tool":
            out.append({"role": "user",
                        "content": f"<tool_result name=\"{m.get('name', '')}\">\n{m.get('content', '')}\n</tool_result>"})
        else:
            out.append({"role": m["role"], "content": m.get("content", "")})
    merged: list[dict] = []
    for m in out:
        if merged and merged[-1]["role"] == m["role"] == "user":
            merged[-1]["content"] += "\n\n" + m["content"]
        else:
            merged.append(m)
    return merged


def parse_prompt_tool_calls(text: str) -> list[ToolCall]:
    calls = []
    for raw in TOOL_CALL_RE.findall(text):
        raw = raw.strip().strip("`")
        if raw.startswith("json"):
            raw = raw[4:]
        data = parse_json_args(raw)
        name = data.get("name") or data.get("tool")
        if name:
            args = data.get("arguments") or data.get("args") or data.get("parameters") or {}
            calls.append(ToolCall(new_call_id(), name, parse_json_args(args)))
    return calls


def _size(m: dict) -> int:
    return len(json.dumps(m, ensure_ascii=False))


def compact_messages(messages: list[dict], budget: int) -> list[dict]:
    """Keeps the conversation under `budget` characters."""
    if sum(_size(m) for m in messages) <= budget:
        return messages
    msgs = [dict(m) for m in messages]
    keep_tail = 10
    for m in msgs[:-keep_tail]:
        if m["role"] == "user" and m.get("images"):
            m.pop("images", None)
        if m["role"] == "tool" and len(m.get("content", "")) > 1500:
            m["content"] = m["content"][:1200] + "\n…[older tool output truncated to save context]"
        if m["role"] == "assistant" and m.get("tool_calls"):
            new_calls = []
            for c in m["tool_calls"]:
                args = dict(c.get("arguments") or {})
                for k in ("content",):
                    if isinstance(args.get(k), str) and len(args[k]) > 800:
                        args[k] = args[k][:600] + "\n…[truncated]"
                new_calls.append({**c, "arguments": args})
            m["tool_calls"] = new_calls
    if sum(_size(m) for m in msgs) <= budget:
        return msgs
    # drop whole old turn groups after system + first user message
    head = [m for m in msgs[:2]]
    body = msgs[2:]
    note = {"role": "user", "content": "[Earlier conversation steps were removed to fit the context window.]"}
    while body and sum(_size(m) for m in head + body) > budget and len(body) > keep_tail:
        first = body.pop(0)
        if first["role"] == "assistant" and first.get("tool_calls"):
            while body and body[0]["role"] == "tool":
                body.pop(0)
    while body and body[0]["role"] == "tool":
        body.pop(0)
    return head + [note] + body


TOOL_ACTIVITY_LABELS = {
    "read_file": "Reading Files",
    "list_directory": "Reading Files",
    "file_info": "Reading Files",
    "project_overview": "Reading Files",
    "search_files": "Searching",
    "grep": "Searching",
    "write_file": "Editing Files",
    "edit_file": "Editing Files",
    "delete_path": "Editing Files",
    "move_path": "Editing Files",
    "create_directory": "Editing Files",
    "run_command": "Running Command",
    "start_process": "Running Command",
    "read_process_output": "Running Command",
    "send_process_input": "Running Command",
    "stop_process": "Running Command",
    "git": "Running Git",
    "android_build": "Building Android App",
    "windows_build": "Building Windows App",
    "build_env_check": "Checking Build Environment",
    "integration_call": "Using Integration",
    "integrations_status": "Checking Integrations",
}


class AgentEngine:
    def __init__(self, services, emit: Callable[[str, dict], None]):
        self.services = services
        self.emit = emit
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    async def run_loop(self, *, messages: list[dict], chain: list[ModelRef], ctx: ToolContext,
                       tool_names: Optional[set[str]], persist: Callable[[dict], None],
                       max_steps: Optional[int] = None, agent_label: str = "agent") -> str:
        settings = self.services.settings
        max_steps = max_steps or int(settings.get("agent.max_steps", 40))
        temperature = settings.get("agent.temperature", 0.2)
        max_tokens = int(settings.get("agent.max_output_tokens", 8192))
        budget = int(settings.get("agent.context_char_budget", 400_000))
        pm = self.services.providers
        if not chain:
            raise ProviderError("No model selected. Choose a provider and model in the toolbar or Settings.")
        native = pm.uses_native_tools(chain[0].provider_id)
        chain = [c for c in chain if pm.uses_native_tools(c.provider_id) == native]
        specs = tool_specs(tool_names)
        if not native and specs:
            messages[0] = {**messages[0], "content": messages[0]["content"] + prompts.tools_prompt(specs)}

        final_text = ""
        for step in range(1, max_steps + 1):
            if self.cancelled:
                raise AgentCancelled()
            send = compact_messages(messages, budget)
            if not native:
                send = to_prompt_mode(send)
            msg_id = uuid.uuid4().hex
            t_req = time.perf_counter()
            ttft_ms: Optional[int] = None
            state = "connecting"
            self.emit("assistant_start", {"msg_id": msg_id, "agent": agent_label, "step": step,
                                          "model": f"{chain[0].model}"})
            self.emit("agent_state", {"msg_id": msg_id, "state": "connecting", "label": "Connecting…"})
            text, reasoning, calls = "", "", []
            used: Optional[ModelRef] = None
            interrupted = False
            try:
                async for ref, ev in pm.stream(chain, send, specs if native else [], temperature, max_tokens,
                                               on_notice=lambda t: self.emit("notice", {"text": t, "level": "warn"})):
                    used = ref
                    if self.cancelled:
                        interrupted = True
                        raise AgentCancelled()
                    if isinstance(ev, TextDelta):
                        if ttft_ms is None:
                            ttft_ms = int((time.perf_counter() - t_req) * 1000)
                            self.emit("ttft", {"msg_id": msg_id, "ttft_ms": ttft_ms, "model": ref.model})
                        if state != "streaming":
                            state = "streaming"
                            self.emit("agent_state", {"msg_id": msg_id, "state": "streaming", "label": "Generating Response"})
                        text += ev.text
                        self.emit("text_delta", {"msg_id": msg_id, "text": ev.text})
                    elif isinstance(ev, ReasoningDelta):
                        if ttft_ms is None:
                            ttft_ms = int((time.perf_counter() - t_req) * 1000)
                            self.emit("ttft", {"msg_id": msg_id, "ttft_ms": ttft_ms, "model": ref.model})
                        if state != "thinking":
                            state = "thinking"
                            self.emit("agent_state", {"msg_id": msg_id, "state": "thinking", "label": "Thinking"})
                        reasoning += ev.text
                        self.emit("reasoning_delta", {"msg_id": msg_id, "text": ev.text})
                    elif isinstance(ev, ToolCallArgDelta):
                        if ttft_ms is None:
                            ttft_ms = int((time.perf_counter() - t_req) * 1000)
                            self.emit("ttft", {"msg_id": msg_id, "ttft_ms": ttft_ms, "model": ref.model})
                        if state != "streaming":
                            state = "streaming"
                            self.emit("agent_state", {"msg_id": msg_id, "state": "streaming", "label": "Generating Code"})
                        self.emit("tool_arg_delta", {"msg_id": msg_id, "index": ev.index,
                                                     "name": ev.name, "text": ev.delta})
                    elif isinstance(ev, ToolCallsEvent):
                        calls.extend(ev.calls)
                    elif isinstance(ev, UsageEvent):
                        self.emit("usage", {"model": ref.model, "provider": ref.provider_id,
                                            "input": ev.input_tokens, "output": ev.output_tokens, "cost": ev.cost})
                    elif isinstance(ev, DoneEvent):
                        pass
            except (asyncio.CancelledError, AgentCancelled):
                interrupted = True
                if text.strip():
                    persist({"role": "assistant", "content": text + "\n\n_(Stopped)_", "agent": agent_label})
                raise AgentCancelled()
            finally:
                total_ms = int((time.perf_counter() - t_req) * 1000)
                self.emit("assistant_end", {
                    "msg_id": msg_id,
                    "model": used.model if used else "",
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "interrupted": interrupted,
                })
            if not native:
                calls = parse_prompt_tool_calls(text)
                if calls:
                    text = TOOL_CALL_RE.sub("", text).strip()
            assistant = {"role": "assistant", "content": text, "agent": agent_label}
            if calls:
                assistant["tool_calls"] = [c.to_dict() for c in calls]
            messages.append(assistant)
            persist(assistant)
            if not calls:
                final_text = text
                break
            for i, call in enumerate(calls):
                if self.cancelled:
                    for rest in calls[i:]:
                        m = {"role": "tool", "tool_call_id": rest.id, "name": rest.name,
                             "content": "Cancelled by user.", "agent": agent_label}
                        messages.append(m)
                        persist(m)
                    raise AgentCancelled()
                ctx.current_call_id = call.id
                act_label = TOOL_ACTIVITY_LABELS.get(call.name, f"Using {call.name}")
                self.emit("agent_state", {"msg_id": msg_id, "state": "using_tools", "label": act_label})
                self.emit("tool_start", {"call_id": call.id, "name": call.name, "args": call.arguments,
                                         "agent": agent_label, "msg_id": msg_id})
                try:
                    result, is_error = await execute_tool(ctx, call.name, call.arguments)
                except asyncio.CancelledError:
                    m = {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": "Cancelled by user.",
                         "agent": agent_label}
                    messages.append(m)
                    persist(m)
                    raise
                except Exception as exc:  # never let a tool crash the loop
                    log.exception("tool %s crashed", call.name)
                    result, is_error = f"Error: tool crashed: {exc}", True
                self.emit("tool_end", {"call_id": call.id, "name": call.name, "result": result,
                                       "is_error": is_error})
                m = {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": result,
                     "is_error": is_error, "agent": agent_label}
                messages.append(m)
                persist(m)
        else:
            final_text = (final_text or "") + f"\n\n_(Stopped after reaching the step limit of {max_steps}.)_"
            self.emit("notice", {"text": f"Step limit ({max_steps}) reached", "level": "warn"})
        return final_text
