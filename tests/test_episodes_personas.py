import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from aq.episodes import EXCERPT_CAP, build_episodes
from aq.parsers.claude import parse_claude
from aq.parsers.codex import parse_codex
from personas.build import build

SPECS = Path(__file__).resolve().parent.parent / "personas" / "specs"
SINCE = datetime(2020, 1, 1, tzinfo=timezone.utc)


class PersonaEpisodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        cls.results = {}
        for spec_path in sorted(SPECS.glob("*.json")):
            spec = json.loads(spec_path.read_text())
            pid = spec["id"]
            root = out / pid
            build(spec, root)
            cwd = spec["project"]["cwd"]
            sessions = parse_claude(root / "claude") + parse_codex(root / "codex")
            log = (root / "git" / (pid + ".log"))
            logs = {cwd: log.read_text() if log.exists() else ""}
            cls.results[pid] = (sessions, logs)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def episodes(self, pid):
        sessions, logs = self.results[pid]
        return build_episodes(sessions, SINCE, None, git_logs=logs)[0]

    def test_every_persona_has_episodes(self):
        for pid in self.results:
            with self.subTest(pid):
                eps = self.episodes(pid)
                self.assertGreaterEqual(len(eps), 2)
                for e in eps:
                    self.assertLessEqual(len(e.excerpt), EXCERPT_CAP)
                    self.assertNotIn("sk-ant-", e.excerpt)
                    self.assertNotIn("AKIA", e.excerpt)

    def test_sprinter_commit_bursts_group(self):
        eps = self.episodes("sprinter")
        grouped = [e for e in eps if len(e.commits) >= 2]
        self.assertTrue(grouped)
        self.assertTrue(any(len(e.sessions) >= 2 for e in grouped))

    def test_hashes_stable(self):
        for pid in self.results:
            with self.subTest(pid):
                one = [(e.id, e.content_hash) for e in self.episodes(pid)]
                two = [(e.id, e.content_hash) for e in self.episodes(pid)]
                self.assertEqual(one, two)


if __name__ == "__main__":
    unittest.main()
