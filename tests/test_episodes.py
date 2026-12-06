import os
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone

from aq.episodes import EXCERPT_CAP, build_episodes, parse_git_log
from aq.model import Prompt, Session, ToolCall

UTC = timezone.utc
SINCE = datetime(2026, 11, 1, tzinfo=UTC)


def session(sid, cwd, start, prompts=("hello",), agent="claude", minutes=5):
    s = Session(id=sid, agent=agent, cwd=cwd)
    for i, text in enumerate(prompts):
        ts = start + timedelta(minutes=i)
        s.prompts.append(Prompt("%s-%d" % (sid, i), sid, ts, text, text, "default", False))
    s.tools.append(ToolCall(sid, start + timedelta(minutes=1), "Bash", "shell"))
    s.tools[0].path = "git status"
    s.replies.append((start + timedelta(minutes=minutes), "all done " * 100))
    return s


def git(cwd, *args, **env):
    full = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                GIT_COMMITTER_EMAIL="t@t", **env)
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True, env=full)


class EpisodeTests(unittest.TestCase):
    def test_non_repo_session_is_one_episode(self):
        s = session("a", "/nonexistent/path/xyz", datetime(2026, 11, 3, 9, tzinfo=UTC))
        eps, info = build_episodes([s], SINCE, None)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].sessions, ["a"])
        self.assertEqual(eps[0].commits, [])
        self.assertEqual(info, {"total": 1, "kept": 1, "sampled": False, "unclaimed_commit_groups": 0})

    def test_two_hour_burst_groups(self):
        with tempfile.TemporaryDirectory() as repo:
            git(repo, "init", "-q")
            for i, (h, m) in enumerate([(10, 0), (11, 30), (15, 0)]):
                when = "2026-11-03T%02d:%02d:00+00:00" % (h, m)
                git(repo, "commit", "-q", "--allow-empty", "-m", "c%d" % i,
                    GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
            day = datetime(2026, 11, 3, tzinfo=UTC)
            ss = [session("s1", repo, day.replace(hour=9, minute=50), minutes=100),
                  session("s2", repo, day.replace(hour=14, minute=50), minutes=15)]
            eps, _ = build_episodes(ss, SINCE, None)
            self.assertEqual(len(eps), 2)
            self.assertEqual([len(e.commits) for e in eps], [2, 1])

    def test_git_logs_override_and_binary(self):
        log = ("%s\t2026-11-03T10:00:00+00:00\tadd logo\n\n1\t0\ta.py\n-\t-\tlogo.png\n" % ("a" * 40))
        commits = parse_git_log(log)
        self.assertEqual((commits[0]["added"], commits[0]["files"], commits[0]["binary"]), (1, 2, 1))
        s = session("s", "/x", datetime(2026, 11, 3, 9, 55, tzinfo=UTC))
        eps, _ = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertEqual(len(eps[0].commits), 1)

    def log(self, *entries):
        return "".join("%s\t%s\t%s\n\n" % (("%040x" % i), ts, subj) for i, (ts, subj) in enumerate(entries))

    def test_late_commit_joins_session(self):
        s = session("s", "/x", datetime(2026, 11, 3, 10, tzinfo=UTC), minutes=5)
        log = self.log(("2026-11-03T10:35:00+00:00", "late fix"))
        eps, info = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertEqual(len(eps[0].commits), 1)
        self.assertEqual(info["unclaimed_commit_groups"], 0)

    def test_session_spanning_two_bursts_gets_both(self):
        s = session("s", "/x", datetime(2026, 11, 3, 9, tzinfo=UTC), minutes=600)
        log = self.log(("2026-11-03T10:00:00+00:00", "a"), ("2026-11-03T10:30:00+00:00", "b"),
                       ("2026-11-03T16:00:00+00:00", "c"))
        eps, _ = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertEqual(len(eps), 1)
        self.assertEqual([c["subject"] for c in eps[0].commits], ["a", "b", "c"])

    def test_unclaimed_group_counted(self):
        s = session("s", "/x", datetime(2026, 11, 3, 10, tzinfo=UTC), minutes=5)
        log = self.log(("2026-11-03T10:02:00+00:00", "near"), ("2026-11-03T20:00:00+00:00", "far"))
        eps, info = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertEqual(len(eps), 1)
        self.assertEqual(len(eps[0].commits), 1)
        self.assertEqual(info["unclaimed_commit_groups"], 1)

    def test_commit_subject_redacted(self):
        key = "sk-ant-api03-" + "A1b2C3d4" * 4
        s = session("s", "/x", datetime(2026, 11, 3, 10, tzinfo=UTC))
        log = self.log(("2026-11-03T10:02:00+00:00", "rotate " + key))
        eps, _ = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertNotIn("sk-ant-", eps[0].commits[0]["subject"])

    def test_non_ascii_subject(self):
        s = session("s", "/x", datetime(2026, 11, 3, 10, tzinfo=UTC))
        log = self.log(("2026-11-03T10:02:00+00:00", "ajouter le caf\u00e9 \u2615"))
        eps, _ = build_episodes([s], SINCE, None, git_logs={"/x": log})
        self.assertEqual(eps[0].commits[0]["subject"], "ajouter le caf\u00e9 \u2615")

    def test_mixed_agent(self):
        a = session("a", "/x", datetime(2026, 11, 3, 10, tzinfo=UTC))
        b = session("b", "/x", datetime(2026, 11, 3, 10, 3, tzinfo=UTC), agent="codex")
        log = "%s\t2026-11-03T10:04:00+00:00\tship\n\n" % ("b" * 40)
        eps, _ = build_episodes([a, b], SINCE, None, git_logs={"/x": log})
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].agent, "mixed")

    def test_excerpt_redacted(self):
        key = "sk-ant-api03-" + "A1b2C3d4" * 4
        s = session("a", "", datetime(2026, 11, 3, tzinfo=UTC), prompts=["use key " + key])
        eps, _ = build_episodes([s], SINCE, None)
        self.assertNotIn("sk-ant-", eps[0].excerpt)
        self.assertNotIn(key[10:], eps[0].excerpt)

    def test_excerpt_capped(self):
        s = session("a", "", datetime(2026, 11, 3, tzinfo=UTC), prompts=["x" * 5000] * 20)
        eps, _ = build_episodes([s], SINCE, None)
        self.assertLessEqual(len(eps[0].excerpt), EXCERPT_CAP)
        self.assertIn("[shell] git status", eps[0].excerpt)

    def test_budget_samples_500_sessions(self):
        ss = [session("s%d" % i, "/proj/%d" % (i % 5),
                      datetime(2026, 11, 2, tzinfo=UTC) + timedelta(hours=7 * i), prompts=["p"] * (1 + i % 4))
              for i in range(500)]
        t0 = time.time()
        eps, info = build_episodes(ss, SINCE, None, git_logs={})
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(len(eps), 60)
        self.assertEqual(info, {"total": 500, "kept": 60, "sampled": True, "unclaimed_commit_groups": 0})
        again, _ = build_episodes(ss, SINCE, None, git_logs={})
        self.assertEqual([e.id for e in eps], [e.id for e in again])

    def test_hash_stable(self):
        s = session("a", "", datetime(2026, 11, 3, tzinfo=UTC))
        one, _ = build_episodes([s], SINCE, None)
        two, _ = build_episodes([s], SINCE, None)
        self.assertEqual(one[0].content_hash, two[0].content_hash)
        self.assertEqual(len(one[0].content_hash), 64)


if __name__ == "__main__":
    unittest.main()
