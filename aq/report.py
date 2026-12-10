"""Write report.html, scores.json and share.svg from signals, episode scores and the profile.

scores.json and share.svg come from aq.public and carry numbers and fixed labels only.
Everything the person typed, and everything the judge wrote about it, stays in report.html,
where it is redacted again and HTML-escaped.
"""
import html
import json
import math
import re
import string
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from aq import benchmark as bench
from aq import levels
from aq.charts import level_var, ruler_svg, trend_svg
from aq.judge import AXES, PROMPT_QUOTE_CAP, QUOTE_CAP, TITLE_CAP, is_judged
from aq.model import TOOL_KINDS
from aq.outcomes import REWORK_TOUCHES
from aq.public import (AGENT_NAMES, AXIS_NAMES, NOTICE, REPO_URL, aggregate, archetype_label, badge_svg,
                       fmt_count, fmt_score, is_date, number, pairs, public_scores, share_post, share_svg)
from aq.redact import redact
from aq.rubric import COMPARABLE_VERSIONS, rubric_text
from aq.signals import STOP, SWEAR_RE, WEEKDAYS, caps_ratio

# aggregate is part of this module's interface (tests and other tools use it).
__all__ = ["aggregate", "render_report", "write_outputs"]

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "report.html"

TOOL_KIND_NAMES = {
    "shell": "Shell commands",
    "file_read": "Reading files",
    "file_edit": "Editing files",
    "browser": "Web browser",
    "subagent": "Sub-agents and other sessions",
    "web": "Web search",
    "desktop": "Desktop apps (computer use)",
    "connector": "Connectors (MCP)",
    "other": "Other tools",
}
MODE_NAMES = {"plan": "plan", "auto": "auto", "default": "default", "accept_edits": "accept-edits",
              "bypass": "bypass-permissions"}
NOT_JUDGED = ("No episodes have been judged yet. Run <code>python3 -m aq judge</code>, "
              "then <code>python3 -m aq report</code> again.")
MAX_PROJECTS = 8
SHORT_AXIS = {"shipping": "Shipping", "direction": "Direction", "craft": "Craft",
              "user_sense": "User sense", "foresight": "Foresight"}

_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
# Rubric sentences addressed to the judge rather than the reader.
_JUDGE_ONLY = re.compile(r"\b(person|episode|signals?|primary|secondary|Shape)\b")


# --- formatting --------------------------------------------------------------------------------


def _esc(text) -> str:
    """Tool-made text."""
    return html.escape(str(text))


def _said(text) -> str:
    """Text that came from the person's prompts or the judge: redacted again, then escaped."""
    return html.escape(redact(str(text)))


def _pct(x) -> str:
    return "%d%%" % round((number(x) or 0) * 100)


def _clip(text, n: int) -> str:
    """Cut at a word boundary within n characters and mark the cut."""
    text = " ".join(str(text).split())
    if len(text) <= n:
        return text
    cut = text[:n]
    if " " in cut:
        cut = cut[:cut.rfind(" ")]
    return cut.rstrip(" ,.;:-") + "…"


def _short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _plural(n, word: str, many: Optional[str] = None) -> str:
    return "%s %s" % (fmt_count(n), word if n == 1 else (many or word + "s"))


def _and(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def model_name(model: str) -> str:
    """claude-opus-5-5 -> Opus 5.5; other names stay as they are."""
    base = re.sub(r"\[.*\]$", "", model)
    if not base.startswith("claude-"):
        return model
    parts = base[len("claude-"):].split("-")
    version = [p for p in parts[1:] if p.isdigit() and len(p) < 4]
    return (parts[0].title() + " " + ".".join(version)).strip()


def _pairs_of(signals: dict, key: str) -> List[Tuple[str, float]]:
    return [(k, v) for k, v in pairs(signals.get(key), lambda v: isinstance(v, str))]


def archetype_blurb(name: str) -> str:
    """The first two reader-facing sentences of the archetype's description in rubric.md."""
    m = re.search(r"^#### " + re.escape(name) + r"\s*\n(.*?)(?=^#|\Z)", rubric_text(), re.M | re.S)
    if not m:
        return ""
    sentences = _SENTENCE_BREAK.split(" ".join(m.group(1).split()))
    return " ".join([t for t in sentences if not _JUDGE_ONLY.search(t)][:2])


# --- report sections ---------------------------------------------------------------------------


def _facts(signals: dict) -> str:
    calls = sum(v for _, v in _pairs_of(signals, "tool_kinds"))
    facts = [(signals.get("sessions"), "sessions"), (signals.get("prompts"), "prompts you wrote"),
             (signals.get("active_days"), "active days"), (calls, "tool calls by your agents")]
    return "".join('<div class="fact"><b>%s</b><span>%s</span></div>' % (fmt_count(n), _esc(label))
                   for n, label in facts)


def _episode_reason(scores: List[dict], axis: str, rank) -> Optional[Tuple[float, str]]:
    """The scorer's reason and score from the judged piece of work that ranks first (lowest
    rank(score)) on this axis; ties go to the one with more prompts."""
    best = None
    for s in (s for s in scores if is_judged(s)):
        reason = (s.get("reasons") or {}).get(axis) if isinstance(s.get("reasons"), dict) else None
        value = number(s["scores"].get(axis))
        if isinstance(reason, str) and reason.strip() and value is not None:
            key = (rank(value), -(s.get("prompt_count") or 0))
            if best is None or key < best[0]:
                best = (key, value, reason)
    return (best[1], best[2]) if best else None


def representative_reason(scores: List[dict], axis: str, mean: Optional[float]) -> Optional[str]:
    """The reason from the piece of work whose score on this axis is closest to the mean."""
    found = _episode_reason(scores, axis, lambda v: abs(v - mean)) if mean is not None else None
    return found[1] if found else None


def _delta(value: Optional[float]) -> str:
    if value is None or abs(value) < 0.05:
        return ""
    arrow, cls = ("▲", "up") if value > 0 else ("▼", "down")
    return '<span class="delta %s" title="Change since your last run">%s %+.1f</span>' % (cls, arrow, value)


def _level_chip(score) -> str:
    name = levels.level(score)
    if name is None:
        return '<span class="chip">Not scored</span>'
    return '<span class="chip" style="--c:%s">%s</span>' % (level_var(score), _esc(name))


def _axis_cards(scores: List[dict], agg: dict, others: Optional[dict], deltas: Dict[str, Optional[float]]) -> str:
    if not agg["judged"]:
        return '<p class="sub">%s</p>' % NOT_JUDGED
    out = []
    for n, axis in enumerate(AXES, start=1):
        mean = agg["axes"][axis]
        values = levels.episode_values(scores, axis)
        spread = levels.quartiles(values)
        pool = others["axes"].get(axis) if others else None
        pct = bench.percentile(pool, mean) if pool and mean is not None else None
        reason = representative_reason(scores, axis, mean)
        step = levels.next_step(axis, mean)
        caption = "Your average is %s (%s)." % (fmt_score(mean), levels.level(mean) or "not scored")
        if spread:
            caption += " Each dot is one piece of work we scored; the grey bar is your usual range, %s to %s." % (
                fmt_score(spread[0]), fmt_score(spread[1]))
        if pct is not None:
            caption += " The shaded curve is everyone else: you are ahead of %d%% of %s." % (
                pct, _plural(len(pool), "person", "people"))
        body = ['<header><h3>%s</h3><div class="axis-score">%s%s<b>%s</b><small>/10</small></div></header>'
                % (_esc(AXIS_NAMES[axis]), _delta(deltas.get(axis)), _level_chip(mean), fmt_score(mean)),
                '<p class="def">%s</p>' % _esc(levels.definition(axis)),
                '<figure class="fig">%s<figcaption><b>Fig. %d</b> %s</figcaption></figure>'
                % (ruler_svg(AXIS_NAMES[axis], mean, values, spread, pool, pct), n, _esc(caption))]
        cols = []
        if reason:
            cols.append('<div><p class="eyebrow">What the scorer saw</p><p>%s</p></div>' % _said(reason))
        if step:
            example = ('<p class="try"><span>Try writing it like this</span><code>%s</code></p>' % _esc(step["example"])
                       if step["example"] else "")
            cols.append('<div><p class="eyebrow">%s</p><p>%s</p>%s</div>' % (_esc(step["heading"]), _esc(step["text"]), example))
        body.append('<div class="axis-notes">%s</div>' % "".join(cols))
        out.append('<article class="panel axis" id="axis-%s">%s</article>' % (axis, "".join(body)))
    note = ("Averages are over %s, weighted by how many prompts each had. Scores are 1 to 10: %s."
            % (_plural(agg["judged"], "scored piece of work", "scored pieces of work"), levels.scale_text()))
    return "".join(out) + '<p class="note">%s</p>' % note


def _results(signals: dict, episodes: Dict[str, dict]) -> str:
    """Outcome tiles: what the agents' commands and the git log say actually happened."""
    def n(key):
        return number(signals.get("outcome_" + key))

    tests, checks = n("test_runs"), n("check_runs")
    if tests is None and checks is None:
        return ""
    ends = [(e.get("outcomes") or {}).get("ended_green") for e in episodes.values()]
    ends = [v for v in ends if isinstance(v, bool)]
    tiles = []
    runs = (tests or 0) + (checks or 0)
    fails = (n("test_failures") or 0) + (n("check_failures") or 0)
    tiles.append(("Tests and checks run", fmt_count(runs),
                  "%s failed along the way." % _plural(fails, "run") if runs else "None ran in this window."))
    if ends:
        green = sum(ends)
        tiles.append(("Work that ended passing", "%d of %d" % (green, len(ends)),
                      "Pieces of work whose last test and last check both passed."))
    verified = n("verified_share")
    if verified is not None:
        tiles.append(("Edits checked", _pct(verified),
                      "Of the turns that changed files, how often a test or check ran after the last edit."))
    tiles.append(("Shipped", fmt_count(n("ship_actions") or 0),
                  "Pushes, pull requests and deploys your agents ran."))
    tiles.append(("Thrown away", fmt_count(n("undo_actions") or 0),
                  "Reverts, hard resets and discarded changes."))
    rework = n("rework_share")
    if rework is not None:
        tiles.append(("Reworked", _pct(rework),
                      "Of all edits, the share that went to files changed %d or more times in one piece "
                      "of work." % REWORK_TOUCHES))
    cells = "".join('<div class="tile"><p class="eyebrow">%s</p><b>%s</b><p>%s</p></div>'
                    % (_esc(t), _esc(v), _esc(d)) for t, v, d in tiles)
    return ('<h4 class="minor">What actually happened</h4><section class="tiles">%s</section>'
            '<p class="note">Read from your agents\' commands and your git history, not from how you wrote. '
            'Commands are matched by pattern, so treat these as close estimates. The scorer sees them too, '
            'but only to check what your prompts show: a test your agent ran is not your credit, while moving '
            'on past a failure you could see counts against you.</p>' % cells)


def _compare(public: dict, others: Optional[dict]) -> str:
    if not others:
        return ""
    rows = []
    for axis in AXES:
        mean = public["axes"].get(axis)
        pool = others["axes"].get(axis) or []
        if mean is None or not pool:
            continue
        pct = bench.percentile(pool, mean)
        rows.append('<div class="cmp" data-tip="%s"><span>%s</span><span class="htrack"><span class="hfill" '
                    'style="width:%d%%"></span></span><b>ahead of %d%%</b></div>'
                    % (_esc("Among %s with a %s score" % (_plural(len(pool), "person", "people"), AXIS_NAMES[axis])),
                       _esc(AXIS_NAMES[axis]), pct, pct))
    arch = public.get("archetype")
    share = ""
    if arch in others["archetypes"] and others["n"]:
        share = ('<p class="sub">%d%% of people who published their AQ are %s.</p>'
                 % (round(100 * others["archetypes"][arch] / others["n"]), _esc(arch)))
    return ('<section class="panel"><p class="sub">Compared with %s who published their AQ on rubric %s.</p>%s%s</section>'
            % (_plural(others["n"], "person", "people"), _esc(public["rubric_version"]), "".join(rows), share))


def _fact(axis: str, sig: dict, scores: List[dict], strength: bool = False) -> Optional[str]:
    """The axis's hard number from the person's own data, as a phrase: its signal if there is one,
    else the middle half of its scores across the pieces of work. A zero never backs a strength."""
    key, phrase, kind = levels.WATCH[axis]
    value = number(sig.get(key)) if key else None
    if value is not None and not (strength and value == 0):
        return phrase.format(_pct(value) if kind == "share" else fmt_count(value))
    values = levels.episode_values(scores, axis)
    spread = levels.quartiles(values)
    if not spread or fmt_score(spread[0]) == fmt_score(spread[1]):
        return None  # a range of one value would only repeat the score
    return "most pieces of work scored %s to %s" % (fmt_score(spread[0]), fmt_score(spread[1]))


def _first_sentence(text: str, words: int) -> str:
    """The first sentence, cut to at most this many words: the first screen has a word budget."""
    sentence = levels.first_sentences(str(text), 1).split()
    return " ".join(sentence) if len(sentence) <= words else " ".join(sentence[:words]).rstrip(",;:") + "…"


def _goal(axis: str, mean: float) -> str:
    """A two-week goal from the score as shown: hold Exceptional; reach the next level when it is
    0.3 to 1 point away; otherwise half a point up, rounded to the half point."""
    top = levels.LEVEL_RANGES["Exceptional"][0]
    if mean >= top:
        return "keep %s at %s+" % (AXIS_NAMES[axis], levels.fmt_cut(top))
    gap = next(cut for cut, _ in levels.LEVELS if cut > mean) - mean
    target = mean + gap if 0.3 <= gap <= 1.0 else math.ceil((mean + 0.5) * 2) / 2
    return "aim for %s %s+ (now %s)" % (AXIS_NAMES[axis], levels.fmt_cut(target), fmt_score(mean))


def _score_row(axis: str, value: Optional[float], delta: Optional[float], lowest: bool) -> str:
    width = 0 if value is None else max(2, min(100, value * 10))
    level = levels.level(value) or "Not scored"
    return ('<li%s><span class="name">%s%s</span><span class="track"><span class="fill" style="width:%.0f%%">'
            '</span></span><b>%s</b><span class="meta">%s%s</span></li>'
            % (' class="weak"' if lowest else "", _esc(AXIS_NAMES[axis]),
               '<em class="tag"><span>Your </span>lowest</em>' if lowest else "", width, fmt_score(value), _esc(level),
               _delta(delta)))


def _focus(profile: dict, axes: Dict[str, Optional[float]]) -> dict:
    """What the first screen points at, decided once so the summary and "More things to try" agree:
    the strongest axis, the lowest ones, whether the scores are even, and the one step to try with
    the index of the growth edge it came from (None when it came from the rubric)."""
    scored = {a: axes[a] for a in AXES if axes.get(a) is not None}
    if not scored:
        return {"strong": None, "lows": [], "even": False, "step": None, "edge": None}
    top, bottom = max(scored.values()), min(scored.values())
    even = len(scored) > 1 and top - bottom < levels.EVEN_SPREAD
    strong = next(a for a in scored if top - scored[a] < levels.TIE)
    exceptional = bottom >= levels.LEVEL_RANGES["Exceptional"][0]
    lows = [] if even or exceptional or len(scored) < 2 else [a for a in scored if scored[a] - bottom < levels.TIE]
    edges = [(i, e) for i, e in enumerate(_items(profile, "growth_edge")) if e.get("axis") in scored]
    # The lowest axis the scorer had a suggestion for; with even scores, the scorer's first suggestion.
    pool = lows or ([e["axis"] for _, e in edges[:1]] if even else [])
    pool = pool or [next(a for a in scored if scored[a] - bottom < levels.TIE)]
    found = next(((i, e) for i, e in edges if e["axis"] in pool), None)
    if found is None:
        axis = pool[0]
        step = {"axis": axis, "text": levels.NEXT_STEP[axis][0], "example": levels.NEXT_STEP[axis][1]}
        return {"strong": strong, "lows": lows, "even": even, "step": step, "edge": None}
    i, edge = found
    example = levels.example_prompt(str(edge.get("advice", "")))
    if not example or len(example.split()) > 18:  # no short prompt from the scorer: the rubric's own
        example = levels.NEXT_STEP[edge["axis"]][1]
    title = " ".join(str(edge.get("title", "")).split())
    if not re.match(r"when\b", title, re.I):  # only a when-then line reaches the first screen
        title = levels.NEXT_STEP[edge["axis"]][0]
    step = {"axis": edge["axis"], "text": _clip(title, TITLE_CAP), "example": example}
    return {"strong": strong, "lows": lows, "even": even, "step": step, "edge": i}


def _headline(axes: Dict[str, Optional[float]], focus: dict) -> str:
    """The first screen in one line, from the scores: what is strong and what is next."""
    strong, step = focus["strong"], focus["step"]
    if strong is None:
        return "Your scores"
    nxt = step["axis"] if step else None
    if focus["even"]:
        names = {levels.level(v) for v in axes.values() if v is not None}
        level = names.pop() if len(names) == 1 else None
        head = ("Even scores, all %s." % level) if level in ("Strong", "Exceptional") else "Your scores are even."
        return head + (" %s is next." % AXIS_NAMES[nxt] if nxt else "")
    best = "is your strength" if axes[strong] >= levels.LEVEL_RANGES["Strong"][0] else "is your best so far"
    head = "%s %s." % (AXIS_NAMES[strong], best)
    return head + (" %s is next." % AXIS_NAMES[nxt] if nxt and nxt != strong else "")


def first_screen(public: dict, profile: dict) -> dict:
    """What the report's first screen says, for the terminal card too: the scores as shown (one decimal),
    the focus, the headline and the two-week goal."""
    shown = {a: None if v is None else round(v, 1) for a, v in public["axes"].items()}
    focus = _focus(profile if isinstance(profile, dict) else {}, shown)
    step = focus["step"]
    return {"axes": shown, "focus": focus, "headline": _headline(shown, focus),
            "goal": _goal(step["axis"], shown[step["axis"]]) if step else None}


def _summary(agg: dict, public: dict, scores: List[dict], deltas: Dict[str, Optional[float]], focus: dict) -> str:
    """The first screen: who you are as a builder, the numbers behind it, and one thing to try next."""
    if not agg["judged"]:
        return '<section class="summary panel"><p class="sub">%s</p></section>' % NOT_JUDGED
    axes, sig = agg["axes"], public["signals"]
    strong, lows, step = focus["strong"], focus["lows"], focus["step"]
    named = [a for a in (strong, step and step["axis"]) if a] if not focus["even"] else []
    days = public["days_seen"]
    arch = public["archetype"]
    out = ['<p class="eyebrow">Your AQ%s · %s%s</p>' % (
        ' · <a href="#habits">%s</a>' % _esc(arch) if arch else "",
        _plural(agg["judged"], "piece of work", "pieces of work"), ", %s" % _plural(days, "day") if days else "")]
    out.append("<h2>%s</h2>" % _esc(_headline(axes, focus)))
    evidence = []
    for axis in dict.fromkeys(named):
        fact = _fact(axis, sig, scores, strength=axis == strong)
        if fact:
            evidence.append("%s %s: %s." % (AXIS_NAMES[axis], fmt_score(axes[axis]), fact))
    if focus["even"]:
        evidence.append("Your scores sit within %s of each other." % fmt_score(levels.EVEN_SPREAD))
    if evidence:
        out.append('<p class="because"><span>In numbers</span> %s</p>' % _esc(" ".join(evidence)))
    cuts = ";".join("--cut%d:%s%%" % (i + 1, fmt_score(top * 10)) for i, (top, _) in enumerate(levels.LEVELS[:-1]))
    out.append('<ul class="scores" style="%s">%s</ul>' % (cuts, "".join(
        _score_row(a, axes[a], deltas.get(a), a in lows) for a in AXES)))
    out.append('<p class="scale">%s</p>'
               % _esc(levels.scale_short()))
    rows = []
    best = _episode_reason(scores, strong, lambda v: -v) if strong else None  # the best piece of work
    strength = levels.LEVEL_RANGES["Strong"][0]
    if best and best[0] >= strength:  # quote only work that itself scored Strong or better
        label = "Keep doing" if axes[strong] >= strength else "Your best so far"
        rows.append((label, '<p>%s</p>' % _said(_first_sentence(best[1], 18))))
    if step:
        box = ('<div class="copy"><code id="try">%s</code>'
               '<button class="button ghost" type="button" data-copy="try">Copy</button></div>'
               % _said(step["example"]) if step["example"] else "")
        rows.append(("Try next · " + AXIS_NAMES[step["axis"]], '<p>%s</p>%s' % (_said(step["text"]), box)))
        now = None if step["axis"] in named else _fact(step["axis"], sig, scores)  # else already shown above
        rows.append(("You will know", "<p>Run AQ in two weeks: %s%s.</p>"
                     % (_esc(_goal(step["axis"], axes[step["axis"]])), _esc("; today " + now) if now else "")))
    out.append('<dl class="next">%s</dl>' % "".join(
        '<div><dt>%s</dt><dd>%s</dd></div>' % (_esc(k), v) for k, v in rows))
    if levels.confidence(agg["judged"]) == "low":
        out.append('<p class="note">Few pieces of work so far: treat as rough. <a href="#method">Why</a></p>')
    return '<section class="summary panel" id="summary">%s</section>' % "".join(out)


def _more_ideas(profile: dict, judged: bool, used: Optional[int]) -> str:
    """The scorer's other suggestions: every growth edge except the one the first screen shows."""
    edges = [g for i, g in enumerate(_items(profile, "growth_edge")) if i != used]
    if not judged or not edges:
        return ""
    cells = []
    for g in edges:
        example = levels.example_prompt(str(g.get("advice", "")))
        cells.append('<article class="panel drill"><h3>%s</h3><p>%s</p>%s</article>'
                     % (_said(g.get("title", "")).rstrip("."), _said(g.get("advice", "")),
                        '<p class="try"><span>Try this</span><code>%s</code></p>' % _said(example) if example else ""))
    return '<h4 class="minor">More things to try</h4><section class="drills">%s</section>' % "".join(cells)


def _progress(history: List[dict], public: dict) -> str:
    if not history:
        return ""
    last = history[-1]
    since = last.get("label") or "your last run"
    rows = []
    for axis in AXES:
        points = [(h.get("label") or "run %d" % (i + 1), number((h.get("axes") or {}).get(axis)))
                  for i, h in enumerate(history)]
        now = public["axes"].get(axis)
        points = [(lbl, v) for lbl, v in points if v is not None]
        if now is not None:
            points.append(("now", now))
        delta = levels.deltas(public["axes"], last).get(axis)
        rows.append('<div class="prog"><span>%s</span>%s<b>%s</b>%s</div>'
                    % (_esc(AXIS_NAMES[axis]), trend_svg(points) if len(points) >= 2 else '<span></span>',
                       fmt_score(now), _delta(delta) or '<span class="delta">no change</span>'))
    return ('<section class="panel"><p class="sub">Change since %s, across %s.</p>%s</section>'
            % (_esc(since), _plural(len(history) + 1, "run"), "".join(rows)))


def _evidence(scores: List[dict], episodes: Dict[str, dict]) -> str:
    judged = [s for s in scores if is_judged(s)]
    if not judged:
        return '<p class="sub">%s</p>' % NOT_JUDGED

    def when(s):
        return (episodes.get(s.get("episode_id")) or {}).get("date") or ""

    head = "".join('<span title="%s">%s</span>' % (_esc(AXIS_NAMES[a]), _esc(SHORT_AXIS[a])) for a in AXES)
    rows = []
    for s in sorted(judged, key=when):
        meta = episodes.get(s.get("episode_id")) or {}
        cells = []
        for a in AXES:
            v = number(s["scores"].get(a))
            i = levels.level_index(v)
            cells.append('<span class="cell%s" data-tip="%s">%s</span>'
                         % (" l%d" % (i + 1) if i is not None else "",
                            _esc("%s: %s" % (AXIS_NAMES[a], fmt_score(v))), fmt_score(v)))
        reasons = s.get("reasons") if isinstance(s.get("reasons"), dict) else {}
        detail = "".join('<li><b>%s.</b> %s</li>' % (_esc(AXIS_NAMES[a]), _said(reasons[a]))
                         for a in AXES if isinstance(reasons.get(a), str))
        green = (meta.get("outcomes") or {}).get("ended_green")
        mark = {True: ('<span class="res ok" data-tip="Last test or check passed">✓</span>'),
                False: ('<span class="res bad" data-tip="Last test or check failed">✗</span>')}.get(
            green, '<span class="res" data-tip="No tests or checks ran">–</span>')
        rows.append('<details class="ep"><summary><span class="when">%s</span><span class="proj">%s</span>'
                    '<span class="n">%s</span>%s%s</summary><ul>%s</ul></details>'
                    % (_said(meta.get("date") or "–"), _said(meta.get("project") or "–"),
                       fmt_count(s.get("prompt_count") or 0), "".join(cells), mark, detail))
    return ('<section class="panel evidence"><div class="ephead"><span>Date</span><span>Project</span>'
            '<span>Prompts</span>%s<span title="Did the last test and the last check both pass?">Tests</span></div>%s<p class="note"><b>Fig. 6</b> Every piece of work that was scored, one row '
            'each, coloured by level. Open a row to read why it got those scores.</p></section>'
            % (head, "".join(rows)))


def _card(question: str, answer: str, detail: str, quote_answer: bool = False) -> str:
    cls = ' class="said"' if quote_answer else ""
    return '<article class="card"><p class="q">%s</p><h3%s>%s</h3><p>%s</p></article>' % (
        _esc(question), cls, answer, detail)


def _cards(signals: dict) -> str:
    """The question cards. Answers and details are already escaped HTML; a card is skipped when its
    signal is missing."""
    prompts = number(signals.get("prompts")) or 0
    cards = []

    models = _pairs_of(signals, "models")
    if models:
        total = sum(v for _, v in models) or 1
        name, n = models[0]
        detail = "%s of replies came from %s" % (_pct(n / total), _esc(model_name(name)))
        if len(models) > 1:
            detail += ", %s from %s" % (_pct(models[1][1] / total), _esc(model_name(models[1][0])))
        effort = _pairs_of(signals, "effort")
        detail += ". Mostly at %s effort." % _esc(effort[0][0]) if effort else "."
        cards.append(_card("Which model do you use most?", "Mostly " + _esc(model_name(name)), detail))

    hours = signals.get("hours")
    if prompts and isinstance(hours, list) and len(hours) == 24:
        peak = max(range(24), key=lambda h: number(hours[h]) or 0)
        label = ("Morning person" if 5 <= peak < 12 else "Day shift" if peak < 18 and peak >= 12
                 else "Evening builder" if 18 <= peak < 22 else "Night shift")
        cards.append(_card("When are you most productive?", label,
                           "Peak hour is %02d:00. %s of prompts land between 10 PM and 3 AM."
                           % (peak, _pct(signals.get("night_share_22_to_3")))))

    if prompts:
        plan = number(signals.get("plan_share")) or 0
        lead = ("You think before you build." if plan >= 0.2 else
                "You plan the big ones and go straight in on the rest." if plan > 0 else "You go straight in.")
        modes = [(m, v) for m, v in _pairs_of(signals, "permission_modes") if m in MODE_NAMES]
        if modes:
            lead += " Most prompts went out in %s mode." % _esc(MODE_NAMES[modes[0][0]])
        cards.append(_card("How often do you plan?", "%s in plan mode" % _pct(plan), lead))

    phrases = [(g, n) for g, n in _pairs_of(signals, "phrases")
               if n >= 2 and sum(w not in STOP for w in g.split()) >= 2]
    if phrases:
        g, n = phrases[0]
        cards.append(_card("What's your go-to prompt?", "“%s”" % _said(_short(g, 60)),
                           "Your most-used phrase, across %s." % _plural(n, "different session"), True))

    if prompts:
        peak = number(signals.get("peak_parallel_agents")) or 0
        subagents = dict(_pairs_of(signals, "tool_kinds")).get("subagent", 0)
        agents = [AGENT_NAMES[a] for a, _ in _pairs_of(signals, "agents") if a in AGENT_NAMES]
        detail = "You reached for sub-agents or other sessions %s." % _plural(subagents, "time")
        if len(agents) > 1:
            detail += " Split across %s." % _and(agents)
        elif agents:
            detail += " All in %s." % agents[0]
        answer = "%s in parallel" % _plural(peak, "agent") if peak >= 2 else "One at a time"
        cards.append(_card("How many agents do you run?", answer, detail))

        median = number(signals.get("prompt_words_median")) or 0
        detail = "%s are under 10 words." % _pct(signals.get("prompt_under_10_words_share"))
        dictated = number(signals.get("dictated_share"))
        if signals.get("typo_rate") is not None and dictated:
            detail += " About %s read like long dictated briefs." % _pct(dictated)
        cards.append(_card("How long are your prompts?", "Median %s" % _plural(median, "word"), detail))

    cryptic = [c for c in signals.get("cryptic") or [] if isinstance(c, str) and c.strip()]
    if signals.get("typo_rate") is not None and cryptic:
        cards.append(_card("Your most cryptic prompt?", "“%s”" % _said(_short(cryptic[0], 60)),
                           "%s of the words you type aren't in the dictionary. The agent figured it out anyway."
                           % _pct(signals["typo_rate"]), True))

    if prompts:
        thanks, please = number(signals.get("thanks")) or 0, number(signals.get("please")) or 0
        rate = (thanks + please) / prompts
        answer = "Very polite" if rate >= 0.2 else "Polite enough" if rate >= 0.05 else "Strictly business"
        cards.append(_card("How polite are you to your agents?", answer, "%s and %s in %s." % (
            _plural(thanks, "thank-you"), _plural(please, "please", "pleases"), _plural(prompts, "prompt"))))

        steer = number(signals.get("redirect_share")) or 0
        answer = ("You steer hard" if steer >= 0.15 else "You trim, you don't swerve" if steer >= 0.05
                  else "You let it run")
        cards.append(_card("How often do you change course?", answer,
                           "%s of prompts are an outright no, wait or stop, plus %s. Another %s are quick edits "
                           "like 'shorter' or 'remove…'." % (
                               _pct(steer), _plural(number(signals.get("interrupts")) or 0, "mid-task interrupt"),
                               _pct(signals.get("revision_share")))))

    runs = [r for r in signals.get("longest_runs") or [] if isinstance(r, dict) and number(r.get("minutes"))]
    if runs:
        run = runs[0]
        detail = "“%s”" % _said(_short(run.get("session") or "", 50)) if run.get("session") else "One run"
        if isinstance(run.get("started"), str):
            detail += " on %s" % _said(run["started"][:10])
        detail += ". Median turn: %s min." % fmt_count(signals.get("median_run_minutes"))
        cards.append(_card("What's your longest agent run?", "%s min" % fmt_count(round(run["minutes"])), detail))

    if prompts:
        crash = signals.get("crash_out")
        swears = number(signals.get("swear_prompts")) or 0
        if isinstance(crash, str) and (caps_ratio(crash) >= 0.5 or SWEAR_RE.search(crash)):
            detail = ("%s with swearing in total." % _plural(swears, "prompt") if swears
                      else "The caps lock came on at least once.")
            answer = "“%s”" % _said(_short(crash, 70))
            cards.append(_card("What's your biggest crash out?", answer, detail, True))
        else:
            cards.append(_card("What's your biggest crash out?", "No crash outs",
                               "No all-caps rants or swearing in %s. Remarkably calm."
                               % _plural(prompts, "prompt")))

        lines = number(signals.get("lines_written")) or 0
        if lines:
            cards.append(_card("How much did you ship?", "%s lines" % fmt_count(lines),
                               "Written by your agents across %s."
                               % _plural(signals.get("files_touched") or 0, "file")))
        else:
            cards.append(_card("How much did you ship?", "No file edits",
                               "Your agents read and ran things but wrote no files in this window."))

        questions = number(signals.get("question_share")) or 0
        explain = number(signals.get("explain_share")) or 0
        short = number(signals.get("prompt_under_10_words_share")) or 0
        answer = ("Like a teacher" if explain >= 0.1 else "Like a sounding board" if questions >= 0.3
                  else "Like a command line" if short >= 0.6 else "Like a colleague")
        asks = (" and %s ask for an explanation" % _pct(explain)) if round(explain * 100) else ""
        cards.append(_card("How do you talk to your agent?", answer,
                           "%s of prompts are questions%s. %s are under 10 words."
                           % (_pct(questions), asks, _pct(short))))

    weekdays = [(d, n) for d, n in _pairs_of(signals, "weekdays") if d in WEEKDAYS]
    if prompts and weekdays:
        day, n = max(weekdays, key=lambda kv: kv[1])
        detail = "%s of %s (%s)." % (fmt_count(n), _plural(prompts, "prompt"), _pct(n / prompts))
        busiest = pairs(signals.get("busiest_day"), is_date)
        if busiest:
            detail += " Biggest single day: %s, with %s." % (busiest[0][0], _plural(busiest[0][1], "prompt"))
        cards.append(_card("When do you ship most?", "%ss" % day, detail))

    if not cards:
        return '<p class="sub">No sessions in this window, so there is nothing to count yet.</p>'
    return '<section class="grid">%s</section>' % "".join(cards)


def bar_chart(cid: str, labels: List[str], values: List[float], title: str, unit: str,
              names: Optional[List[str]] = None) -> str:
    """A column chart with a tooltip per column and a table view. names are the long labels used
    in tooltips and the table; labels are the short axis ticks."""
    names = names or labels
    peak = max(values) if values and max(values) > 0 else 1
    bars = []
    for label, name, v in zip(labels, names, values):
        h = 0 if v == 0 else max(2, round(v / peak * 100))
        tip = "%s: %s %s" % (name, fmt_count(v), unit)
        bars.append('<div class="bar" tabindex="0" data-tip="%s" aria-label="%s">'
                    '<span class="fill" style="height:%d%%"></span><span class="tick">%s</span></div>'
                    % (_esc(tip), _esc(tip), h, _esc(label)))
    rows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (_esc(n), fmt_count(v)) for n, v in zip(names, values))
    return ('<figure class="chart" id="%s"><figcaption>%s</figcaption>'
            '<div class="bars" style="--n:%d">%s</div>'
            '<details><summary>Show as table</summary><table><tr><th></th><th>%s</th></tr>%s</table></details>'
            '</figure>' % (cid, _esc(title), len(values), "".join(bars), _esc(unit), rows))


def hbar_list(title: str, items: List[Tuple[str, float, str]], unit: str) -> str:
    """items are (label, value, tooltip label), with both labels already escaped."""
    head = '<p class="chart-title">%s</p>' % _esc(title)
    if not items:
        return head + '<p class="sub">Nothing recorded.</p>'
    peak = max(v for _, v, _ in items) or 1
    rows = []
    for label, v, tip in items:
        rows.append('<div class="hrow" tabindex="0" data-tip="%s: %s %s"><span class="hlabel">%s</span>'
                    '<span class="htrack"><span class="hfill" style="width:%d%%"></span></span>'
                    '<span class="hval">%s</span></div>'
                    % (tip, fmt_count(v), _esc(unit), label, max(1, round(v / peak * 100)), fmt_count(v)))
    return head + "".join(rows)


def _tools(signals: dict) -> str:
    names = [(_esc(TOOL_KIND_NAMES[k]), v) for k, v in _pairs_of(signals, "tool_kinds") if k in TOOL_KINDS]
    items = [(name, v, name) for name, v in names]
    return hbar_list("Tool calls by kind", sorted(items, key=lambda kv: kv[1], reverse=True), "calls")


def _short_path(path: str) -> str:
    parts = path.rstrip("/").split("/")
    return "…/" + "/".join(parts[-2:]) if len(parts) > 3 else path


def _projects(signals: dict) -> str:
    items = sorted(_pairs_of(signals, "projects"), key=lambda kv: kv[1], reverse=True)
    shown = [(_said(_short_path(path)), n, _said(path)) for path, n in items[:MAX_PROJECTS]]
    rest = sum(n for _, n in items[MAX_PROJECTS:])
    if rest:
        shown.append(("Other folders", rest, "Other folders"))
    return hbar_list("Prompts by folder", shown, "prompts")


def _hours(signals: dict) -> str:
    hours = signals.get("hours")
    values = [number(h) or 0 for h in hours] if isinstance(hours, list) and len(hours) == 24 else [0] * 24
    return bar_chart("hours", ["%02d" % h for h in range(24)], values, "Prompts by hour of day", "prompts",
                     ["%02d:00" % h for h in range(24)])


def _weekdays(signals: dict) -> str:
    counts = dict(_pairs_of(signals, "weekdays"))
    return bar_chart("week", [d[:3] for d in WEEKDAYS], [counts.get(d, 0) for d in WEEKDAYS],
                     "Prompts by day of week", "prompts", list(WEEKDAYS))


def _items(profile: dict, key: str) -> List[dict]:
    value = profile.get(key)
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _quotes(quotes) -> str:
    return "".join("<blockquote>%s</blockquote>" % _said(_clip(q, QUOTE_CAP)) for q in quotes or [] if isinstance(q, str))


def _patterns(profile: dict, judged: bool) -> str:
    patterns = _items(profile, "patterns")
    if not patterns:
        return '<p class="sub">%s</p>' % (NOT_JUDGED if not judged else "No repeated patterns stood out.")
    return '<section class="patterns">%s</section>' % "".join(
        '<article class="pattern"><h3>%s</h3><p>%s</p>%s</article>'
        % (_said(p.get("title", "")), _said(p.get("summary", "")), _quotes(p.get("quotes")))
        for p in patterns)


def _archetype(profile: dict) -> str:
    """The archetype in full, with the runner-up, at the top of the habits fold."""
    arch, second = archetype_label(profile.get("archetype")), archetype_label(profile.get("secondary"))
    if not arch:
        return '<p class="sub">No builder type yet: the scorer has not named one.</p>'
    out = '<section class="panel"><h3>%s</h3><p>%s</p>' % (_esc(arch), _esc(archetype_blurb(arch)))
    if second:
        out += '<p class="sub">Also a bit of %s: %s</p>' % (_esc(second), _esc(archetype_blurb(second)))
    return out + "</section>"


def _questionable(profile: dict, judged: bool) -> str:
    items = [q for q in _items(profile, "questionable_prompts") if isinstance(q.get("prompt"), str)]
    if not items:
        return '<p class="sub">%s</p>' % (NOT_JUDGED if not judged else "None stood out. Nice.")
    return "".join('<div class="qp"><blockquote>%s</blockquote><p>%s</p></div>'
                   % (_said(_clip(q["prompt"], PROMPT_QUOTE_CAP)), _said(q.get("reason", ""))) for q in items)


def _specimen(signals: dict, public: dict) -> str:
    eps = public["episodes"]
    conf = levels.confidence(eps["judged"])
    rng = public["signals"]["range"]
    period = "%s to %s" % (rng[0], rng[1]) if rng and all(rng) else "no sessions found"
    rows = [("Period", period), ("Agents", _title_agents(signals)),
            ("Work scored", "%s from %s" % (_plural(eps["judged"], "piece"), _plural(signals.get("sessions") or 0, "session")))]
    cells = "".join('<div><dt>%s</dt><dd>%s</dd></div>' % (_esc(k), _esc(v)) for k, v in rows)
    return ('<dl class="specimen">%s<div><dt>Confidence</dt><dd><span class="badge %s">%s</span></dd></div></dl>'
            '<p class="conf-note">%s</p>' % (cells, conf, conf, _esc(levels.CONFIDENCE_NOTE[conf])))


def _method(signals: dict, public: dict) -> str:
    eps = public["episodes"]
    judge_model = public["judge_model"] or "an unrecorded model"
    days = public["days_seen"]
    lines = [
        "Rubric version %s, scored by %s. AQ %s."
        % (_esc(public["rubric_version"] or "unknown"), _esc(judge_model),
           _esc(public["tool_version"] or "unknown")),
        "%s of history seen. Pieces of work: %s scored, %s could not be scored%s."
        % (_plural(days, "day") if days is not None else "An unknown number of days", fmt_count(eps["judged"]),
           fmt_count(eps["unjudged"]), ", sampled from a longer history" if eps["sampled"] else ""),
        "Counts come from local transcript files. Only the judging step reads your prompts, and it runs "
        "through your own agent.",
        "Prompts are the messages you typed or dictated. Pasted blocks, attachments and system notices "
        "are left out, and prompts copied into forked sessions count once.",
        "An agent run is timed from your prompt until the agent goes quiet for more than 10 minutes. "
        "Parallel agents means separate sessions working at the same moment.",
        "Test, check, ship and undo counts are matched from the shell commands your agents ran, and pass or "
        "fail from the exit code the transcript recorded. The scorer uses them only to check what your "
        "prompts show.",
        "Direction, questions and politeness are matched by keyword, so treat them as rough. The archetype, "
        "scores, patterns and growth edge come from the scorer reading episodes against the rubric.",
        "Claude Code deletes transcripts after 30 days by default, so older work may be missing.",
        "Progress over time appears from your second run. A comparison with others appears once at least "
        "%s people have published scores on this rubric." % bench.MIN_PEOPLE,
    ]
    if signals.get("typo_rate") is None:
        lines.append("No system dictionary was found, so typo and dictation counts are skipped.")
    return "<ul>%s</ul>" % "".join("<li>%s</li>" % line for line in lines)


def _data_href(svg: str) -> str:
    return "data:image/svg+xml;charset=utf-8," + quote(svg, safe="")


def _share(public: dict, svg: str) -> str:
    """Card, ready-made post and README badge. Everything here comes from scores.json."""
    badge = badge_svg(public)
    markdown = "[![My AQ](aq-badge.svg)](%s)" % REPO_URL
    return (
        '<section class="panel share">%s'
        '<div class="actions"><a class="button" download="aq-card.svg" href="%s">Download card (SVG)</a>'
        '<button class="button" type="button" data-png>Download card (PNG)</button>'
        '<span>Made only from scores.json: scores and labels, never your prompts.</span></div>'
        '<div class="kit"><div><p class="eyebrow">Post it</p><textarea readonly rows="5" id="post">%s</textarea>'
        '<button class="button ghost" type="button" data-copy="post">Copy post</button></div>'
        '<div><p class="eyebrow">Put it on your GitHub profile</p><p class="badge-slot"><img alt="AQ badge" src="%s"></p>'
        '<textarea readonly rows="2" id="badge-md">%s</textarea>'
        '<p class="sub">Save the badge next to your README, then paste the line above.</p>'
        '<a class="button ghost" download="aq-badge.svg" href="%s">Download badge</a> '
        '<button class="button ghost" type="button" data-copy="badge-md">Copy line</button></div></div></section>'
        % (svg, _data_href(svg), _esc(share_post(public)), _data_href(badge), _esc(markdown), _data_href(badge)))


def _title_agents(signals: dict) -> str:
    agents = [AGENT_NAMES[a] for a, _ in _pairs_of(signals, "agents") if a in AGENT_NAMES]
    return _and(agents) if agents else "AI coding agents"


def render_report(signals: dict, scores: List[dict], profile: dict, public: dict, svg: str,
                  episodes: Optional[Dict[str, dict]] = None, history: Optional[List[dict]] = None,
                  benchmark: Optional[dict] = None) -> str:
    signals = signals if isinstance(signals, dict) else {}
    profile = profile if isinstance(profile, dict) else {}
    history = [h for h in history or [] if isinstance(h, dict)]
    # Every judgement on the page (levels, ties, headline, goal) reads the score as shown, to one decimal.
    screen = first_screen(public, profile)
    shown, focus = screen["axes"], screen["focus"]
    agg = {**public["episodes"], "axes": shown}
    judged = bool(agg["judged"])
    others = bench.for_version(bench.load() if benchmark is None else benchmark, public["rubric_version"])
    deltas = levels.deltas(public["axes"], history[-1]) if history else {}
    template = string.Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    folds = [
        ("why", "Why each score", "What the scorer saw on each axis, and what the next level looks like.",
         _axis_cards(scores, agg, others, deltas)),
        ("happened", "What actually happened", "Tests, pushes and rework, and every piece of work that was scored.",
         _results(signals, episodes or {}) + _evidence(scores, episodes or {})),
        ("habits", "Your habits", "Your builder type in full, patterns in how you work, prompts worth rethinking "
         "and more things to try.",
         _archetype(profile) + '<h4 class="minor">Patterns</h4>' + _patterns(profile, judged)
         + '<h4 class="minor">Prompts worth rethinking</h4><section class="panel">%s</section>'
         % _questionable(profile, judged) + _more_ideas(profile, judged, focus["edge"])),
        ("progress", "What changed since last time", "Your scores across runs.", _progress(history, public)),
        ("compare", "Compared with others", "Where you sit among people who published their AQ.",
         _compare(public, others)),
        ("fun", "Fun stats", "Peak hours, tools, projects and quirks. Not part of the scores.",
         '<div class="facts">%s</div>%s<section class="two"><div class="panel">%s</div><div class="panel">%s</div>'
         '</section><section class="two"><div class="panel">%s</div><div class="panel">%s</div></section>'
         % (_facts(signals), _cards(signals), _hours(signals), _weekdays(signals), _tools(signals),
            _projects(signals))),
        ("share", "Share your AQ", "A card, a ready-made post and a README badge. Never your prompts.",
         _share(public, svg)),
        ("method", "How this was scored", "The period, how sure the scores are, and the limits.",
         _specimen(signals, public) + '<section class="method">%s</section>' % _method(signals, public)),
    ]
    return template.substitute(
        agents=_esc(_title_agents(signals)),
        summary=_summary(agg, public, scores, deltas, focus),
        folds="".join('<details class="fold" id="%s"><summary><b>%s</b><span>%s</span></summary>'
                      '<div class="fold-body">%s</div></details>' % (key, _esc(title), _esc(hint), body)
                      for key, title, hint, body in folds if body),
        notice=html.escape(NOTICE, quote=False),
    )

# --- entry point -------------------------------------------------------------------------------

HISTORY_DIR = "history"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _history_entry(data) -> Optional[dict]:
    if not isinstance(data, dict) or data.get("tool") != "aq" or not isinstance(data.get("axes"), dict):
        return None
    rng = (data.get("signals") or {}).get("range") if isinstance(data.get("signals"), dict) else None
    end = rng[1] if isinstance(rng, list) and len(rng) == 2 and is_date(rng[1]) else None
    return {"axes": {a: number(data["axes"].get(a)) for a in AXES}, "label": end,
            "rubric_version": data.get("rubric_version")}


def keep_history(out_dir: Path, new_axes: Dict[str, Optional[float]]) -> List[dict]:
    """Save the previous scores.json into history/ when its scores differ from the new ones, and
    return every saved run, oldest first. A re-run with the same scores saves nothing."""
    folder = out_dir / HISTORY_DIR
    previous = _read_json(out_dir / "scores.json")
    entry = _history_entry(previous)
    if entry and entry["axes"] != {a: number(new_axes.get(a)) for a in AXES}:
        folder.mkdir(parents=True, exist_ok=True)
        saved = sorted(folder.glob("*.json"))
        last = _history_entry(_read_json(saved[-1])) if saved else None
        if not last or (last["axes"], last["rubric_version"]) != (entry["axes"], entry["rubric_version"]):
            name = "%s-%03d.json" % (entry["label"] or "0000-00-00", len(saved) + 1)
            (folder / name).write_text(json.dumps(previous, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    runs = [_history_entry(_read_json(p)) for p in sorted(folder.glob("*.json"))] if folder.is_dir() else []
    return [r for r in runs if r]


def write_outputs(out_dir: Path, signals: dict, scores: List[dict], profile: dict, meta: dict,
                  episodes: Optional[Dict[str, dict]] = None) -> Dict[str, Path]:
    """Write report.html, scores.json, share.svg and aq-badge.svg into out_dir, keeping the previous
    scores.json in out_dir/history. Returns the paths by kind: "report", "scores", "share", "badge"."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    scores = [s for s in scores or [] if isinstance(s, dict)]
    public = public_scores(signals, scores, profile, meta)
    history = [h for h in keep_history(out_dir, public["axes"])
               if h.get("rubric_version") in COMPARABLE_VERSIONS | {public["rubric_version"]}]
    svg = share_svg(public)
    paths = {"report": out_dir / "report.html", "scores": out_dir / "scores.json", "share": out_dir / "share.svg",
             "badge": out_dir / "aq-badge.svg"}
    paths["scores"].write_text(json.dumps(public, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    paths["share"].write_text(svg, encoding="utf-8")
    paths["badge"].write_text(badge_svg(public), encoding="utf-8")
    paths["report"].write_text(render_report(signals, scores, profile, public, svg, episodes, history),
                               encoding="utf-8")
    return paths
