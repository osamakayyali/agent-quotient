import json
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aq import report
from aq.episodes import _tool_line
from aq.judge import AXES
from aq.model import Prompt, Session, ToolCall
from aq.outcomes import CHECK_RE, REWORK_TOUCHES, SHIP_RE, TEST_RE, UNDO_RE, _bare, outcomes, verified_turns
from aq.parsers import claude, codex
from aq.parsers.claude import parse_claude
from aq.parsers.codex import _command, _exit_code

T0 = datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def prompt(minute, sid="s"):
    return Prompt(uid="p%d" % minute, session_id=sid, ts=at(minute), text="go", own_text="go", mode="default",
                  pasted=False)


def shell(minute, cmd, failed=None, sid="s"):
    return ToolCall(session_id=sid, ts=at(minute), name="Bash", kind="shell", command=cmd, failed=failed)


def edit(minute, path="a.py", sid="s"):
    return ToolCall(session_id=sid, ts=at(minute), name="Edit", kind="file_edit", path=path)


class Patterns(unittest.TestCase):
    def test_test_commands(self):
        for cmd in ("pytest -q", "python3 -m unittest discover", "npm test", "pnpm --filter web test",
                    "yarn run test --watch=false", "go test ./...", "cargo test", "npx vitest run",
                    "cd api && pytest", "./gradlew test", "bun test"):
            self.assertTrue(TEST_RE.search(cmd), cmd)
        for cmd in ("ls tests", "cat test_app.py", "echo testing", "git commit -m 'add test'", "mkdir latest",
                    "cat pytest.ini", "grep -r jest src", "vim tox.ini"):
            self.assertFalse(TEST_RE.search(cmd), cmd)

    def test_checks_ship_undo(self):
        self.assertTrue(CHECK_RE.search("npx tsc --noEmit"))
        self.assertTrue(CHECK_RE.search("pnpm lint"))
        self.assertFalse(CHECK_RE.search("cat ruff.toml"))
        self.assertTrue(CHECK_RE.search("pnpm --filter @pulsekit/sdk exec tsc --noEmit"))
        self.assertTrue(CHECK_RE.search("cd web && uv run mypy ."))
        self.assertFalse(SHIP_RE.search("echo git push"))
        self.assertTrue(SHIP_RE.search("git push origin main"))
        self.assertTrue(SHIP_RE.search("gh pr create --fill"))
        self.assertTrue(SHIP_RE.search("vercel --prod"))
        self.assertFalse(SHIP_RE.search("git pushd"))
        self.assertTrue(UNDO_RE.search("git reset --hard HEAD~1"))
        self.assertTrue(UNDO_RE.search("git checkout -- src/app.py"))
        self.assertFalse(UNDO_RE.search("git checkout -b feature"))

    def test_chained_and_prefixed_commands(self):
        chain = "cd web && CI=1 npm test && git push origin main"
        self.assertTrue(TEST_RE.search(chain))
        self.assertTrue(SHIP_RE.search(chain))
        self.assertTrue(TEST_RE.search("time poetry run pytest -x"))
        self.assertTrue(CHECK_RE.search("(cd api; uvx ruff check .)"))
        self.assertTrue(CHECK_RE.search("pnpm run build"))
        self.assertFalse(SHIP_RE.search("git log --oneline | grep push"))
        self.assertFalse(TEST_RE.search("echo 'run pytest later'"))
        self.assertTrue(UNDO_RE.search("git stash && git clean -fd"))

    def test_more_runners_and_tools(self):
        for cmd in ("make test", "make check", "bundle exec rspec spec/a_spec.rb", "python manage.py test",
                    "env CI=1 pytest", "uv run --with x pytest", "uv run --frozen pytest -q",
                    "[REDACTED:env_assignment] pytest"):
            self.assertTrue(TEST_RE.search(cmd), cmd)
        for cmd in ("make build", "python manage.py migrate", "env | grep pytest"):
            self.assertFalse(TEST_RE.search(cmd), cmd)
        for cmd in ("go build ./...", "cargo build --release", "ruff check .", "ruff .", "ruff format --check ."):
            self.assertTrue(CHECK_RE.search(cmd), cmd)
        for cmd in ("tsc --version", "tsc -v", "eslint --version", "ruff format .", "ruff --version"):
            self.assertFalse(CHECK_RE.search(cmd), cmd)

    def test_ship_and_undo_edge_cases(self):
        for cmd in ("git push -f origin x", "git push --no-verify", "git push origin HEAD:main"):
            self.assertTrue(SHIP_RE.search(cmd), cmd)
        for cmd in ("git push --dry-run", "git push -n origin x", "git push origin --delete x",
                    "git push origin :old-branch", "git push -d origin x"):
            self.assertFalse(SHIP_RE.search(cmd), cmd)
        for cmd in ("git checkout .", "git checkout -- .", "git checkout HEAD -- a.py", "git restore a.py",
                    "git restore --staged --worktree a.py"):
            self.assertTrue(UNDO_RE.search(cmd), cmd)
        for cmd in ("git restore --staged a.py", "git restore -S a.py", "git checkout main", "git checkout ./x"):
            self.assertFalse(UNDO_RE.search(cmd), cmd)


    def test_quoted_text_is_not_a_command(self):
        for rx, cmd in ((TEST_RE, 'git commit -m "wip; pytest passes"'), (SHIP_RE, 'echo "done; git push next"'),
                        (UNDO_RE, "git commit -m 'a && git reset --hard'"), (TEST_RE, "echo 'run pytest'")):
            self.assertFalse(rx.search(_bare(cmd)), cmd)
        for cmd in ("bash -lc 'cd app && pytest -q'", 'pytest -k "a and b"', "  pytest"):
            self.assertTrue(TEST_RE.search(_bare(cmd)), cmd)
        s = Session(id="s", agent="claude", cwd="/x", tools=[shell(1, 'git commit -m "fix; npm test"')])
        self.assertEqual(outcomes([s])["test_runs"], 0)

    def test_runners_found_by_the_round_three_review(self):
        for cmd in ("pnpm vitest run", "./node_modules/.bin/jest", "cargo nextest run", "nx test web",
                    "turbo run test", "bazel test //...", "pytest -v"):
            self.assertTrue(TEST_RE.search(cmd), cmd)
        for cmd in ("make lint", "next build", "vite build"):
            self.assertTrue(CHECK_RE.search(cmd), cmd)
        self.assertFalse(TEST_RE.search("pytest --version"))
        for cmd in ("npm publish --dry-run", "vercel deploy --help", "fly deploy -h"):
            self.assertFalse(SHIP_RE.search(cmd), cmd)

    def test_wrappers_and_lookalikes_found_by_the_round_four_review(self):
        for cmd in ("docker compose run --rm web pytest", "timeout 60 pytest", "nohup pytest", "xargs pytest",
                    "sudo -E pytest", "./run_tests.sh", "npm run test:unit", "tox -e py311"):
            self.assertTrue(TEST_RE.search(cmd), cmd)
        for cmd in ("npm run test-results-upload", "pytest-watch", "tox -e lint", "pytest --collect-only",
                    "pytest --co -q", "jest --listTests"):
            self.assertFalse(TEST_RE.search(cmd), cmd)
        for cmd in ("npm run build-storybook", "yarn build:docs"):
            self.assertFalse(CHECK_RE.search(cmd), cmd)
        for cmd in ("git -C repo push", "vercel", "vercel --yes"):
            self.assertTrue(SHIP_RE.search(cmd), cmd)
        for cmd in ("vercel env pull", "vercel dev", "vercel login"):
            self.assertFalse(SHIP_RE.search(cmd), cmd)


class Outcomes(unittest.TestCase):
    def test_counts_and_last_result(self):
        s = Session(id="s", agent="claude", cwd="/x", prompts=[prompt(0)],
                    tools=[edit(1), shell(2, "pytest", failed=True), edit(3), shell(4, "pytest", failed=False),
                           shell(5, "git push"), shell(6, "npx tsc --noEmit", failed=False)])
        out = outcomes([s], [{"subject": "Revert \"oops\""}, {"subject": "add thing"}])
        self.assertEqual(out["test_runs"], 2)
        self.assertEqual(out["test_failures"], 1)
        self.assertEqual(out["check_runs"], 1)
        self.assertTrue(out["ended_green"])
        self.assertEqual(out["ship_actions"], 1)
        self.assertEqual(out["undo_actions"], 1)
        self.assertEqual(out["commits"], 2)

    def test_green_needs_the_last_test_and_the_last_check(self):
        s = Session(id="s", agent="claude", cwd="/x",
                    tools=[shell(1, "pytest", failed=True), shell(2, "npx tsc --noEmit", failed=False)])
        self.assertFalse(outcomes([s])["ended_green"])
        s.tools.append(shell(3, "pytest", failed=False))
        self.assertTrue(outcomes([s])["ended_green"])

    def test_unknown_results_give_none(self):
        s = Session(id="s", agent="claude", cwd="/x", tools=[shell(1, "pytest")])
        self.assertIsNone(outcomes([s])["ended_green"])
        self.assertIsNone(outcomes([])["ended_green"])

    def test_rework_needs_enough_edits(self):
        s = Session(id="s", agent="claude", cwd="/x", tools=[edit(i) for i in range(4)])
        self.assertIsNone(outcomes([s])["rework_share"])
        s.tools += [edit(5, "b.py"), edit(6, "c.py")]
        self.assertAlmostEqual(outcomes([s])["rework_share"], 4 / 6, places=3)

    def test_verified_turns(self):
        s = Session(id="s", agent="claude", cwd="/x", prompts=[prompt(0), prompt(10), prompt(20)],
                    tools=[edit(1), shell(2, "pytest"),          # checked
                           shell(11, "pytest"), edit(12),        # edit after the check: not checked
                           shell(21, "ls")])                     # no edits: not counted
        self.assertEqual(verified_turns(s), 0.5)
        self.assertIsNone(verified_turns(Session(id="e", agent="claude", cwd="")))


class ExcerptLines(unittest.TestCase):
    def test_shell_line_shows_command_and_result(self):
        self.assertEqual(_tool_line(shell(1, "pytest -q", failed=True)), "[shell] pytest -q -> failed")
        self.assertEqual(_tool_line(shell(1, "npm run build", failed=False)), "[shell] npm run build -> ok")
        self.assertEqual(_tool_line(shell(1, None)), "[shell] Bash")
        self.assertEqual(_tool_line(edit(1)), "[file_edit] a.py")

    def test_secrets_in_commands_are_redacted(self):
        line = _tool_line(shell(1, "curl -H 'x-api-key: sk-ant-api03-" + "x" * 40 + "' https://a"))
        self.assertNotIn("x" * 40, line)
        for cmd in ("sshpass -p hunter22pw ssh box", "docker login -p hunter22pw", "redis-cli -a hunter22pw ping",
                    "openssl enc -k hunter22pw -in f", "curl -H 'Authorization: Basic hunter22pw' x",
                    "export DB_PASS=hunter22pw", "curl -H 'X-Api-Key: hunter22pw' x",
                    "curl 'https://a.io/v1?api_key=hunter22pw&x=1'", "curl -d client_secret=hunter22pw x",
                    "gh auth --token hunter22pw", "cli --auth-token hunter22pw", "az login -u me -p hunter22pw",
                    "db_pass=hunter22pw ./run"):
            self.assertNotIn("hunter22pw", _tool_line(shell(1, cmd)), cmd)


class Parsers(unittest.TestCase):
    def test_claude_records_command_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            rows = [
                {"type": "user", "sessionId": "s1", "uuid": "u1", "timestamp": "2026-11-03T10:00:00Z", "cwd": "/x",
                 "message": {"role": "user", "content": "run the tests"}},
                {"type": "assistant", "sessionId": "s1", "uuid": "a1", "timestamp": "2026-11-03T10:00:05Z",
                 "message": {"id": "m1", "model": "claude-x", "content": [
                     {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest -q"}}]}},
                {"type": "user", "sessionId": "s1", "uuid": "u2", "timestamp": "2026-11-03T10:00:09Z",
                 "message": {"role": "user", "content": [
                     {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "1 failed"}]}},
            ]
            (proj / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
            call = parse_claude(Path(tmp))[0].tools[0]
            self.assertEqual(call.command, "pytest -q")
            self.assertTrue(call.failed)
            rows[2]["message"]["content"][0]["content"] = [
                {"type": "text", "text": "The user doesn't want to proceed with this tool use."}]
            (proj / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
            self.assertIsNone(parse_claude(Path(tmp))[0].tools[0].failed)

    def test_token_across_the_cap_is_redacted(self):
        token = "ghp_" + "Ab3" * 12
        cmd = "echo " + "x" * (claude.COMMAND_CAP - 15) + " " + token + " | gh auth login --with-token"
        self.assertIn(token[:9], cmd[:claude.COMMAND_CAP])
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            rows = [
                {"type": "user", "sessionId": "s1", "uuid": "u1", "timestamp": "2026-11-03T10:00:00Z", "cwd": "/x",
                 "message": {"role": "user", "content": "log in"}},
                {"type": "assistant", "sessionId": "s1", "uuid": "a1", "timestamp": "2026-11-03T10:00:05Z",
                 "message": {"id": "m1", "model": "claude-x", "content": [
                     {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": cmd}}]}},
            ]
            (proj / "s1.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
            stored = parse_claude(Path(tmp))[0].tools[0].command
        self.assertNotIn(token[:9], stored)
        self.assertLessEqual(len(stored), claude.COMMAND_CAP)
        stored = _command({"arguments": json.dumps({"command": ["bash", "-lc", cmd]})})
        self.assertNotIn(token[:9], stored)
        self.assertLessEqual(len(stored), codex.COMMAND_CAP)

    def test_codex_command_and_exit_code(self):
        self.assertEqual(_command({"arguments": json.dumps({"command": ["bash", "-lc", "npm test"]})}), "npm test")
        self.assertEqual(_command({"arguments": json.dumps({"cmd": "pytest"})}), "pytest")
        self.assertIsNone(_command({"arguments": "not json"}))
        self.assertEqual(_exit_code("Process exited with code 1\nOutput:\nboom"), 1)
        self.assertEqual(_exit_code(json.dumps({"output": "x", "metadata": {"exit_code": 0}})), 0)
        self.assertIsNone(_exit_code("no code here"))
        self.assertIsNone(_exit_code(None))
        self.assertEqual(_exit_code([{"type": "input_text", "text": "Process exited with code 2\nOutput:\nx"}]), 2)
        self.assertIsNone(_exit_code([{"type": "input_image"}, "junk"]))


def judged(ep_id):
    return {"episode_id": ep_id, "status": "judged", "scores": {a: 5 for a in AXES},
            "reasons": {a: "fine" for a in AXES}, "prompt_count": 3}


class ReportTiles(unittest.TestCase):
    def test_tiles_show_results_and_rework(self):
        signals = {"outcome_test_runs": 5, "outcome_check_runs": 2, "outcome_test_failures": 1,
                   "outcome_check_failures": 0, "outcome_verified_share": 0.5, "outcome_ship_actions": 3,
                   "outcome_undo_actions": 1, "outcome_rework_share": 0.25}
        eps = {"a": {"outcomes": {"ended_green": True}}, "b": {"outcomes": {"ended_green": False}}}
        html = report._results(signals, eps)
        for text in ("What actually happened", ">7<", "1 run failed", "1 of 2", "50%", ">3<", "Reworked",
                     "25%", "changed %d or more times" % REWORK_TOUCHES, "is not your credit"):
            self.assertIn(text, html)

    def test_no_tiles_without_commands(self):
        self.assertEqual(report._results({}, {}), "")
        html = report._results({"outcome_test_runs": 0, "outcome_check_runs": 0}, {})
        self.assertIn("None ran in this window.", html)
        self.assertNotIn("Reworked", html)

    def test_evidence_marks_pass_fail_and_unknown(self):
        eps = {"a": {"date": "2026-11-03", "outcomes": {"ended_green": True}},
               "b": {"date": "2026-11-04", "outcomes": {"ended_green": False}},
               "c": {"date": "2026-11-05", "outcomes": {"ended_green": None}}}
        html = report._evidence([judged("a"), judged("b"), judged("c")], eps)
        self.assertEqual(html.count('class="res ok"'), 1)
        self.assertEqual(html.count('class="res bad"'), 1)
        self.assertIn("–", html)


COMMANDS = ["pytest", "npm test", "ls", "git push", "git reset --hard", "npx tsc --noEmit", "cat x", "",
            "go test ./...", "rm -rf build", "pnpm lint", None]


def random_session(rng, sid):
    prompts = [prompt(m, sid) for m in sorted(rng.sample(range(500), rng.randint(0, 12)))]
    tools = []
    for _ in range(rng.randint(0, 80)):
        minute = rng.randint(0, 520)
        if rng.random() < 0.4:
            tools.append(edit(minute, rng.choice(["a.py", "b.py", "c.py", None]), sid))
        else:
            tools.append(shell(minute, rng.choice(COMMANDS), rng.choice([True, False, None]), sid))
    rng.shuffle(tools)
    return Session(id=sid, agent=rng.choice(["claude", "codex"]), cwd="/x", prompts=prompts, tools=tools)


class Generated(unittest.TestCase):
    """Thousands of random sessions: nothing crashes and every count stays consistent."""

    def test_invariants_hold(self):
        rng = random.Random(20261205)
        for i in range(3000):
            sessions = [random_session(rng, "s%d-%d" % (i, k)) for k in range(rng.randint(0, 3))]
            commits = [{"subject": rng.choice(["Revert x", "fix", ""])} for _ in range(rng.randint(0, 4))]
            out = outcomes(sessions, commits)
            self.assertLessEqual(out["test_failures"], out["test_runs"])
            self.assertLessEqual(out["check_failures"], out["check_runs"])
            self.assertIn(out["ended_green"], (True, False, None))
            for key in ("rework_share", "verified_share"):
                if out[key] is not None:
                    self.assertTrue(0 <= out[key] <= 1, (key, out[key]))
            json.dumps(out)


if __name__ == "__main__":
    unittest.main()
