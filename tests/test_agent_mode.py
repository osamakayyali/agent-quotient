"""The agent path: the user's own Claude Code or Codex session scores episodes through
`pending`, `prompt` and `submit`, with no headless judge calls."""
import json
import unittest
from pathlib import Path
from unittest import mock

from aq.judge import JUDGE_MARKER
from tests.test_cli import HAS_REPORT, CliCase, report_answer, score_answer


class AgentMode(CliCase):
    def setUp(self):
        super().setUp()
        self.scan()
        self.ids = json.loads((self.work / "plan.json").read_text())
        self.assertTrue(self.ids)

    def answer_file(self, obj, name="answer.json"):
        path = self.dir / name
        path.write_text(json.dumps(obj) if not isinstance(obj, str) else obj, encoding="utf-8")
        return str(path)

    def submit(self, ep_id, obj):
        return self.run_cli(["submit", ep_id, "--file", self.answer_file(obj), "--work", str(self.work)])

    def submit_all(self):
        for ep_id in self.ids:
            code, _, err = self.submit(ep_id, score_answer(ep_id))
            self.assertEqual(code, 0, err)

    def test_pending_lists_every_planned_episode(self):
        code, out, _ = self.run_cli(["pending", "--work", str(self.work)])
        self.assertEqual(code, 0)
        self.assertEqual(out.split(), self.ids)

    def test_prompt_prints_the_judge_prompt(self):
        code, out, _ = self.run_cli(["prompt", self.ids[0], "--work", str(self.work)])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(JUDGE_MARKER))
        self.assertIn("Episode id: %s" % self.ids[0], out)

    def test_prompt_for_unknown_episode(self):
        code, _, err = self.run_cli(["prompt", "ep-nope", "--work", str(self.work)])
        self.assertEqual(code, 2)
        self.assertIn("ep-nope", err)

    def test_submit_saves_a_judged_score_and_clears_pending(self):
        ep_id = self.ids[0]
        code, out, err = self.submit(ep_id, score_answer(ep_id, 7))
        self.assertEqual(code, 0, err)
        saved = json.loads((self.work / "scores" / (ep_id + ".json")).read_text())
        self.assertEqual(saved["status"], "judged")
        self.assertEqual(saved["judge"], "agent")
        self.assertEqual(saved["scores"]["foresight"], 7)
        _, pending, _ = self.run_cli(["pending", "--work", str(self.work)])
        self.assertNotIn(ep_id, pending.split())

    def test_submit_accepts_json_wrapped_in_prose(self):
        ep_id = self.ids[0]
        text = "Here is the score:\n```json\n%s\n```" % json.dumps(score_answer(ep_id))
        code, _, err = self.submit(ep_id, text)
        self.assertEqual(code, 0, err)

    def test_bad_submit_is_rejected_with_reasons_and_saves_nothing(self):
        ep_id = self.ids[0]
        bad = score_answer(ep_id)
        bad["scores"]["foresight"] = 11
        code, _, err = self.submit(ep_id, bad)
        self.assertEqual(code, 1)
        self.assertIn("foresight", err)
        self.assertFalse((self.work / "scores" / (ep_id + ".json")).exists())

    def test_submit_for_the_wrong_episode_is_rejected(self):
        code, _, err = self.submit(self.ids[0], score_answer("ep-someoneelse"))
        self.assertEqual(code, 1)
        self.assertIn("ep-someoneelse", err)
        self.assertFalse((self.work / "scores" / (self.ids[0] + ".json")).exists())

    def test_work_path_expands_home(self):
        with mock.patch.dict("os.environ", {"HOME": str(self.dir)}):
            code, _, _ = self.run_cli(["pending", "--work", "~/missing"])
        self.assertEqual(code, 2)
        self.assertFalse(Path("~").exists())

    def test_submit_with_missing_file(self):
        code, _, err = self.run_cli(["submit", self.ids[0], "--file", str(self.dir / "none.json"),
                                     "--work", str(self.work)])
        self.assertEqual(code, 2)
        self.assertIn("none.json", err)

    def test_profile_prompt_needs_judged_episodes(self):
        code, _, err = self.run_cli(["prompt", "--profile", "--work", str(self.work)])
        self.assertEqual(code, 2)
        self.assertIn("pending", err)

    def test_profile_round_trip(self):
        self.submit_all()
        code, out, _ = self.run_cli(["prompt", "--profile", "--work", str(self.work)])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(JUDGE_MARKER))
        code, _, err = self.run_cli(["submit", "--profile", "--file", self.answer_file(report_answer()),
                                     "--work", str(self.work)])
        self.assertEqual(code, 0, err)
        profile = json.loads((self.work / "profile.json").read_text())
        self.assertEqual(profile["status"], "judged")

    def test_profile_drops_fields_the_rubric_does_not_define(self):
        self.submit_all()
        answer = report_answer()
        answer["growth_edge"][0]["apart"] = ""
        answer["extra"] = "x"
        self.run_cli(["submit", "--profile", "--file", self.answer_file(answer), "--work", str(self.work)])
        profile = json.loads((self.work / "profile.json").read_text())
        self.assertNotIn("extra", profile)
        self.assertEqual(set(profile["growth_edge"][0]), {"axis", "title", "advice"})

    def test_bad_profile_is_rejected(self):
        self.submit_all()
        bad = dict(report_answer(), archetype="The Wizard")
        code, _, err = self.run_cli(["submit", "--profile", "--file", self.answer_file(bad),
                                     "--work", str(self.work)])
        self.assertEqual(code, 1)
        self.assertIn("archetype", err)
        self.assertFalse((self.work / "profile.json").exists())

    def test_submit_needs_an_id_or_profile(self):
        code, _, err = self.run_cli(["submit", "--file", self.answer_file({}), "--work", str(self.work)])
        self.assertEqual(code, 2)

    @unittest.skipUnless(HAS_REPORT, "aq.report is not available")
    def test_report_after_agent_scoring_makes_no_judge_calls(self):
        self.submit_all()
        self.run_cli(["submit", "--profile", "--file", self.answer_file(report_answer()),
                      "--work", str(self.work)])

        def no_calls(*a, **kw):
            raise AssertionError("report must not call a judge")

        out_dir = self.dir / "out"
        code, out, err = self.run_cli(["report", "--work", str(self.work), "--out", str(out_dir)],
                                      runner=no_calls)
        self.assertEqual(code, 0, err)
        html = (out_dir / "report.html").read_text()
        self.assertIn("your own agent", html)

    @unittest.skipUnless(HAS_REPORT, "aq.report is not available")
    def test_report_with_agent_scores_and_no_profile_says_what_to_do(self):
        self.submit_all()
        code, _, err = self.run_cli(["report", "--work", str(self.work), "--out", str(self.dir / "out")])
        self.assertEqual(code, 2)
        self.assertIn("prompt --profile", err)


if __name__ == "__main__":
    unittest.main()
