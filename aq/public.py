"""What may leave the machine: scores.json and the share card.

Both are built key by key from allowlists, never by filtering out bad keys: numbers, dates, the
archetype names from the rubric and a few fixed labels. Prompt text, judge reasons and quotes,
session titles and project paths have no way in. report.py renders the private page from the
same public dict plus the full signals and profile.
"""
import html
import math
import re
from typing import Callable, Dict, List, Optional, Tuple

from aq.judge import AXES, PUBLIC_EPISODE_KEYS, axis_means, is_judged
from aq.redact import redact
from aq.model import PROMPT_MODES, TOOL_KINDS
from aq.rubric import ARCHETYPES
from aq.signals import WEEKDAYS

NOTICE = "Open source. Runs on your machine; your prompts never leave it."
MADE_WITH = "made with AQ · Agent Quotient"
REPO_URL = "https://github.com/osamakayyali/agent-quotient"
INVITE = "Measure yours: " + REPO_URL.split("://", 1)[1]

AXIS_NAMES = {
    "shipping": "Shipping",
    "direction": "Direction",
    "craft": "Craft",
    "user_sense": "User sense",
    "foresight": "Foresight",
}
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex"}

_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)?$")
_META_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:()\[\]/-]{0,63}$")

# Signals that may leave the machine. Anything not named here stays out of scores.json.
SIGNAL_NUMBERS = (
    "sessions", "prompts", "active_days", "night_share_22_to_3", "prompt_words_median",
    "prompt_under_10_words_share", "prompts_with_paste_share", "plan_share", "thanks", "please",
    "redirect_prompts", "redirect_share", "revision_share", "interrupts", "swear_prompts", "typo_rate",
    "dictated_share", "question_share", "explain_share", "repeated_prompts", "median_run_minutes",
    "peak_parallel_agents", "lines_written", "files_touched",
    "outcome_test_runs", "outcome_test_failures", "outcome_check_runs", "outcome_check_failures",
    "outcome_ship_actions", "outcome_undo_actions", "outcome_files_edited", "outcome_rework_share",
    "outcome_verified_share",
)


def _is_token(value) -> bool:
    return isinstance(value, str) and bool(_TOKEN.match(value))


def _is_label(value) -> bool:
    """A model or effort name: token-shaped and unchanged by redaction, so no secret rides along."""
    return _is_token(value) and redact(value) == value


SIGNAL_PAIRS: Dict[str, Callable[[object], bool]] = {
    "agents": lambda v: v in AGENT_NAMES,
    "models": _is_label,
    "effort": _is_label,
    "permission_modes": lambda v: v in PROMPT_MODES,
    "weekdays": lambda v: v in WEEKDAYS,
    "tool_kinds": lambda v: v in TOOL_KINDS,
}


def aggregate(scores: List[dict]) -> dict:
    """Per-axis means over judged episodes, weighted by prompt count, plus judged/unjudged counts."""
    judged = sum(1 for s in scores if is_judged(s))
    means = axis_means(scores)
    return {"axes": {axis: means.get(axis) for axis in AXES}, "judged": judged, "unjudged": len(scores) - judged}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def is_date(value) -> bool:
    return _match(_DATE, value) is not None


def _match(rx, value) -> Optional[str]:
    return value if isinstance(value, str) and rx.match(value) else None


def pairs(value, allowed: Callable[[object], bool]) -> list:
    out = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, (list, tuple)) and len(item) == 2 and allowed(item[0]) and number(item[1]) is not None:
            out.append([item[0], item[1]])
    return out


def public_signals(signals: dict) -> dict:
    out = {key: number(signals.get(key)) for key in SIGNAL_NUMBERS}
    out.update({key: pairs(signals.get(key), allowed) for key, allowed in SIGNAL_PAIRS.items()})
    hours = signals.get("hours")
    out["hours"] = [number(h) or 0 for h in hours] if isinstance(hours, list) and len(hours) == 24 else None
    rng = signals.get("range")
    out["range"] = [_match(_DATE, d) for d in rng] if isinstance(rng, list) and len(rng) == 2 else None
    out["busiest_day"] = pairs(signals.get("busiest_day"), is_date)[:1]
    out["peak_parallel_at"] = _match(_DATETIME, signals.get("peak_parallel_at"))
    runs = signals.get("longest_runs")
    first = runs[0] if isinstance(runs, list) and runs and isinstance(runs[0], dict) else {}
    out["longest_run_minutes"] = number(first.get("minutes"))
    return out


def _public_episode(score: dict) -> dict:
    out = {}
    for key in PUBLIC_EPISODE_KEYS:
        if key not in score:
            continue
        value = score[key]
        if key == "scores":
            value = {axis: number(value.get(axis)) for axis in AXES} if isinstance(value, dict) else None
        elif key == "prompt_count":
            value = number(value)
        elif key == "status":
            value = value if value in ("judged", "unjudged") else None
        else:
            value = value if _is_token(value) else None
        out[key] = value
    return out


def _meta_label(value) -> Optional[str]:
    return value if isinstance(value, str) and _META_LABEL.match(value) else None


def archetype_label(value) -> Optional[str]:
    return value if value in ARCHETYPES else None


def public_scores(signals: dict, scores: List[dict], profile: dict, meta: dict) -> dict:
    """Everything scores.json holds. Built key by key from allowlists, never by filtering."""
    profile = profile if isinstance(profile, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    agg = aggregate(scores)
    return {
        "tool": "aq",
        "notice": NOTICE,
        "tool_version": _meta_label(meta.get("tool_version")),
        "rubric_version": _meta_label(meta.get("rubric_version")),
        "judge_model": _meta_label(meta.get("judge_model")),
        "days_seen": number(meta.get("days_seen")),
        "archetype": archetype_label(profile.get("archetype")),
        "secondary": archetype_label(profile.get("secondary")),
        "axes": agg["axes"],
        "episodes": {"judged": agg["judged"], "unjudged": agg["unjudged"], "sampled": bool(meta.get("sampled"))},
        "signals": public_signals(signals if isinstance(signals, dict) else {}),
        "episode_scores": [_public_episode(s) for s in scores if isinstance(s, dict)],
    }


def fmt_count(n) -> str:
    n = number(n) or 0
    return "{:,}".format(int(n)) if float(n).is_integer() else "{:,.1f}".format(n)


def fmt_score(x) -> str:
    return "–" if x is None else "%.1f" % x


# --- share card --------------------------------------------------------------------------------

_FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
_INK = "#f2f3f5"
_MUTED = "#a3a9b3"
_TRACK = "#2a2e36"
_FILL = "#338ced"
_BG = "#15171c"
# Level cuts live here because aq.levels imports this module; aq.levels re-exports them.
LEVEL_CUTS = ((3.5, "Starting out"), (6.5, "Solid"), (9.0, "Strong"), (10.01, "Exceptional"))
_LEVEL_FILLS = ("#1757ac", "#257de0", "#519ced", "#9dc8f7")


def level_name(score) -> Optional[str]:
    value = number(score)
    if value is None:
        return None
    value = round(value, 1)  # the level of the score as shown, so 6.45 shown as 6.5 reads Strong
    return next((name for top, name in LEVEL_CUTS if value < top), LEVEL_CUTS[-1][1])


def _ranked_axes(public: dict) -> List[Tuple[str, float]]:
    """Judged axes, highest first, as (axis, score)."""
    pairs_ = [(a, number(public["axes"].get(a))) for a in AXES]
    return sorted([(a, v) for a, v in pairs_ if v is not None], key=lambda p: -p[1])


def share_post(public: dict) -> str:
    """A ready-to-paste post. Built from the public dict only: archetype, scores and fixed words."""
    archetype = public["archetype"]
    ranked = _ranked_axes(public)
    if not archetype or not ranked:
        return "I measured how I work with AI coding agents with AQ. %s" % INVITE
    top = ranked[0]
    lines = ["My AQ (Agent Quotient): %s." % archetype,
             "Strongest axis: %s, %s (%s)." % (AXIS_NAMES[top[0]], fmt_score(top[1]), level_name(top[1])),
             " · ".join("%s %s" % (AXIS_NAMES[a], fmt_score(v)) for a, v in ranked),
             "How do you work with Claude Code and Codex? Free, open source and it runs on your machine. %s"
             % INVITE]
    return "\n".join(lines)


def badge_svg(public: dict) -> str:
    """A small README badge: "AQ | <archetype> · <strongest axis score>". Public dict only."""
    archetype = public["archetype"] or "not judged yet"
    ranked = _ranked_axes(public)
    right = archetype if not ranked else "%s · %s %s" % (archetype, AXIS_NAMES[ranked[0][0]], fmt_score(ranked[0][1]))
    left_w, right_w = 38, 16 + round(7.2 * len(right))
    width = left_w + right_w
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="22" viewBox="0 0 %d 22" role="img" '
            'aria-label="AQ: %s">'
            '<rect width="%d" height="22" rx="4" fill="%s"/>'
            '<rect x="%d" width="%d" height="22" rx="4" fill="%s"/><rect x="%d" width="6" height="22" fill="%s"/>'
            '<g font-family="%s" font-size="12" fill="#fff">'
            '<text x="%d" y="15" text-anchor="middle" font-weight="700">AQ</text>'
            '<text x="%d" y="15">%s</text></g></svg>\n'
            % (width, width, html.escape(right), width, _BG, left_w, right_w, _LEVEL_FILLS[0], left_w,
               _LEVEL_FILLS[0],
               html.escape(_FONT), left_w // 2, left_w + 7, html.escape(right, quote=False)))


def _headlines(sig: dict) -> List[Tuple[str, str]]:
    def n(key):
        return number(sig.get(key)) or 0

    third = (("agents at once", n("peak_parallel_agents")) if n("peak_parallel_agents") >= 2
             else ("lines written", n("lines_written")) if n("lines_written")
             else ("sessions", n("sessions")))
    shown = (("prompts", n("prompts")), ("active days", n("active_days")), third)
    return [(fmt_count(v), label) for label, v in shown]


def share_svg(public: dict) -> str:
    """The 1200x630 social card. Reads only the public dict, so it cannot carry prompt text."""
    def x(text):
        return html.escape(text, quote=False)

    archetype = public["archetype"] or "Not judged yet"
    size = 72 if len(archetype) <= 20 else 56
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 630" width="1200" height="630" '
        'font-family="%s" role="img" aria-label="AQ share card: %s">'
        % (html.escape(_FONT), html.escape(archetype)),
        '<rect width="1200" height="630" fill="%s"/>' % _BG,
        '<rect x="64" y="56" width="40" height="6" rx="3" fill="%s"/>' % _FILL,
        '<text x="64" y="98" font-size="20" letter-spacing="3" fill="%s">AGENT QUOTIENT</text>' % _MUTED,
        '<text x="64" y="176" font-size="%d" font-weight="700" fill="%s">%s</text>' % (size, _INK, x(archetype)),
    ]
    if public["secondary"]:
        out.append('<text x="64" y="222" font-size="26" fill="%s">with a streak of %s</text>'
                   % (_MUTED, x(public["secondary"])))
    for i, axis in enumerate(AXES):
        y = 290 + i * 52
        value = public["axes"].get(axis)
        name = level_name(value)
        out.append('<text x="64" y="%d" font-size="24" fill="%s">%s</text>' % (y, _INK, x(AXIS_NAMES[axis])))
        if name:
            out.append('<text x="600" y="%d" font-size="18" text-anchor="end" fill="%s">%s</text>' % (y, _MUTED, x(name)))
        out.append('<text x="684" y="%d" font-size="28" font-weight="700" text-anchor="end" fill="%s">%s</text>'
                   % (y, _INK, fmt_score(value)))
        out.append('<rect x="64" y="%d" width="620" height="12" rx="6" fill="%s"/>' % (y + 12, _TRACK))
        if value:
            width = round(620 * (min(max(value, 1), 10) - 1) / 9)
            out.append('<rect x="64" y="%d" width="%d" height="12" rx="6" fill="%s"/>'
                       % (y + 12, max(width, 12), _LEVEL_FILLS[[n for _, n in LEVEL_CUTS].index(name)]))
        for cut, _ in LEVEL_CUTS[:-1]:
            cx = 64 + round(620 * (cut - 1) / 9)
            out.append('<rect x="%d" y="%d" width="2" height="12" fill="%s"/>' % (cx, y + 12, _BG))
    out.append('<rect x="760" y="262" width="1" height="262" fill="%s"/>' % _TRACK)
    for i, (value, label) in enumerate(_headlines(public["signals"])):
        y = 312 + i * 90
        out.append('<text x="808" y="%d" font-size="56" font-weight="700" fill="%s">%s</text>'
                   % (y, _INK, x(value)))
        out.append('<text x="808" y="%d" font-size="22" fill="%s">%s</text>' % (y + 32, _MUTED, x(label)))
    out += [
        '<rect x="64" y="552" width="1072" height="1" fill="%s"/>' % _TRACK,
        '<text x="64" y="588" font-size="22" font-weight="600" fill="%s">%s</text>' % (_INK, x(MADE_WITH)),
        '<text x="64" y="614" font-size="18" fill="%s">%s</text>' % (_MUTED, x(INVITE)),
        "</svg>",
    ]
    return "\n".join(out) + "\n"
