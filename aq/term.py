"""How the one-command run looks in a terminal: colour, a live progress line and the score card.

Colour and the live line are only used on a real terminal. Piped, logged, under NO_COLOR or with
TERM=dumb, the same calls print plain lines, and plain ASCII if the output can't encode Unicode.
"""
import os
import shutil
import sys
import textwrap
import threading
import time
from typing import Optional

from aq.judge import AXES
from aq.public import AXIS_NAMES, level_name

_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34", "magenta": "35",
          "cyan": "36"}
_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_EIGHTHS = " ▏▎▍▌▋▊▉"
LEVEL_COLOUR = {"Starting out": "yellow", "Solid": "cyan", "Strong": "green", "Exceptional": "magenta"}


def _encodes(stream, text: str) -> bool:
    try:
        text.encode(getattr(stream, "encoding", None) or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


class Term:
    def __init__(self, stream=None, colour: Optional[bool] = None):
        self.out = stream or sys.stdout
        tty = hasattr(self.out, "isatty") and self.out.isatty()
        self.live = tty and os.environ.get("TERM") != "dumb"
        self.colour = (self.live and "NO_COLOR" not in os.environ) if colour is None else colour
        self.unicode = _encodes(self.out, "█━✓╭⠋›→·")

    def paint(self, text: str, *styles: Optional[str]) -> str:
        styles = tuple(x for x in styles if x)
        if not self.colour or not styles:
            return text
        return "\033[%sm%s\033[0m" % (";".join(_CODES[s] for s in styles), text)

    def sym(self, fancy: str, plain: str) -> str:
        return fancy if self.unicode else plain

    def say(self, text: str = "") -> None:
        print(text, file=self.out, flush=True)

    def bar(self, value: float, width: int = 20, colour: Optional[str] = None) -> str:
        """value out of 10 as a bar `width` cells wide, to an eighth of a cell."""
        eighths = max(0, min(width * 8, round(value / 10 * width * 8)))
        if not self.unicode:
            full = eighths // 8
            return "#" * full + "-" * (width - full)
        full, part = divmod(eighths, 8)
        filled = "█" * full + (_EIGHTHS[part] if part else "")
        rest = "░" * (width - len(filled))
        return self.paint(filled, colour) + self.paint(rest, "dim") if colour else filled + rest


class Progress:
    """One line that redraws itself: spinner, bar, count and time left. Plain output gets a line per step."""

    def __init__(self, term: Term, total: int, seconds_each: float, label: str = "Scoring"):
        self.term, self.total, self.guess, self.label = term, total, seconds_each, label
        self.done, self.status, self.started = 0, "", time.monotonic()
        self._lock, self._stop, self._thread = threading.Lock(), threading.Event(), None

    def __enter__(self):
        if self.term.live:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
            self.term.out.write("\r\033[K")
            self.term.out.flush()

    def step(self, status: str = "") -> None:
        with self._lock:
            self.done += 1
            self.status = status
        if not self.term.live:
            self.term.say("%s %d/%d%s" % (self.label, self.done, self.total, " · " + status if status else ""))

    def note(self, status: str) -> None:
        """Change what the line says without counting a step (live only; plain output stays quiet)."""
        with self._lock:
            self.status = status

    def _left(self) -> str:
        left = self.total - self.done
        if left <= 0:
            return ""
        each = (time.monotonic() - self.started) / self.done if self.done else self.guess
        minutes = round(left * each / 60)
        return " · %s left" % ("under a minute" if minutes < 1 else "%d min" % minutes)

    def line(self, frame: int) -> str:
        t = self.term
        with self._lock:
            done, status = self.done, self.status
        width = 28
        n = round(done / self.total * width) if self.total else width
        bar = t.paint(t.sym("━", "#") * n, "magenta") + t.paint(t.sym("━", "-") * (width - n), "dim")
        spin = t.paint(_SPINNER[frame % len(_SPINNER)] if t.unicode else "-\\|/"[frame % 4], "magenta")
        tail = t.paint("%d/%d%s" % (done, self.total, self._left()), "dim")
        return "%s %s %s %s%s" % (spin, self.label, bar, tail, t.paint("  " + status, "dim") if status else "")

    def _spin(self) -> None:
        frame = 0
        while not self._stop.wait(0.08):
            self.term.out.write("\r\033[K" + self.line(frame))
            self.term.out.flush()
            frame += 1


def home(path) -> str:
    text, home = str(path), os.path.expanduser("~")
    return "~" + text[len(home):] if text.startswith(home + os.sep) else text


def score_card(t: Term, public: dict, screen: dict, report_path, opened: bool) -> None:
    """The end of the run: the report's first screen, drawn in the terminal. Scores, levels and the
    next step only, never prompt text, so a screenshot of it is safe to share."""
    width = max(50, min(shutil.get_terminal_size((80, 24)).columns, 100) - 2)
    axes, step = screen["axes"], screen["focus"]["step"]
    judged, days = public["episodes"]["judged"], public.get("days_seen")

    def row(label: str, text: str, style: Optional[str] = None) -> None:
        lines = textwrap.wrap(text, width - 13) or [""]
        for i, line in enumerate(lines):
            t.say("%s  %s" % (t.paint("%-11s" % label, "dim") if i == 0 else " " * 11, t.paint(line, style)))

    work = "%d piece%s of work" % (judged, "" if judged == 1 else "s")
    eyebrow = ["Your AQ"] + ([t.paint(public["archetype"], "magenta")] if public.get("archetype") else [])
    t.say(t.paint(" · ", "dim").join(eyebrow + [t.paint(work + (", %d days" % days if days else ""), "dim")]))
    t.say()
    t.say(t.paint(screen["headline"], "bold"))
    t.say()
    pad = max((len(level_name(v)) for v in axes.values() if v is not None), default=0)
    for axis in AXES:
        value, name = axes.get(axis), "%-11s" % AXIS_NAMES[axis]
        if value is None:
            t.say("%s %s" % (name, t.paint("not scored", "dim")))
            continue
        lvl = level_name(value)
        colour = LEVEL_COLOUR.get(lvl)
        mark = t.paint("  " + t.sym("← next", "<- next"), "red") if step and step["axis"] == axis else ""
        t.say(("%s %s  %s  %s%s" % (name, t.bar(value, 20, colour), t.paint("%4.1f" % value, "bold"),
                                    t.paint(lvl.ljust(pad) if mark else lvl, colour), mark)).rstrip())
    t.say()
    if step:
        row("Try next", step["text"])
        if step.get("example"):
            row("", t.sym("› ", "> ") + step["example"], "yellow")
        if screen.get("goal"):
            row("You'll know", "Run AQ in two weeks: %s." % screen["goal"])
        t.say()
    if judged < 8:
        t.say(t.paint("Few pieces of work so far, so treat these as rough. A longer --since gives a steadier "
                      "read.", "dim"))
    t.say("%s Report  %s%s" % (t.paint(t.sym("→", "->"), "cyan"), home(report_path),
                               t.paint("  (opened in your browser)", "dim") if opened else ""))
    t.say(t.paint("scores.json, share.svg and aq-badge.svg are safe to share. The report quotes your prompts, "
                  "so keep it to yourself.", "dim"))
