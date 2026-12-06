"""Counted numbers from parsed sessions: the inputs to the report cards and the AI judge."""
import os
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Dict, List, Optional, Set

from .model import Session
from .outcomes import outcomes
from .redact import redact

WORD_RE = re.compile(r"[A-Za-z']+")
STEER_RE = re.compile(
    r"^(no\b|nah\b|nope\b|wait\b|stop\b|don'?t\b|dont\b|actually\b|instead\b|not that\b|wrong\b|undo\b|revert\b)"
    r"|\bi (literally )?said\b|\bthat'?s not\b|\bnot what i\b",
    re.I,
)
THANKS_RE = re.compile(r"\b(thanks?|thank you|thx|ty|cheers|appreciate)\b", re.I)
PLEASE_RE = re.compile(r"\b(please|pls|plz)\b", re.I)
QUESTION_RE = re.compile(
    r"\?\s*$|^(what|whats|what's|how|why|where|when|who|which|is|are|can|could|do|does|did|would|should|will)\b", re.I
)
EXPLAIN_RE = re.compile(
    r"\b(explain|simply|simple terms|beginner|understand|undersand|i don'?t get|clueless|what is)\b", re.I
)
REVISE_RE = re.compile(
    r"^(shorter|longer|remove|add|make|change|say|dont|don't|no\b|keep|put|go back|redraft|rewrite)", re.I
)
SWEAR_RE = re.compile(r"\b(fuck\w*|shit\w*|wtf|damn|bloody|crap)\b", re.I)
STOP = set(
    "i you the a an to and of in on it is my me this that for with be do can what so just "
    "are was have it's its at from or as if but not your we they he she them all any".split()
)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
IDLE = timedelta(minutes=10)
DICT_PATH = "/usr/share/dict/words"


def _load_dictionary() -> Set[str]:
    try:
        with open(DICT_PATH, encoding="utf-8", errors="ignore") as fh:
            return {w.strip().lower() for w in fh}
    except OSError:
        return set()


def _local(ts: datetime, tz: Optional[tzinfo]) -> datetime:
    """ts in tz; with tz None, in the machine's own zone with that date's daylight-saving rules."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(tz)


def _share(n: int, total: int) -> float:
    return round(n / total, 3) if total else 0


def _pairs(counter: Counter) -> list:
    return [[k, v] for k, v in counter.most_common()]


def caps_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return sum(c.isupper() for c in letters) / len(letters) if len(letters) >= 12 else 0


def compute_signals(sessions: List[Session], tz: Optional[tzinfo]) -> Dict:
    words = _load_dictionary()

    def known(w: str) -> bool:
        return w in words or w.rstrip("s") in words

    def misspelled(s: str):
        ws = [w.lower().strip("'") for w in WORD_RE.findall(s) if len(w) > 2]
        return sum(1 for w in ws if not known(w)), len(ws)

    def typo_ratio(s: str) -> float:
        ws = [w.lower().strip("'") for w in WORD_RE.findall(s)]
        ws = [w for w in ws if len(w) > 2]
        if not 4 <= len(ws) <= 16 or not words:
            return 0
        return sum(1 for w in ws if not known(w)) / len(ws)

    seen = set()
    plist = []
    for s in sessions:
        for p in s.prompts:
            if p.uid in seen:
                continue
            seen.add(p.uid)
            plist.append((_local(p.ts, tz), p))
    plist.sort(key=lambda x: x[0])
    n = len(plist)
    own = [p.own_text for _, p in plist]

    hours = Counter(t.hour for t, _ in plist)
    weekdays = Counter(WEEKDAYS[t.weekday()] for t, _ in plist)
    days = Counter(t.date().isoformat() for t, _ in plist)
    night = sum(v for h, v in hours.items() if h >= 22 or h < 3)
    lengths = [len(WORD_RE.findall(o)) for o in own]
    modes = Counter(p.mode or "unknown" for _, p in plist)

    def count(rx):
        return sum(1 for o in own if rx.search(o))

    steer = count(STEER_RE)
    questions = sum(1 for o in own if QUESTION_RE.search(o.strip()))
    revisions = sum(1 for o in own if REVISE_RE.search(o.strip()))

    crash = max(own, key=lambda o: (caps_ratio(o), len(SWEAR_RE.findall(o))), default=None)
    cryptic = sorted((o for o in own if typo_ratio(o) > 0), key=typo_ratio, reverse=True)[:5]
    typo_rate = None
    dictated = 0
    if words:
        spell = [misspelled(o) for o in own]
        typo_rate = round(sum(b for b, _ in spell) / max(1, sum(c for _, c in spell)), 3)
        dictated = sum(
            1 for o, (b, c), w in zip(own, spell, lengths) if w >= 15 and o[:1].isupper() and c and b / c < 0.15
        )

    by_session = defaultdict(list)
    for t, p in plist:
        by_session[p.session_id].append((t, p))
    repeats = sum(
        1
        for ps in by_session.values()
        for (ta, a), (tb, b) in zip(ps, ps[1:])
        if a.own_text and a.own_text[:120] == b.own_text[:120] and (tb - ta) < timedelta(minutes=15)
    )

    gram_sessions = defaultdict(set)
    for _, p in plist:
        ws = [w.lower() for w in WORD_RE.findall(p.own_text)]
        for size in (2, 3, 4):
            for i in range(len(ws) - size + 1):
                g = ws[i : i + size]
                if not all(w in STOP for w in g):
                    gram_sessions[" ".join(g)].add(p.session_id)
    phrases = sorted(gram_sessions.items(), key=lambda kv: (len(kv[1]), len(kv[0].split()), kv[0]), reverse=True)[:15]

    runs = []
    turns = []

    def close(sid, start, last):
        if start and last and last > start:
            runs.append(((last - start).total_seconds(), sid, start))
            turns.append((start, last))

    by_id = {s.id: s for s in sessions}
    for s in sessions:
        evs = sorted({(_local(e.ts, tz), e.kind) for e in s.events})
        start = last = None
        for t, kind in evs:
            if kind == "human":
                close(s.id, start, last)
                start, last = t, None
            elif start:
                if t - (last or start) > IDLE:
                    close(s.id, start, last)
                    start = last = None
                else:
                    last = t
        close(s.id, start, last)
    runs.sort(key=lambda r: (r[0], r[1]), reverse=True)

    marks = sorted([(a, 1) for a, _ in turns] + [(b, -1) for _, b in turns])
    cur = peak = 0
    peak_at = None
    for t, d in marks:
        cur += d
        if cur > peak:
            peak, peak_at = cur, t

    models = Counter()
    efforts = Counter()
    kinds = Counter()
    files = set()
    lines = 0
    for s in sessions:
        models.update(s.models)
        efforts.update(s.efforts)
        for tc in s.tools:
            kinds[tc.kind] += 1
            lines += tc.lines_written
            if tc.kind == "file_edit" and tc.path:
                files.add(tc.path)
    home = os.path.expanduser("~").rstrip("/\\")

    def cwd_of(sid):
        if sid not in by_id:
            return "?"
        cwd = by_id[sid].cwd or "?"
        if cwd == home or cwd.startswith((home + "/", home + "\\")):
            return "~" + cwd[len(home):]
        return cwd

    projects = Counter(cwd_of(p.session_id) for _, p in plist)
    agents = Counter(by_id[p.session_id].agent for _, p in plist if p.session_id in by_id)

    return {
        "range": [plist[0][0].date().isoformat(), plist[-1][0].date().isoformat()] if plist else None,
        "sessions": len({p.session_id for _, p in plist}),
        "prompts": n,
        "agents": _pairs(agents),
        "active_days": len(days),
        "busiest_day": _pairs(days)[:1],
        "models": _pairs(models),
        "effort": _pairs(efforts),
        "hours": [hours.get(h, 0) for h in range(24)],
        "night_share_22_to_3": _share(night, n),
        "weekdays": _pairs(weekdays),
        "prompt_words_median": statistics.median(lengths) if lengths else 0,
        "prompt_under_10_words_share": _share(sum(1 for w in lengths if w < 10), n),
        "prompts_with_paste_share": _share(sum(1 for _, p in plist if p.pasted), n),
        "permission_modes": _pairs(modes),
        "plan_share": _share(modes.get("plan", 0), n),
        "thanks": count(THANKS_RE),
        "please": count(PLEASE_RE),
        "redirect_prompts": steer,
        "redirect_share": _share(steer, n),
        "revision_share": _share(revisions, n),
        "interrupts": sum(s.interrupts for s in sessions),
        "swear_prompts": count(SWEAR_RE),
        "typo_rate": typo_rate,
        "dictated_share": _share(dictated, n),
        "question_share": _share(questions, n),
        "explain_share": _share(count(EXPLAIN_RE), n),
        "repeated_prompts": repeats,
        "crash_out": redact(crash)[:300] if crash else None,
        "cryptic": [redact(o)[:200] for o in cryptic],
        "phrases": [[redact(g), len(s)] for g, s in phrases],
        "longest_runs": [
            {
                "minutes": round(sec / 60, 1),
                "session": (redact(by_id[sid].title) if sid in by_id and by_id[sid].title else sid[:8]),
                "started": st.isoformat(timespec="minutes"),
            }
            for sec, sid, st in runs[:5]
        ],
        "median_run_minutes": round(statistics.median([r[0] for r in runs]) / 60, 1) if runs else 0,
        "peak_parallel_agents": peak,
        "peak_parallel_at": peak_at.isoformat(timespec="minutes") if peak_at else None,
        "tool_kinds": _pairs(kinds),
        "lines_written": lines,
        "files_touched": len(files),
        **{"outcome_" + k: v for k, v in outcomes(sessions).items() if k not in ("commits", "ended_green")},
        "projects": _pairs(projects),
    }
