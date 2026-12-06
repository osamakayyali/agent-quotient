"""Parse Codex rollout files (sessions/YYYY/MM/DD/rollout-*.jsonl) into Sessions."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from aq.model import Event, Prompt, Session, ToolCall, tool_kind
from aq.redact import redact
from aq.rubric import is_judge_prompt

_POLICY_MODES = {
    "never": "bypass",
    "on-request": "default",
    "on-failure": "auto",
    "untrusted": "default",
}
_PASTED = re.compile(r"<pasted_content\b[^>]*>.*?</pasted_content\b[^>]*>", re.DOTALL)
_MENTION = re.compile(r'(?<!\S)@(?:"[^"]*"|\S+)')
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_EXIT = re.compile(r"(?:Process exited with code|Exit code:?)\s*(-?\d+)")
COMMAND_CAP = 300


def _ts(value) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return _EPOCH


def _text(payload: dict) -> str:
    parts = payload.get("content")
    if not isinstance(parts, list):
        return ""
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict))


def _patch_text(payload: dict) -> str:
    raw = payload.get("input")
    if raw is None:
        raw = payload.get("arguments", "")
        try:
            args = json.loads(raw)
        except (TypeError, ValueError):
            return raw if isinstance(raw, str) else ""
        if isinstance(args, dict):
            raw = args.get("input") or args.get("patch") or ""
    return raw if isinstance(raw, str) else ""


def _command(payload: dict) -> Optional[str]:
    """The shell command of a function call, as one string."""
    try:
        args = json.loads(payload.get("arguments") or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(args, dict):
        return None
    cmd = args.get("command", args.get("cmd"))
    if isinstance(cmd, list):
        parts = [str(c) for c in cmd]
        if len(parts) >= 3 and parts[1] in ("-lc", "-c"):
            parts = parts[2:]
        cmd = " ".join(parts)
    return redact(cmd)[:COMMAND_CAP] if isinstance(cmd, str) and cmd.strip() else None


def _exit_code(output) -> Optional[int]:
    """The exit code in a function call's output, when it says one. Newer rollouts store the
    output as a list of text parts rather than a string."""
    if isinstance(output, list):
        output = "\n".join(part.get("text", "") for part in output
                           if isinstance(part, dict) and isinstance(part.get("text"), str))
    if isinstance(output, str):
        try:
            data = json.loads(output)
        except ValueError:
            data = None
        if isinstance(data, dict):
            meta = data.get("metadata")
            if isinstance(meta, dict) and isinstance(meta.get("exit_code"), int):
                return meta["exit_code"]
            output = data.get("output") if isinstance(data.get("output"), str) else output
        found = _EXIT.search(output)
        return int(found.group(1)) if found else None
    return None


def _tool_call(session_id: str, ts: datetime, payload: dict) -> ToolCall:
    name = payload.get("name") or ""
    call = ToolCall(session_id=session_id, ts=ts, name=name, kind=tool_kind(name),
                    command=_command(payload) if tool_kind(name) == "shell" else None,
                    call_id=payload.get("call_id"))
    if name == "apply_patch":
        patch = _patch_text(payload)
        call.lines_written = sum(
            1 for ln in patch.splitlines() if ln.startswith("+") and not ln.startswith("+++")
        )
        found = _PATCH_FILE.search(patch)
        if found:
            call.path = found.group(1).strip()
    return call


def _parse_file(path: Path) -> Optional[Session]:
    session = Session(id=path.stem, agent="codex", cwd="")
    mode = "unknown"
    seen = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for number, raw in enumerate(fh, start=1):
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                continue
            seen = True
            kind, payload, ts = row.get("type"), row["payload"], _ts(row.get("timestamp"))
            if kind == "session_meta":
                session.id = payload.get("id") or session.id
                session.cwd = payload.get("cwd") or session.cwd
            elif kind == "turn_context":
                collab = payload.get("collaboration_mode") or {}
                if collab.get("mode") == "plan":
                    mode = "plan"
                else:
                    mode = _POLICY_MODES.get(payload.get("approval_policy"), "unknown")
                if payload.get("model"):
                    session.models[payload["model"]] += 1
                if payload.get("effort"):
                    session.efforts[payload["effort"]] += 1
            elif kind == "event_msg":
                if payload.get("type") == "turn_aborted":
                    session.interrupts += 1
                    session.events.append(Event(session.id, ts, "interrupt"))
            elif kind == "response_item":
                _response_item(session, payload, ts, mode, number)
    return session if seen else None


def _injected(text: str) -> bool:
    """Context Codex adds as a user message (environment, AGENTS.md), not something the person typed."""
    head = text.lstrip()
    return head.startswith("<") or head.startswith("# AGENTS.md instructions")


def _response_item(session: Session, payload: dict, ts: datetime, mode: str, number: int) -> None:
    ptype = payload.get("type")
    if ptype == "message":
        role, text = payload.get("role"), _text(payload)
        if role == "user" and text and not _injected(text):
            own = _MENTION.sub("", _PASTED.sub("", text)).strip()
            session.prompts.append(Prompt(
                uid=payload.get("id") or "%s:%d" % (session.id, number),
                session_id=session.id, ts=ts, text=text, own_text=own,
                mode=mode, pasted=bool(_PASTED.search(text)),
            ))
            session.events.append(Event(session.id, ts, "human"))
        elif role == "assistant" and text:
            session.replies.append((ts, text))
            session.events.append(Event(session.id, ts, "assistant"))
    elif ptype in ("function_call", "custom_tool_call"):
        session.tools.append(_tool_call(session.id, ts, payload))
        session.events.append(Event(session.id, ts, "tool"))
    elif ptype in ("function_call_output", "custom_tool_call_output"):
        code = _exit_code(payload.get("output"))
        call_id = payload.get("call_id")
        if code is not None and call_id:
            for call in reversed(session.tools):
                if call.call_id == call_id:
                    call.failed = code != 0
                    break


def parse_codex(root: Path, skipped: Optional[List[Path]] = None) -> List[Session]:
    """Read every rollout file under root/YYYY/MM/DD/, dropping sessions AQ's judge started.

    A file that cannot be read is skipped, and added to `skipped` when that list is given.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    sessions = []
    for path in sorted(root.glob("*/*/*/rollout-*.jsonl")):
        try:
            session = _parse_file(path)
        except OSError:
            if skipped is not None:
                skipped.append(path)
            continue
        if session is not None and not (session.prompts and is_judge_prompt(session.prompts[0].text)):
            sessions.append(session)
    return sessions
