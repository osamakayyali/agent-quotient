import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from aq import benchmark, charts, levels, report
from aq.cli import main
from aq.judge import AXES
from aq.rubric import ARCHETYPES, RUBRIC_VERSION
from tests.test_report import META, judged, profile, signals


class Levels(unittest.TestCase):
    def test_level_names_follow_rubric_bands(self):
        self.assertEqual([levels.level(v) for v in (1, 3.4, 3.5, 6.4, 6.5, 8.9, 9, 10)],
                         ["Starting out", "Starting out", "Solid", "Solid", "Strong", "Strong",
                          "Exceptional", "Exceptional"])
        self.assertIsNone(levels.level(None))
        self.assertIsNone(levels.level("7"))

    def test_every_axis_has_a_definition_and_three_anchors(self):
        for axis in AXES:
            self.assertTrue(levels.definition(axis))
            self.assertNotIn("the person", levels.definition(axis))
            self.assertEqual(sorted(levels.anchors(axis)), [2, 5, 8])

    def test_next_step_targets_the_band_above(self):
        self.assertEqual(levels.next_step("foresight", 2.0)["target"], 5)
        self.assertEqual(levels.next_step("foresight", 5.0)["heading"], "Next level: Strong")
        self.assertEqual(levels.next_step("foresight", 9.5)["heading"], "What keeps you Exceptional")
        self.assertIsNone(levels.next_step("foresight", 7.0)["example"])
        self.assertTrue(levels.next_step("foresight", 5.0)["example"])
        self.assertIsNone(levels.next_step("foresight", None))

    def test_example_prompt_takes_double_or_single_quotes(self):
        self.assertEqual(levels.example_prompt('say "plan this first, no code" now'), "plan this first, no code")
        self.assertEqual(levels.example_prompt("e.g. 'do phases 1 and 2, then stop'."), "do phases 1 and 2, then stop")
        self.assertIsNone(levels.example_prompt("users won't know what's next"))

    def test_quartiles_and_confidence(self):
        self.assertEqual(levels.quartiles([1, 2, 3, 4]), (1.75, 3.25))
        self.assertIsNone(levels.quartiles([5]))
        self.assertEqual([levels.confidence(n) for n in (0, 7, 8, 19, 20)],
                         ["low", "low", "medium", "medium", "high"])

    def test_deltas(self):
        now = {a: 6.0 for a in AXES}
        before = {"axes": dict(now, foresight=4.5, direction=None)}
        d = levels.deltas(now, before)
        self.assertEqual(d["foresight"], 1.5)
        self.assertIsNone(d["direction"])
        self.assertEqual(d["shipping"], 0.0)


class Charts(unittest.TestCase):
    def test_ruler_parses_and_marks_every_episode(self):
        svg = charts.ruler_svg("Foresight", 6.2, [5, 5, 6, 8.5], (5.0, 6.6), others=[4, 5, 6, 7], percentile=55)
        root = ET.fromstring(svg)
        circles = [c for c in root.iter("{http://www.w3.org/2000/svg}circle")] or list(root.iter("circle"))
        self.assertEqual(len(circles), 5)
        self.assertIn("ahead of 55%", svg)
        self.assertNotIn("http", svg)

    def test_ruler_without_scores(self):
        ET.fromstring(charts.ruler_svg("Foresight", None, [], None))

    def test_swarm_stacks_close_dots(self):
        self.assertEqual(charts._swarm([10, 12, 30, 11]), [0, 1, 0, 2])

    def test_fingerprint_and_trend_parse(self):
        names = {a: a.title() for a in AXES}
        ET.fromstring(charts.fingerprint_svg({a: 5.0 for a in AXES}, names, AXES))
        ET.fromstring(charts.trend_svg([("a", 4.0), ("b", 4.0), ("now", 6.5)]))
        self.assertEqual(charts.trend_svg([("now", 5.0)]), "")


def records(n, version=RUBRIC_VERSION):
    return [{"aq": {"tool": "aq", "rubric_version": version, "archetype": ARCHETYPES[i % 2],
                    "axes": {a: 3 + (i % 7) for a in AXES}}} for i in range(n)]


class Benchmark(unittest.TestCase):
    def test_build_keeps_counts_and_sorted_scores_only(self):
        data = benchmark.build(records(5) + [{"aq": {"axes": "bad"}}, "junk"])
        slot = data["versions"][RUBRIC_VERSION]
        self.assertEqual(slot["n"], 5)
        self.assertEqual(slot["axes"]["foresight"], sorted(slot["axes"]["foresight"]))
        self.assertEqual(sum(slot["archetypes"].values()), 5)

    def test_hidden_below_minimum(self):
        self.assertIsNone(benchmark.for_version(benchmark.build(records(benchmark.MIN_PEOPLE - 1)), RUBRIC_VERSION))
        self.assertIsNotNone(benchmark.for_version(benchmark.build(records(benchmark.MIN_PEOPLE)), RUBRIC_VERSION))
        self.assertIsNone(benchmark.for_version(benchmark.build(records(30, "0.0")), RUBRIC_VERSION))
        self.assertIsNone(benchmark.for_version({"versions": "nope"}, RUBRIC_VERSION))

    def test_axis_with_too_few_scores_is_dropped(self):
        data = benchmark.build(records(25))
        data["versions"][RUBRIC_VERSION]["axes"]["foresight"] = [5.0, 6.0]
        slot = benchmark.for_version(data, RUBRIC_VERSION)
        self.assertEqual(slot["axes"]["foresight"], [])
        self.assertEqual(len(slot["axes"]["direction"]), 25)

    def test_percentile_counts_ties_as_half(self):
        self.assertEqual(benchmark.percentile([1, 2, 3, 4, 5], 3), 50)
        self.assertEqual(benchmark.percentile([], 3), 0)

    def test_shipped_file_loads(self):
        self.assertIsInstance(benchmark.load(), dict)

    def test_cli_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for i, rec in enumerate(records(3)):
                (d / ("r%d.json" % i)).write_text(json.dumps(rec))
            out = d / "bm.json"
            self.assertEqual(main(["benchmark", str(d), "--out", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text())["versions"][RUBRIC_VERSION]["n"], 3)


def scores(value=7.0):
    return [judged("ep-aaaaaaaaaaaa", {a: value for a in AXES}, 6), judged("ep-bbbbbbbbbbbb", {a: value - 2 for a in AXES}, 3)]


class Report(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def html(self, **kw):
        report.write_outputs(self.out, signals(), kw.get("scores") or scores(), profile(), META, kw.get("episodes"))
        return (self.out / "report.html").read_text(encoding="utf-8")

    def test_sections_and_figures_present(self):
        page = self.html(episodes={"ep-aaaaaaaaaaaa": {"date": "2026-11-02", "project": "<shop>"}})
        for text in ("§1", "§10", "Anatomy of how you work", "Most room to grow", "Fig. 2", "Next level", "Try writing it like this",
                     "so it is never made up", "This is your first run", "2026-11-02",
                     "Confidence"):
            self.assertIn(text, page)
        self.assertIn("&lt;shop&gt;", page)
        self.assertNotIn("<shop>", page)

    def test_history_kept_only_when_scores_change(self):
        self.html(scores=scores(7.0))
        self.html(scores=scores(7.0))
        self.assertFalse((self.out / "history").exists())
        page = self.html(scores=scores(8.0))
        self.assertEqual(len(list((self.out / "history").glob("*.json"))), 1)
        self.assertIn("Change since 2026-11-28", page)
        self.assertIn("+1.0", page)
        self.html(scores=scores(8.0))
        self.assertEqual(len(list((self.out / "history").glob("*.json"))), 1)

    def test_comparison_shown_with_enough_people(self):
        bm = benchmark.build(records(benchmark.MIN_PEOPLE))
        page = report.render_report(signals(), scores(), profile(),
                                    report.public_scores(signals(), scores(), profile(), META), "<svg/>", {}, [], bm)
        self.assertIn("ahead of", page)
        self.assertIn("Compared with 20 people", page)

    def test_share_card_has_level_names_and_no_prompts(self):
        self.html()
        svg = (self.out / "share.svg").read_text(encoding="utf-8")
        ET.fromstring(svg)
        self.assertIn("Solid", svg)
        self.assertNotIn("SECRET", svg)


if __name__ == "__main__":
    unittest.main()
