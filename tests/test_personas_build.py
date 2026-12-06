import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from aq.parsers.claude import parse_claude
from aq.parsers.codex import parse_codex
from personas.build import ALLOWED_MODES, ALLOWED_TOOLS, build
from personas.scan import scan_persona

SPECS = Path(__file__).resolve().parent.parent / "personas" / "specs"

SPEC = {
    "id": "unit",
    "name": "Unit Persona",
    "project": {"name": "demo", "cwd": "/Users/example/My Projects/demo"},
    "sessions": [
        {
            "agent": "claude",
            "model": "claude-opus-5-5",
            "effort": "high",
            "start": "2026-11-03T09:40:00+01:00",
            "title": "line items",
            "turns": [
                {"gap_min": 0, "mode": "plan", "prompt": "plan the line items change",
                 "pasted": "Traceback: boom at line 3", "reply": "Here is a plan.", "run_min": 2,
                 "tools": [{"name": "Read", "path": "src/models.py"}, {"name": "Grep", "pattern": "Invoice"}]},
                {"gap_min": 3, "mode": "auto", "prompt": "ok go", "reply": "Done.", "run_min": 4,
                 "tools": [{"name": "Edit", "path": "src/models.py", "lines": 7},
                           {"name": "Write", "path": "src/new.py", "lines": 4},
                           {"name": "Bash", "cmd": "pytest -q", "fail": True}],
                 "commit": {"msg": "add line items", "files": [["src/models.py", 7, 1], ["src/new.py", 4, 0]]}},
                {"gap_min": 1, "mode": "auto", "prompt": "no stop, wrong file", "reply": "Editing the wrong file, stopping.", "run_min": 1,
                 "interrupt": True,
                 "tools": [{"name": "Read", "path": "a.py"}, {"name": "Read", "path": "b.py"},
                           {"name": "Read", "path": "c.py"}]},
            ],
        },
        {
            "agent": "codex",
            "model": "gpt-6.2-sol",
            "effort": "medium",
            "start": "2026-11-04T23:15:00+00:00",
            "turns": [
                {"gap_min": 0, "mode": "plan", "prompt": "plan the port", "reply": "Plan ready.", "run_min": 3,
                 "tools": [{"name": "exec_command", "cmd": "ls -la"}]},
                {"gap_min": 2, "mode": "default", "prompt": "do it", "reply": "Patched.", "run_min": 5,
                 "tools": [{"name": "apply_patch", "path": "main.go", "lines": 5},
                           {"name": "exec_command", "cmd": "go test ./...", "fail": True}]},
                {"gap_min": 1, "mode": "default", "prompt": "stop", "reply": "Sleeping instead of testing.", "run_min": 2, "interrupt": True,
                 "tools": [{"name": "exec_command", "cmd": "sleep 30"}]},
            ],
        },
    ],
}


def _prompt_times(session):
    t = datetime.fromisoformat(session["start"])
    out = []
    for i, turn in enumerate(session["turns"]):
        if i:
            t += timedelta(minutes=turn["gap_min"])
        out.append(t)
        t += timedelta(minutes=turn["run_min"])
    return out


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        self.paths = build(SPEC, self.out)

    def test_layout(self):
        names = sorted(str(p.relative_to(self.out)) for p in self.paths)
        self.assertEqual(len([n for n in names if n.startswith("claude/-Users-example-My-Projects-demo/")]), 1)
        codex = [n for n in names if n.startswith("codex/2026/11/04/rollout-2026-11-04T23-14-58-")]
        self.assertEqual(len(codex), 1)
        self.assertIn("git/unit.log", names)

    def test_folder_encoding(self):
        spec = json.loads(json.dumps(SPEC))
        spec["project"]["cwd"] = "/Users/e.x/My Proj_1/demo"
        with tempfile.TemporaryDirectory() as tmp:
            build(spec, Path(tmp))
            self.assertEqual([p.name for p in (Path(tmp) / "claude").iterdir()], ["-Users-e-x-My-Proj-1-demo"])

    def test_unknown_values_raise(self):
        for field, value in (("mode", "yolo"), ("tools", [{"name": "Teleport"}])):
            spec = json.loads(json.dumps(SPEC))
            spec["sessions"][0]["turns"][1][field] = value
            with self.assertRaises(ValueError) as ctx:
                build(spec, self.out / "bad")
            self.assertIn("unit: session 0 turn 1", str(ctx.exception))
            self.assertIn(str(value if field == "mode" else "Teleport"), str(ctx.exception))

    def test_zero_run_min_is_monotonic(self):
        spec = json.loads(json.dumps(SPEC))
        for turn in spec["sessions"][0]["turns"]:
            turn["run_min"] = 0
        with tempfile.TemporaryDirectory() as tmp:
            build(spec, Path(tmp))
            f = next((Path(tmp) / "claude").glob("*/*.jsonl"))
            first = [json.loads(l) for l in f.read_text().splitlines()]
            rows = [r for r in first if r["type"] in ("user", "assistant") and r["timestamp"]]
            turn0 = []
            for r in rows:
                if r.get("turnPosition", {}).get("promptIndex") == 2:
                    break
                turn0.append(r["timestamp"])
            self.assertEqual(turn0, sorted(turn0))

    def test_claude_parse(self):
        sessions = parse_claude(self.out / "claude")
        self.assertEqual(len(sessions), 1)
        s = sessions[0]
        self.assertEqual([p.mode for p in s.prompts], ["plan", "auto", "auto"])
        self.assertEqual([p.pasted for p in s.prompts], [True, False, False])
        self.assertEqual([p.own_text for p in s.prompts][0], "plan the line items change")
        self.assertEqual(s.interrupts, 1)
        self.assertIn("wrong file, stopping", [r for _, r in s.replies][-1])
        self.assertEqual(sum(t.lines_written for t in s.tools), 11)
        self.assertEqual(list(s.models), ["claude-opus-5-5"])
        self.assertEqual(set(s.efforts), {"high"})
        self.assertEqual(s.title, "line items")
        self.assertEqual([(t.command, t.failed) for t in s.tools if t.kind == "shell"], [("pytest -q", True)])
        self.assertEqual(s.cwd, SPEC["project"]["cwd"])
        for got, want in zip(s.prompts, _prompt_times(SPEC["sessions"][0])):
            self.assertEqual(got.ts, want)
        self.assertTrue(all(not p.text.lstrip().startswith("<") or "pasted_content" in p.text
                            for p in s.prompts))

    def test_codex_parse(self):
        sessions = parse_codex(self.out / "codex")
        self.assertEqual(len(sessions), 1)
        s = sessions[0]
        self.assertEqual([p.mode for p in s.prompts], ["plan", "default", "default"])
        self.assertEqual(s.interrupts, 1)
        self.assertIn("Sleeping instead of testing", [r for _, r in s.replies][-1])
        self.assertEqual(sum(t.lines_written for t in s.tools), 5)
        self.assertEqual([t.path for t in s.tools if t.name == "apply_patch"], ["main.go"])
        self.assertEqual([(t.command, t.failed) for t in s.tools if t.kind == "shell"],
                         [("ls -la", False), ("go test ./...", True), ("sleep 30", False)])
        self.assertEqual(list(s.models), ["gpt-6.2-sol"])
        self.assertEqual(set(s.efforts), {"medium"})
        self.assertEqual(s.cwd, SPEC["project"]["cwd"])
        for got, want in zip(s.prompts, _prompt_times(SPEC["sessions"][1])):
            self.assertEqual(got.ts, want)

    def test_noise_present_but_not_prompts(self):
        claude_file = next((self.out / "claude").glob("*/*.jsonl"))
        rows = [json.loads(line) for line in claude_file.read_text().splitlines()]
        kinds = {r["type"] for r in rows}
        self.assertTrue({"attachment", "system", "api-request", "custom-title"} <= kinds)
        self.assertTrue(any(r.get("isMeta") for r in rows))
        self.assertTrue(any(b.get("type") == "thinking" for r in rows if r["type"] == "assistant"
                            for b in r["message"]["content"]))
        self.assertTrue(any("<pasted_content id=" in json.dumps(r) for r in rows))
        codex_file = next((self.out / "codex").glob("*/*/*/*.jsonl"))
        text = codex_file.read_text()
        self.assertIn("<environment_context>", text)
        self.assertIn('"token_count"', text)
        self.assertIn('"turn_aborted"', text)
        self.assertIn("*** Begin Patch", text)

    def test_timestamps_have_millis_and_z(self):
        for path in self.paths:
            if path.suffix != ".jsonl":
                continue
            for line in path.read_text().splitlines():
                ts = json.loads(line).get("timestamp")
                if ts:
                    self.assertRegex(ts, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_git_log(self):
        log = (self.out / "git" / "unit.log").read_text().splitlines()
        hash_, date, subject = log[0].split("\t")
        self.assertEqual(len(hash_), 40)
        self.assertEqual(subject, "add line items")
        self.assertTrue(date.startswith("2026-11-03T"))
        self.assertEqual(log[1], "")
        self.assertEqual(log[2], "7\t1\tsrc/models.py")
        self.assertEqual(len(log), 4)

    def test_deterministic(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        again = build(SPEC, Path(other.name))
        self.assertEqual(len(again), len(self.paths))
        for a, b in zip(self.paths, again):
            self.assertEqual(a.relative_to(self.out), b.relative_to(Path(other.name)))
            self.assertEqual(a.read_bytes(), b.read_bytes())


class SpecFilesTests(unittest.TestCase):
    def test_specs_use_allowed_values(self):
        specs = sorted(SPECS.glob("*.json")) if SPECS.is_dir() else []
        if not specs:
            self.skipTest("no persona specs yet")
        for path in specs:
            spec = json.loads(path.read_text(encoding="utf-8"))
            for si, session in enumerate(spec["sessions"]):
                agent = session["agent"]
                self.assertIn(agent, ALLOWED_TOOLS, path.name)
                for ti, turn in enumerate(session["turns"]):
                    where = "%s session %d turn %d" % (path.name, si, ti)
                    if turn.get("mode") is not None:
                        self.assertIn(turn["mode"], ALLOWED_MODES[agent], where)
                    for tool in turn.get("tools", []):
                        self.assertIn(tool["name"], ALLOWED_TOOLS[agent], where)

    def test_every_spec_builds_and_parses(self):
        specs = sorted(SPECS.glob("*.json")) if SPECS.is_dir() else []
        if not specs:
            self.skipTest("no persona specs yet")
        for path in specs:
            spec = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(spec=path.name), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                build(spec, out)
                for agent, parse in (("claude", parse_claude), ("codex", parse_codex)):
                    want = sum(len(s["turns"]) for s in spec["sessions"] if s["agent"] == agent)
                    got = sum(len(s.prompts) for s in parse(out / agent))
                    self.assertEqual(got, want, agent)


class ScanTests(unittest.TestCase):
    def test_scan_reads_only_the_persona_folders(self):
        spec = json.loads(json.dumps(SPEC))
        spec["sessions"] = [spec["sessions"][0]]  # Claude only: the Codex folder must still be the empty one
        with tempfile.TemporaryDirectory() as tmp:
            work = scan_persona(spec, Path(tmp))
            episodes = [json.loads(p.read_text()) for p in (work / "episodes").glob("*.json")]
            self.assertTrue(episodes)
            self.assertTrue(all(e["cwd"].startswith("/Users/example/") for e in episodes))

    def test_scan_stops_on_sessions_from_outside(self):
        spec = json.loads(json.dumps(SPEC))
        spec["project"]["cwd"] = "/Users/someone/real-project"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                scan_persona(spec, Path(tmp))
            self.assertFalse((Path(tmp) / "work").exists())


if __name__ == "__main__":
    unittest.main()
