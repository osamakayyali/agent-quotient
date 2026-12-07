"""The scoring rubric: its text, version and archetype list, all read from aq/rubric.md.

The rubric ships inside the package so it is found the same way from a cloned repo, a plugin
install or an installed package. The repo-root rubric.md only points here.
"""
import re
from pathlib import Path
from typing import FrozenSet, List

RUBRIC_PATH = Path(__file__).resolve().parent / "rubric.md"

_VERSION_RE = re.compile(r"^<!--\s*rubric-version:\s*(\S+)\s*-->\s*$")
_SAME_AXIS_RE = re.compile(r"^<!--\s*same-axis-rules-as:\s*(.+?)\s*-->\s*$", re.M)
_REPORT_PART = "\n## Part 2:"
_ARCHETYPES_HEADING = "### Archetypes"


def parse_version(text: str) -> str:
    first = text.split("\n", 1)[0]
    match = _VERSION_RE.match(first)
    if not match:
        raise ValueError("rubric.md must start with <!-- rubric-version: X -->, found %r" % first[:80])
    return match.group(1)


def parse_comparable(text: str) -> FrozenSet[str]:
    """This version plus any earlier ones the rubric says score the axes by the same rules, so
    their scores can sit side by side (deltas, progress). Declared as
    <!-- same-axis-rules-as: 0.3, 0.2 --> under the version line."""
    match = _SAME_AXIS_RE.search(text.split("\n# ", 1)[0])
    earlier = [v.strip() for v in match.group(1).split(",")] if match else []
    return frozenset([parse_version(text)] + [v for v in earlier if v])


def parse_archetypes(text: str) -> List[str]:
    """The #### headings under '### Archetypes', in order."""
    names: List[str] = []
    inside = False
    for line in text.splitlines():
        if line.strip() == _ARCHETYPES_HEADING:
            inside = True
        elif inside and line.startswith("#### "):
            names.append(line[5:].strip())
        elif inside and line.startswith(("# ", "## ", "### ")):
            break
    if not names:
        raise ValueError("rubric.md has no archetypes under %r" % _ARCHETYPES_HEADING)
    return names


_TEXT = RUBRIC_PATH.read_text(encoding="utf-8")

RUBRIC_VERSION = parse_version(_TEXT)
COMPARABLE_VERSIONS = parse_comparable(_TEXT)
ARCHETYPES = parse_archetypes(_TEXT)

# Every judge prompt starts with this line, so the parsers can drop the judge's own sessions
# if the agent saved them despite being told not to.
JUDGE_MARKER_PREFIX = "aq-judge v"
JUDGE_MARKER = JUDGE_MARKER_PREFIX + RUBRIC_VERSION


def is_judge_prompt(text: str) -> bool:
    return text.lstrip().startswith(JUDGE_MARKER_PREFIX)


def rubric_text() -> str:
    """The whole rubric: episode scoring and the report step."""
    return _TEXT


def episode_rubric_text() -> str:
    """Part 1 only, which is all an episode judge needs."""
    cut = _TEXT.find(_REPORT_PART)
    return _TEXT if cut < 0 else _TEXT[:cut].rstrip() + "\n"
