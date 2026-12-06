import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

from aq import __version__
from aq.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
CLAUDE_SKILL = ROOT / "skills" / "run" / "SKILL.md"
CODEX_SKILL = ROOT / "codex-skill" / "aq" / "SKILL.md"


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, "%s has no frontmatter" % path
    fields = dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in fields.items()}, text


def subcommands():
    sub = next(a for a in build_parser()._actions if a.dest == "cmd")
    return set(sub.choices)


class Packaging(unittest.TestCase):
    def test_plugin_json(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(plugin["name"], "aq")
        self.assertEqual(plugin["version"], __version__)

    def test_marketplace_points_at_this_repo(self):
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual([p["name"] for p in market["plugins"]], ["aq"])
        self.assertEqual(market["plugins"][0]["source"], "./")

    def test_skills_have_frontmatter(self):
        for path, name in ((CLAUDE_SKILL, "run"), (CODEX_SKILL, "aq")):
            with self.subTest(path.name):
                fields, _ = frontmatter(path)
                self.assertEqual(fields["name"].strip('"'), name)
                self.assertGreater(len(fields["description"]), 40)

    def test_skills_only_use_real_subcommands(self):
        real = subcommands()
        for path in (CLAUDE_SKILL, CODEX_SKILL):
            with self.subTest(path.name):
                _, text = frontmatter(path)
                used = set(re.findall(r"`(scan|judge|report|pending|prompt|submit|compare)\b", text))
                self.assertTrue({"scan", "pending", "prompt", "submit", "report"} <= used)
                self.assertTrue(used <= real)
                self.assertIn("run_aq.py", text)

    def test_launcher_runs_without_install(self):
        done = subprocess.run([sys.executable, str(ROOT / "run_aq.py"), "--help"],
                              capture_output=True, text=True, cwd=str(ROOT.parent))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("pending", done.stdout)


if __name__ == "__main__":
    unittest.main()
