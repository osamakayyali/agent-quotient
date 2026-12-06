import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aq.parsers import codex
from aq.parsers.codex import parse_codex
from aq.rubric import JUDGE_MARKER

FIXTURES = Path(__file__).parent / "fixtures" / "codex"
FILE = FIXTURES / "2026" / "11" / "30" / "rollout-2026-11-30T12-00-00-test.jsonl"


def one():
    sessions = parse_codex(FIXTURES)
    assert len(sessions) == 1
    return sessions[0]


class CodexParserTests(unittest.TestCase):
    def test_session_basics(self):
        s = one()
        self.assertEqual((s.id, s.agent, s.cwd, s.title), ("sess-codex-1", "codex", "/work/demo", None))

    def test_user_prompts_only(self):
        self.assertEqual(len(one().prompts), 2)

    def test_agents_md_context_is_not_a_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = Path(tmp) / "2026" / "11" / "30"
            day.mkdir(parents=True)
            lines = FILE.read_text().splitlines()
            injected = {"timestamp": "2026-11-30T12:00:00.500Z", "type": "response_item",
                        "payload": {"type": "message", "role": "user",
                                    "content": [{"type": "input_text",
                                                 "text": "# AGENTS.md instructions for /work/demo\n\nbe terse"}]}}
            lines.insert(1, json.dumps(injected))
            (day / FILE.name).write_text("\n".join(lines) + "\n")
            sessions = parse_codex(Path(tmp))
        self.assertEqual(len(sessions[0].prompts), 2)
        self.assertFalse(any("AGENTS.md" in p.text for p in sessions[0].prompts))

    def test_prompt_text_and_pasted(self):
        p = one().prompts[0]
        self.assertEqual(p.uid, "u1")
        self.assertTrue(p.pasted)
        self.assertEqual(p.own_text, "add a hello script, see")
        self.assertIn("Traceback", p.text)
        self.assertFalse(one().prompts[1].pasted)

    def test_plan_mode_from_collaboration_mode(self):
        p1, p2 = one().prompts
        self.assertEqual(p1.mode, "default")
        self.assertEqual(p2.mode, "plan")

    def test_model_and_effort(self):
        s = one()
        self.assertEqual(s.models["gpt-test-1"], 2)
        self.assertEqual(s.efforts["medium"], 1)
        self.assertEqual(s.efforts["high"], 1)

    def test_tool_kinds(self):
        shell, patch = one().tools
        self.assertEqual(shell.kind, "shell")
        self.assertEqual(patch.kind, "file_edit")
        self.assertEqual(patch.lines_written, 4)
        self.assertEqual(patch.path, "hello.py")

    def test_custom_tool_call_patch(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "2026" / "01" / "02" / "rollout-x.jsonl"
            f.parent.mkdir(parents=True)
            patch = "*** Begin Patch\n*** Update File: a.py\n--- a\n+++ b\n+x\n+y\n*** End Patch"
            rows = [
                {"timestamp": "2026-01-02T00:00:00Z", "type": "session_meta", "payload": {"id": "s2", "cwd": "/c"}},
                {"timestamp": "2026-01-02T00:00:01Z", "type": "response_item",
                 "payload": {"type": "custom_tool_call", "name": "apply_patch", "input": patch}},
            ]
            f.write_text("\n".join(json.dumps(r) for r in rows))
            t = parse_codex(Path(d))[0].tools[0]
            self.assertEqual((t.kind, t.lines_written, t.path), ("file_edit", 2, "a.py"))

    def test_judge_sessions_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            for sid, text in (("judge", JUDGE_MARKER + "\nScore this episode"), ("human", "add a cli flag")):
                f = Path(d) / "2026" / "01" / "02" / ("rollout-%s.jsonl" % sid)
                f.parent.mkdir(parents=True, exist_ok=True)
                rows = [
                    {"timestamp": "2026-01-02T00:00:00Z", "type": "session_meta", "payload": {"id": sid, "cwd": "/c"}},
                    {"timestamp": "2026-01-02T00:00:01Z", "type": "response_item", "payload": {
                        "type": "message", "role": "user",
                        "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}},
                    {"timestamp": "2026-01-02T00:00:02Z", "type": "response_item", "payload": {
                        "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}},
                ]
                f.write_text("\n".join(json.dumps(r) for r in rows))
            self.assertEqual([s.id for s in parse_codex(Path(d))], ["human"])

    def test_abort_is_interrupt(self):
        s = one()
        self.assertEqual(s.interrupts, 1)
        self.assertEqual([e.kind for e in s.events].count("interrupt"), 1)

    def test_events_and_replies(self):
        s = one()
        kinds = [e.kind for e in s.events]
        self.assertEqual(kinds.count("human"), 2)
        self.assertEqual(kinds.count("assistant"), 1)
        self.assertEqual(kinds.count("tool"), 2)
        self.assertEqual([t for _, t in s.replies], ["On it."])

    def test_truncated_last_line_skipped(self):
        self.assertTrue(FILE.read_text().rstrip("\n").splitlines()[-1].endswith('"mess'))
        self.assertEqual(len(one().prompts), 2)

    def test_date_folders_walked(self):
        self.assertEqual([s.id for s in parse_codex(FIXTURES)], ["sess-codex-1"])

    def test_missing_root(self):
        self.assertEqual(parse_codex(FIXTURES / "nope"), [])


class UnreadableFile(unittest.TestCase):
    def test_one_unreadable_file_is_skipped_and_reported(self):
        real = codex._parse_file
        with tempfile.TemporaryDirectory() as tmp:
            day = Path(tmp) / "2026" / "11" / "30"
            day.mkdir(parents=True)
            for name in ("a", "b"):
                (day / ("rollout-2026-11-30T12-00-00-%s.jsonl" % name)).write_text(FILE.read_text())

            def flaky(path):
                if path.name.endswith("-a.jsonl"):
                    raise PermissionError(13, "denied")
                return real(path)

            skipped = []
            with mock.patch.object(codex, "_parse_file", flaky):
                sessions = parse_codex(Path(tmp), skipped)
                self.assertEqual(len(parse_codex(Path(tmp))), 1)
            self.assertEqual(len(sessions), 1)
            self.assertEqual([p.name[-8:] for p in skipped], ["-a.jsonl"])


if __name__ == "__main__":
    unittest.main()
