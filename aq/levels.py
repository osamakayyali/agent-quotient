"""What a score means: level names, the rubric's own words for each axis, the spread behind an
average, how much to trust it, and what to try next.

Everything here is derived from the rubric and the scores already on disk, so explaining a
result costs no extra judging.
"""
import re
from typing import Dict, List, Optional, Tuple

from aq.judge import AXES, is_judged
from aq.public import LEVEL_CUTS, level_name, number
from aq.rubric import rubric_text

# Upper bounds (exclusive) and names. The cuts sit on the rubric's band edges (1-3, 4-6, 7-10),
# with the top of the high band split off so "Exceptional" means something.
LEVELS: Tuple[Tuple[float, str], ...] = LEVEL_CUTS
LEVEL_RANGES = {name: (low, min(top, 10)) for (low, _), (top, name) in zip(((1, None),) + LEVEL_CUTS[:-1], LEVEL_CUTS)}

CONFIDENCE = (("low", 8), ("medium", 20))  # judged episodes below these counts
CONFIDENCE_NOTE = {
    "low": "Under 8 pieces of work were scored, so one session can swing a score. Score more history "
           "(--since 60d) for a steadier read.",
    "medium": "Enough work to see your habits; a few more weeks would tighten the ranges.",
    "high": "Plenty of scored work behind these numbers.",
}

# Signals the person can watch to see a drill working. Values come from scores.json.
WATCH = {
    "execution_leverage": ("peak_parallel_agents", "Most agents you ran at once", "count"),
    "steering": ("steering_share", "Share of prompts that redirect the agent", "share"),
    "engineering_quality": (None, "", ""),
    "product_thinking": (None, "", ""),
    "planning": ("plan_share", "Share of prompts sent in plan mode", "share"),
}

_QUOTED = re.compile(r"[\"“]([^\"”]{8,160})[\"”]")
_SINGLE_QUOTED = re.compile(r"(?:^|(?<=[\s(]))['‘]([^'’]{8,160})['’](?=[\s.,;:!?)]|$)")


def level(score) -> Optional[str]:
    return level_name(score)


def level_index(score) -> Optional[int]:
    name = level(score)
    return None if name is None else [n for _, n in LEVELS].index(name)


def _axis_block(axis: str) -> str:
    m = re.search(r"^#### " + re.escape(axis) + r"\s*\n(.*?)(?=^#|\Z)", rubric_text(), re.M | re.S)
    return m.group(1) if m else ""


def definition(axis: str) -> str:
    """The rubric's one-paragraph description of the axis."""
    block = _axis_block(axis)
    first = block.strip().split("\n\n")[0] if block.strip() else ""
    return re.sub(r"\bthe person (\w+?)s\b", r"you \1", " ".join(first.split()))


def anchors(axis: str) -> Dict[int, str]:
    """The rubric's 2, 5 and 8 anchors for the axis, as plain text."""
    out = {}
    for m in re.finditer(r"^- \*\*(\d+)\*\*:\s*(.*?)(?=^- \*\*|^\S|\Z)", _axis_block(axis), re.M | re.S):
        out[int(m.group(1))] = " ".join(m.group(2).split())
    return out


def example_prompt(text: str) -> Optional[str]:
    """The first quoted example in an anchor, the closest thing to a prompt to copy."""
    m = _QUOTED.search(text) or _SINGLE_QUOTED.search(text)
    return m.group(1) if m else None


def next_step(axis: str, score) -> Optional[dict]:
    """What to aim for, in the rubric's words. Starting out aims at the middle anchor's first
    sentence; Solid aims at the high anchor, with its example prompt to copy; Strong and above
    already meet the high anchor, so it is shown as what keeps the score there, with no example."""
    value = number(score)
    marks = anchors(axis)
    if value is None or 5 not in marks or 8 not in marks:
        return None
    if value < 3.5:
        return {"heading": "Next level: Solid", "text": _first_sentences(marks[5], 1),
                "example": example_prompt(marks[8]), "target": 5}
    if value < 6.5:
        return {"heading": "Next level: Strong", "text": _first_sentences(marks[8], 2),
                "example": example_prompt(marks[8]), "target": 8}
    return {"heading": "What keeps you %s" % level(value), "text": _first_sentences(marks[8], 2),
            "example": None, "target": 8}


def _first_sentences(text: str, n: int) -> str:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", text)
    return " ".join(parts[:n])


def episode_values(scores: List[dict], axis: str) -> List[float]:
    out = []
    for s in scores:
        if not is_judged(s) or not isinstance(s.get("scores"), dict):
            continue
        value = number(s["scores"].get(axis))
        if value is not None:
            out.append(float(value))
    return out


def quartiles(values: List[float]) -> Optional[Tuple[float, float]]:
    """The 25th and 75th percentiles by linear interpolation; None below two values."""
    if len(values) < 2:
        return None
    ordered = sorted(values)

    def at(q):
        pos = q * (len(ordered) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(ordered) - 1)
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)

    return at(0.25), at(0.75)


def confidence(judged: int) -> str:
    for name, below in CONFIDENCE:
        if judged < below:
            return name
    return "high"


def strongest_weakest(axes: Dict[str, Optional[float]]) -> Optional[Tuple[str, str]]:
    scored = sorted((v, a) for a, v in axes.items() if number(v) is not None)
    if len(scored) < 2:
        return None
    return scored[-1][1], scored[0][1]


def deltas(axes: Dict[str, Optional[float]], previous: Optional[dict]) -> Dict[str, Optional[float]]:
    """Change per axis since a previous scores.json; None where either side is missing."""
    before = previous.get("axes") if isinstance(previous, dict) else None
    before = before if isinstance(before, dict) else {}
    out = {}
    for axis in AXES:
        now, then = number(axes.get(axis)), number(before.get(axis))
        out[axis] = None if now is None or then is None else round(now - then, 2)
    return out
