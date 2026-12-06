"""Group sessions into episodes (the unit the judge scores) and build redacted excerpts."""
import hashlib
import json
import os
import random
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from aq.model import Session
from aq.outcomes import outcomes
from aq.redact import redact
from aq.rubric import RUBRIC_VERSION

BURST_GAP = timedelta(hours=2)
PROMPT_CAP = 1500
REPLY_CAP = 400
TOOL_DETAIL_CAP = 200
EXCERPT_CAP = 12000
GIT_TIMEOUT = 20

_HEADER = re.compile(r"^[0-9a-f]{7,64}$")


@dataclass
class Episode:
    id: str
    sessions: List[str]
    agent: str
    cwd: str
    start: datetime
    end: datetime
    commits: List[dict]
    prompt_count: int
    signals: dict
    excerpt: str
    content_hash: str


@dataclass
class _Group:
    cwd: str
    sessions: List[Session] = field(default_factory=list)
    commits: List[dict] = field(default_factory=list)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        return _aware(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except ValueError:
        return None


def parse_git_log(text: str) -> List[dict]:
    """Parse `git log --numstat --format=%H%x09%aI%x09%s` output, oldest first."""
    commits: List[dict] = []
    current: Optional[dict] = None
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        if len(parts) == 3 and _HEADER.match(parts[0]):
            ts = _parse_iso(parts[1])
            if ts is not None:
                current = {"hash": parts[0], "ts": ts, "subject": parts[2],
                           "added": 0, "deleted": 0, "files": 0, "binary": 0}
                commits.append(current)
                continue
        if current is None or len(parts) != 3:
            continue
        added, deleted, _path = parts
        current["files"] += 1
        if added == "-" or deleted == "-":
            current["binary"] += 1
        elif added.isdigit() and deleted.isdigit():
            current["added"] += int(added)
            current["deleted"] += int(deleted)
    commits.sort(key=lambda c: c["ts"])
    return commits


def _git_env() -> dict:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _run(cmd: List[str]) -> str:
    try:
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=GIT_TIMEOUT, env=_git_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _git_log(cwd: str, since: datetime) -> str:
    if not cwd or not os.path.isdir(cwd):
        return ""
    return _run(["git", "-C", cwd, "log", "--since=" + since.replace(microsecond=0).isoformat(), "--numstat",
                 "--format=%H%x09%aI%x09%s"])


def _gh_in(cwd: str) -> Dict[str, int]:
    if not cwd or not os.path.isdir(cwd):
        return {}
    cmd = ["gh", "pr", "list", "--state", "all", "--limit", "200", "--json", "number,commits"]
    try:
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                              timeout=GIT_TIMEOUT, cwd=cwd, stdin=subprocess.DEVNULL,
                              env=dict(_git_env(), GH_PROMPT_DISABLED="1"))
        prs = json.loads(done.stdout) if done.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    found: Dict[str, int] = {}
    for pr in prs:
        for commit in pr.get("commits", []):
            if commit.get("oid"):
                found[commit["oid"]] = pr["number"]
    return found


def _is_merge(commit: dict) -> bool:
    return commit["subject"].startswith("Merge ")


def _commit_groups(commits: List[dict], prs: Dict[str, int]) -> List[List[dict]]:
    """Commits in one PR go together; the rest split on merge commits and 2-hour gaps."""
    by_pr: Dict[int, List[dict]] = defaultdict(list)
    loose: List[dict] = []
    for c in commits:
        if c["hash"] in prs:
            by_pr[prs[c["hash"]]].append(c)
        else:
            loose.append(c)
    groups = [g for _, g in sorted(by_pr.items())]
    current: List[dict] = []
    for c in loose:
        if current and (c["ts"] - current[-1]["ts"] > BURST_GAP or _is_merge(current[-1])):
            groups.append(current)
            current = []
        current.append(c)
    if current:
        groups.append(current)
    return groups


def session_span(s: Session) -> Optional[Tuple[datetime, datetime]]:
    stamps = [p.ts for p in s.prompts] + [t.ts for t in s.tools] + [e.ts for e in s.events] \
        + [ts for ts, _ in s.replies]
    if not stamps:
        return None
    stamps = [_aware(t) for t in stamps]
    return min(stamps), max(stamps)


_span = session_span


def _overlap(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> float:
    return (min(a1, b1) - max(a0, b0)).total_seconds()


def _distance(s0, s1, g0, g1) -> timedelta:
    return max(timedelta(0), g0 - s1, s0 - g1)


def _attach(commit_groups, members):
    """Attach commit groups to sessions. Returns (groups with sessions, unclaimed count, claimed ids).

    Groups touched by the same session merge into one episode. Each merged group then joins the
    nearest session within BURST_GAP (ties: larger overlap, then session id).
    """
    parent = list(range(len(commit_groups)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    windows = [(g.commits[0]["ts"], g.commits[-1]["ts"]) for g in commit_groups]
    for _, (s0, s1) in members:
        touched = [i for i, (g0, g1) in enumerate(windows) if _distance(s0, s1, g0, g1) == timedelta(0)]
        for i in touched[1:]:
            parent[find(i)] = find(touched[0])

    merged: Dict[int, _Group] = {}
    count: Counter = Counter()
    for i, g in enumerate(commit_groups):
        root = find(i)
        count[root] += 1
        if root in merged:
            merged[root].commits.extend(g.commits)
        else:
            merged[root] = _Group(cwd=g.cwd, commits=list(g.commits))

    owner: Dict[str, _Group] = {}
    out: List[_Group] = []
    unclaimed = 0
    for root, g in merged.items():
        g0, g1 = g.commits[0]["ts"], g.commits[-1]["ts"]
        ranked = sorted(((_distance(s0, s1, g0, g1), -_overlap(s0, s1, g0, g1), s.id), s)
                        for s, (s0, s1) in members)
        ranked = [(k, s) for k, s in ranked if k[0] <= BURST_GAP]
        if not ranked:
            unclaimed += count[root]
            continue
        touching = [s for k, s in ranked if k[0] == timedelta(0)]
        joined = touching or [ranked[0][1]]
        target = next((owner[s.id] for s in joined if s.id in owner), None)
        if target is None:
            target = g
            out.append(g)
        else:
            target.commits.extend(g.commits)
        for s in joined:
            if s.id not in owner:
                target.sessions.append(s)
                owner[s.id] = target
    for g in out:
        g.commits.sort(key=lambda c: c["ts"])
    return out, unclaimed, set(owner)


def _short(text: str, cap: int) -> str:
    text = redact(text)
    return text if len(text) <= cap else text[:cap].rstrip() + "..."


def _tool_line(t) -> str:
    detail = t.path or (t.command if t.kind == "shell" else None) or t.name
    line = "[%s] %s" % (t.kind, _short(" ".join(detail.split()), TOOL_DETAIL_CAP))
    if t.kind == "shell" and t.failed is not None:
        line += " -> failed" if t.failed else " -> ok"
    return line


def _signals(sessions: List[Session], commits: Optional[List[dict]] = None) -> dict:
    tools: Counter = Counter()
    modes: Counter = Counter()
    prompts = 0
    for s in sessions:
        prompts += len(s.prompts)
        tools.update(t.kind for t in s.tools)
        modes.update(p.mode for p in s.prompts)
    return {"prompt_count": prompts, "tools": dict(tools), "modes": dict(modes),
            "interrupts": sum(s.interrupts for s in sessions), "outcomes": outcomes(sessions, commits)}


def _excerpt(group: _Group) -> str:
    items: List[Tuple[datetime, int, str]] = []
    for s in group.sessions:
        for p in s.prompts:
            items.append((_aware(p.ts), 0, "[prompt] " + _short(p.text, PROMPT_CAP)))
        for ts, text in s.replies:
            items.append((_aware(ts), 1, "[reply] " + _short(text, REPLY_CAP)))
        for t in s.tools:
            items.append((_aware(t.ts), 2, _tool_line(t)))
    for c in group.commits:
        line = "[commit] %s (+%d -%d, %d files)" % (_short(c["subject"], TOOL_DETAIL_CAP),
                                                    c["added"], c["deleted"], c["files"])
        items.append((c["ts"], 3, line))
    items.sort(key=lambda i: (i[0], i[1]))
    text = "\n".join(line for _, _, line in items)
    if len(text) > EXCERPT_CAP:
        marker = "\n...[truncated]...\n"
        tail = 3000
        head = text[:EXCERPT_CAP - tail - len(marker)]
        head = head[:head.rfind("\n")] if "\n" in head else head
        rest = text[-tail:]
        rest = rest[rest.find("\n") + 1:] if "\n" in rest else rest
        text = head + marker + rest
    return text


def _episode(group: _Group) -> Episode:
    spans = [_span(s) for s in group.sessions]
    spans = [sp for sp in spans if sp]
    agents = {s.agent for s in group.sessions}
    group.sessions.sort(key=lambda s: s.id)
    excerpt = _excerpt(group)
    ids = sorted(s.id for s in group.sessions)
    key = "|".join(ids + [c["hash"] for c in group.commits])
    return Episode(
        id="ep-" + hashlib.sha256(key.encode()).hexdigest()[:12],
        sessions=ids,
        agent=agents.pop() if len(agents) == 1 else "mixed",
        cwd=group.cwd,
        start=min(sp[0] for sp in spans),
        end=max(sp[1] for sp in spans),
        commits=[dict(c, ts=c["ts"].isoformat(), subject=redact(c["subject"])) for c in group.commits],
        prompt_count=sum(len(s.prompts) for s in group.sessions),
        signals=_signals(group.sessions, group.commits),
        excerpt=excerpt,
        content_hash=hashlib.sha256((excerpt + RUBRIC_VERSION).encode()).hexdigest(),
    )


def _sample(groups: List[_Group], limit: int, seed: int) -> List[_Group]:
    """Pick `limit` groups, proportional to prompts across (project, ISO week) buckets."""
    buckets: Dict[Tuple[str, str], List[_Group]] = defaultdict(list)
    for g in groups:
        first = min(sp[0] for sp in (_span(s) for s in g.sessions) if sp)
        year, week, _ = first.isocalendar()
        buckets[(g.cwd, "%d-W%02d" % (year, week))].append(g)
    keys = sorted(buckets)
    weight = {k: sum(max(1, sum(len(s.prompts) for s in g.sessions)) for g in buckets[k]) for k in keys}
    total = sum(weight.values())
    quota = {k: min(len(buckets[k]), int(limit * weight[k] / total)) for k in keys}
    by_fraction = sorted(keys, key=lambda k: (-(limit * weight[k] / total - int(limit * weight[k] / total)), k))
    while sum(quota.values()) < limit:
        room = [k for k in by_fraction if quota[k] < len(buckets[k])]
        if not room:
            break
        quota[room[0]] += 1
        by_fraction.remove(room[0])
        by_fraction.append(room[0])
    rng = random.Random(seed)
    picked: List[_Group] = []
    for k in keys:
        picked.extend(rng.sample(buckets[k], quota[k]))
    return picked


def build_episodes(sessions: List[Session], since: datetime, until: Optional[datetime] = None,
                   use_gh: bool = False, max_episodes: int = 60, seed: int = 0,
                   git_logs: Optional[dict] = None) -> Tuple[List[Episode], dict]:
    """Group sessions into episodes and build redacted excerpts.

    git_logs maps cwd to raw `git log --numstat --format=%H%x09%aI%x09%s` text; when given it is used
    instead of running git. Naive datetimes (since, until) are treated as UTC. A session is kept when
    its activity span reaches into [since, until]; one that straddles `since` is kept whole, but only
    commits inside the window count. The info dict reports total, kept, sampled and
    unclaimed_commit_groups (commit groups with no session within 2 hours).
    """
    since = _aware(since)
    until = _aware(until) if until else None

    live = []
    for s in sessions:
        span = _span(s)
        if span is None or span[1] < since or (until and span[0] > until):
            continue
        live.append((s, span))

    by_cwd: Dict[str, List[Tuple[Session, Tuple[datetime, datetime]]]] = defaultdict(list)
    for s, span in live:
        by_cwd[s.cwd or ""].append((s, span))

    groups: List[_Group] = []
    unclaimed = 0
    for cwd, members in by_cwd.items():
        raw = ""
        if cwd:
            raw = git_logs.get(cwd, "") if git_logs is not None else _git_log(cwd, since)
        commits = [c for c in parse_git_log(raw) if c["ts"] >= since and (not until or c["ts"] <= until)]
        prs = _gh_in(cwd) if use_gh and commits and git_logs is None else {}
        commit_groups = [_Group(cwd=cwd, commits=cg) for cg in _commit_groups(commits, prs)]

        claimed = _attach(commit_groups, members)
        groups.extend(claimed[0])
        unclaimed += claimed[1]
        groups.extend(_Group(cwd=cwd, sessions=[m[0]]) for m in members if m[0].id not in claimed[2])

    groups.sort(key=lambda g: (min(sp[0] for sp in (_span(s) for s in g.sessions) if sp), g.cwd,
                               sorted(s.id for s in g.sessions)))
    total = len(groups)
    sampled = total > max_episodes
    if sampled:
        groups = _sample(groups, max_episodes, seed)
        groups.sort(key=lambda g: (min(sp[0] for sp in (_span(s) for s in g.sessions) if sp), g.cwd,
                                   sorted(s.id for s in g.sessions)))
    episodes = [_episode(g) for g in groups]
    return episodes, {"total": total, "kept": len(episodes), "sampled": sampled,
                      "unclaimed_commit_groups": unclaimed}
