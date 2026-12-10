"""Run the real `npx agent-quotient` flow on the repo's made-up personas with a fake scorer."""
import json, shutil, sys, time
from pathlib import Path
REPO, S = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO))
import tests.test_cli as T
from aq import cli, term
from personas.build import build

sessions = S / "sessions"
for spec in sorted((REPO / "personas/specs").glob("*.json")):
    build(json.loads(spec.read_text()), S / "built" / spec.stem)
    for agent in ("claude", "codex"):
        src = S / "built" / spec.stem / agent
        if src.exists():
            shutil.copytree(src, sessions / agent, dirs_exist_ok=True)

LIFT = {"shipping": 2, "user_sense": 2, "direction": 1, "foresight": 0, "craft": -1}
T.score_answer = lambda ep, v=6: {"episode_id": ep, "scores": {a: max(1, min(10, v + LIFT[a])) for a in LIFT},
                                  "reasons": {a: "ok" for a in LIFT}, "quotes": []}
start = time.monotonic()
real = time.monotonic
term.time.monotonic = lambda: start + (real() - start) * 20 / 0.14  # each call reads as the real ~20s

class Slow(T.FakeRunner):
    def __call__(self, *a, **k):
        time.sleep(0.14)
        return super().__call__(*a, **k)

cli.webbrowser.open = lambda url: True
sys.exit(cli.main(["--since", "60d", "--claude-dir", str(sessions / "claude"), "--codex-dir", str(sessions / "codex")],
                  runner=Slow(values=(6, 6, 5, 7, 6, 6, 7, 5))))
