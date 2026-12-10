"""The AQ command line: scan, judge, report, and pending/prompt/submit for scoring in your own agent.

Everything between the commands lives in the work directory (default ./work):

    signals.json          counted signals for the scanned window
    scan.json             what the last scan found (counts, window, sampling)
    episodes/<id>.json    one redacted episode each, datetimes as ISO strings
    plan.json             list of episode ids that still need judging (the cache: an episode is
                          done when scores/<id>.json holds a judged result for its content_hash)
    scores/<id>.json      the judge's result. The top level is what report.py and judge_report read:
                          the first judged run's reasons and quotes, plus "scores", the per-axis mean
                          over the judged runs. Alongside it, "runs" lists every run as the judge
                          returned it (judged or unjudged) and "mean" repeats the per-axis mean.
    profile.json          the report-level judgement (archetype, patterns, growth edge)
"""
import argparse
import json
import re
import shutil
import sys
import webbrowser
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from aq import __version__, term
from aq.episodes import Episode, build_episodes, session_span
from aq.judge import (AXES, JudgeFailed, build_episode_prompt, build_report_prompt, check_episode_answer,
                      check_report_answer, episode_result, is_judged, judge_episode, judge_report,
                      extract_json, report_result)
from aq.parsers.claude import parse_claude
from aq.public import AGENT_NAMES
from aq.parsers.codex import parse_codex
from aq.rubric import RUBRIC_VERSION
from aq.signals import compute_signals

DEFAULT_CLAUDE_DIR = "~/.claude/projects"
DEFAULT_CODEX_DIR = "~/.codex/sessions"
SECONDS_PER_CALL = 20
JUDGE_LABEL = {"claude": "claude", "codex": "codex", "agent": "your own agent session"}
AGENT = "agent"

_SINCE = re.compile(r"^(\d+)d$", re.IGNORECASE)
_EPISODE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_when(value: str, end_of_day: bool = False) -> datetime:
    """'30d' means 30 days ago; YYYY-MM-DD means local midnight (end of that day for --until)."""
    match = _SINCE.match(value.strip())
    if match:
        return datetime.now(timezone.utc) - timedelta(days=int(match.group(1)))
    try:
        day = datetime.strptime(value.strip(), "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not like 30d or 2026-01-31" % value)
    local = day.astimezone()
    return (local + timedelta(days=1) - timedelta(seconds=1)) if end_of_day else local


def _since(value: str) -> datetime:
    return parse_when(value)


def _until(value: str) -> datetime:
    return parse_when(value, end_of_day=True)


def project_name(cwd: str) -> str:
    return (cwd or "").rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1].lower()


def episode_from_dict(d: dict) -> Episode:
    return Episode(
        id=d["id"], sessions=list(d["sessions"]), agent=d["agent"], cwd=d["cwd"],
        start=datetime.fromisoformat(d["start"]), end=datetime.fromisoformat(d["end"]),
        commits=list(d["commits"]), prompt_count=d["prompt_count"], signals=dict(d["signals"]),
        excerpt=d["excerpt"], content_hash=d["content_hash"],
    )


def load_episode(path: Path) -> Optional[Episode]:
    data = _load(path)
    try:
        return episode_from_dict(data)
    except (KeyError, TypeError, ValueError):
        return None


def load_score(work: Path, ep_id: str, content_hash: Optional[str] = None) -> Optional[dict]:
    """The stored score for an episode, or None when missing or made from different content."""
    score = _load(work / "scores" / (ep_id + ".json"))
    if not isinstance(score, dict):
        return None
    if content_hash is not None and score.get("content_hash") != content_hash:
        return None
    return score


def judged_runs(score: Optional[dict]) -> List[dict]:
    """The judged runs stored in a score; a score from before runs were kept counts as one."""
    if not is_judged(score):
        return []
    runs = score.get("runs")
    if isinstance(runs, list):
        return [r for r in runs if isinstance(r, dict) and r.get("status") == "judged"]
    return [score]


def combine_runs(runs: List[dict]) -> dict:
    """One score from several judge runs: per-axis mean over the judged ones.

    run_count is how many judged runs the mean rests on; judge compares it with --repeat.
    """
    judged = [r for r in runs if r.get("status") == "judged"]
    if not judged:
        last = runs[-1]
        return {"episode_id": last["episode_id"], "status": "unjudged", "error": last.get("error", ""),
                "prompt_count": last.get("prompt_count"), "content_hash": last.get("content_hash"),
                "runs": runs, "run_count": 0}
    mean = {a: round(sum(r["scores"][a] for r in judged) / len(judged), 2) for a in AXES}
    first = judged[0]
    return dict(first, scores=mean, mean=mean, runs=runs, run_count=len(judged))


def _read_sessions(label: str, parse, root: Path) -> list:
    skipped: List[Path] = []
    try:
        found = parse(root, skipped) if parse is parse_codex else parse(root)
        for path in skipped:
            print("warning: skipped unreadable %s file %s" % (label, path), file=sys.stderr)
        return found
    except OSError as exc:
        print("warning: could not read all of the %s sessions in %s: %s" % (label, root, exc),
              file=sys.stderr)
        return []


def _pluralise(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _git_logs(items: List[str]) -> Optional[Dict[str, str]]:
    """--git-log CWD=FILE values as {cwd: log text}; raises ValueError with a message."""
    if not items:
        return None
    logs = {}
    for item in items:
        cwd, sep, path = item.partition("=")
        if not sep or not cwd or not path:
            raise ValueError("--git-log takes CWD=FILE, got %r" % item)
        try:
            logs[cwd] = Path(path).expanduser().read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            raise ValueError("--git-log could not read %s: %s" % (path, err))
    return logs


def _scan(args) -> Tuple[int, Optional[dict]]:
    """Read the sessions and write the work directory. Returns the exit code and, when there was
    something to scan, what was found."""
    try:
        git_logs = _git_logs(args.git_log)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2, None
    claude_dir = Path(args.claude_dir).expanduser()
    codex_dir = Path(args.codex_dir).expanduser()
    sessions = (_read_sessions("Claude Code", parse_claude, claude_dir)
                + _read_sessions("Codex", parse_codex, codex_dir))
    if not sessions:
        print("No Claude Code or Codex sessions found in %s and %s" % (claude_dir, codex_dir))
        return 0, None

    want = {p.lower() for p in args.project}
    skip = {p.lower() for p in args.exclude}
    if want:
        sessions = [s for s in sessions if project_name(s.cwd) in want]
    sessions = [s for s in sessions if project_name(s.cwd) not in skip]

    since, until = args.since, args.until
    sessions = [s for s in sessions if session_span(s) and session_span(s)[1] >= since
                and (not until or session_span(s)[0] <= until)]
    if not sessions:
        print("Found sessions, but none match the window and project filters. "
              "Try a longer --since or fewer --project/--exclude.")
        return 0, None

    work = Path(args.work)
    signals = compute_signals(sessions, None)
    episodes, info = build_episodes(sessions, since, until, use_gh=args.use_gh,
                                    max_episodes=args.max_episodes, git_logs=git_logs)

    _dump(work / "signals.json", signals)
    episodes_dir = work / "episodes"
    episodes_dir.mkdir(parents=True, exist_ok=True)
    before = {}
    for stale in episodes_dir.glob("*.json"):
        old = load_episode(stale)
        before[stale.stem] = old.content_hash if old else None
        stale.unlink()
    (work / ".gitignore").write_text("*\n", encoding="utf-8")
    for ep in episodes:
        _dump(episodes_dir / (ep.id + ".json"), asdict(ep))

    (work / "profile.json").unlink(missing_ok=True)
    plan = [ep.id for ep in episodes if not is_judged(load_score(work, ep.id, ep.content_hash))]
    _dump(work / "plan.json", plan)
    per_agent = {}
    for s in sessions:
        per_agent[s.agent] = per_agent.get(s.agent, 0) + 1
    first = min(session_span(s)[0] for s in sessions)
    window = (until or datetime.now(timezone.utc)) - max(since, first)
    window_days = max(1, -(-int(window.total_seconds()) // 86400))
    _dump(work / "scan.json", {"days_seen": window_days, "sessions": per_agent, "total": info["total"], "kept": info["kept"],
                               "sampled": info["sampled"], "since": since.isoformat(),
                               "until": until.isoformat() if until else None,
                               "active_days": signals.get("active_days", 0)})
    return 0, {"work": work, "sessions": per_agent, "kept": info["kept"], "total": info["total"],
               "sampled": info["sampled"], "plan": plan}


def cmd_scan(args) -> int:
    code, found = _scan(args)
    if found is None:
        return code
    work, per_agent, plan = found["work"], found["sessions"], found["plan"]
    print("Note: %s holds excerpts of your prompts (keys and passwords redacted) and your project "
          "paths. Keep it to yourself and delete it when you are done." % work)
    print("Sessions: %s" % (", ".join("%d %s" % (n, a) for a, n in sorted(per_agent.items()))))
    print("Episodes: %d kept of %d%s" % (found["kept"], found["total"],
                                         " (sampled down to --max-episodes %d)" % args.max_episodes
                                         if found["sampled"] else ""))
    print("To judge: %d (%d already scored)" % (len(plan), found["kept"] - len(plan)))
    if plan:
        print("Estimate: about %s for one run each (~%ds per call)"
              % (_minutes(len(plan)), SECONDS_PER_CALL))
        print("Next: score them with `judge`, or in your own agent with `pending`, `prompt` and `submit`")
    else:
        print("Next: `report`")
    return 0


def _interactive() -> bool:
    return sys.stdin.isatty()


def _confirm(message: str, assume_yes: bool, prompt: str = "Continue? [y/N] ") -> bool:
    print(message)
    if assume_yes:
        return True
    if not _interactive():
        print("Not running interactively and no --yes given, so nothing was run.", file=sys.stderr)
        return False
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _judge_kwargs(runner) -> dict:
    return {"runner": runner} if runner is not None else {}


def _minutes(calls: int) -> str:
    return _pluralise(max(1, round(calls * SECONDS_PER_CALL / 60)), "minute")


def _calls_message(calls: int, judge: str, detail: str = "") -> str:
    return "This will make %s to %s on your plan%s (about %s)." % (
        _pluralise(calls, "call"), JUDGE_LABEL[judge], detail, _minutes(calls))


def _stopped(judge: str, exc: Exception, kept: int) -> int:
    print("aq: %s failed: %s. Stopped; %s kept." % (judge, exc, _pluralise(kept, "score")),
          file=sys.stderr)
    return 1


def _judge_todo(work: Path, repeat: int) -> List[Tuple[Episode, int]]:
    """Each episode that has fewer than `repeat` judged runs, with how many it is missing."""
    todo = []
    for path in sorted((work / "episodes").glob("*.json")):
        ep = load_episode(path)
        if ep is None:
            continue
        have = len(judged_runs(load_score(work, ep.id, ep.content_hash)))
        if have < repeat:
            todo.append((ep, repeat - have))
    return todo


def _judge_each(work: Path, todo: List[Tuple[Episode, int]], judge: str, runner, on_result
                ) -> Tuple[int, int, Optional[JudgeFailed]]:
    """Judge and save every episode in `todo`, calling on_result(i, episode, result, runs) after each.
    Returns (judged, unjudged, failure); a failure stops the loop, keeping what was saved."""
    done = unjudged = 0
    for i, (ep, missing) in enumerate(todo, 1):
        kept = judged_runs(load_score(work, ep.id, ep.content_hash))
        runs = list(kept)
        try:
            for _ in range(missing):
                runs.append(judge_episode(ep, judge, **_judge_kwargs(runner)))
        except JudgeFailed as exc:
            if len(runs) > len(kept):
                _save_score(work, runs)
            return done, unjudged, exc
        result = _save_score(work, runs)
        if result["status"] == "judged":
            done += 1
        else:
            unjudged += 1
        on_result(i, ep, result, runs)
    return done, unjudged, None


def cmd_judge(args, runner=None) -> int:
    work = Path(args.work)
    if not isinstance(_load(work / "plan.json"), list):
        print("No plan found in %s. Run `scan` first." % work, file=sys.stderr)
        return 2
    repeat = max(1, args.repeat)
    todo = _judge_todo(work, repeat)
    if not todo:
        print("Nothing to judge: every episode already has %s." % _pluralise(repeat, "run"))
        return 0

    calls = sum(missing for _, missing in todo)
    detail = " (%s x %d)" % (_pluralise(len(todo), "episode"), repeat) if repeat > 1 else \
        " (%s)" % _pluralise(len(todo), "episode")
    if not _confirm(_calls_message(calls, args.judge, detail), args.yes):
        return 1

    def show(i, ep, result, runs):
        if result["status"] == "judged":
            avg = sum(result["scores"].values()) / len(AXES)
            bad = sum(1 for r in runs if r["status"] != "judged")
            note = " (%d of %d runs unjudged)" % (bad, len(runs)) if bad else ""
            print("[%d/%d] %s judged, mean %.1f%s" % (i, len(todo), ep.id, avg, note))
        else:
            print("[%d/%d] %s unjudged: %s" % (i, len(todo), ep.id, result.get("error", "")))

    done, unjudged, failure = _judge_each(work, todo, args.judge, runner, show)
    if failure:
        return _stopped(args.judge, failure, done)
    print("Judged %d, unjudged %d. Next: `report`" % (done, unjudged))
    return 0


def _save_score(work: Path, runs: List[dict]) -> dict:
    result = combine_runs(runs)
    _dump(work / "scores" / (result["episode_id"] + ".json"), result)
    (work / "profile.json").unlink(missing_ok=True)
    return result


def _collect_scores(work: Path) -> List[dict]:
    scores = []
    for path in sorted((work / "episodes").glob("*.json")):
        ep = load_episode(path)
        score = load_score(work, ep.id, ep.content_hash) if ep else None
        if score:
            scores.append(score)
    return scores


def _pending_ids(work: Path) -> Optional[List[str]]:
    plan = _load(work / "plan.json")
    if not isinstance(plan, list):
        return None
    pending = []
    for ep_id in plan:
        ep = _episode(work, ep_id)
        if ep and not is_judged(load_score(work, ep.id, ep.content_hash)):
            pending.append(ep.id)
    return pending


def _episode(work: Path, ep_id: str) -> Optional[Episode]:
    if not isinstance(ep_id, str) or not _EPISODE_ID.match(ep_id):
        return None
    return load_episode(work / "episodes" / (ep_id + ".json"))


def cmd_pending(args) -> int:
    pending = _pending_ids(Path(args.work))
    if pending is None:
        print("No plan found in %s. Run `scan` first." % args.work, file=sys.stderr)
        return 2
    for ep_id in pending:
        print(ep_id)
    return 0


def _profile_inputs(work: Path):
    scores = _collect_scores(work)
    signals = _load(work / "signals.json")
    if signals is None or not any(is_judged(s) for s in scores):
        print("No scored episodes in %s yet. Score the ones `pending` lists first."
              % work, file=sys.stderr)
        return None
    return scores, signals


def cmd_prompt(args) -> int:
    work = Path(args.work)
    if args.profile:
        inputs = _profile_inputs(work)
        if inputs is None:
            return 2
        print(build_report_prompt(*inputs))
        return 0
    if not args.episode:
        print("Give an episode id from `pending`, or --profile.", file=sys.stderr)
        return 2
    ep = _episode(work, args.episode)
    if ep is None:
        print("No episode %s in %s." % (args.episode, work), file=sys.stderr)
        return 2
    print(build_episode_prompt(ep))
    return 0


def _rejected(errors: List[str]) -> int:
    print("aq: answer not saved. Fix these and submit again:", file=sys.stderr)
    for error in errors:
        print("  - %s" % error, file=sys.stderr)
    return 1


def cmd_submit(args) -> int:
    work = Path(args.work)
    try:
        text = Path(args.file).read_text(encoding="utf-8")
    except OSError as exc:
        print("aq: could not read %s: %s" % (args.file, exc), file=sys.stderr)
        return 2
    if args.profile:
        inputs = _profile_inputs(work)
        if inputs is None:
            return 2
        obj, errors = check_report_answer(text, *inputs)
        if errors:
            return _rejected(errors)
        _dump(work / "profile.json", report_result(obj))
        print("Profile saved. Next: `report`")
        return 0
    if not args.episode:
        print("Give an episode id from `pending`, or --profile.", file=sys.stderr)
        return 2
    ep = _episode(work, args.episode)
    if ep is None:
        print("No episode %s in %s." % (args.episode, work), file=sys.stderr)
        return 2
    obj, errors = check_episode_answer(ep, text)
    if obj is not None and _answer_id(text) not in (None, ep.id):
        errors = ["episode_id is %r but this is episode %s" % (_answer_id(text), ep.id)] + errors
    if errors:
        return _rejected(errors)
    result = _save_score(work, [episode_result(ep, obj, AGENT)])
    left = len(_pending_ids(work) or [])
    print("Saved %s (mean %.1f). %d left." % (ep.id, sum(result["scores"].values()) / len(AXES), left))
    return 0


def _answer_id(text: str) -> Optional[str]:
    obj = extract_json(text, "scores")
    value = obj.get("episode_id") if isinstance(obj, dict) else None
    return value if isinstance(value, str) else None


def _path(value: str) -> Path:
    return Path(value).expanduser()


def _report_judge(args, scores: List[dict]) -> str:
    """The judge named on the command line, else the one that scored most episodes."""
    if args.judge:
        return args.judge
    used = Counter(s.get("judge") for s in scores if is_judged(s) and s.get("judge") in JUDGE_LABEL)
    return used.most_common(1)[0][0] if used else "claude"


def _episode_meta(work: Path, scores: List[dict]) -> Dict[str, dict]:
    """Date, project folder name and agent for each scored episode, for the report's evidence table."""
    out = {}
    for s in scores:
        ep_id = s.get("episode_id")
        if not isinstance(ep_id, str) or not _EPISODE_ID.match(ep_id):
            continue
        ep = _load(work / "episodes" / (ep_id + ".json"))
        if not isinstance(ep, dict):
            continue
        start, cwd = ep.get("start"), ep.get("cwd")
        signals = ep.get("signals") if isinstance(ep.get("signals"), dict) else {}
        out[ep_id] = {"date": start[:10] if isinstance(start, str) else None,
                      "project": Path(cwd).name if isinstance(cwd, str) and cwd else None,
                      "agent": ep.get("agent"),
                      "outcomes": signals.get("outcomes") if isinstance(signals.get("outcomes"), dict) else {}}
    return out


def _write_report(work: Path, out: Path, judge: str, signals: dict, scores: List[dict], profile: dict
                  ) -> Tuple[Dict[str, Path], dict]:
    """Write the report files. Returns their paths and the public scores they were built from."""
    from aq import report
    from aq.public import public_scores
    judged = [s for s in scores if is_judged(s)]
    scan = _load(work / "scan.json") or {}
    meta = {"rubric_version": RUBRIC_VERSION, "judge_model": JUDGE_LABEL.get(judge, judge),
            "days_seen": scan.get("days_seen"), "sampled": bool(scan.get("sampled")),
            "tool_version": __version__}
    paths = report.write_outputs(out, signals, scores, profile, meta, _episode_meta(work, judged))
    return paths, public_scores(signals, scores, profile, meta)


def cmd_report(args, runner=None) -> int:
    try:
        from aq import report  # noqa: F401
    except ImportError:
        print("aq: the report module is not installed in this copy.", file=sys.stderr)
        return 1
    work = Path(args.work)
    signals = _load(work / "signals.json")
    scores = _collect_scores(work)
    judged = [s for s in scores if is_judged(s)]
    if signals is None or not judged:
        print("No judged episodes in %s. Run `scan` and `judge` first." % work, file=sys.stderr)
        return 2

    judge = _report_judge(args, scores)
    profile = _load(work / "profile.json")
    if not isinstance(profile, dict) or profile.get("status") != "judged":
        if judge == AGENT:
            print("No profile yet. Run `prompt --profile`, answer it, then "
                  "`submit --profile --file <answer>`.", file=sys.stderr)
            return 2
        if not _confirm(_calls_message(1, judge, " to write the profile"), args.yes):
            return 1
        try:
            profile = judge_report(scores, signals, judge, **_judge_kwargs(runner))
        except JudgeFailed as exc:
            return _stopped(judge, exc, len(judged))
        if profile.get("status") != "judged":
            print("aq: the judge could not write the profile: %s" % profile.get("error", ""),
                  file=sys.stderr)
            return 1
        _dump(work / "profile.json", profile)

    outputs, _ = _write_report(work, Path(args.out), judge, signals, scores, profile)
    print("Report: %s" % outputs["report"])
    print("scores.json, share.svg and aq-badge.svg are safe to share; the report's \"Share your AQ\" panel has a "
          "ready-made post. report.html quotes your own prompts, so keep it to yourself.")
    return 0


def cmd_benchmark(args) -> int:
    from aq.benchmark import MIN_PEOPLE, build
    from aq.compare import load_records
    records, problems = load_records([Path(p) for p in args.paths])
    for problem in problems:
        print("skipped %s" % problem, file=sys.stderr)
    if not records:
        print("No AQ results found in %s." % ", ".join(args.paths), file=sys.stderr)
        return 2
    data = build(records)
    Path(args.out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for version, slot in sorted(data["versions"].items()):
        shown = "shown in reports" if slot["n"] >= MIN_PEOPLE else "hidden until %d" % MIN_PEOPLE
        print("rubric %s: %d people (%s)" % (version, slot["n"], shown))
    print("Wrote %s" % args.out)
    return 0


def cmd_compare(args) -> int:
    from aq.compare import compare, format_table, load_records
    records, problems = load_records([Path(p) for p in args.paths])
    for problem in problems:
        print("skipped %s" % problem, file=sys.stderr)
    if not records:
        print("No AQ results found in %s." % ", ".join(args.paths), file=sys.stderr)
        return 2
    result = compare(records)
    print(json.dumps(result, indent=2) if args.json else format_table(result))
    return 0


REPORT_DIR = "~/aq-report"


def _installed_judge() -> Optional[str]:
    return next((name for name in ("claude", "codex") if shutil.which(name)), None)


def _box(t: term.Term, lines: List[str]) -> str:
    """Lines (plain text) in a rounded box, drawn dim."""
    inner = max(len(line) for line in lines) + 2
    edge = lambda left, right: t.paint(t.sym(left, "+") + t.sym("─", "-") * inner + t.sym(right, "+"), "dim")
    side = t.paint(t.sym("│", "|"), "dim")
    return "\n".join([edge("╭", "╮")] + ["%s %s %s" % (side, line.ljust(inner - 2), side) for line in lines]
                     + [edge("╰", "╯")])


def cmd_run(args, runner=None) -> int:
    """Everything in one go: scan, one confirmation, score, write the report, open it."""
    judge = args.judge or _installed_judge()
    if judge is None:
        print("AQ scores your work with your own Claude Code or Codex, and neither `claude` nor `codex` "
              "is on your PATH. Install one, or run AQ inside Claude Code with /aq:run.", file=sys.stderr)
        return 2
    t = term.Term()
    tick = t.paint(t.sym("✓", "ok"), "green")
    t.say("%s %s  %s" % (t.paint(t.sym("◆", "*"), "magenta"), t.paint("AQ", "bold"),
                         t.paint("Agent Quotient · v%s" % __version__, "dim")))
    t.say()

    out = Path(args.out).expanduser()
    work = out / "work"
    scan = ["scan", "--out", str(work), "--since", args.since, "--max-episodes", str(args.max_episodes),
            "--claude-dir", args.claude_dir, "--codex-dir", args.codex_dir]
    for name in args.project:
        scan += ["--project", name]
    for name in args.exclude:
        scan += ["--exclude", name]
    code, found = _scan(build_parser().parse_args(scan))
    if found is None:
        return code
    window = "last %s days" % args.since[:-1] if _SINCE.match(args.since) else "since %s" % args.since
    agents = " · ".join("%d %s" % (n, AGENT_NAMES.get(a, a)) for a, n in sorted(found["sessions"].items()))
    t.say("%s Read %-22s %s" % (tick, _pluralise(sum(found["sessions"].values()), "session"), t.paint(agents, "dim")))
    if not found["kept"]:
        t.say("No finished pieces of work in the %s. Try a longer window, like --since 60d." % window)
        return 0
    t.say("%s Found %-21s %s" % (tick, _pluralise(found["kept"], "piece") + " of work", t.paint(
        window + (", sampled down to %d" % args.max_episodes if found["sampled"] else ""), "dim")))
    t.say(t.paint("  %s holds excerpts of your prompts (keys and passwords redacted). Keep it to yourself."
                  % term.home(work), "dim"))
    t.say()

    todo = _judge_todo(work, 1)
    calls = len(todo) + 1  # every episode still to score, then the profile
    cached = found["kept"] - len(todo)
    box = ["Your own %s scores your work, on your plan." % AGENT_NAMES.get(judge, judge),
           "%s · about %s%s" % (_pluralise(calls, "call"), _minutes(calls),
                                " · %d already scored" % cached if cached else "")]
    if not _confirm(_box(t, box), args.yes, "Continue? %s" % t.paint("[y/N] ", "dim")):
        return 1
    t.say()

    failure, unjudged, profile = None, 0, None
    with term.Progress(t, calls, SECONDS_PER_CALL) as bar:
        _, unjudged, failure = _judge_each(work, todo, judge, runner, lambda *_: bar.step())
        signals, scores = _load(work / "signals.json"), _collect_scores(work)
        judged = [s for s in scores if is_judged(s)]
        if failure is None and judged:
            bar.note("Writing your profile…")
            try:
                profile = judge_report(scores, signals, judge, **_judge_kwargs(runner))
            except JudgeFailed as exc:
                failure = exc
            bar.step()
    if failure:
        return _stopped(judge, failure, len(judged))
    if not judged:
        other = "codex" if judge == "claude" else "claude"
        print("aq: none of your work could be scored, so there is no report. Try again in a minute; if it "
              "keeps happening, try scoring with --judge %s." % other, file=sys.stderr)
        return 1
    if profile.get("status") != "judged":
        print("aq: the judge could not write the profile: %s" % profile.get("error", ""), file=sys.stderr)
        return 1
    _dump(work / "profile.json", profile)
    t.say("%s Scored %s%s" % (tick, _pluralise(len(judged), "piece") + " of work",
                              t.paint(" · %d couldn't be scored and were left out" % unjudged, "dim")
                              if unjudged else ""))
    t.say()

    from aq.report import first_screen
    paths, public = _write_report(work, out, judge, signals, scores, profile)
    opened = _interactive() and not args.no_open
    if opened:
        webbrowser.open(paths["report"].resolve().as_uri())
    term.score_card(t, public, first_screen(public, profile), paths["report"], opened)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="aq",
                                 description="Profile how you use Claude Code and Codex.")
    sub = ap.add_subparsers(dest="cmd", metavar="{run,scan,judge,report,pending,prompt,submit,compare,benchmark}")

    run = sub.add_parser("run", help="do it all: scan, score with your own agent, write and open the report "
                                     "(the default when no command is given)")
    run.add_argument("--since", default="30d", help="30d or YYYY-MM-DD (default 30d)")
    run.add_argument("--project", action="append", default=[], help="only this project; repeatable")
    run.add_argument("--exclude", action="append", default=[], help="skip this project; repeatable")
    run.add_argument("--max-episodes", type=int, default=60)
    run.add_argument("--judge", choices=("claude", "codex"), default=None,
                     help="which agent scores (default: claude if installed, else codex)")
    run.add_argument("--out", default=REPORT_DIR, help="where the report goes (default %s)" % REPORT_DIR)
    run.add_argument("--yes", action="store_true", help="skip the confirmation")
    run.add_argument("--no-open", action="store_true", help="don't open the report when done")
    run.add_argument("--claude-dir", default=DEFAULT_CLAUDE_DIR, help=argparse.SUPPRESS)
    run.add_argument("--codex-dir", default=DEFAULT_CODEX_DIR, help=argparse.SUPPRESS)

    scan = sub.add_parser("scan", help="read your sessions and plan what to judge")
    scan.add_argument("--claude-dir", default=DEFAULT_CLAUDE_DIR)
    scan.add_argument("--codex-dir", default=DEFAULT_CODEX_DIR)
    scan.add_argument("--since", type=_since, default=parse_when("30d"),
                      help="30d or YYYY-MM-DD (default 30d)")
    scan.add_argument("--until", type=_until, default=None, help="YYYY-MM-DD, inclusive")
    scan.add_argument("--project", action="append", default=[],
                      help="only this project (last folder of the cwd); repeatable")
    scan.add_argument("--exclude", action="append", default=[],
                      help="skip this project; repeatable")
    scan.add_argument("--max-episodes", type=int, default=60)
    scan.add_argument("--use-gh", action="store_true", help="group commits by PR using gh")
    scan.add_argument("--git-log", action="append", default=[], metavar="CWD=FILE",
                      help="read commits for the project at CWD from this saved `git log --numstat "
                           "--format=%%H%%x09%%aI%%x09%%s` output instead of running git; when given, "
                           "git is not run for any project (used by the test personas)")
    scan.add_argument("--out", "--work", dest="work", type=_path, default="work", help="work directory")

    judge = sub.add_parser("judge", help="score the planned episodes")
    judge.add_argument("--judge", choices=("claude", "codex"), default="claude")
    judge.add_argument("--repeat", type=int, default=1, help="judge each episode N times and average")
    judge.add_argument("--yes", action="store_true", help="skip the confirmation")
    judge.add_argument("--work", type=_path, default="work")

    rep = sub.add_parser("report", help="write the report")
    rep.add_argument("--judge", choices=("claude", "codex", AGENT), default=None,
                     help="who writes the profile (default: whoever scored most episodes)")
    rep.add_argument("--yes", action="store_true", help="skip the confirmation")
    rep.add_argument("--work", type=_path, default="work")
    rep.add_argument("--out", type=_path, default=".", help="where to write the report files")

    pend = sub.add_parser("pending", help="list episodes that still need a score (agent scoring)")
    pend.add_argument("--work", type=_path, default="work")

    prm = sub.add_parser("prompt", help="print the scoring prompt for one episode, or --profile")
    prm.add_argument("episode", nargs="?")
    prm.add_argument("--profile", action="store_true", help="the report-level prompt instead")
    prm.add_argument("--work", type=_path, default="work")

    sbm = sub.add_parser("submit", help="check an answer and save it")
    sbm.add_argument("episode", nargs="?")
    sbm.add_argument("--profile", action="store_true", help="the answer is the report-level profile")
    sbm.add_argument("--file", type=_path, required=True, help="file holding the JSON answer")
    sbm.add_argument("--work", type=_path, default="work")

    cmp_ = sub.add_parser("compare", help="compare published scores.json files with their reference scores")
    cmp_.add_argument("paths", nargs="+", help="result files or folders of them")
    cmp_.add_argument("--json", action="store_true", help="print the numbers as JSON")

    bm = sub.add_parser("benchmark", help="build the comparison file from published scores.json files")
    bm.add_argument("paths", nargs="+", help="result files or folders of them")
    bm.add_argument("--out", type=_path, default=Path(__file__).resolve().parent / "benchmark.json",
                    help="where to write it (default: the benchmark.json that ships with AQ)")
    return ap


def main(argv: Optional[List[str]] = None, runner=None) -> int:
    ap = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    # Plain `aq` (or only options, like `aq --since 60d`) means `run`.
    args = ap.parse_args(["run"] + argv if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help")
                         else argv)
    if args.cmd == "run":
        return cmd_run(args, runner)
    if args.cmd == "scan":
        return cmd_scan(args)
    if args.cmd == "judge":
        return cmd_judge(args, runner)
    if args.cmd == "report":
        return cmd_report(args, runner)
    if args.cmd == "pending":
        return cmd_pending(args)
    if args.cmd == "prompt":
        return cmd_prompt(args)
    if args.cmd == "submit":
        return cmd_submit(args)
    if args.cmd == "compare":
        return cmd_compare(args)
    if args.cmd == "benchmark":
        return cmd_benchmark(args)
    ap.print_help()
    return 2
