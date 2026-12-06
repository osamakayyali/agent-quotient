import json
import tempfile
import unittest
from datetime import timezone
from pathlib import Path

from aq.parsers.claude import parse_claude
from aq.parsers.codex import parse_codex
from aq.signals import compute_signals
from personas.build import build

SPECS = Path(__file__).resolve().parent.parent / "personas" / "specs"


class PersonaSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sig = {}
        for spec_path in sorted(SPECS.glob("*.json")):
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            out = Path(cls.tmp.name) / spec["id"]
            build(spec, out)
            sessions = parse_claude(out / "claude") + parse_codex(out / "codex")
            cls.sig[spec["id"]] = compute_signals(sessions, timezone.utc)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_failures_reach_the_outcomes(self):
        self.assertGreaterEqual(self.sig["guardian"]["outcome_test_failures"], 4)
        self.assertEqual(self.sig["velocity"]["outcome_check_failures"], 1)
        self.assertEqual(self.sig["delegator"]["outcome_test_failures"], 0)

    def test_nightowl_works_at_night(self):
        self.assertGreaterEqual(self.sig["nightowl"]["night_share_22_to_3"], 0.9)

    def test_architect_plans_velocity_does_not(self):
        self.assertEqual(self.sig["velocity"]["plan_share"], 0)
        self.assertGreater(self.sig["architect"]["plan_share"], self.sig["velocity"]["plan_share"])

    def test_steerer_interrupts_most(self):
        mine = self.sig["steerer"]["interrupts"]
        for pid, sig in self.sig.items():
            if pid != "steerer":
                self.assertGreater(mine, sig["interrupts"], pid)

    def test_parallel_agents(self):
        for pid in ("velocity", "nightowl"):
            self.assertGreaterEqual(self.sig[pid]["peak_parallel_agents"], 2, pid)

    def test_guardian_writes_less_than_velocity(self):
        self.assertLess(self.sig["guardian"]["lines_written"], self.sig["velocity"]["lines_written"])

    def test_delegator_prompts_shorter_than_architect(self):
        self.assertLess(self.sig["delegator"]["prompt_words_median"], self.sig["architect"]["prompt_words_median"])


if __name__ == "__main__":
    unittest.main()
