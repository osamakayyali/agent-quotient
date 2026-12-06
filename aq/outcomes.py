"""What actually happened in a piece of work, read from the agent's commands and the git log:
were tests and checks run, did they pass at the end, did anything ship, was work thrown away.

These are results, not style, so they are much harder to game than prompt wording. Shell
commands are matched by pattern, so treat the counts as good estimates rather than exact.
"""
import re
from bisect import bisect_right
from collections import Counter
from typing import Iterable, List, Optional

from aq.model import Session, ToolCall

# The start of a command: line start or after ; & | (, then optional env, VAR=value (or one the
# redactor already replaced), wrappers such as sudo, time, timeout 60, nohup, xargs or
# docker compose run svc, then an optional runner such as npx, uv run --with x,
# python -m, bundle exec, pnpm vitest, pnpm --filter x exec or node_modules/.bin/.
_CMD = (r"(?:^\s*|[;&|(]\s*)(?:env\s+)?(?:(?:\w+=\S*|\[REDACTED:\w+\])\s+)*"
        r"(?:(?:sudo(?:\s+-\S+)*|time|nohup|timeout\s+(?:-\S+\s+)*\S+|xargs(?:\s+-\S+)*"
        r"|docker[\s-]compose\s+(?:run|exec)(?:\s+-\S+)*\s+\S+)\s+)*"
        r"(?:(?:npx|bunx|uvx|uv\s+run(?:\s+--?[\w-]+(?:(?:=|\s+)(?!-)\S+)?)*|poetry\s+run|pipenv\s+run"
        r"|python3?\s+-m|bundle\s+exec|pnpm|yarn|bun"
        r"|(?:npm|pnpm|yarn|bun)\b[^;&|\n]*?\b(?:exec|dlx))\s+|(?:\./)?node_modules/\.bin/)?")
_PKG = r"(?:npm|pnpm|yarn|bun)\b[^;&|\n]*?\b"
_REST = r"[^;&|\n]*?\s"  # later in the same command

TEST_RE = re.compile(_CMD + r"(?:pytest|py\.test|unittest|nose2|tox|jest|vitest|mocha|ava|rspec|phpunit|ctest"
                     r"|go\s+test|cargo\s+(?:test|nextest)|dotnet\s+test|swift\s+test|mix\s+test|deno\s+test"
                     r"|(?:nx|bazel)\s+test|turbo\s+(?:run\s+)?test|\./\S*tests?\.sh"
                     r"|make\s+(?:test|check)|python3?\s+manage\.py\s+test"
                     r"|(?:playwright|cypress)\s+(?:test|run)|" + _PKG + r"test"
                     r"|(?:mvn|gradle|\./gradlew)\b[^;&|\n]*?\btest)\b(?![-.\w])"
                     # Listing, version and help runs, and tox lint environments, are not test runs.
                     r"(?![^;&|\n]*?\s(?:--version|--help|-V|--collect-only|--co|--listTests"
                     r"|-e\s+(?:lint|type|typing|mypy|format|docs))(?![\w-]))")
CHECK_RE = re.compile(_CMD + r"(?:(?:tsc|mypy|pyright|eslint|flake8|pylint|black\s+--check|prettier\s+--check"
                      r"|cargo\s+(?:check|clippy|build)|go\s+(?:vet|build)|golangci-lint|make\s+lint"
                      r"|(?:next|vite)\s+build"
                      r"|" + _PKG + r"(?:lint|typecheck|type-check|build)(?![\w:-]))\b"
                      r"|ruff\s+(?:check\b|\.(?!\S)|format\b(?=" + _REST + r"--check\b)))"
                      r"(?!\s+(?:--version|-v|-V)\b)")
SHIP_RE = re.compile(_CMD + r"(?:git\s+(?:-C\s+\S+\s+)?push\b(?!" + _REST + r"(?:--dry-run|-n|--delete|-d|:\S))"
                     r"|gh\s+pr\s+(?:create|merge)|vercel\b[^;&|\n]*?(?:--prod|deploy)|vercel(?:\s+-\S+)*(?=\s*(?:$|[;&|)]))"
                     r"|fly\s+deploy|netlify\s+deploy|railway\s+up|(?:npm|pnpm|yarn)\s+publish|docker\s+push"
                     r"|wrangler\s+(?:deploy|publish)|firebase\s+deploy|eas\s+(?:submit|update))\b"
                     r"(?![^;&|\n]*?\s(?:--dry-run|--help|-h)(?![\w-]))")
# git restore --staged only unstages, so it counts only when it also touches the working tree.
UNDO_RE = re.compile(_CMD + r"(?:git\s+revert\b|git\s+reset\s+--hard\b|git\s+checkout\b" + _REST + r"--\s"
                     r"|git\s+checkout\s+\.(?!\S)|git\s+restore\b(?=" + _REST + r"(?:--worktree|-W)\b"
                     r"|(?!" + _REST + r"(?:--staged|-S)\b))(?=\s)"
                     r"|git\s+stash\s+drop\b|git\s+clean\s+-[a-z]*f)")

REWORK_TOUCHES = 4  # a file edited this often in one piece of work counts as reworked
MIN_EDITS = 5       # below this many edits there is too little to call anything rework


_WRAPPED = re.compile(r"""^\s*(?:ba|z)?sh\s+-l?c\s+(['"])(.*)\1\s*$""", re.S)
_QUOTED = re.compile(r""""(?:[^"\\\n]|\\.)*"|'[^'\n]*'""")


def _bare(command: str) -> str:
    """The command with quoted text blanked, so a commit message or echo string such as
    "wip; pytest passes" is not read as a command. A command wrapped in sh -c is unwrapped first."""
    wrapped = _WRAPPED.match(command)
    return _QUOTED.sub('""', wrapped.group(2) if wrapped else command)


def _is(t: ToolCall, rx) -> bool:
    return t.kind == "shell" and bool(t.command) and bool(rx.search(_bare(t.command)))


def _runs(tools: Iterable[ToolCall], rx) -> List[ToolCall]:
    return [t for t in tools if _is(t, rx)]


def _share(part: int, whole: int) -> Optional[float]:
    return round(part / whole, 3) if whole else None


def verified_turns(session: Session) -> Optional[float]:
    """Of the turns where files were edited, the share where a test or check ran after the last
    edit and before the person's next prompt."""
    starts = sorted(p.ts for p in session.prompts)
    if not starts:
        return None
    edited = verified = 0
    turn, last_edit, checked = -1, False, False
    for t in sorted((t for t in session.tools if t.ts >= starts[0]), key=lambda t: t.ts):
        index = bisect_right(starts, t.ts) - 1
        if index != turn:
            edited += last_edit
            verified += last_edit and checked
            turn, last_edit, checked = index, False, False
        if t.kind == "file_edit":
            last_edit, checked = True, False
        elif last_edit and (_is(t, TEST_RE) or _is(t, CHECK_RE)):
            checked = True
    edited += last_edit
    verified += last_edit and checked
    return _share(verified, edited)


def outcomes(sessions: List[Session], commits: Optional[List[dict]] = None) -> dict:
    """Result counts for one piece of work (or a whole history when commits is None)."""
    tools = sorted((t for s in sessions for t in s.tools), key=lambda t: t.ts)
    tests, checks = _runs(tools, TEST_RE), _runs(tools, CHECK_RE)
    # Green only if the last known test and the last known check both passed.
    last = [runs[-1] for runs in ([t for t in tests if t.failed is not None],
                                  [t for t in checks if t.failed is not None]) if runs]
    edits = [t for t in tools if t.kind == "file_edit" and t.path]
    touches = Counter(t.path for t in edits)
    reworked = sum(n for n in touches.values() if n >= REWORK_TOUCHES)
    commits = commits or []
    reverts = sum(1 for c in commits if str(c.get("subject", "")).startswith("Revert"))
    turns = [v for v in (verified_turns(s) for s in sessions) if v is not None]
    return {
        "test_runs": len(tests),
        "test_failures": sum(1 for t in tests if t.failed),
        "check_runs": len(checks),
        "check_failures": sum(1 for t in checks if t.failed),
        "ended_green": not any(t.failed for t in last) if last else None,
        "ship_actions": len(_runs(tools, SHIP_RE)),
        "undo_actions": len(_runs(tools, UNDO_RE)) + reverts,
        "commits": len(commits),
        "files_edited": len(touches),
        "rework_share": _share(reworked, len(edits)) if len(edits) >= MIN_EDITS else None,
        "verified_share": round(sum(turns) / len(turns), 3) if turns else None,
    }
