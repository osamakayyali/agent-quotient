"""Check a scoring run on the test personas against the answer key.

    python3 personas/check.py RUN_DIR [--save]

RUN_DIR holds one folder per persona id, each with the scores.json that `report` wrote. Prints
whether every axis landed in its answer-key band (with half a point of slack), whether the
archetype matches, and the compare numbers against the band midpoints. --save writes the result to
personas/results/<rubric-version>.json so the README's accuracy line has a file behind it.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from aq.compare import BAND_MIDPOINT, compare, in_band  # noqa: E402
from aq.judge import AXES  # noqa: E402

SHORT = {"execution_leverage": "exec", "steering": "steer", "engineering_quality": "eng",
         "product_thinking": "product", "planning": "plan"}


def check(run_dir: Path) -> dict:
    key = json.loads((HERE / "answer_key.json").read_text())
    rows, records = [], []
    for pid, bands in key["personas"].items():
        path = run_dir / pid / "scores.json"
        if not path.exists():
            rows.append({"persona": pid, "missing": True})
            continue
        scores = json.loads(path.read_text())
        spec = json.loads((HERE / "specs" / (pid + ".json")).read_text())
        axes = {}
        for axis in AXES:
            value = scores["axes"].get(axis)
            axes[axis] = {"score": value, "band": bands[axis],
                          "ok": value is not None and in_band(value, bands[axis], key["bands"])}
        rows.append({"persona": pid, "axes": axes, "archetype": scores.get("archetype"),
                     "expected_archetype": spec["name"], "archetype_ok": scores.get("archetype") == spec["name"],
                     "rubric_version": scores.get("rubric_version")})
        records.append({"aq": scores, "reference": {"source": "answer_key", "archetype": spec["name"],
                                                    "scores": {a: BAND_MIDPOINT[bands[a]] for a in AXES}}})
    done = [r for r in rows if not r.get("missing")]
    return {
        "rubric_versions": sorted({str(r["rubric_version"]) for r in done}),
        "axes_in_band": sum(a["ok"] for r in done for a in r["axes"].values()),
        "axes_total": len(done) * len(AXES),
        "archetypes_right": sum(r["archetype_ok"] for r in done),
        "personas": len(done),
        "missing": [r["persona"] for r in rows if r.get("missing")],
        "compare": compare(records),
        "rows": rows,
    }


def table(result: dict) -> str:
    head = "%-11s" % "persona" + "".join("%9s" % SHORT[a] for a in AXES) + "  archetype"
    lines = [head]
    for row in result["rows"]:
        if row.get("missing"):
            lines.append("%-11s (no scores.json)" % row["persona"])
            continue
        cells = "".join("%9s" % ("%.1f%s" % (c["score"], "" if c["ok"] else "!") if c["score"] is not None else "–")
                        for c in (row["axes"][a] for a in AXES))
        mark = "ok" if row["archetype_ok"] else "got %s" % row["archetype"]
        lines.append("%-11s%s  %s" % (row["persona"], cells, mark))
    lines.append("")
    lines.append("In band: %d of %d axes.  Archetype right: %d of %d.  (! = outside its band)"
                 % (result["axes_in_band"], result["axes_total"], result["archetypes_right"], result["personas"]))
    ref = result["compare"]["reference"]
    lines.append("Mean error vs band midpoints: " + ", ".join(
        "%s %.2f" % (SHORT[a], ref["per_axis_mae"][a]) for a in AXES if ref["per_axis_mae"][a] is not None))
    lines.append("Rank correlation with the key: " + ", ".join(
        "%s %.2f" % (SHORT[a], ref["spearman"][a]) for a in AXES if ref["spearman"][a] is not None))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run_dir")
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args(argv)
    result = check(Path(args.run_dir))
    print(table(result))
    if args.save and result["personas"]:
        out = HERE / "results" / ("rubric-%s.json" % "+".join(result["rubric_versions"]))
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({k: v for k, v in result.items()}, indent=2) + "\n")
        print("Saved %s" % out.relative_to(HERE.parent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
