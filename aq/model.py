"""The shared session model both transcript parsers produce."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple

PROMPT_MODES = ("plan", "auto", "default", "accept_edits", "bypass", "unknown")
TOOL_KINDS = ("shell", "browser", "file_read", "file_edit", "subagent", "web", "desktop", "connector", "other")
EVENT_KINDS = ("human", "assistant", "tool", "interrupt")


@dataclass
class Prompt:
    uid: str
    session_id: str
    ts: datetime
    text: str
    own_text: str
    mode: str
    pasted: bool


@dataclass
class ToolCall:
    session_id: str
    ts: datetime
    name: str
    kind: str
    lines_written: int = 0
    path: Optional[str] = None
    command: Optional[str] = None
    failed: Optional[bool] = None
    call_id: Optional[str] = None


@dataclass
class Event:
    session_id: str
    ts: datetime
    kind: str


@dataclass
class Session:
    id: str
    agent: str
    cwd: str
    title: Optional[str] = None
    prompts: List[Prompt] = field(default_factory=list)
    tools: List[ToolCall] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)
    models: Counter = field(default_factory=Counter)
    efforts: Counter = field(default_factory=Counter)
    interrupts: int = 0
    replies: List[Tuple[datetime, str]] = field(default_factory=list)


_EXACT = {
    "Bash": "shell", "shell": "shell", "exec_command": "shell", "local_shell": "shell",
    "Read": "file_read", "Glob": "file_read", "Grep": "file_read", "read_file": "file_read",
    "Edit": "file_edit", "Write": "file_edit", "MultiEdit": "file_edit", "NotebookEdit": "file_edit",
    "apply_patch": "file_edit",
    "Agent": "subagent", "Task": "subagent", "SendMessage": "subagent", "spawn_agent": "subagent",
    "WebSearch": "web", "WebFetch": "web", "web_search": "web",
}


def tool_kind(name: str) -> str:
    """Map a tool name from either agent to one of TOOL_KINDS."""
    if name in _EXACT:
        return _EXACT[name]
    low = name.lower()
    if "claude-in-chrome" in low or "claude_browser" in low or "browser" in low:
        return "browser"
    if "computer-use" in low or "computer_use" in low:
        return "desktop"
    if "firecrawl" in low or "websearch" in low or "webfetch" in low:
        return "web"
    if "ccd_session" in low:
        return "subagent"
    if low.startswith("mcp__"):
        return "connector"
    return "other"
