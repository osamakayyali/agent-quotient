"""Write report.html, scores.json and share.svg from signals, episode scores and the profile.

scores.json and share.svg come from aq.public and carry numbers and fixed labels only.
Everything the person typed, and everything the judge wrote about it, stays in report.html,
where it is redacted again and HTML-escaped.
"""
import html
import json
import re
import string
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from aq import benchmark as bench
from aq import levels
from aq.figure import anatomy_svg
from aq.charts import fingerprint_svg, level_var, ruler_svg, trend_svg
from aq.judge import AXES, PROMPT_QUOTE_CAP, QUOTE_CAP, is_judged
from aq.model import TOOL_KINDS
from aq.outcomes import REWORK_TOUCHES
from aq.public import (AGENT_NAMES, AXIS_NAMES, NOTICE, REPO_URL, aggregate, archetype_label, badge_svg,
                       fmt_count, fmt_score, is_date, number, pairs, public_scores, share_post, share_svg)
from aq.redact import redact
from aq.rubric import rubric_text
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
SHORT_AXIS = {"execution_leverage": "Leverage", "steering": "Steer", "engineering_quality": "Quality",
              "product_thinking": "Product", "planning": "Plan"}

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


def _archetype(profile: dict, axes: Dict[str, Optional[float]]) -> str:
    primary, second = archetype_label(profile.get("archetype")), archetype_label(profile.get("secondary"))
    if not primary:
        return ('<p class="sub">The archetype step has not run yet. Run '
                '<code>python3 -m aq report</code> again.</p>')
    out = ('<p class="eyebrow">Your archetype</p><h3>%s</h3><p>%s</p>'
           % (_esc(primary), _esc(archetype_blurb(primary))))
    if second:
        out += ('<div class="second"><p class="eyebrow">Your streak</p><h4>%s</h4><p class="sub">%s</p></div>'
                % (_esc(second), _esc(archetype_blurb(second))))
    scored = sorted((v, a) for a, v in axes.items() if v is not None)
    if len(scored) >= 2:
        out += ('<dl class="extremes"><div><dt>Strongest</dt><dd>%s <b>%s</b></dd></div>'
                '<div><dt>Room to grow</dt><dd>%s <b>%s</b></dd></div></dl>'
                % (_esc(AXIS_NAMES[scored[-1][1]]), fmt_score(scored[-1][0]),
                   _esc(AXIS_NAMES[scored[0][1]]), fmt_score(scored[0][0])))
    return out


def _hero(profile: dict, agg: dict) -> str:
    if not agg["judged"]:
        return '<section class="panel"><p class="sub">%s</p></section>' % NOT_JUDGED
    figure = anatomy_svg(agg["axes"], AXIS_NAMES)
    return ('<section class="hero"><figure class="fig">%s</figure>'
            '<div class="panel archetype">%s</div></section>' % (figure, _archetype(profile, agg["axes"])))


def representative_reason(scores: List[dict], axis: str, mean: Optional[float]) -> Optional[str]:
    """The reason from the judged episode whose score on this axis is closest to the mean;
    ties go to the episode with more prompts."""
    best = None
    for s in (s for s in scores if is_judged(s)):
        reason = (s.get("reasons") or {}).get(axis) if isinstance(s.get("reasons"), dict) else None
        value = number(s["scores"].get(axis))
        if not isinstance(reason, str) or not reason.strip() or value is None or mean is None:
            continue
        key = (abs(value - mean), -(s.get("prompt_count") or 0))
        if best is None or key < best[0]:
            best = (key, reason)
    return best[1] if best else None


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
    for n, axis in enumerate(AXES, start=2):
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
    note = ("Averages are over %s, weighted by how many prompts each had. Scores are 1 to 10: below 3.5 is "
            "Starting out, 3.5 to 6.4 Solid, 6.5 to 8.9 Strong and 9 or more Exceptional."
            % _plural(agg["judged"], "scored piece of work", "scored pieces of work"))
    return "".join(out) + '<p class="note">%s</p>' % note


def _glance(agg: dict) -> str:
    if not agg["judged"]:
        return ""
    pair = levels.strongest_weakest(agg["axes"])
    caption = ""
    if pair:
        caption = " Strongest: %s. Most room to grow: %s." % (AXIS_NAMES[pair[0]], AXIS_NAMES[pair[1]])
    return ('<figure class="panel fig">%s<figcaption><b>Fig. 7</b> All five axes on one scale.%s</figcaption></figure>'
            % (fingerprint_svg(agg["axes"], AXIS_NAMES, AXES), _esc(caption)))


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
        return ('<section class="panel"><p>Comparison with other people appears here once AQ ships results '
                'from at least %s on rubric %s, so it is never made up. Until then, the level bands above say '
                'what each score means.</p></section>'
                % (_plural(bench.MIN_PEOPLE, "person", "people"), _esc(public["rubric_version"] or "?")))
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


def _watch(axis: str, sig: dict) -> Optional[str]:
    key, label, kind = levels.WATCH[axis]
    if not key:
        return None
    value = number(sig.get(key))
    if value is None:
        return None
    return "%s: %s" % (label, _pct(value) if kind == "share" else fmt_count(value))


def _practice(profile: dict, agg: dict, public: dict) -> str:
    edges = _items(profile, "growth_edge")
    if not agg["judged"] or not edges:
        return '<p class="sub">%s</p>' % (NOT_JUDGED if not agg["judged"] else "No growth edge was written.")
    drills = []
    for i, g in enumerate(edges[:3], start=1):
        advice = str(g.get("advice", ""))
        example = levels.example_prompt(advice)
        drills.append('<article class="panel drill"><p class="num">%02d</p><h3>%s</h3><p>%s</p>%s</article>'
                      % (i, _said(g.get("title", "")).rstrip("."), _said(advice),
                         '<p class="try"><span>Try this</span><code>%s</code></p>' % _said(example) if example else ""))
    pair = levels.strongest_weakest(agg["axes"])
    measure = ""
    if pair:
        weak = pair[1]
        mean = agg["axes"][weak]
        step = levels.next_step(weak, mean)
        target = 3.5 if mean is not None and mean < 3.5 else 6.5
        goal = ("lift %s from %s to %s or more" % (AXIS_NAMES[weak], fmt_score(mean), fmt_score(target))
                if mean is not None and mean < target else "hold %s above %s" % (AXIS_NAMES[weak], fmt_score(target)))
        watch = _watch(weak, public["signals"])
        measure = ('<article class="panel drill measure"><p class="num">✓</p><h3>How you will know it worked</h3>'
                   '<p>Work this way for two weeks, then run AQ again. The goal: %s.%s</p></article>'
                   % (_esc(goal), " %s." % _esc(watch) if watch else ""))
    return '<section class="drills">%s%s</section>' % ("".join(drills), measure)


def _progress(history: List[dict], public: dict) -> str:
    if not history:
        return ('<p class="sub">This is your first run. Run AQ again in a couple of weeks and this section '
                'will show what changed.</p>')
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
            '<span>Prompts</span>%s<span title="Did the last test and the last check both pass?">Tests</span></div>%s<p class="note"><b>Fig. 8</b> Every piece of work that was scored, one row '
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

        steer = number(signals.get("steering_share")) or 0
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


def _questionable(profile: dict, judged: bool) -> str:
    items = [q for q in _items(profile, "questionable_prompts") if isinstance(q.get("prompt"), str)]
    if not items:
        return '<p class="sub">%s</p>' % (NOT_JUDGED if not judged else "None stood out. Nice.")
    return "".join('<div class="qp"><blockquote>%s</blockquote><p>%s</p></div>'
                   % (_said(_clip(q["prompt"], PROMPT_QUOTE_CAP)), _said(q.get("reason", ""))) for q in items)


def _verdict(public: dict) -> str:
    """The one-line answer to "what's my level?" for the top of the page."""
    pair = levels.strongest_weakest(public["axes"])
    if not pair:
        return ""
    parts = []
    if public.get("archetype"):
        parts.append("<b>%s</b>" % _esc(public["archetype"]))
    for label, axis in (("strongest", pair[0]), ("most room to grow", pair[1])):
        value = public["axes"][axis]
        parts.append('%s: %s <span class="chip" style="--c:%s">%s %s</span>'
                     % (label[0].upper() + label[1:], _esc(AXIS_NAMES[axis]), level_var(value),
                        _esc(levels.level(value)), fmt_score(value)))
    return '<p class="verdict">%s</p>' % "".join("<span>%s</span>" % part for part in parts)


def _specimen(signals: dict, public: dict) -> str:
    eps = public["episodes"]
    conf = levels.confidence(eps["judged"])
    rng = public["signals"]["range"]
    period = "%s to %s" % (rng[0], rng[1]) if rng and all(rng) else "no sessions found"
    rows = [("Period", period), ("Agents", _title_agents(signals)),
            ("Work scored", "%s from %s" % (_plural(eps["judged"], "piece"), _plural(signals.get("sessions") or 0, "session")))]
    cells = "".join('<div><dt>%s</dt><dd>%s</dd></div>' % (_esc(k), _esc(v)) for k, v in rows)
    return (_verdict(public) + '<dl class="specimen">%s<div><dt>Confidence</dt><dd><span class="badge %s">%s</span></dd></div></dl>'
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
        "Steering, questions and politeness are matched by keyword, so treat them as rough. The archetype, "
        "scores, patterns and growth edge come from the scorer reading episodes against the rubric.",
        "Claude Code deletes transcripts after 30 days by default, so older work may be missing.",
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
        '<h4 class="minor" id="share">Share your AQ</h4><section class="panel share">%s'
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
    agg = {"axes": public["axes"], **public["episodes"]}
    judged = bool(agg["judged"])
    others = bench.for_version(bench.load() if benchmark is None else benchmark, public["rubric_version"])
    deltas = levels.deltas(public["axes"], history[-1]) if history else {}
    template = string.Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    return template.substitute(
        agents=_esc(_title_agents(signals)),
        specimen=_specimen(signals, public),
        facts=_facts(signals),
        hero=_hero(profile, agg),
        axes=_axis_cards(scores, agg, others, deltas),
        glance=_glance(agg) + _results(signals, episodes or {}),
        compare=_compare(public, others),
        practice=_practice(profile, agg, public),
        progress=_progress(history, public),
        evidence=_evidence(scores, episodes or {}),
        cards=_cards(signals),
        hours=_hours(signals),
        weekdays=_weekdays(signals),
        tools=_tools(signals),
        projects=_projects(signals),
        patterns=_patterns(profile, judged),
        questionable=_questionable(profile, judged),
        share=_share(public, svg),
        method=_method(signals, public),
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
               if h.get("rubric_version") == public["rubric_version"]]
    svg = share_svg(public)
    paths = {"report": out_dir / "report.html", "scores": out_dir / "scores.json", "share": out_dir / "share.svg",
             "badge": out_dir / "aq-badge.svg"}
    paths["scores"].write_text(json.dumps(public, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    paths["share"].write_text(svg, encoding="utf-8")
    paths["badge"].write_text(badge_svg(public), encoding="utf-8")
    paths["report"].write_text(render_report(signals, scores, profile, public, svg, episodes, history),
                               encoding="utf-8")
    return paths
