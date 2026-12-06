import json
import tempfile
import unittest
from pathlib import Path

from aq.compare import BAND_MIDPOINT, compare, in_band, load_records, spearman
from aq.judge import AXES


def record(aq_scores, ref_scores=None, archetype="The Architect", ref_archetype=None,
           version="0.1"):
    rec = {"aq": {"tool": "aq", "rubric_version": version, "archetype": archetype,
                  "axes": {a: aq_scores[i] for i, a in enumerate(AXES)}}}
    if ref_scores is not None:
        rec["reference"] = {"source": "other", "scores": {a: ref_scores[i] for i, a in enumerate(AXES)}}
        if ref_archetype:
            rec["reference"]["archetype"] = ref_archetype
    return rec


class Spearman(unittest.TestCase):
    def test_perfect_order(self):
        self.assertAlmostEqual(spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)

    def test_reversed(self):
        self.assertAlmostEqual(spearman([1, 2, 3], [3, 2, 1]), -1.0)

    def test_ties_use_average_ranks(self):
        self.assertAlmostEqual(spearman([1, 1, 2], [1, 1, 2]), 1.0)

    def test_constant_side_has_no_correlation(self):
        self.assertIsNone(spearman([5, 5, 5], [1, 2, 3]))

    def test_too_few(self):
        self.assertIsNone(spearman([1, 2], [1, 2]))


class Compare(unittest.TestCase):
    def test_mae_and_archetype_agreement(self):
        recs = [record([5, 5, 5, 5, 5], [6, 4, 5, 5, 7], archetype="The Architect", ref_archetype="The Architect"),
                record([8, 8, 8, 8, 8], [8, 8, 6, 8, 8], archetype="Night Owl", ref_archetype="The Architect"),
                record([2, 2, 2, 2, 2], [3, 3, 3, 3, 3])]
        out = compare(recs)
        self.assertEqual(out["n"], 3)
        ref = out["reference"]
        self.assertEqual(ref["n"], 3)
        self.assertAlmostEqual(ref["per_axis_mae"]["execution_leverage"], (1 + 0 + 1) / 3, places=3)
        self.assertAlmostEqual(ref["per_axis_mae"]["planning"], (2 + 0 + 1) / 3, places=3)
        self.assertEqual(ref["archetype_agreement"], 0.5)
        self.assertAlmostEqual(ref["spearman"]["steering"], 1.0)

    def test_without_reference(self):
        out = compare([record([5] * 5), record([6] * 5)])
        self.assertEqual(out["reference"]["n"], 0)
        self.assertIsNone(out["reference"]["per_axis_mae"]["planning"])

    def test_rubric_versions_reported(self):
        out = compare([record([5] * 5, version="0.1"), record([5] * 5, version="0.2")])
        self.assertEqual(out["rubric_versions"], ["0.1", "0.2"])

    def test_missing_axis_is_skipped_for_that_axis(self):
        rec = record([5] * 5, [6] * 5)
        del rec["reference"]["scores"]["planning"]
        out = compare([rec])
        self.assertEqual(out["reference"]["per_axis_mae"]["steering"], 1.0)
        self.assertIsNone(out["reference"]["per_axis_mae"]["planning"])


class OddInput(unittest.TestCase):
    def test_reference_scores_that_are_not_an_object(self):
        rec = record([5] * 5, [6] * 5)
        rec["reference"]["scores"] = [1, 2, 3]
        rec["reference"]["archetype"] = 7
        out = compare([rec])
        self.assertIsNone(out["reference"]["per_axis_mae"]["planning"])
        self.assertIsNone(out["reference"]["archetype_agreement"])


class Bands(unittest.TestCase):
    def test_in_band(self):
        bands = {"high": [7, 9], "mid": [4, 6], "low": [1, 3]}
        self.assertTrue(in_band(6.4, "mid", bands))
        self.assertTrue(in_band(3.4, "low", bands))
        self.assertFalse(in_band(6.6, "mid", bands))
        self.assertEqual(BAND_MIDPOINT, {"high": 8, "mid": 5, "low": 2})


class Loading(unittest.TestCase):
    def test_loads_files_and_folders_and_reports_bad_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a.json").write_text(json.dumps(record([5] * 5)))
            (d / "sub").mkdir()
            (d / "sub" / "b.json").write_text(json.dumps(record([6] * 5)))
            (d / "bad.json").write_text("{nope")
            (d / "plain.json").write_text(json.dumps(record([7] * 5)["aq"]))
            recs, problems = load_records([d])
            self.assertEqual(len(recs), 3)
            self.assertEqual(len(problems), 1)
            self.assertIn("bad.json", problems[0])


if __name__ == "__main__":
    unittest.main()
