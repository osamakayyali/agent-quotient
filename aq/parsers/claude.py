"""Parse Claude Code transcripts (~/.claude/projects/<cwd>/<session>.jsonl)."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from aq.model import Event, Prompt, Session, ToolCall, tool_kind
from aq.redact import redact
from aq.rubric import is_judge_prompt

PASTE_RE = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
TAG_RE = re.compile(r"<[^>]+>")
FILE_RE = re.compile(r'@"[^"]*"|@\S+')

_EPOCH = datetime.fromtimestamp(0, timezone.utc)
COMMAND_CAP = 300

MODES = {
    "plan": "plan",
    "auto": "auto",
    "default": "default",
    "acceptEdits": "accept_edits",
    "bypassPermissions": "bypass",
}


def _parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()


def _text_of(content) -> Optional[str]:
    """Text of a user message, or None when it is a tool result or unreadable."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
            return None
        return " ".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    return None


def _own_words(text: str) -> str:
    """The words the person typed, without pasted blocks, tags or @file mentions."""
    t = PASTE_RE.sub(" ", text)
    t = TAG_RE.sub(" ", t)
    t = FILE_RE.sub(" ", t)
    return t.strip()


def _is_human(entry: dict, text: str) -> bool:
    if entry.get("isMeta") or entry.get("isSidechain") or entry.get("isCompactSummary"):
        return False
    if entry.get("turnOrigin") in ("host_synthetic", "task_notification"):
        return False
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return False
    s = text.lstrip()
    if not s or s.startswith("<") or s.startswith("This session is being continued"):
        return False
    if s.startswith("Task (from the session that started this one)"):
        return False
    return True


def _lines_written(name: str, inp: dict) -> int:
    if name == "Edit":
        return len((inp.get("new_string") or "").splitlines())
    if name == "Write":
        return len((inp.get("content") or "").splitlines())
    if name == "MultiEdit":
        edits = inp.get("edits")
        if not isinstance(edits, list):
            return 0
        return sum(len((x.get("new_string") or "").splitlines()) for x in edits if isinstance(x, dict))
    return 0


REJECTED = ("doesn't want to proceed with this tool use", "tool use was rejected")


def _rejected(item: dict) -> bool:
    body = item.get("content")
    if isinstance(body, list):
        body = " ".join(str(part.get("text", "")) for part in body if isinstance(part, dict))
    return bool(item.get("is_error")) and any(text in str(body or "") for text in REJECTED)


def _mark_results(content, calls: Dict[str, ToolCall]) -> None:
    """Record whether each tool call in this result message failed."""
    if not isinstance(content, list):
        return
    for item in content:
        if isinstance(item, dict) and item.get("type") == "tool_result":
            call = calls.get(item.get("tool_use_id"))
            if call is not None:
                # A call the person turned down never ran, so it neither passed nor failed.
                call.failed = None if _rejected(item) else bool(item.get("is_error"))


def _entries(path: Path):
    """Yield JSON objects from a transcript, skipping unreadable or cut-off lines."""
    try:
        with open(str(path), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    yield entry
    except OSError:
        return


def parse_claude(root: Path) -> List[Session]:
    """Read every session under root/<project>/*.jsonl, sorted by first prompt time.

    Sessions that AQ's own judge started (first typed text is the judge marker) are dropped.
    """
    root = Path(root)
    sessions: Dict[str, Session] = {}
    first_seen: Dict[str, datetime] = {}
    first_text: Dict[str, str] = {}
    seen_uuids = set()
    seen_messages = set()
    seen_tools = set()
    calls: Dict[str, ToolCall] = {}

    if not root.is_dir():
        return []

    for path in sorted(root.glob("*/*.jsonl")):
        for e in _entries(path):
            sid = e.get("sessionId")
            if not sid:
                continue
            session = sessions.get(sid)
            if e.get("type") == "custom-title":
                if session is None:
                    session = sessions[sid] = Session(id=sid, agent="claude", cwd="")
                title = e.get("customTitle")
                if title:
                    session.title = title
                continue

            raw_ts = e.get("timestamp")
            if not raw_ts or e.get("isSidechain"):
                continue
            try:
                ts = _parse_ts(raw_ts)
            except ValueError:
                continue
            if session is None:
                session = sessions[sid] = Session(id=sid, agent="claude", cwd="")
            if not session.cwd and e.get("cwd"):
                session.cwd = e["cwd"]
            if sid not in first_seen or ts < first_seen[sid]:
                first_seen[sid] = ts

            kind = e.get("type")
            if kind not in ("user", "assistant"):
                continue
            uid = e.get("uuid")
            if uid:
                if uid in seen_uuids:
                    continue
                seen_uuids.add(uid)

            msg = e.get("message") or {}
            if kind == "user":
                text = _text_of(msg.get("content"))
                if text and sid not in first_text and not text.lstrip().startswith("<"):
                    first_text[sid] = text
                if text is None:
                    session.events.append(Event(sid, ts, "tool"))
                    _mark_results(msg.get("content"), calls)
                elif "[Request interrupted by user" in text:
                    session.interrupts += 1
                    session.events.append(Event(sid, ts, "interrupt"))
                elif _is_human(e, text):
                    session.prompts.append(Prompt(
                        uid=uid or "%s@%s" % (sid, raw_ts),
                        session_id=sid,
                        ts=ts,
                        text=text,
                        own_text=_own_words(text),
                        mode=MODES.get(e.get("permissionMode"), "unknown"),
                        pasted=bool(PASTE_RE.search(text)),
                    ))
                    session.events.append(Event(sid, ts, "human"))
                continue

            mid = msg.get("id") or uid
            model = msg.get("model")
            if model and model != "<synthetic>" and mid not in seen_messages:
                seen_messages.add(mid)
                session.models[model] += 1
            if e.get("effort"):
                session.efforts[e["effort"]] += 1
            session.events.append(Event(sid, ts, "assistant"))
            blocks = msg.get("content")
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    session.replies.append((ts, block["text"]))
                elif block.get("type") == "tool_use":
                    tid = block.get("id")
                    if tid:
                        if tid in seen_tools:
                            continue
                        seen_tools.add(tid)
                    name = block.get("name") or ""
                    inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                    command = inp.get("command")
                    call = ToolCall(
                        session_id=sid,
                        ts=ts,
                        name=name,
                        kind=tool_kind(name),
                        lines_written=_lines_written(name, inp),
                        path=inp.get("file_path"),
                        command=redact(command)[:COMMAND_CAP] if isinstance(command, str) else None,
                        call_id=tid,
                    )
                    session.tools.append(call)
                    if tid:
                        calls[tid] = call

    ordered = [s for s in sessions.values() if not is_judge_prompt(first_text.get(s.id, ""))]
    for s in ordered:
        s.prompts.sort(key=lambda p: p.ts)
    def sort_key(s: Session):
        if s.prompts:
            return (0, s.prompts[0].ts)
        return (1, first_seen.get(s.id, _EPOCH))

    ordered.sort(key=sort_key)
    return ordered
