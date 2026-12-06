"""How a result compares with other people's, from results they chose to publish.

benchmark.json ships with AQ and is read offline. Per rubric version it holds the number of
people, each axis's scores as a sorted list (not linked across axes, so no one's profile can be
rebuilt) and a count per archetype. No comparison is shown below MIN_PEOPLE results.
"""
import json
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

from aq.judge import AXES
from aq.public import number
from aq.rubric import ARCHETYPES

BENCHMARK_PATH = Path(__file__).resolve().parent / "benchmark.json"
MIN_PEOPLE = 20


def build(records: List[dict]) -> dict:
    """A benchmark from compare-style records (each with an "aq" scores.json)."""
    versions: Dict[str, dict] = {}
    for rec in records:
        aq = rec.get("aq") if isinstance(rec, dict) else None
        if not isinstance(aq, dict) or not isinstance(aq.get("axes"), dict):
            continue
        version = aq.get("rubric_version")
        if not isinstance(version, str):
            continue
        slot = versions.setdefault(version, {"n": 0, "axes": {a: [] for a in AXES}, "archetypes": {}})
        values = {a: number(aq["axes"].get(a)) for a in AXES}
        if all(v is None for v in values.values()):
            continue
        slot["n"] += 1
        for axis, value in values.items():
            if value is not None:
                slot["axes"][axis].append(round(float(value), 1))
        if aq.get("archetype") in ARCHETYPES:
            slot["archetypes"][aq["archetype"]] = slot["archetypes"].get(aq["archetype"], 0) + 1
    for slot in versions.values():
        for axis in AXES:
            slot["axes"][axis].sort()
    return {"generated": date.today().isoformat(), "min_people": MIN_PEOPLE, "versions": versions}


def load(path: Path = BENCHMARK_PATH) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def percentile(values: List[float], score: float) -> int:
    """The share of people below this score, counting ties as half."""
    if not values:
        return 0
    below = sum(1 for v in values if v < score)
    same = sum(1 for v in values if v == score)
    return int(round(100 * (below + same / 2) / len(values)))


def for_version(benchmark: dict, version: Optional[str]) -> Optional[dict]:
    """The usable slot for this rubric version, or None if there are too few people."""
    versions = benchmark.get("versions") if isinstance(benchmark, dict) else None
    slot = versions.get(version) if isinstance(versions, dict) and isinstance(version, str) else None
    if not isinstance(slot, dict) or not isinstance(slot.get("n"), int) or slot["n"] < MIN_PEOPLE:
        return None
    axes = slot.get("axes") if isinstance(slot.get("axes"), dict) else {}
    clean = {}
    for axis in AXES:
        values = [v for v in axes.get(axis, []) if number(v) is not None] if isinstance(axes.get(axis), list) else []
        clean[axis] = values if len(values) >= MIN_PEOPLE else []
    archetypes = slot.get("archetypes") if isinstance(slot.get("archetypes"), dict) else {}
    return {"n": slot["n"], "axes": clean,
            "archetypes": {k: v for k, v in archetypes.items() if k in ARCHETYPES and isinstance(v, int)}}
