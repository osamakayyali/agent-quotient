import json
import tempfile
import unittest
from pathlib import Path

from aq.parsers.claude import parse_claude
from aq.rubric import JUDGE_MARKER

FIXTURES = Path(__file__).parent / "fixtures" / "claude"


class ClaudeParserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sessions = parse_claude(FIXTURES)
        cls.s = cls.sessions[0]

    def test_counts_only_human_prompts(self):
        self.assertEqual(len(self.s.prompts), 3)

    def test_plan_mode_read(self):
        self.assertEqual([p.mode for p in self.s.prompts].count("plan"), 1)

    def test_paste_stripped_from_own_text(self):
        pasted = [p for p in self.s.prompts if p.pasted]
        self.assertEqual(len(pasted), 1)
        self.assertNotIn("KeyError", pasted[0].own_text)
        self.assertIn("KeyError", pasted[0].text)

    def test_fork_deduplicated(self):
        uids = [p.uid for s in self.sessions for p in s.prompts]
        self.assertEqual(len(uids), 3)
        self.assertEqual(len(set(uids)), 3)

    def test_interrupt_counted(self):
        self.assertEqual(self.s.interrupts, 1)
        self.assertEqual([e.kind for e in self.s.events].count("interrupt"), 1)

    def test_edit_lines(self):
        edits = [t for t in self.s.tools if t.kind == "file_edit"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0].lines_written, 3)
        self.assertTrue(edits[0].path.endswith("app.js"))

    def test_models(self):
        self.assertEqual(self.s.models["claude-opus-5-5"], 2)
        self.assertEqual(self.s.efforts["high"], 2)

    def test_truncated_last_line_skipped(self):
        self.assertEqual(self.s.id, "11111111-2222-3333-4444-555555555555")
        self.assertEqual(len(self.sessions), 1)

    def test_metadata(self):
        self.assertEqual(self.s.agent, "claude")
        self.assertEqual(self.s.cwd, "/Users/example/Desktop/todo-app")
        self.assertEqual(self.s.title, "Todo app deletes")

    def test_replies_and_order(self):
        self.assertEqual(len(self.s.replies), 2)
        stamps = [p.ts for p in self.s.prompts]
        self.assertEqual(stamps, sorted(stamps))

    def test_missing_root_gives_no_sessions(self):
        self.assertEqual(parse_claude(FIXTURES / "nope"), [])

    def _parse_lines(self, entries):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "-Users-example-Desktop-x"
            proj.mkdir()
            with open(str(proj / "s.jsonl"), "w") as fh:
                for e in entries:
                    fh.write(json.dumps(e) + "\n")
            return parse_claude(Path(d))

    def _assistant(self, uid, blocks):
        return {"type": "assistant", "uuid": uid, "sessionId": "solo", "timestamp": "2026-03-02T09:00:00.000Z",
                "message": {"id": "m" + uid, "model": "claude-opus-5-5", "content": blocks}}

    def test_session_without_prompts_does_not_crash(self):
        sessions = self._parse_lines([self._assistant("x1", [{"type": "text", "text": "hi"}])])
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].prompts, [])

    def test_prompt_less_session_sorts_last(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "p"
            proj.mkdir()
            solo = self._assistant("y1", [])
            solo["timestamp"] = "2020-01-01T00:00:00.000Z"
            talk = {"type": "user", "uuid": "y2", "sessionId": "talk", "timestamp": "2026-01-01T00:00:00.000Z",
                    "message": {"role": "user", "content": "hello"}, "origin": {"kind": "human"}}
            with open(str(proj / "s.jsonl"), "w") as fh:
                fh.write(json.dumps(solo) + "\n" + json.dumps(talk) + "\n")
            self.assertEqual([s.id for s in parse_claude(Path(d))], ["talk", "solo"])

    def test_judge_sessions_dropped(self):
        def user(uid, sid, text):
            return {"type": "user", "uuid": uid, "sessionId": sid, "timestamp": "2026-03-02T09:00:00.000Z",
                    "message": {"role": "user", "content": text}}
        sessions = self._parse_lines([
            user("j1", "judge", JUDGE_MARKER + "\n<!-- rubric-version: 0.1 -->\nScore this"),
            self._assistant("j2", [{"type": "text", "text": "{}"}]),
            user("h1", "human", "fix the login bug"),
            user("h2", "human", JUDGE_MARKER + " pasted later by the person"),
        ])
        self.assertEqual([s.id for s in sessions], ["human", "solo"])

    def test_multiedit_lines_summed(self):
        block = {"type": "tool_use", "id": "t1", "name": "MultiEdit", "input": {
            "file_path": "/x/a.py", "edits": [{"new_string": "a\nb"}, {"new_string": "c\n"}, {"new_string": ""}]}}
        sessions = self._parse_lines([self._assistant("z1", [block])])
        self.assertEqual(sessions[0].tools[0].lines_written, 3)

    def test_line_counting_edges(self):
        blocks = [
            {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "/x/a", "new_string": ""}},
            {"type": "tool_use", "id": "t2", "name": "Write", "input": {"file_path": "/x/b", "content": "a\nb\n"}},
        ]
        tools = self._parse_lines([self._assistant("w1", blocks)])[0].tools
        self.assertEqual([t.lines_written for t in tools], [0, 2])


if __name__ == "__main__":
    unittest.main()
