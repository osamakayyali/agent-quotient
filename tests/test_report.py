import html
import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from aq import public, report
from aq.judge import AXES
from aq.rubric import ARCHETYPES, RUBRIC_VERSION

SECRET = "SECRET-PHRASE"
META = {"rubric_version": RUBRIC_VERSION, "judge_model": "claude", "days_seen": 28, "sampled": False,
        "tool_version": "0.1.0"}


def judged(eid, scores, prompts, reason="steady work"):
    return {
        "episode_id": eid, "status": "judged", "scores": dict(scores),
        "reasons": {a: reason for a in AXES}, "quotes": ["make it work"],
        "prompt_count": prompts, "content_hash": "h" * 64, "rubric_version": RUBRIC_VERSION, "judge": "claude",
    }


def signals(**over):
    sig = {
        "range": ["2026-11-01", "2026-11-28"], "sessions": 12, "prompts": 140,
        "agents": [["claude", 100], ["codex", 40]], "active_days": 18, "busiest_day": [["2026-11-12", 22]],
        "models": [["claude-opus-5-5", 300], ["gpt-5", 40]], "effort": [["high", 200]],
        "hours": [0] * 9 + [10, 20, 15, 5, 8, 12, 14, 18, 10, 6, 4, 3, 2, 1, 0],
        "night_share_22_to_3": 0.01,
        "weekdays": [["Tuesday", 40], ["Monday", 30], ["Friday", 20], ["Sunday", 5]],
        "prompt_words_median": 11, "prompt_under_10_words_share": 0.45, "prompts_with_paste_share": 0.1,
        "permission_modes": [["default", 100], ["plan", 30], ["auto", 10]], "plan_share": 0.214,
        "thanks": 3, "please": 9, "redirect_prompts": 12, "redirect_share": 0.086, "revision_share": 0.12,
        "interrupts": 4, "swear_prompts": 1, "typo_rate": 0.04, "dictated_share": 0.1, "question_share": 0.2,
        "explain_share": 0.03, "repeated_prompts": 2,
        "crash_out": "WHY IS THIS STILL BROKEN " + SECRET, "cryptic": ["fx teh thng " + SECRET],
        "phrases": [["run the tests " + SECRET, 6]],
        "longest_runs": [{"minutes": 48.5, "session": "Session " + SECRET, "started": "2026-11-12T10:00"}],
        "median_run_minutes": 3.2, "peak_parallel_agents": 3, "peak_parallel_at": "2026-11-12T10:20",
        "tool_kinds": [["shell", 400], ["file_edit", 300], ["file_read", 250], ["subagent", 12]],
        "lines_written": 5400, "files_touched": 80,
        "projects": [["~/code/" + SECRET, 100], ["~/code/other", 40]],
    }
    sig.update(over)
    return sig


def profile():
    return {
        "status": "judged", "archetype": ARCHETYPES[0], "secondary": ARCHETYPES[1],
        "patterns": [{"title": "Plans " + SECRET, "summary": "Summary " + SECRET, "quotes": ["q " + SECRET]}],
        "growth_edge": [{"axis": "craft", "title": "Edge " + SECRET, "advice": "Advice " + SECRET}] * 3,
        "questionable_prompts": [{"prompt": "fix it " + SECRET, "reason": "vague " + SECRET}],
    }


def leaky_scores():
    a = judged("ep-aaaaaaaaaaaa", {x: 8 for x in AXES}, 10, reason="reason " + SECRET)
    a["quotes"] = ["quote " + SECRET]
    b = {"episode_id": "ep-bbbbbbbbbbbb", "status": "unjudged", "error": "judge said " + SECRET}
    return [a, b]


class Aggregate(unittest.TestCase):
    def test_weighted_mean(self):
        scores = [judged("ep-1", {a: 8 for a in AXES}, 3), judged("ep-2", {a: 4 for a in AXES}, 1)]
        agg = report.aggregate(scores)
        for axis in AXES:
            self.assertAlmostEqual(agg["axes"][axis], 7.0)
        self.assertEqual(agg["judged"], 2)
        self.assertEqual(agg["unjudged"], 0)

    def test_zero_prompt_episode_counts_once(self):
        scores = [judged("ep-1", {a: 8 for a in AXES}, 0), judged("ep-2", {a: 4 for a in AXES}, 1)]
        self.assertAlmostEqual(report.aggregate(scores)["axes"]["foresight"], 6.0)

    def test_unjudged_excluded_and_counted(self):
        scores = [
            judged("ep-1", {a: 6 for a in AXES}, 5),
            {"episode_id": "ep-2", "status": "unjudged", "error": "timed out"},
            {"episode_id": "ep-3", "status": "unjudged", "error": "bad json"},
        ]
        agg = report.aggregate(scores)
        self.assertEqual(agg["judged"], 1)
        self.assertEqual(agg["unjudged"], 2)
        self.assertEqual(agg["axes"]["direction"], 6.0)

    def test_no_episodes_gives_null_axes(self):
        agg = report.aggregate([])
        self.assertEqual(agg, {"axes": {a: None for a in AXES}, "judged": 0, "unjudged": 0})


class Outputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, sig=None, scores=None, prof=None, meta=None):
        paths = report.write_outputs(self.out, signals() if sig is None else sig,
                                     leaky_scores() if scores is None else scores,
                                     profile() if prof is None else prof, META if meta is None else meta)
        return {k: p.read_text(encoding="utf-8") for k, p in paths.items()}

    def test_writes_four_files(self):
        paths = report.write_outputs(self.out, signals(), leaky_scores(), profile(), META)
        self.assertEqual({p.name for p in paths.values()}, {"report.html", "scores.json", "share.svg", "aq-badge.svg"})
        self.assertEqual(set(paths), {"report", "scores", "share", "badge"})

    def test_scores_json_has_no_prompt_text(self):
        files = self.write()
        self.assertNotIn(SECRET, files["scores"])
        self.assertNotIn(SECRET, files["share"])
        self.assertNotIn(SECRET, files["badge"])
        self.assertNotIn(SECRET, public.share_post(json.loads(files["scores"])))
        self.assertNotIn("SECRET", files["scores"])
        data = json.loads(files["scores"])
        self.assertEqual(data["archetype"], ARCHETYPES[0])
        self.assertEqual(data["secondary"], ARCHETYPES[1])
        self.assertEqual(data["axes"]["foresight"], 8.0)
        self.assertEqual(data["episodes"], {"judged": 1, "unjudged": 1, "sampled": False})
        for key in ("crash_out", "cryptic", "phrases", "projects", "longest_runs"):
            self.assertNotIn(key, data["signals"])
        self.assertEqual(data["signals"]["longest_run_minutes"], 48.5)
        for ep in data["episode_scores"]:
            self.assertFalse({"reasons", "quotes", "error"} & set(ep))

    def test_report_escapes_prompt_text(self):
        sig = signals(crash_out="<script>alert(1)</script> FIX IT NOW " + SECRET)
        prof = profile()
        prof["patterns"][0]["quotes"] = ["<img src=x onerror=alert(1)> " + SECRET]
        html = self.write(sig=sig, prof=prof)["report"]
        self.assertIn(SECRET, html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x", html)

    def test_report_redacts_secrets_again(self):
        key = "sk-ant-" + "a" * 30
        prof = profile()
        prof["questionable_prompts"] = [{"prompt": "use " + key, "reason": "pasted a key"}]
        html = self.write(prof=prof)["report"]
        self.assertNotIn(key, html)
        self.assertIn("[REDACTED:anthropic_key]", html)

    def test_archetype_outside_rubric_is_dropped(self):
        prof = profile()
        prof["archetype"] = "The " + SECRET
        files = self.write(prof=prof)
        self.assertIsNone(json.loads(files["scores"])["archetype"])
        self.assertNotIn(SECRET, files["share"])

    def test_notice_and_invite(self):
        files = self.write()
        self.assertIn(report.NOTICE, files["report"])
        self.assertIn(public.INVITE, files["share"])
        self.assertIn(public.MADE_WITH, files["share"])
        self.assertEqual(json.loads(files["scores"])["notice"], report.NOTICE)

    def test_share_kit_carries_no_prompt_text(self):
        files = self.write()
        self.assertNotIn(SECRET, files["badge"])
        ET.fromstring(files["badge"])
        data = json.loads(files["scores"])
        post = public.share_post(data)
        self.assertNotIn(SECRET, post)
        self.assertIn(public.INVITE, post)
        self.assertIn(html.escape(post, quote=False).split("\n")[0], files["report"])
        self.assertIn("aq-badge.svg", files["report"])
        self.assertIn("Share your AQ", files["report"])

    def test_share_post_without_scores(self):
        empty = public.public_scores({}, [], {}, {})
        self.assertIn(public.INVITE, public.share_post(empty))
        ET.fromstring(public.badge_svg(empty))

    def test_report_is_self_contained(self):
        html = self.write()["report"]
        self.assertIsNone(re.search(r"""(src|href)=["']?(https?:)?//""", html))
        self.assertNotIn("@import", html)
        self.assertNotIn("url(http", html)
        self.assertIn("prefers-color-scheme: dark", html)

    def test_report_shows_meta(self):
        html = self.write()["report"]
        for text in (RUBRIC_VERSION, "0.1.0", "28 days", "1 scored", "1 could not be scored"):
            self.assertIn(text, html)

    def test_report_renders_with_zero_episodes(self):
        files = self.write(scores=[], prof={"status": "unjudged", "error": "no judged episodes " + SECRET})
        self.assertIn("No episodes have been judged yet", files["report"])
        self.assertIn(report.NOTICE, files["report"])
        data = json.loads(files["scores"])
        self.assertEqual(data["axes"], {a: None for a in AXES})
        self.assertEqual(data["episodes"]["judged"], 0)
        self.assertIsNone(data["archetype"])
        self.assertNotIn(SECRET, files["share"])
        self.assertNotIn(SECRET, files["scores"])
        self.assertIn("<svg", files["share"])

    def test_sparse_signals_still_render(self):
        sig = {
            "range": None, "sessions": 0, "prompts": 0, "agents": [], "active_days": 0, "busiest_day": [],
            "models": [], "effort": [], "hours": [0] * 24, "weekdays": [], "typo_rate": None,
            "crash_out": None, "cryptic": [], "phrases": [], "longest_runs": [], "tool_kinds": [],
            "projects": [], "lines_written": 0, "files_touched": 0, "peak_parallel_agents": 0,
        }
        files = self.write(sig=sig, scores=[], prof={})
        self.assertIn(report.NOTICE, files["report"])
        self.assertIn("<svg", files["share"])

    def test_signal_allowlist_rejects_odd_labels(self):
        sig = signals(models=[["claude-opus-5-5", 3], ["say " + SECRET + " now", 1]],
                      weekdays=[["Monday", 3], [SECRET, 1]], tool_kinds=[["shell", 3], [SECRET, 1]],
                      prompts="140 " + SECRET)
        data = json.loads(self.write(sig=sig)["scores"])
        self.assertEqual(data["signals"]["models"], [["claude-opus-5-5", 3]])
        self.assertEqual(data["signals"]["weekdays"], [["Monday", 3]])
        self.assertEqual(data["signals"]["tool_kinds"], [["shell", 3]])
        self.assertIsNone(data["signals"]["prompts"])

    def test_share_svg_parses(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(self.write()["share"])
        self.assertEqual(root.get("viewBox"), "0 0 1200 630")


class RoundTwoPolish(unittest.TestCase):
    def test_scores_json_has_no_content_hash(self):
        from aq import public
        out = public.public_scores(signals(), [judged("ep-1", {a: 5 for a in AXES}, 2)], profile(), META)
        self.assertNotIn("content_hash", out["episode_scores"][0])

    def test_model_label_that_redacts_is_dropped(self):
        from aq import public
        sig = dict(signals(), models=[["claude-opus-4", 3], ["sk-ant-api03-abcdefghijklmnop0123456789", 2]])
        self.assertEqual(public.public_signals(sig)["models"], [["claude-opus-4", 3]])

    def test_pct_ignores_non_numbers(self):
        self.assertEqual(report._pct("lots"), "0%")
        self.assertEqual(report._pct(0.5), "50%")

    def test_clip_cuts_at_word_boundary(self):
        out = report._clip("one two three four", 10)
        self.assertEqual(out, "one two…")
        self.assertEqual(report._clip("short", 10), "short")


if __name__ == "__main__":
    unittest.main()
