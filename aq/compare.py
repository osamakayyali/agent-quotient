"""Compare AQ results with a reference: a known answer (the test personas) or scores from another
source.

A record is one JSON file:

    {"aq": <the person's scores.json>,
     "reference": {"source": "answer_key" | "other",        optional
                   "scores": {axis: number}, "archetype": "..."}}

A bare scores.json (no "aq" key) also loads, as a record with nothing to compare it to.
"""
import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from aq.judge import AXES

BAND_MIDPOINT = {"high": 8, "mid": 5, "low": 2}
BAND_SLACK = 0.5


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _ranks(values: List[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: List[float], ys: List[float]) -> Optional[float]:
    """Rank correlation with average ranks for ties. None below 3 pairs or when a side is constant."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx == 0 or vy == 0:
        return None
    return cov / (vx * vy) ** 0.5


def in_band(score: float, band: str, bands: Dict[str, List[float]]) -> bool:
    """Whether a score sits in an answer-key band, allowing half a point either side."""
    low, high = bands[band]
    return low - BAND_SLACK <= score <= high + BAND_SLACK


def _aq_axes(record: dict) -> Dict[str, Optional[float]]:
    axes = (record.get("aq") or {}).get("axes")
    axes = axes if isinstance(axes, dict) else {}
    return {a: _number(axes.get(a)) for a in AXES}


def compare(records: List[dict]) -> dict:
    versions = sorted({str((r.get("aq") or {}).get("rubric_version")) for r in records
                       if (r.get("aq") or {}).get("rubric_version")})

    with_ref = [r for r in records if isinstance(r.get("reference"), dict)]
    mae: Dict[str, Optional[float]] = {}
    rho: Dict[str, Optional[float]] = {}
    for axis in AXES:
        pairs = []
        for r in with_ref:
            ours = _aq_axes(r)[axis]
            ref_scores = r["reference"].get("scores")
            theirs = _number(ref_scores.get(axis)) if isinstance(ref_scores, dict) else None
            if ours is not None and theirs is not None:
                pairs.append((ours, theirs))
        mae[axis] = round(sum(abs(a - b) for a, b in pairs) / len(pairs), 3) if pairs else None
        corr = spearman([a for a, _ in pairs], [b for _, b in pairs])
        rho[axis] = None if corr is None else round(corr, 3)

    named = [(r["aq"].get("archetype"), r["reference"]["archetype"]) for r in with_ref
             if isinstance(r.get("aq"), dict) and isinstance(r["reference"].get("archetype"), str)]
    agreement = round(sum(1 for a, b in named if a == b) / len(named), 3) if named else None

    return {
        "n": len(records),
        "rubric_versions": versions,
        "reference": {"n": len(with_ref), "per_axis_mae": mae, "spearman": rho,
                      "archetype_agreement": agreement},
    }


def _as_record(data) -> Optional[dict]:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("aq"), dict):
        return data
    if data.get("tool") == "aq" and isinstance(data.get("axes"), dict):
        return {"aq": data}
    return None


def load_records(paths: Iterable[Path]) -> Tuple[List[dict], List[str]]:
    """Every record in the given files and folders (folders searched for *.json), plus problems."""
    files: List[Path] = []
    for path in paths:
        path = Path(path)
        files.extend(sorted(path.rglob("*.json")) if path.is_dir() else [path])
    records, problems = [], []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append("%s: %s" % (f, exc))
            continue
        rec = _as_record(data)
        if rec is None:
            problems.append("%s: not an AQ result" % f)
        else:
            records.append(rec)
    return records, problems


def format_table(result: dict) -> str:
    def cell(v):
        return "  –  " if v is None else "%5.2f" % v

    ref = result["reference"]
    lines = ["Results: %d (rubric %s)" % (result["n"], ", ".join(result["rubric_versions"]) or "?")]
    if len(result["rubric_versions"]) > 1:
        lines.append("Warning: results come from different rubric versions; compare one version at a time.")
    lines.append("With a reference score: %d" % ref["n"])
    if ref["n"]:
        lines.append("")
        lines.append("%-20s %7s %9s" % ("axis", "error", "rank corr"))
        for axis in AXES:
            lines.append("%-20s %7s %9s" % (axis, cell(ref["per_axis_mae"][axis]), cell(ref["spearman"][axis])))
        if ref["archetype_agreement"] is not None:
            lines.append("Archetype agreement: %.0f%%" % (100 * ref["archetype_agreement"]))
    return "\n".join(lines)
