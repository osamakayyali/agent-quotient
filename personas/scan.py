"""Build the test personas and scan each one, ready for scoring.

    python3 personas/scan.py OUT_DIR [ids ...]

Writes OUT_DIR/<id>/src (the transcript files) and OUT_DIR/<id>/work (the scan). Both agent
folders are always passed to `aq scan`, using an empty folder for an agent the persona does not
use, and the persona's own git log stands in for running git. Leaving a folder out would make
`scan` fall back to the real ~/.claude or ~/.codex and mix your own sessions into the test set,
so this script refuses to finish if any episode comes from outside the personas' invented
/Users/example paths.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from personas.build import build  # noqa: E402

PERSONA_ROOT = "/Users/example/"
WINDOW = ("--since", "2026-11-01", "--until", "2026-12-01")


def scan_persona(spec: dict, out: Path) -> Path:
    src, work, empty = out / "src", out / "work", out / "empty"
    build(spec, src)
    dirs = {}
    for agent in ("claude", "codex"):
        dirs[agent] = src / agent if (src / agent).is_dir() else empty / agent
        dirs[agent].mkdir(parents=True, exist_ok=True)
    log = src / "git" / (spec["id"] + ".log")
    git = ["--git-log", "%s=%s" % (spec["project"]["cwd"], log)] if log.is_file() else []
    done = subprocess.run([sys.executable, "-m", "aq", "scan", "--claude-dir", str(dirs["claude"]),
                           "--codex-dir", str(dirs["codex"]), *git, *WINDOW, "--out", str(work)],
                          capture_output=True, text=True, cwd=HERE.parent)
    if done.returncode:
        raise SystemExit("aq scan failed for %s:\n%s" % (spec["id"], done.stderr))
    for path in (work / "episodes").glob("*.json"):
        cwd = json.loads(path.read_text(encoding="utf-8")).get("cwd", "")
        if not cwd.startswith(PERSONA_ROOT):
            shutil.rmtree(work)
            raise SystemExit("%s came from outside the personas; deleted %s and stopped." % (path.name, work))
    return work


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out")
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    specs = sorted((HERE / "specs").glob("*.json"))
    for path in specs:
        spec = json.loads(path.read_text(encoding="utf-8"))
        if args.ids and spec["id"] not in args.ids:
            continue
        work = scan_persona(spec, Path(args.out) / spec["id"])
        print("%s: %d episodes in %s" % (spec["id"], len(list((work / "episodes").glob("*.json"))), work))
    return 0


if __name__ == "__main__":
    sys.exit(main())
