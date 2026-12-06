#!/usr/bin/env python3
"""Turn persona specs (personas/specs/*.json) into Claude Code and Codex transcript files.

Output layout under the out directory (default personas/sessions):

    claude/<encoded-cwd>/<session-uuid>.jsonl
    codex/YYYY/MM/DD/rollout-<YYYY-MM-DDTHH-MM-SS>-<session-uuid>.jsonl
    git/<persona-id>.log

The git log matches `git log --numstat --format=%H%x09%aI%x09%s`, newest commit first: a header
line "<40 hex hash><TAB><ISO 8601 author date with offset><TAB><subject>", a blank line, then one
"<added><TAB><deleted><TAB><path>" line per file. Commits follow each other with no blank line
between them.

Everything is derived from the spec: ids, hashes and filler text come from sha1 / seeded RNGs,
so building twice gives byte-identical files. Only invented content is written.
"""
import argparse
import hashlib
import json
import random
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
NS = uuid.UUID("5d0f1c2e-7b1a-4c55-9e0e-0b1d9a6f3a11")

CLAUDE_VERSION = "2.1.150"
CODEX_VERSION = "0.140.0"

CODEX_APPROVAL = {
    "default": "on-request",
    "acceptEdits": "on-request",
    "auto": "on-failure",
    "bypassPermissions": "never",
}

WORDS = ["config", "value", "result", "handler", "items", "total", "client", "state", "record",
         "query", "token", "limit", "offset", "status", "payload", "cache", "index", "mapper"]


def _digest(*parts) -> str:
    return hashlib.sha1("/".join(str(p) for p in parts).encode()).hexdigest()


def _uuid(*parts) -> str:
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))


def _alnum(*parts, n=24) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    rng = random.Random(_digest(*parts))
    return "".join(rng.choice(alphabet) for _ in range(n))


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (dt.microsecond // 1000)


def _dump(rows: List[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)


def _encode_cwd(cwd: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _abs(cwd: str, path: str) -> str:
    return path if path.startswith("/") else cwd.rstrip("/") + "/" + path


def _code_lines(rng: random.Random, n: int, indent: str = "    ") -> List[str]:
    out = []
    for i in range(n):
        a, b = rng.choice(WORDS), rng.choice(WORDS)
        style = rng.randint(0, 3)
        if style == 0:
            out.append("%s%s = %s.get(%r)" % (indent, a, b, a))
        elif style == 1:
            out.append("%sif not %s:" % (indent, a))
        elif style == 2:
            out.append("%sreturn %s_%d(%s)" % (indent, a, i, b))
        else:
            out.append("%s# %s %s" % (indent, a, b))
    return out


def _text_block(rng: random.Random, n: int) -> str:
    return "\n".join(_code_lines(rng, n))


def _paste_wrapper(sid: str, ti: int, prompt: str, pasted: Optional[str]) -> str:
    if not pasted:
        return prompt
    pid = _digest("paste", sid, ti)[:8]
    block = '<pasted_content id="%s">%s</pasted_content id="%s">' % (pid, pasted, pid)
    return prompt + "\n\n" + block if prompt else block


def _tool_slots(t0: datetime, run_s: float, n: int):
    """Call and result time for each of n tools, spread over the run."""
    slot = run_s / (n + 1) if n else run_s
    return [(t0 + timedelta(seconds=slot * (i + 0.4)), t0 + timedelta(seconds=slot * (i + 0.9)))
            for i in range(n)]


def _turn_times(session: dict) -> List[datetime]:
    t = _parse_time(session["start"])
    out = []
    for i, turn in enumerate(session["turns"]):
        if i:
            t = t + timedelta(minutes=turn.get("gap_min", 0))
        out.append(t)
        t = t + timedelta(minutes=turn.get("run_min", 0))
    return out


def _interrupt_plan(turn: dict, key: str):
    """(tools kept, whether the last kept tool is still running when the user stops)."""
    tools = turn.get("tools", [])
    if not turn.get("interrupt"):
        return tools, False
    kept = tools[:max(1, len(tools) // 2)] if tools else []
    in_flight = bool(kept) and int(_digest("flight", key)[:2], 16) % 2 == 0
    return kept, in_flight


# ---------------------------------------------------------------- Claude

def _claude_tool(tool: dict, cwd: str, rng: random.Random):
    """(name, input, result text) for one spec tool call."""
    name = tool.get("name", "Bash")
    path = _abs(cwd, tool["path"]) if tool.get("path") else None
    lines = int(tool.get("lines", 0) or 0)
    if name == "Read":
        body = "\n".join("%6d\t%s" % (i + 1, ln) for i, ln in enumerate(_code_lines(rng, 8)))
        return name, {"file_path": path}, body
    if name == "Edit":
        inp = {"file_path": path, "old_string": _text_block(rng, max(1, lines // 2)),
               "new_string": _text_block(rng, lines)}
        return name, inp, "The file %s has been updated successfully." % path
    if name == "Write":
        return name, {"file_path": path, "content": _text_block(rng, lines)}, \
            "File created successfully at: %s" % path
    if name == "MultiEdit":
        first = lines // 2
        edits = [{"old_string": _text_block(rng, 1), "new_string": _text_block(rng, k)}
                 for k in (first, lines - first)]
        return name, {"file_path": path, "edits": edits}, "Applied %d edits to %s" % (len(edits), path)
    if name == "Grep":
        inp = {"pattern": tool.get("pattern", "TODO")}
        if path:
            inp["path"] = path
        return name, inp, "Found 2 files\nsrc/app.py\nsrc/util.py"
    if name == "Glob":
        return name, {"pattern": tool.get("pattern", "**/*.py")}, "src/app.py\nsrc/util.py\ntests/test_app.py"
    if name == "Agent":
        desc = tool.get("desc", "look into it")
        inp = {"description": desc,
               "prompt": "%s. Report back with the files involved and what you would change." % desc,
               "subagent_type": tool.get("subagent_type", "general-purpose")}
        return name, inp, "Looked through the relevant files. Two places need changes.\n- the main handler\n- its tests"
    if name == "WebSearch":
        return name, {"query": tool.get("query") or tool.get("desc", "best practice")}, \
            "Results:\n1. Official docs\n2. A short guide\n3. A forum thread"
    if name == "WebFetch":
        inp = {"url": tool.get("url", "https://example.com/docs"), "prompt": tool.get("desc", "summarise this page")}
        return name, inp, "The page covers setup and common options."
    cmd = tool.get("cmd", "ls")
    inp = {"command": cmd, "description": tool.get("desc") or "Run " + cmd.split(" ")[0]}
    if tool.get("fail"):
        return "Bash", inp, "Exit code 1\n1 failed, 2 passed in 0.51s" if "test" in cmd else "Exit code 1\nerror"
    return "Bash", inp, "ok\n3 passed in 0.42s" if "test" in cmd else "done"


def _claude_session(spec: dict, si: int, session: dict) -> Tuple[str, str]:
    pid = spec["id"]
    cwd = spec["project"]["cwd"]
    branch = spec["project"].get("branch", "main")
    sid = _uuid(pid, "claude", si)
    model = session.get("model", "claude-opus-5-5")
    effort = session.get("effort", "high")
    times = _turn_times(session)
    rows: List[dict] = []
    parent = [None]

    def add(entry_type: str, ts: datetime, key: str, **fields) -> str:
        uid = _uuid(sid, key)
        row = {"parentUuid": parent[0], "isSidechain": False}
        row.update(fields)
        row.update({"type": entry_type, "uuid": uid, "timestamp": _iso(ts), "userType": "external",
                    "entrypoint": "cli", "cwd": cwd, "sessionId": sid, "version": CLAUDE_VERSION,
                    "gitBranch": branch})
        rows.append(row)
        parent[0] = uid
        return uid

    title = session.get("title")
    if title:
        rows.append({"type": "custom-title", "customTitle": title, "sessionId": sid})
    rows.append({"type": "mode", "mode": "normal", "sessionId": sid})

    last_prompt = ""
    for ti, turn in enumerate(session["turns"]):
        t0 = times[ti]
        run_s = turn.get("run_min", 0) * 60.0
        mode = turn.get("mode") or "auto"
        text = _paste_wrapper(sid, ti, turn["prompt"], turn.get("pasted"))
        last_prompt = turn["prompt"]
        prompt_id = _uuid(sid, "promptid", ti)
        rows.append({"type": "permission-mode", "permissionMode": mode, "sessionId": sid})
        rows.append({"type": "file-history-snapshot", "messageId": _uuid(sid, "user", ti),
                     "snapshot": {"messageId": _uuid(sid, "user", ti), "trackedFileBackups": {},
                                  "timestamp": _iso(t0)}, "isSnapshotUpdate": False})
        add("user", t0, "user/%d" % ti, promptId=prompt_id, message={"role": "user", "content": text},
            permissionMode=mode, origin={"kind": "human"}, promptSource="sdk", turnOrigin="human",
            turnPosition={"promptIndex": ti + 1, "turnIndex": ti + 1})
        if ti == 0:
            add("attachment", t0 + timedelta(milliseconds=40), "att-env",
                attachment={"type": "environment", "snapshot": {
                    "workingDirectory": cwd, "isWorktree": False, "isGitRepo": True,
                    "additionalWorkingDirectories": [], "platform": "darwin", "shell": "zsh",
                    "osVersion": "Darwin 24.1.0"}},
                rendered=[{"content": "<environment>\nWorking directory: %s\nPlatform: darwin\n</environment>" % cwd}],
                renderedRole="system")
            add("attachment", t0 + timedelta(milliseconds=80), "att-model",
                attachment={"type": "model", "identity": {"modelId": model, "marketingName": "Claude",
                                                          "knowledgeCutoff": "June 2026"},
                            "text": "You are powered by the model %s." % model},
                rendered=[{"content": "<system-reminder>The model is %s.</system-reminder>" % model}],
                renderedRole="system")
        add("user", t0 + timedelta(milliseconds=120), "meta/%d" % ti, promptId=prompt_id, isMeta=True,
            turnCompanion=True,
            message={"role": "user", "content": [{"type": "text", "text":
                     "<system-reminder>\nAs you answer the user's questions, you can use the following context.\n"
                     "Today's date is %s.\n</system-reminder>" % t0.strftime("%Y-%m-%d")}]})

        kept, in_flight = _interrupt_plan(turn, "%s/%d/%d" % (pid, si, ti))
        # keep entries after the meta and api-request lines even when run_min is 0
        floor = t0 + timedelta(milliseconds=250)
        slots = [(max(c, floor), max(r, floor)) for c, r in _tool_slots(t0, run_s, len(kept))]
        rng = random.Random(_digest(pid, "claude", si, ti))

        rows.append({"type": "api-request", "sessionId": sid, "id": _alnum(sid, "api", ti, n=22),
                     "timestamp": _iso(t0 + timedelta(milliseconds=200)), "version": CLAUDE_VERSION,
                     "querySource": "sdk",
                     "params": {"model": model, "max_tokens": 64000,
                                "thinking": {"type": "adaptive", "display": "summarized"},
                                "output_config": {"effort": effort}}})

        def assistant(ts: datetime, key: str, blocks: list, stop: str) -> str:
            usage = {"input_tokens": 2 + len(key) % 5, "cache_creation_input_tokens": 1200 + rng.randint(0, 900),
                     "cache_read_input_tokens": 18000 + rng.randint(0, 9000),
                     "output_tokens": 80 + rng.randint(0, 400), "service_tier": "standard"}
            return add("assistant", ts, key, message={
                "model": model, "id": "msg_" + _alnum(sid, key, n=24), "type": "message", "role": "assistant",
                "content": blocks, "container": None, "stop_reason": stop, "stop_sequence": None,
                "usage": usage}, requestId="req_" + _alnum(sid, "req", key, n=24), effort=effort)

        assistant(max(floor, t0 + timedelta(seconds=min(1.5, run_s * 0.1))), "a/%d/think" % ti,
                  [{"type": "thinking", "thinking": "", "signature": _alnum(sid, "sig", ti, n=96)}], "tool_use")

        for k, tool in enumerate(kept):
            name, inp, result = _claude_tool(tool, cwd, rng)
            tool_id = "toolu_" + _alnum(sid, "tool", ti, k, n=24)
            call_ts, result_ts = slots[k]
            auid = assistant(call_ts, "a/%d/%d" % (ti, k),
                             [{"type": "tool_use", "id": tool_id, "name": name, "input": inp,
                               "caller": {"type": "direct"}}], "tool_use")
            if in_flight and k == len(kept) - 1:
                break  # on purpose: real files keep the tool_use with no tool_result here
            payload = [{"type": "text", "text": result}]
            outcome = {"tool_use_id": tool_id, "type": "tool_result", "content": payload}
            if tool.get("fail"):
                outcome["is_error"] = True
            add("user", result_ts, "r/%d/%d" % (ti, k), promptId=prompt_id,
                message={"role": "user", "content": [outcome]},
                toolUseResult=payload, sourceToolAssistantUUID=auid,
                permissionDecision={"decision": "allow", "source": "config", "reasonType": "rule",
                                    "ruleSource": "user"})

        end = max(t0 + timedelta(seconds=run_s), floor + timedelta(milliseconds=10))
        if turn.get("interrupt"):
            marker = "[Request interrupted by user for tool use]" if in_flight else "[Request interrupted by user]"
            if turn.get("reply"):
                said = max([t0 + timedelta(seconds=run_s * 0.6)] + [c + timedelta(milliseconds=1) for c, _ in slots])
                said = max(said, floor + timedelta(milliseconds=5))
                assistant(said, "a/%d/partial" % ti, [{"type": "text", "text": turn["reply"]}], "tool_use")
            add("user", end, "int/%d" % ti, message={"role": "user", "content": [{"type": "text", "text": marker}]})
        else:
            if turn.get("reply"):
                assistant(end, "a/%d/final" % ti, [{"type": "text", "text": turn["reply"]}], "end_turn")
            add("system", end + timedelta(milliseconds=30), "sys/%d" % ti, subtype="stop_hook_summary",
                hookCount=1, hookInfos=[{"command": "notify"}], hookErrors=[], hookAdditionalContext=[],
                preventedContinuation=False, stopReason="", hasOutput=False, level="suggestion",
                toolUseID=_uuid(sid, "hook", ti))

    rows.append({"type": "last-prompt", "lastPrompt": last_prompt[:200], "leafUuid": parent[0],
                 "sessionId": sid})
    if title:
        rows.append({"type": "custom-title", "customTitle": title, "sessionId": sid})
    return sid, _dump(rows)


# ---------------------------------------------------------------- Codex

def _codex_patch(tool: dict, rng: random.Random) -> str:
    path = tool.get("path", "src/app.py")
    lines = int(tool.get("lines", 0) or 0)
    added = ["+" + ln for ln in _code_lines(rng, lines)]
    removed = ["-" + ln for ln in _code_lines(rng, lines // 3)]
    body = ["@@", " " + _code_lines(rng, 1)[0]] + removed + added
    return "*** Begin Patch\n*** Update File: %s\n%s\n*** End Patch" % (path, "\n".join(body))


def _codex_call(tool: dict, cwd: str, rng: random.Random):
    """(response_item type, name, arguments or input, output text)."""
    name = tool.get("name", "exec_command")
    if name == "apply_patch":
        return "custom_tool_call", "apply_patch", _codex_patch(tool, rng), \
            "Success. Updated the following files:\nM %s" % tool.get("path", "src/app.py")
    raw = tool.get("cmd", "ls")
    cmd = raw if isinstance(raw, list) else ["bash", "-lc", raw]
    args = json.dumps({"cmd": cmd, "workdir": cwd, "yield_time_ms": 10000}, separators=(",", ":"))
    passed = "3 passed in 0.31s" if "test" in " ".join(cmd) else "ok"
    failed = "1 failed, 2 passed in 0.44s" if "test" in " ".join(cmd) else "error"
    out = "Process exited with code %d\nOutput:\n%s" % ((1, failed) if tool.get("fail") else (0, passed))
    return "function_call", "exec_command", args, out


def _codex_session(spec: dict, si: int, session: dict):
    pid = spec["id"]
    cwd = spec["project"]["cwd"]
    sid = _uuid(pid, "codex", si)
    model = session.get("model", "gpt-6.2-sol")
    effort = session.get("effort", "medium")
    times = _turn_times(session)
    started = times[0] - timedelta(seconds=2)
    rows: List[dict] = []

    def add(ts: datetime, row_type: str, payload: dict, **extra):
        row = {"timestamp": _iso(ts), "ordinal": len(rows), "type": row_type, "payload": payload}
        row.update(extra)
        rows.append(row)

    add(started, "session_meta", {
        "session_id": sid, "id": sid, "timestamp": _iso(started), "cwd": cwd,
        "runtime_workspace_roots": [cwd], "originator": "codex_cli", "cli_version": CODEX_VERSION,
        "source": "cli", "thread_source": "user", "model_provider": "openai",
        "base_instructions": {"text": "You are a coding agent running in a terminal.",
                              "provenance": {"type": "model", "model": model}},
        "history_mode": "persisted", "context_window": {"window_id": _uuid(sid, "window")}, "git": {}})

    for ti, turn in enumerate(session["turns"]):
        t0 = times[ti]
        run_s = turn.get("run_min", 0) * 60.0
        mode = turn.get("mode") or "default"
        kind = "plan" if mode == "plan" else "default"
        policy = CODEX_APPROVAL.get(mode, "on-request")
        turn_id = _uuid(sid, "turn", ti)
        text = _paste_wrapper(sid, ti, turn["prompt"], turn.get("pasted"))
        rng = random.Random(_digest(pid, "codex", si, ti))
        epoch = int(t0.timestamp())

        def meta(n: int) -> dict:
            return {"turn_id": turn_id, "create_time": t0.timestamp() + n * 0.01}

        add(t0, "event_msg", {
            "type": "task_started",
            "turn_attribution": {"turn_id": turn_id, "turn_trigger": "user", "parent_turn_id": None,
                                 "initiating_agent_path": None, "root_turn_id": turn_id},
            "turn_id": turn_id, "root_turn_id": turn_id, "started_at": epoch,
            "model_context_window": 475000, "collaboration_mode_kind": kind})
        if ti == 0:
            add(t0, "response_item", {
                "type": "message", "id": _uuid(sid, "dev"), "role": "developer",
                "content": [{"type": "input_text", "text": "<permissions>Approvals are on request.</permissions>"}],
                "internal_chat_message_metadata_passthrough": meta(1)},
                metadata={"history_sequence": 1, "sampled_through_sequence": 0, "client_authored": False})
            add(t0, "response_item", {
                "type": "message", "id": _uuid(sid, "env"), "role": "user",
                "content": [{"type": "input_text", "text":
                             "<environment_context>\n  <cwd>%s</cwd>\n  <shell>zsh</shell>\n"
                             "</environment_context>" % cwd}],
                "internal_chat_message_metadata_passthrough": meta(2)},
                metadata={"history_sequence": 2, "sampled_through_sequence": 0, "client_authored": False})
        add(t0, "turn_context", {
            "turn_id": turn_id, "root_turn_id": turn_id, "cwd": cwd, "approval_policy": policy,
            "model": model, "effort": effort, "summary": "auto",
            "collaboration_mode": {"mode": kind, "settings": {"model": model, "reasoning_effort": effort,
                                                              "developer_instructions": None}},
            "sandbox_policy": {"type": "workspace-write", "writable_roots": [cwd], "network_access": False}})
        add(t0, "event_msg", {
            "type": "thread_settings_applied", "thread_id": sid,
            "thread_settings": {"model": model, "approval_policy": policy, "cwd": cwd,
                                "reasoning_effort": effort,
                                "collaboration_mode": {"mode": kind, "settings": {"model": model}}}})
        add(t0, "response_item", {
            "type": "message", "id": _uuid(sid, "user", ti), "role": "user",
            "content": [{"type": "input_text", "text": text}],
            "internal_chat_message_metadata_passthrough": meta(3)},
            metadata={"history_sequence": 3 + ti * 20, "sampled_through_sequence": 0, "client_authored": True})
        add(t0, "event_msg", {
            "type": "item_completed", "thread_id": sid, "turn_id": turn_id,
            "item": {"type": "UserMessage", "id": _uuid(sid, "uitem", ti), "client_id": _uuid(sid, "client", ti),
                     "content": [{"type": "text", "text": text, "text_elements": []}]},
            "started_at_ms": int(t0.timestamp() * 1000), "completed_at_ms": int(t0.timestamp() * 1000)})

        kept, in_flight = _interrupt_plan(turn, "%s/%d/%d" % (pid, si, ti))
        slots = _tool_slots(t0, run_s, len(kept))
        add(t0 + timedelta(seconds=min(1.5, run_s * 0.1)), "response_item", {
            "type": "reasoning", "id": _uuid(sid, "reason", ti), "summary": [],
            "encrypted_content": _alnum(sid, "enc", ti, n=120),
            "internal_chat_message_metadata_passthrough": {"turn_id": turn_id}})

        for k, tool in enumerate(kept):
            call_ts, result_ts = slots[k]
            ptype, name, body, output = _codex_call(tool, cwd, rng)
            call_id = "call_" + _alnum(sid, "call", ti, k, n=24)
            item = {"type": ptype, "status": "completed", "id": _uuid(sid, "item", ti, k), "call_id": call_id,
                    "name": name, "internal_chat_message_metadata_passthrough": meta(10 + k)}
            item["input" if ptype == "custom_tool_call" else "arguments"] = body
            add(call_ts, "response_item", item)
            if in_flight and k == len(kept) - 1:
                break
            usage = {"input_tokens": 24000 + k * 300, "cached_input_tokens": 14000, "cache_write_input_tokens": 0,
                     "output_tokens": 120 + rng.randint(0, 200), "reasoning_output_tokens": 0}
            usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
            add(result_ts, "response_item", {
                "type": ptype + "_output", "id": _uuid(sid, "out", ti, k), "call_id": call_id,
                "output": [{"type": "input_text", "text": output}],
                "internal_chat_message_metadata_passthrough": meta(11 + k)})
            add(result_ts, "token_usage_record", {
                "thread_id": sid, "turn_id": turn_id, "session_id": sid, "root_turn_id": turn_id,
                "response_id": "resp_" + _alnum(sid, "resp", ti, k, n=40), "usage": usage,
                "turn_token_usage": usage, "thread_token_usage": usage})
            add(result_ts, "event_msg", {
                "type": "token_count",
                "info": {"total_token_usage": usage, "last_token_usage": usage,
                         "last_usage_includes_reasoning": True, "model_context_window": 475000},
                "rate_limits": {"limit_id": "codex", "limit_name": None,
                                "primary": {"used_percent": 1.0, "window_minutes": 10080,
                                            "resets_at": epoch + 500000}, "secondary": None}})

        end = t0 + timedelta(seconds=run_s)
        duration_ms = int(run_s * 1000)
        reply = turn.get("reply") or ""
        if turn.get("interrupt"):
            if reply:
                said = max([t0 + timedelta(seconds=run_s * 0.6)] + [c + timedelta(milliseconds=1) for c, _ in slots])
                add(said, "response_item", {
                    "type": "message", "status": "completed", "id": _uuid(sid, "reply", ti), "role": "assistant",
                    "content": [{"type": "output_text", "text": reply, "annotations": [], "logprobs": []}],
                    "phase": "commentary", "internal_chat_message_metadata_passthrough": meta(80)})
            add(end, "event_msg", {"type": "turn_aborted", "root_turn_id": turn_id, "turn_id": turn_id,
                                   "reason": "interrupted", "started_at": epoch,
                                   "completed_at": int(end.timestamp()), "duration_ms": duration_ms})
            continue
        if reply:
            add(end, "response_item", {
                "type": "message", "status": "completed", "id": _uuid(sid, "reply", ti), "role": "assistant",
                "content": [{"type": "output_text", "text": reply, "annotations": [], "logprobs": []}],
                "phase": "final_answer", "internal_chat_message_metadata_passthrough": meta(90)},
                metadata={"history_sequence": 4 + ti * 20, "sampled_through_sequence": 3,
                          "client_authored": False})
        add(end, "event_msg", {"type": "task_complete", "root_turn_id": turn_id, "turn_id": turn_id,
                               "last_agent_message": reply, "started_at": epoch,
                               "completed_at": int(end.timestamp()), "duration_ms": duration_ms,
                               "time_to_first_token_ms": 900 + rng.randint(0, 2000)})
    return sid, started, _dump(rows)


# ---------------------------------------------------------------- git + driver

def _git_log(spec: dict) -> str:
    commits = []
    for si, session in enumerate(spec["sessions"]):
        zone = datetime.fromisoformat(session["start"]).tzinfo
        for ti, (turn, t0) in enumerate(zip(session["turns"], _turn_times(session))):
            commit = turn.get("commit")
            if not commit:
                continue
            when = t0 + timedelta(minutes=turn.get("run_min", 0))
            header = "%s\t%s\t%s\n\n" % (_digest(spec["id"], si, ti, commit["msg"]),
                                       when.astimezone(zone).isoformat(timespec="seconds"), commit["msg"])
            stats = "".join("%d\t%d\t%s\n" % (a, d, p) for p, a, d in commit.get("files", []))
            commits.append((when, header + stats))
    commits.sort(key=lambda c: c[0], reverse=True)
    return "".join(text for _, text in commits)


ALLOWED_TOOLS = {
    "claude": {"Read", "Grep", "Glob", "Edit", "Write", "MultiEdit", "Bash", "Agent", "WebSearch", "WebFetch"},
    "codex": {"exec_command", "apply_patch"},
}
ALLOWED_MODES = {
    "claude": {"plan", "auto", "default", "acceptEdits", "bypassPermissions"},
    "codex": {"plan", "default"},
}


def validate(spec: dict) -> None:
    """Raise ValueError naming the spec, session, turn and value for anything the builder does not know."""
    for si, session in enumerate(spec["sessions"]):
        agent = session.get("agent")
        if agent not in ALLOWED_TOOLS:
            raise ValueError("%s: session %d: unknown agent %r" % (spec["id"], si, agent))
        for ti, turn in enumerate(session["turns"]):
            where = "%s: session %d turn %d" % (spec["id"], si, ti)
            mode = turn.get("mode")
            if mode is not None and mode not in ALLOWED_MODES[agent]:
                raise ValueError("%s: unknown %s mode %r" % (where, agent, mode))
            for tool in turn.get("tools", []):
                if tool.get("name") not in ALLOWED_TOOLS[agent]:
                    raise ValueError("%s: unknown %s tool %r" % (where, agent, tool.get("name")))


def build(spec: dict, out_root: Path) -> List[Path]:
    validate(spec)
    out_root = Path(out_root)
    written: List[Path] = []

    def write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(path)

    for si, session in enumerate(spec["sessions"]):
        if not session.get("turns"):
            continue
        if session["agent"] == "codex":
            sid, started, text = _codex_session(spec, si, session)
            folder = out_root / "codex" / started.strftime("%Y/%m/%d")
            write(folder / ("rollout-%s-%s.jsonl" % (started.strftime("%Y-%m-%dT%H-%M-%S"), sid)), text)
        else:
            sid, text = _claude_session(spec, si, session)
            write(out_root / "claude" / _encode_cwd(spec["project"]["cwd"]) / (sid + ".jsonl"), text)

    log = _git_log(spec)
    if log:
        write(out_root / "git" / (spec["id"] + ".log"), log)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build persona transcript files from specs.")
    ap.add_argument("--out", default=str(HERE / "sessions"), help="output directory")
    ap.add_argument("ids", nargs="*", help="persona ids (default: every spec)")
    args = ap.parse_args(argv)

    specs: Dict[str, Path] = {p.stem: p for p in sorted((HERE / "specs").glob("*.json"))}
    wanted = args.ids or list(specs)
    missing = [i for i in wanted if i not in specs]
    if missing:
        print("no spec for: " + ", ".join(missing), file=sys.stderr)
        return 1
    for pid in wanted:
        spec = json.loads(specs[pid].read_text(encoding="utf-8"))
        paths = build(spec, Path(args.out))
        print("%s: %d files" % (pid, len(paths)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
