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
            when, prompt = levels.NEXT_STEP[axis]
            self.assertTrue(when.startswith("When ") and when.endswith(":"))
            self.assertLessEqual(len(prompt.split()), 18)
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

    def test_trend_parses(self):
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
        for text in ('id="summary"', "Try next", "You will know", "Why each score",
                     "What actually happened", "Your habits", "Fun stats", "Share your AQ", "How this was scored",
                     "Fig. 2", "Next level", "Try writing it like this", "2026-11-02", "Confidence"):
            self.assertIn(text, page)
        for text in ("Compared with others", "What changed since last time"):  # nothing to show on a first run
            self.assertNotIn(text, page)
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

    def test_history_from_a_rubric_with_the_same_axis_rules_is_kept(self):
        from aq.rubric import COMPARABLE_VERSIONS, parse_comparable
        self.assertIn("0.3", COMPARABLE_VERSIONS)
        self.assertEqual(parse_comparable("<!-- rubric-version: 0.5 -->\n# R\n"), frozenset({"0.5"}))
        self.html(scores=scores(7.0))
        old = json.loads((self.out / "scores.json").read_text(encoding="utf-8"))
        old["rubric_version"] = "0.3"
        (self.out / "scores.json").write_text(json.dumps(old), encoding="utf-8")
        page = self.html(scores=scores(8.0))
        self.assertIn("+1.0", page)
        old["rubric_version"] = "0.1"  # different axis rules: never mixed
        (self.out / "scores.json").write_text(json.dumps(old), encoding="utf-8")
        for p in (self.out / "history").glob("*.json"):
            p.unlink()
        self.assertNotIn("+1.0", self.html(scores=scores(8.0)))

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



class Summary(unittest.TestCase):
    """The first screen: archetype with evidence, five bars, and one next step with a check."""

    def page(self, sc=None, prof=None, sig=None, history=None):
        sc = sc or [judged("ep-%012d" % i, {"shipping": 8, "direction": 6, "craft": 4, "user_sense": 7, "foresight": 3},
                           5, reason="Pushed the pricing page within the hour.") for i in range(10)]
        prof = profile() if prof is None else prof
        sig = signals(outcome_ship_actions=41, outcome_verified_share=0.2, plan_share=0.08) if sig is None else sig
        public = report.public_scores(sig, sc, prof, META)
        return report.render_report(sig, sc, prof, public, "<svg/>", {}, history or [], {})

    def summary(self, page):
        start = page.index('<section class="summary')
        return page[start:page.index("</section>", start)]

    def words(self, page):
        import html as h
        import re
        text = h.unescape(re.sub(r"<[^>]+>", " ", self.summary(page)))
        return len([w for w in text.split() if re.search(r"[A-Za-z0-9]", w)])

    def test_evidence_bars_and_next_step(self):
        top = self.summary(self.page())
        self.assertIn("The Planner", top)
        self.assertIn("Shipping 8.0: 41 pushes, pull requests and deploys.", top)
        self.assertIn("Foresight 3.0: 8% of your prompts were sent in plan mode.", top)
        self.assertEqual(top.count("<li"), 5)
        self.assertEqual(top.count('class="weak"'), 1)
        self.assertIn('<li class="weak"><span class="name">Foresight<em class="tag"><span>Your </span>lowest</em>', top)
        self.assertIn("Keep doing", top)
        self.assertIn("Pushed the pricing page within the hour.", top)
        self.assertIn("Try next · Foresight", top)
        self.assertIn("aim for Foresight 3.5+ (now 3.0).", top)

    def test_first_screen_is_short(self):
        self.assertLessEqual(self.words(self.page()), 150)

    def test_first_screen_stays_short_in_the_worst_case(self):
        long = " ".join(["word"] * 80) + "."
        sc = [judged("ep-%012d" % i, {"shipping": 8, "direction": 6, "craft": 4, "user_sense": 7, "foresight": 3},
                     5, reason=long) for i in range(5)]  # few pieces of work: the low-confidence note shows too
        prof = dict(profile(), growth_edge=[{"axis": "foresight", "title": "When " + long, "advice": 'Say "%s"' % long[:150]}])
        page = self.page(sc=sc, prof=prof, history=[{"label": "2026-11-01", "axes": {a: 5.0 for a in AXES}}])
        self.assertLessEqual(self.words(page), 150)

    def test_without_a_suggestion_for_the_weakest_axis_the_rubric_next_level_is_used(self):
        for edges in ([], profile()["growth_edge"]):  # none at all, or only for another axis
            top = self.summary(self.page(prof=dict(profile(), growth_edge=edges)))
            self.assertIn("Try next · Foresight", top)
            self.assertIn(levels.NEXT_STEP["foresight"][0], top)
            self.assertIn('<code id="try">', top)

    def test_suggestion_for_the_weakest_axis_wins(self):
        prof = dict(profile(), growth_edge=[
            {"axis": "craft", "title": "When you ship, test", "advice": "x"},
            {"axis": "foresight", "title": "When a change is big, plan first", "advice": 'Say "plan this first, list the files".'},
            {"axis": "craft", "title": "t", "advice": "x"}])
        top = self.summary(self.page(prof=prof))
        self.assertIn("Try next · Foresight", top)
        self.assertIn("When a change is big, plan first", top)
        self.assertIn("plan this first, list the files", top)

    def test_edge_on_an_unknown_axis_is_ignored(self):
        prof = dict(profile(), growth_edge=[{"axis": "speed", "title": "When you start, plan", "advice": "x"}] * 3)
        top = self.summary(self.page(prof=prof))
        self.assertNotIn("When you start, plan", top)
        self.assertIn("Try next · Foresight", top)

    def test_goal_aims_for_the_next_level_with_real_lift(self):
        cases = {3.0: "3.5+ (now 3.0)", 3.4: "4+ (now 3.4)", 6.0: "6.5+ (now 6.0)", 6.4: "7+ (now 6.4)",
                 6.5: "7+ (now 6.5)", 5.0: "5.5+ (now 5.0)", 8.0: "9+ (now 8.0)", 8.6: "9+ (now 8.6)",
                 8.8: "9.5+ (now 8.8)"}
        cases = {k: "aim for Craft " + v for k, v in cases.items()}
        cases.update({9.0: "keep Craft at 9+", 9.4: "keep Craft at 9+"})
        for mean, goal in cases.items():
            self.assertEqual(report._goal("craft", mean), goal, mean)

    def test_keep_doing_only_for_a_real_strength(self):
        sc = [judged("ep-%012d" % i, {"shipping": 6, "direction": 5, "craft": 4, "user_sense": 5, "foresight": 3},
                     5, reason="Shipped it.") for i in range(10)]
        top = self.summary(self.page(sc=sc))
        self.assertNotIn("Keep doing", top)
        self.assertIn("Try next", top)

    def test_even_scores_mark_no_weakest_axis(self):
        sc = [judged("ep-%012d" % i, {a: 5 for a in AXES}, 5, reason="Fine.") for i in range(10)]
        top = self.summary(self.page(sc=sc))
        self.assertNotIn('class="weak"', top)
        self.assertNotIn("Keep doing", top)
        self.assertIn("Your scores sit within 0.3 of each other.", top)
        self.assertIn("Try next · Craft", top)  # the scorer's own suggestion
        self.assertIn("aim for Craft 5.5+ (now 5.0); today a test or check ran after the last edit in 20% of turns.", top)

    def test_axis_without_a_count_shows_its_spread(self):
        sc = [judged("ep-%012d" % i, {"shipping": 8, "direction": 6, "craft": 4, "user_sense": 1 + i % 4, "foresight": 5},
                     5, reason="x") for i in range(12)]
        top = self.summary(self.page(sc=sc))
        self.assertRegex(top, r"User sense 2\.5: most pieces of work scored \d\.\d to \d\.\d\.")

    def test_a_spread_of_one_value_is_not_repeated(self):
        sc = [judged("ep-%012d" % i, {"shipping": 8, "direction": 6, "craft": 4, "user_sense": 2, "foresight": 5},
                     5, reason="x") for i in range(10)]
        top = self.summary(self.page(sc=sc))
        self.assertNotIn("User sense 2.0:", top)
        self.assertIn("Try next · User sense", top)

    def mixed(self, **axes):
        base = {"shipping": 8, "direction": 6, "craft": 4, "user_sense": 7, "foresight": 3}
        return [judged("ep-%012d" % i, dict(base, **axes), 5, reason="x") for i in range(10)]

    def test_even_scores_without_a_suggestion_still_offer_a_step(self):
        sc = [judged("ep-%012d" % i, {a: 5 for a in AXES}, 5, reason="x") for i in range(10)]
        top = self.summary(self.page(sc=sc, prof=dict(profile(), growth_edge=[])))
        self.assertIn("Try next · Shipping", top)
        self.assertIn(levels.NEXT_STEP["shipping"][0], top)
        self.assertIn('<code id="try">', top)

    def test_all_strong_without_a_suggestion_still_offers_a_prompt(self):
        sc = self.mixed(shipping=9, direction=8, craft=8, user_sense=8, foresight=7)
        top = self.summary(self.page(sc=sc, prof=dict(profile(), growth_edge=[])))
        self.assertIn("Try next · Foresight", top)
        self.assertIn('<code id="try">%s</code>' % levels.NEXT_STEP["foresight"][1].replace("'", "&#x27;"), top)
        self.assertIn("aim for Foresight 7.5+", top)

    def test_tied_lowest_axes_are_all_marked_and_the_one_with_a_suggestion_wins(self):
        prof = dict(profile(), growth_edge=[{"axis": "user_sense", "title": "When you add a screen, name the user", "advice": "x"}])
        top = self.summary(self.page(sc=self.mixed(user_sense=3), prof=prof))
        self.assertEqual(top.count('class="weak"'), 2)
        self.assertIn("Try next · User sense", top)

    def test_more_ideas_leaves_out_only_the_suggestion_on_the_first_screen(self):
        prof = dict(profile(), growth_edge=[
            {"axis": "craft", "title": "When first craft idea", "advice": "x"},
            {"axis": "foresight", "title": "When the foresight idea", "advice": "x"},
            {"axis": "craft", "title": "When second craft idea", "advice": "x"}])
        page = self.page(prof=prof)
        more = page[page.index("More things to try"):]
        self.assertIn("When first craft idea", more)
        self.assertIn("When second craft idea", more)
        self.assertNotIn("When the foresight idea", more)
        self.assertIn("When the foresight idea", self.summary(page))
        rubric_step = self.page(prof=dict(prof, growth_edge=prof["growth_edge"][::2]))
        self.assertIn("When first craft idea", rubric_step[rubric_step.index("More things to try"):])

    def test_keep_doing_quotes_the_best_piece_of_work(self):
        sc = [judged("ep-%012d" % i, {"shipping": 9 if i == 3 else 7, "direction": 6, "craft": 4, "user_sense": 5,
                                     "foresight": 3}, 5, reason="Best one." if i == 3 else "Redid it twice.")
              for i in range(10)]
        top = self.summary(self.page(sc=sc))
        self.assertIn("Keep doing", top)
        self.assertIn("Best one.", top)
        self.assertNotIn("Redid it twice.", top)

    def test_best_so_far_when_no_axis_is_strong_yet(self):
        sc = [judged("ep-%012d" % i, {"shipping": 8 if i == 0 else 5, "direction": 5, "craft": 4, "user_sense": 4,
                                     "foresight": 3}, 5, reason="Good one." if i == 0 else "x") for i in range(10)]
        top = self.summary(self.page(sc=sc))
        self.assertIn("Your best so far", top)
        self.assertIn("Good one.", top)

    def test_headline_says_what_is_strong_and_what_is_next(self):
        page = self.page(prof=dict(profile(), archetype="The Sprinter"))
        top = self.summary(page)
        self.assertIn("<h2>Shipping is your strength. Foresight is next.</h2>", top)
        self.assertIn('<a href="#habits">The Sprinter</a>', top)
        self.assertIn("The Sprinter", page[page.index('id="habits"'):])
        low = self.summary(self.page(sc=self.mixed(shipping=5, user_sense=5)))
        self.assertIn("<h2>Direction is your best so far. Foresight is next.</h2>", low)
        even = self.summary(self.page(sc=[judged("ep-%012d" % i, {a: 5 for a in AXES}, 5) for i in range(10)]))
        self.assertIn("<h2>Your scores are even. Craft is next.</h2>", even)

    def test_every_judgement_reads_the_score_as_shown(self):
        sc = self.mixed()
        public = report.public_scores(signals(), sc, profile(), META)
        public["axes"] = {"shipping": 6.45, "direction": 6.44, "craft": 6.46, "user_sense": 6.0, "foresight": 6.04}
        top = self.summary(report.render_report(signals(), sc, profile(), public, "<svg/>", {}, [], {}))
        self.assertIn("<h2>Shipping is your strength.", top)  # 6.45 shows as 6.5: Strong, and tied top
        self.assertIn("<b>6.5</b><span class=\"meta\">Strong", top)
        self.assertEqual(top.count('class="weak"'), 2)  # 6.0 and 6.04 both show as 6.0

    def test_even_high_scores_lead_with_the_strength(self):
        sc = self.mixed(shipping=9.5, direction=9.5, craft=9.5, user_sense=9.5, foresight=9.5)
        self.assertIn("<h2>Even scores, all Exceptional.", self.summary(self.page(sc=sc)))

    def test_all_exceptional_marks_nothing_lowest(self):
        sc = self.mixed(shipping=10, direction=9, craft=9, user_sense=9.5, foresight=9)
        top = self.summary(self.page(sc=sc, prof=dict(profile(), growth_edge=[])))
        self.assertNotIn('class="weak"', top)
        self.assertIn("keep Direction at 9+", top)

    def test_missing_axes_are_never_called_even_or_lowest(self):
        one = report._focus(profile(), {"shipping": 5.0, "direction": None, "craft": None, "user_sense": None,
                                        "foresight": None})
        self.assertFalse(one["even"])
        self.assertEqual(one["lows"], [])
        self.assertEqual(one["step"]["axis"], "shipping")
        two = report._focus(dict(profile(), growth_edge=[]), {"shipping": 7.0, "direction": None, "craft": 3.0,
                                                              "user_sense": None, "foresight": None})
        self.assertEqual(two["lows"], ["craft"])
        self.assertEqual(report._focus(profile(), {a: None for a in AXES})["step"], None)

    def test_suggestion_without_a_short_prompt_borrows_the_rubric_example(self):
        prof = dict(profile(), growth_edge=[{"axis": "foresight", "title": "When a change is big, plan first",
                                             "advice": "Plan more."}])
        top = self.summary(self.page(prof=prof))
        self.assertIn("When a change is big, plan first", top)
        self.assertIn('<code id="try">', top)

    def test_a_zero_count_never_backs_a_strength(self):
        top = self.summary(self.page(sig=signals(outcome_ship_actions=0, outcome_verified_share=0.2, plan_share=0)))
        self.assertNotIn("0 pushes", top)
        self.assertIn("Foresight 3.0: 0% of your prompts were sent in plan mode.", top)  # still evidence for the lowest

    def test_only_a_when_then_title_reaches_the_first_screen(self):
        prof = dict(profile(), growth_edge=[{"axis": "foresight", "title": "You are impatient about planning",
                                             "advice": 'Say "plan this first, list the files".'}])
        top = self.summary(self.page(prof=prof))
        self.assertNotIn("impatient", top)
        self.assertIn(levels.NEXT_STEP["foresight"][0], top)
        self.assertIn("plan this first, list the files", top)

    def test_habits_say_when_there_is_no_builder_type(self):
        page = self.page(prof=dict(profile(), archetype=None))
        self.assertIn("No builder type yet", page[page.index('id="habits"'):])

    def test_level_follows_the_score_as_shown(self):
        self.assertEqual(levels.level(6.45), "Strong")
        self.assertEqual(levels.level(6.44), "Solid")

    def test_low_confidence_note_and_no_archetype(self):
        sc = [judged("ep-aaaaaaaaaaaa", {a: 5 for a in AXES}, 5)]
        prof = dict(profile(), archetype=None)
        top = self.summary(self.page(sc=sc, prof=prof))
        self.assertIn("Your scores", top)
        self.assertIn("treat as rough", top)

    def test_repeat_run_shows_change_and_progress(self):
        page = self.page(history=[{"label": "2026-11-01", "axes": {a: 5.0 for a in AXES}}])
        self.assertIn("+3.0", self.summary(page))
        self.assertIn("What changed since last time", page)

    def test_nothing_scored(self):
        page = self.page(sc=[{"episode_id": "ep-aaaaaaaaaaaa", "status": "unjudged", "error": "x"}])
        self.assertIn("No episodes have been judged yet", self.summary(page))
        self.assertNotIn("Try next", page)


class Scale(unittest.TestCase):
    def test_scale_text_follows_the_level_cuts(self):
        self.assertEqual(levels.scale_text(),
                         "below 3.5 Starting out, 3.5 to 6.4 Solid, 6.5 to 8.9 Strong and 9 and up Exceptional")
        self.assertEqual(levels.scale_short(), "Starting out 1–3.4 · Solid 3.5–6.4 · Strong 6.5–8.9 · Exceptional 9+")

if __name__ == "__main__":
    unittest.main()
