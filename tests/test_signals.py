import json
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

from aq.model import Event, Prompt, Session, ToolCall
from aq.signals import compute_signals

UTC = timezone.utc
BASE = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


def prompt(sid, ts, text, mode="auto"):
    return Prompt("%s-%s" % (sid, ts.isoformat()), sid, ts, text, text, mode, False)


def session(sid, agent="claude", prompts=(), events=()):
    s = Session(id=sid, agent=agent, cwd="/work/" + sid)
    s.prompts = list(prompts)
    s.events = [Event(sid, ts, kind) for ts, kind in events]
    return s


class PreReleaseFixes(unittest.TestCase):
    def test_no_tz_uses_local_rules_for_each_timestamp(self):
        times = [datetime(2026, 1, 15, 22, 30, tzinfo=UTC), datetime(2026, 7, 15, 22, 30, tzinfo=UTC)]
        s = session("a", prompts=[prompt("a", t, "hello there") for t in times])
        expected = sum(1 for t in times if t.astimezone().hour >= 22 or t.astimezone().hour < 3) / 2
        self.assertAlmostEqual(compute_signals([s], None)["night_share_22_to_3"], expected)

    def test_cryptic_leaves_out_prompts_without_typos(self):
        s = session("a", prompts=[prompt("a", BASE, "please update the page with the install steps")])
        self.assertEqual(compute_signals([s], UTC)["cryptic"], [])

    def test_crash_out_is_redacted_before_it_is_cut(self):
        key = "sk-ant-api03-" + "A" * 40
        text = "WHY IS THIS STILL BROKEN " * 11 + key
        s = session("a", prompts=[prompt("a", BASE, text)])
        crash = compute_signals([s], UTC)["crash_out"]
        self.assertNotIn("sk-ant-api03-AAAA", crash)

    def test_home_is_hidden_only_as_a_whole_folder(self):
        a = session("a", prompts=[prompt("a", BASE, "hi")])
        b = session("b", prompts=[prompt("b", BASE + timedelta(minutes=1), "hi")])
        a.cwd, b.cwd = "/Users/sam/app", "/Users/samuel/app"
        with mock.patch("aq.signals.os.path.expanduser", return_value="/Users/sam"):
            projects = dict(compute_signals([a, b], UTC)["projects"])
        self.assertIn("~/app", projects)
        self.assertIn("/Users/samuel/app", projects)


class SignalTests(unittest.TestCase):
    def test_plan_share(self):
        s = session("a", prompts=[
            prompt("a", BASE, "plan it", "plan"),
            prompt("a", BASE + timedelta(minutes=1), "go", "auto"),
            prompt("a", BASE + timedelta(minutes=2), "go on", "auto"),
            prompt("a", BASE + timedelta(minutes=3), "ship", "default"),
        ])
        sig = compute_signals([s], UTC)
        self.assertEqual(sig["plan_share"], 0.25)
        self.assertEqual(dict(sig["permission_modes"])["auto"], 2)

    def test_night_share(self):
        times = [datetime(2026, 11, 2, 23, 0, tzinfo=UTC), datetime(2026, 11, 3, 1, 0, tzinfo=UTC),
                 datetime(2026, 11, 3, 21, 59, tzinfo=UTC)]
        s = session("a", prompts=[prompt("a", t, "hello there") for t in times])
        self.assertAlmostEqual(compute_signals([s], UTC)["night_share_22_to_3"], 0.667)

    def test_night_share_uses_tz_argument(self):
        s = session("a", prompts=[prompt("a", datetime(2026, 11, 2, 23, 0, tzinfo=UTC), "hello")])
        self.assertEqual(compute_signals([s], UTC)["night_share_22_to_3"], 1.0)
        self.assertEqual(compute_signals([s], timezone(timedelta(hours=3)))["night_share_22_to_3"], 1.0)
        self.assertEqual(compute_signals([s], timezone(timedelta(hours=9)))["night_share_22_to_3"], 0)

    def test_run_ends_after_10_min_idle(self):
        evs = [(BASE, "human"), (BASE + timedelta(minutes=4), "assistant"),
               (BASE + timedelta(minutes=20), "assistant")]
        s = session("a", prompts=[prompt("a", BASE, "go")], events=evs)
        sig = compute_signals([s], UTC)
        self.assertEqual(sig["longest_runs"][0]["minutes"], 4.0)
        self.assertEqual(sig["median_run_minutes"], 4.0)

    def test_peak_parallel(self):
        a = session("a", prompts=[prompt("a", BASE, "go")],
                    events=[(BASE, "human"), (BASE + timedelta(minutes=6), "assistant")])
        b = session("b", prompts=[prompt("b", BASE, "go")],
                    events=[(BASE + timedelta(minutes=2), "human"), (BASE + timedelta(minutes=8), "assistant")])
        c = session("c", prompts=[prompt("c", BASE, "go")],
                    events=[(BASE + timedelta(minutes=30), "human"), (BASE + timedelta(minutes=32), "assistant")])
        self.assertEqual(compute_signals([a, b, c], UTC)["peak_parallel_agents"], 2)
        self.assertEqual(compute_signals([a, c], UTC)["peak_parallel_agents"], 1)

    def test_duplicate_events_are_collapsed(self):
        evs = [(BASE, "human"), (BASE + timedelta(minutes=3), "assistant"), (BASE + timedelta(minutes=3), "assistant")]
        s = session("a", prompts=[prompt("a", BASE, "go")], events=evs)
        self.assertEqual(compute_signals([s], UTC)["longest_runs"][0]["minutes"], 3.0)

    def test_steering_and_revision(self):
        texts = ["no stop that is wrong", "shorter please", "build the thing", "make it blue"]
        s = session("a", prompts=[prompt("a", BASE + timedelta(minutes=i), t) for i, t in enumerate(texts)])
        sig = compute_signals([s], UTC)
        self.assertEqual(sig["steering_share"], 0.25)
        self.assertEqual(sig["revision_share"], 0.75)
        self.assertEqual(sig["please"], 1)

    def test_mixed_agents_counted(self):
        a = session("a", "claude", prompts=[prompt("a", BASE, "hi"), prompt("a", BASE + timedelta(minutes=1), "yo")])
        b = session("b", "codex", prompts=[prompt("b", BASE, "hey")])
        a.tools = [ToolCall("a", BASE, "Edit", "file_edit", 3, "x.py"), ToolCall("a", BASE, "Bash", "shell")]
        b.tools = [ToolCall("b", BASE, "apply_patch", "file_edit", 2, "y.py"), ToolCall("b", BASE, "exec_command", "shell")]
        a.interrupts, b.interrupts = 1, 2
        sig = compute_signals([a, b], UTC)
        self.assertEqual(dict(sig["agents"]), {"claude": 2, "codex": 1})
        self.assertEqual(dict(sig["tool_kinds"]), {"file_edit": 2, "shell": 2})
        self.assertEqual(sig["lines_written"], 5)
        self.assertEqual(sig["files_touched"], 2)
        self.assertEqual(sig["interrupts"], 3)
        self.assertEqual(sig["sessions"], 2)

    def test_empty_and_json_serialisable(self):
        sig = compute_signals([], UTC)
        self.assertEqual(sig["prompts"], 0)
        self.assertIsNone(sig["range"])
        s = session("a", prompts=[prompt("a", BASE, "Please explain teh thing?")],
                    events=[(BASE, "human"), (BASE + timedelta(minutes=1), "assistant")])
        s.models["m"] += 1
        json.dumps(compute_signals([s], UTC))


if __name__ == "__main__":
    unittest.main()
