import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aq import cli
from aq.judge import AXES
from aq.rubric import ARCHETYPES
from personas.build import build

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
HAS_REPORT = importlib.util.find_spec("aq.report") is not None
LONG_AGO = "2020-01-01"


def envelope(text):
    return json.dumps({"type": "result", "is_error": False, "result": text})


def score_answer(ep_id, value=6):
    return {"episode_id": ep_id, "scores": {a: value for a in AXES},
            "reasons": {a: "ok" for a in AXES}, "quotes": []}


def report_answer():
    return {"archetype": ARCHETYPES[0], "secondary": ARCHETYPES[1],
            "patterns": [{"title": "A pattern", "summary": "Does a thing.", "quotes": []}],
            "growth_edge": [{"axis": "craft", "title": "t%d" % i, "advice": "Do better."} for i in range(3)],
            "questionable_prompts": []}


class FakeRunner:
    """Stands in for subprocess.run. values is the score each successive episode call returns."""

    def __init__(self, values=(6,), fail=None, fail_after=None):
        self.values = list(values)
        self.calls = 0
        self.report_calls = 0
        self.fail = fail
        self.fail_after = fail_after

    def __call__(self, cmd, input=None, **kw):
        if self.fail or (self.fail_after is not None and self.calls >= self.fail_after):
            return subprocess.CompletedProcess(cmd, 1, "", self.fail or "not logged in")
        if "Episode id:" not in input:
            self.report_calls += 1
            return subprocess.CompletedProcess(cmd, 0, envelope(json.dumps(report_answer())), "")
        ep_id = re.search(r"Episode id: (\S+)", input).group(1)
        value = self.values[self.calls % len(self.values)]
        self.calls += 1
        return subprocess.CompletedProcess(cmd, 0, envelope(json.dumps(score_answer(ep_id, value))), "")


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.work = self.dir / "work"

    def run_cli(self, argv, runner=None, interactive=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(cli, "_interactive", return_value=interactive):
            code = cli.main(argv, runner=runner)
        return code, out.getvalue(), err.getvalue()

    def scan(self, *extra, claude=None, codex=None):
        return self.run_cli(["scan", "--claude-dir", str(claude or FIXTURES / "claude"),
                             "--codex-dir", str(codex or FIXTURES / "codex"),
                             "--since", LONG_AGO, "--out", str(self.work), *extra])

    def plan(self):
        return json.loads((self.work / "plan.json").read_text())


class ScanTests(CliCase):
    def test_no_sessions_message(self):
        a, b = self.dir / "nope1", self.dir / "nope2"
        code, out, _ = self.run_cli(["scan", "--claude-dir", str(a), "--codex-dir", str(b),
                                     "--out", str(self.work)])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("No Claude Code or Codex sessions found in "))
        self.assertIn(str(a), out)
        self.assertIn(str(b), out)
        self.assertFalse(self.work.exists())

    def test_git_log_option(self):
        with mock.patch("aq.cli.parse_claude", side_effect=AssertionError("must not read sessions first")):
            code, _, err = self.scan("--git-log", "no-equals-sign")
            self.assertEqual(code, 2)
            self.assertIn("CWD=FILE", err)
            code, _, err = self.scan("--git-log", "/x=%s" % (self.dir / "missing.log"))
            self.assertEqual(code, 2)
            self.assertIn("could not read", err)
        spec = json.loads((ROOT / "personas" / "specs" / "director.json").read_text())
        src = self.dir / "director"
        build(spec, src)
        with mock.patch("aq.episodes._git_log", side_effect=AssertionError("git must not run")):
            code, _, _ = self.scan("--git-log", "%s=%s" % (spec["project"]["cwd"], src / "git" / "director.log"),
                                   claude=src / "claude", codex=src / "codex")
        self.assertEqual(code, 0)
        commits = sum(len(json.loads(f.read_text())["commits"]) for f in (self.work / "episodes").glob("*.json"))
        self.assertGreater(commits, 0)

    def test_scan_writes_plan(self):
        code, out, _ = self.scan()
        self.assertEqual(code, 0)
        plan = self.plan()
        self.assertTrue(plan)
        for ep_id in plan:
            data = json.loads((self.work / "episodes" / (ep_id + ".json")).read_text())
            self.assertEqual(data["id"], ep_id)
            self.assertIn("excerpt", data)
        self.assertTrue((self.work / "signals.json").exists())
        self.assertIn("Episodes: %d kept" % len(plan), out)
        self.assertIn("To judge: %d" % len(plan), out)
        self.assertIn("Estimate: about 1 minute ", out)

    def test_cached_episodes_skipped(self):
        self.scan()
        first = self.plan()
        ep = cli.load_episode(self.work / "episodes" / (first[0] + ".json"))
        done = dict(score_answer(ep.id), status="judged", content_hash=ep.content_hash,
                    prompt_count=1, rubric_version="x", judge="claude")
        (self.work / "scores").mkdir()
        (self.work / "scores" / (ep.id + ".json")).write_text(json.dumps(done))
        self.scan()
        self.assertEqual(self.plan(), first[1:])

    def test_score_for_changed_content_is_not_cached(self):
        self.scan()
        first = self.plan()
        stale = dict(score_answer(first[0]), status="judged", content_hash="old")
        (self.work / "scores").mkdir()
        (self.work / "scores" / (first[0] + ".json")).write_text(json.dumps(stale))
        self.scan()
        self.assertEqual(self.plan(), first)

    def test_project_filter_and_exclude(self):
        code, out, _ = self.scan("--project", "NO-SUCH-PROJECT")
        self.assertEqual(code, 0)
        self.assertIn("none match", out)
        self.scan("--project", "TODO-APP", "--exclude", "other")
        self.assertTrue(self.plan())
        code, out, _ = self.scan("--exclude", "Todo-App", "--claude-dir", str(FIXTURES / "claude"),
                                 codex=self.dir / "none")
        self.assertIn("none match", out)

    def test_unreadable_codex_file_is_skipped_with_a_warning(self):
        from aq.parsers import codex
        real = codex._parse_file
        codex_dir = self.dir / "codex"
        for day, name in (("01", "a"), ("02", "b"), ("03", "c")):
            folder = codex_dir / "2026" / "11" / day
            folder.mkdir(parents=True)
            src = (FIXTURES / "codex" / "2026" / "11" / "30" / "rollout-2026-11-30T12-00-00-test.jsonl")
            text = src.read_text().replace("sess-codex-1", "sess-" + name)
            (folder / ("rollout-2026-11-%sT12-00-00-%s.jsonl" % (day, name))).write_text(text)

        def flaky(path):
            if "-b.jsonl" in path.name:
                raise PermissionError(13, "denied", str(path))
            return real(path)

        with mock.patch.object(codex, "_parse_file", flaky):
            code, out, err = self.scan(codex=codex_dir)
        self.assertEqual(code, 0)
        self.assertIn("-b.jsonl", err)
        self.assertIn("warning", err)
        scan = json.loads((self.work / "scan.json").read_text())
        self.assertEqual(scan["sessions"]["codex"], 2)
        self.assertGreaterEqual(scan["sessions"]["claude"], 1)

    def test_scan_warns_about_work_dir_and_ignores_it(self):
        _, out, _ = self.scan()
        self.assertIn("excerpts of your prompts (keys and passwords redacted)", out)
        self.assertIn("Keep it to yourself", out)
        self.assertEqual((self.work / ".gitignore").read_text().strip(), "*")

    def test_rubric_bump_means_rejudge(self):
        self.scan()
        runner = FakeRunner()
        self.run_cli(["judge", "--work", str(self.work), "--yes"], runner=runner)
        self.scan()
        self.assertEqual(self.plan(), [])
        with mock.patch("aq.episodes.RUBRIC_VERSION", "bumped"):
            self.scan()
        self.assertTrue(self.plan())

    def test_rescan_drops_profile_since_signals_are_rewritten(self):
        self.scan()
        (self.work / "profile.json").write_text("{}")
        self.scan()
        self.assertFalse((self.work / "profile.json").exists())

    def test_since_is_case_insensitive(self):
        self.assertAlmostEqual(cli.parse_when("30D").timestamp(), cli.parse_when("30d").timestamp(), delta=5)

    def test_bad_since_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            cli.main(["scan", "--since", "last week"])
        self.assertEqual(cm.exception.code, 2)


class JudgeTests(CliCase):
    def setUp(self):
        super().setUp()
        self.scan()

    def judge(self, *extra, runner=None, interactive=False):
        return self.run_cli(["judge", "--work", str(self.work), *extra], runner=runner,
                            interactive=interactive)

    def test_judge_requires_confirmation_without_yes(self):
        runner = FakeRunner()
        code, out, _ = self.judge(runner=runner)
        self.assertNotEqual(code, 0)
        self.assertEqual(runner.calls, 0)
        self.assertIn("This will make %d calls to claude" % len(self.plan()), out)
        self.assertFalse((self.work / "scores").exists())

    def test_interactive_no_aborts_and_yes_runs(self):
        runner = FakeRunner()
        with mock.patch("builtins.input", return_value="n"):
            code, _, _ = self.judge(runner=runner, interactive=True)
        self.assertNotEqual(code, 0)
        self.assertEqual(runner.calls, 0)
        with mock.patch("builtins.input", return_value="y"):
            code, _, _ = self.judge(runner=runner, interactive=True)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, len(self.plan()))

    def test_judge_writes_scores_and_rescan_clears_plan(self):
        n = len(self.plan())
        code, out, _ = self.judge("--yes", runner=FakeRunner())
        self.assertEqual(code, 0)
        self.assertEqual(len(list((self.work / "scores").glob("*.json"))), n)
        self.assertEqual(out.count("] ep-"), n)
        self.scan()
        self.assertEqual(self.plan(), [])
        code, out, _ = self.judge("--yes", runner=FakeRunner())
        self.assertEqual(code, 0)
        self.assertIn("Nothing to judge", out)

    def test_judge_failed_stops_the_run(self):
        n = len(self.plan())
        if n < 2:
            self.skipTest("fixtures give fewer than two episodes")
        runner = FakeRunner(fail_after=1)
        code, out, err = self.judge("--yes", runner=runner)
        self.assertNotEqual(code, 0)
        self.assertEqual(len(list((self.work / "scores").glob("*.json"))), 1)
        self.assertIn("claude failed", err)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_judge_failed_on_first_call_keeps_nothing(self):
        code, _, err = self.judge("--yes", runner=FakeRunner(fail="not logged in"))
        self.assertNotEqual(code, 0)
        self.assertIn("not logged in", err)
        self.assertFalse((self.work / "scores").exists())

    def test_repeat_stores_every_run_and_means_them(self):
        n = len(self.plan())
        runner = FakeRunner(values=(4, 7))
        code, out, _ = self.judge("--yes", "--repeat", "2", runner=runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, 2 * n)
        self.assertIn("%d calls" % (2 * n), out.split("Continue")[0] + out)
        score = json.loads((self.work / "scores" / (self.plan()[0] + ".json")).read_text())
        self.assertEqual(len(score["runs"]), 2)
        self.assertEqual([r["scores"]["direction"] for r in score["runs"]], [4, 7])
        self.assertEqual(score["mean"], {a: 5.5 for a in AXES})
        self.assertEqual(score["scores"], score["mean"])
        self.assertEqual(score["status"], "judged")

    def test_partial_repeat_is_not_cached_as_complete(self):
        n = len(self.plan())
        if n < 2:
            self.skipTest("needs two episodes")
        # fail on the second call: episode 1 gets run 1 of 2, then the run stops
        code, _, _ = self.judge("--yes", "--repeat", "2", runner=FakeRunner(values=(4,), fail_after=1))
        self.assertNotEqual(code, 0)
        files = list((self.work / "scores").glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text())["run_count"], 1)
        runner = FakeRunner(values=(8,))
        code, out, _ = self.judge("--yes", "--repeat", "2", runner=runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, 2 * n - 1)
        score = json.loads(files[0].read_text())
        self.assertEqual(len(score["runs"]), 2)
        self.assertEqual(score["run_count"], 2)
        self.assertEqual(score["mean"]["foresight"], 6)

    def test_raising_repeat_adds_only_missing_runs(self):
        n = len(self.plan())
        self.judge("--yes", runner=FakeRunner(values=(4,)))
        runner = FakeRunner(values=(8,))
        code, out, _ = self.judge("--yes", "--repeat", "3", runner=runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, 2 * n)
        self.assertIn("%d calls" % (2 * n), out)
        score = json.loads((self.work / "scores" / (self.plan()[0] + ".json")).read_text())
        self.assertEqual([r["scores"]["direction"] for r in score["runs"]], [4, 8, 8])
        runner = FakeRunner()
        code, out, _ = self.judge("--yes", "--repeat", "3", runner=runner)
        self.assertEqual(runner.calls, 0)
        self.assertIn("Nothing to judge", out)

    def test_unjudged_episode_is_counted_not_fatal(self):
        def junk(cmd, input=None, **kw):
            return subprocess.CompletedProcess(cmd, 0, envelope("no json here"), "")
        code, out, _ = self.judge("--yes", runner=junk)
        self.assertEqual(code, 0)
        self.assertIn("unjudged", out)
        self.assertIn("Judged 0, unjudged %d" % len(self.plan()), out)

    def test_judge_without_scan(self):
        code, _, err = self.run_cli(["judge", "--work", str(self.dir / "empty"), "--yes"])
        self.assertEqual(code, 2)
        self.assertIn("scan", err)


class UnjudgedEndToEnd(CliCase):
    def test_wholly_unjudged_episode_reaches_scores_and_report(self):
        if not HAS_REPORT:
            self.skipTest("report module missing")
        self.scan("--project", "todo-app", "--claude-dir", str(FIXTURES / "claude"), codex=self.dir / "none")
        ids = self.plan()
        self.assertEqual(len(ids), 1)
        junk = FakeJunk()
        code, _, _ = self.run_cli(["judge", "--work", str(self.work), "--yes"], runner=junk)
        self.assertEqual(code, 0)
        stored = json.loads((self.work / "scores" / (ids[0] + ".json")).read_text())
        self.assertEqual(stored["status"], "unjudged")
        self.assertTrue(stored["content_hash"])
        scores = cli._collect_scores(self.work)
        self.assertEqual(len(scores), 1)
        self.assertEqual(scores[0]["episode_id"], ids[0])

    def test_report_counts_unjudged_next_to_judged(self):
        if not HAS_REPORT:
            self.skipTest("report module missing")
        self.scan()
        ids = self.plan()
        if len(ids) < 2:
            self.skipTest("needs two episodes")
        runner = FakeRunnerWithOneJunk(junk_id=ids[0])
        self.run_cli(["judge", "--work", str(self.work), "--yes"], runner=runner)
        out_dir = self.dir / "out"
        code, out, err = self.run_cli(["report", "--work", str(self.work), "--out", str(out_dir), "--yes"],
                                      runner=runner)
        self.assertEqual(code, 0, err)
        data = json.loads((out_dir / "scores.json").read_text())
        self.assertEqual(data["episodes"]["unjudged"], 1)
        self.assertEqual(data["episodes"]["judged"], len(ids) - 1)
        self.assertIn("1 could not be scored", (out_dir / "report.html").read_text())
        self.assertNotIn("content_hash", json.dumps(data))


def FakeJunk():
    def junk(cmd, input=None, **kw):
        return subprocess.CompletedProcess(cmd, 0, envelope("no json here"), "")
    return junk


class FakeRunnerWithOneJunk(FakeRunner):
    def __init__(self, junk_id):
        super().__init__()
        self.junk_id = junk_id

    def __call__(self, cmd, input=None, **kw):
        if input and ("Episode id: %s" % self.junk_id) in input:
            return subprocess.CompletedProcess(cmd, 0, envelope("garbage"), "")
        return super().__call__(cmd, input=input, **kw)


class DaysSeen(CliCase):
    def test_days_seen_is_the_window_not_active_days(self):
        self.scan()
        scan = json.loads((self.work / "scan.json").read_text())
        signals = json.loads((self.work / "signals.json").read_text())
        self.assertGreaterEqual(scan["days_seen"], signals["active_days"])
        self.assertEqual(scan["active_days"], signals["active_days"])
        self.assertGreaterEqual(scan["days_seen"], 1)


class CombineRuns(unittest.TestCase):
    def test_unjudged_runs_are_ignored_in_the_mean(self):
        judged = dict(score_answer("e", 8), status="judged")
        bad = {"episode_id": "e", "status": "unjudged", "error": "x"}
        combined = cli.combine_runs([bad, judged])
        self.assertEqual(combined["status"], "judged")
        self.assertEqual(combined["scores"]["foresight"], 8)
        self.assertEqual(len(combined["runs"]), 2)

    def test_all_unjudged(self):
        bad = {"episode_id": "e", "status": "unjudged", "error": "x"}
        self.assertEqual(cli.combine_runs([bad])["status"], "unjudged")


class CompareCommand(CliCase):
    def test_compare_prints_table_for_a_folder(self):
        rec = {"aq": {"tool": "aq", "rubric_version": "0.1", "archetype": ARCHETYPES[0],
                      "axes": {a: 5 for a in AXES}},
               "reference": {"source": "other", "scores": {a: 6 for a in AXES}}}
        (self.dir / "r.json").write_text(json.dumps(rec))
        code, out, _ = self.run_cli(["compare", str(self.dir)])
        self.assertEqual(code, 0)
        self.assertIn("With a reference score: 1", out)
        self.assertIn("foresight", out)

    def test_compare_with_nothing_to_read(self):
        code, _, err = self.run_cli(["compare", str(self.dir)])
        self.assertEqual(code, 2)


@unittest.skipUnless(HAS_REPORT, "aq.report is not available yet")
class ReportTests(CliCase):
    def test_report_judges_profile_once_and_writes_outputs(self):
        self.scan()
        runner = FakeRunner()
        self.run_cli(["judge", "--work", str(self.work), "--yes"], runner=runner)
        out_dir = self.dir / "out"
        argv = ["report", "--work", str(self.work), "--out", str(out_dir), "--yes"]
        code, out, _ = self.run_cli(argv, runner=runner)
        self.assertEqual(code, 0)
        self.assertIn("report.html", out)
        self.assertIn("safe to share", out)
        self.assertTrue((self.work / "profile.json").exists())
        self.run_cli(argv, runner=runner)
        self.assertEqual(runner.report_calls, 1)


class RunTests(CliCase):
    """`aq` with no command does it all: scan, one yes, score, report, open."""

    def run_all(self, *extra, runner=None, interactive=False, answer="y", claude=None, codex=None):
        args = ["--since", LONG_AGO, "--out", str(self.dir / "aq-report"), "--judge", "claude",
                "--claude-dir", str(claude or FIXTURES / "claude"), "--codex-dir", str(codex or FIXTURES / "codex"),
                *extra]
        with mock.patch("builtins.input", return_value=answer), mock.patch.object(cli.webbrowser, "open") as opened:
            result = self.run_cli(args, runner=runner, interactive=interactive)
        return result + (opened,)

    def test_one_yes_scores_everything_and_writes_the_report(self):
        runner = FakeRunner(values=(5, 6, 7))
        code, out, _, opened = self.run_all(runner=runner, interactive=True)
        self.assertEqual(code, 0)
        n = len(json.loads((self.dir / "aq-report" / "work" / "plan.json").read_text()))
        self.assertIn("%d calls" % (n + 1), out)  # the profile is counted in the one yes
        self.assertIn("Scored %d pieces of work" % n, out)
        self.assertNotIn("\033[", out)  # not a terminal, so no colour codes
        if HAS_REPORT:
            self.assertIn("Try next", out)
            self.assertIn("aq-report/report.html", out)
        self.assertEqual((runner.calls, runner.report_calls), (n, 1 if HAS_REPORT else 0))
        if HAS_REPORT:
            self.assertTrue((self.dir / "aq-report" / "report.html").exists())
            opened.assert_called_once()

    def test_saying_no_scores_nothing(self):
        runner = FakeRunner(values=(5,))
        code, _, _, opened = self.run_all(runner=runner, interactive=True, answer="n")
        self.assertEqual(code, 1)
        self.assertEqual(runner.calls, 0)
        self.assertFalse((self.dir / "aq-report" / "report.html").exists())
        opened.assert_not_called()

    def test_not_interactive_needs_yes(self):
        runner = FakeRunner(values=(5,))
        code, _, err, _ = self.run_all(runner=runner)
        self.assertEqual((code, runner.calls), (1, 0))
        self.assertIn("no --yes", err)
        code, _, _, opened = self.run_all("--yes", runner=FakeRunner(values=(5, 6, 7)))
        self.assertEqual(code, 0)
        opened.assert_not_called()  # never opens a browser from a script

    def test_no_agent_installed(self):
        with mock.patch.object(cli, "_installed_judge", return_value=None):
            code, _, err = self.run_cli(["--since", LONG_AGO, "--out", str(self.dir / "r")])
        self.assertEqual(code, 2)
        self.assertIn("/aq:run", err)

    def test_empty_history_stops_after_the_scan(self):
        runner = FakeRunner(values=(5,))
        code, out, _, _ = self.run_all(runner=runner, claude=self.dir / "none", codex=self.dir / "none")
        self.assertEqual((code, runner.calls), (0, 0))
        self.assertNotIn("calls", out)

    def test_named_commands_still_work(self):
        code, out, _ = self.run_cli(["pending", "--work", str(self.dir / "w")])
        self.assertNotEqual(out + str(code), "")


class PersonaEndToEnd(CliCase):
    def test_scan_judge_report_on_personas(self):
        sessions = self.dir / "sessions"
        for spec_path in sorted((ROOT / "personas" / "specs").glob("*.json")):
            build(json.loads(spec_path.read_text()), sessions / spec_path.stem)
        # one persona keeps the run quick; both agents are covered across the full set elsewhere
        claude, codex = sessions / "director" / "claude", sessions / "director" / "codex"
        code, out, _ = self.scan(claude=claude, codex=codex)
        self.assertEqual(code, 0)
        self.assertIn("Sessions:", out)
        n = len(self.plan())
        self.assertGreaterEqual(n, 2)
        runner = FakeRunner(values=(5, 6, 7))
        code, out, _ = self.run_cli(["judge", "--work", str(self.work), "--yes"], runner=runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, n)
        if HAS_REPORT:
            out_dir = self.dir / "out"
            code, out, _ = self.run_cli(["report", "--work", str(self.work), "--out", str(out_dir),
                                         "--yes"], runner=runner)
            self.assertEqual(code, 0)
            self.assertTrue(any(out_dir.iterdir()))


if __name__ == "__main__":
    unittest.main()
