import io
import os
import time
import unittest
from unittest import mock

from aq import term
from aq.report import first_screen


class Stream(io.StringIO):
    def __init__(self, tty=False, encoding="utf-8"):
        super().__init__()
        self._tty, self._encoding = tty, encoding

    def isatty(self):
        return self._tty

    @property
    def encoding(self):
        return self._encoding


def plain_env():
    env = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "TERM")}
    return mock.patch.dict(os.environ, env, clear=True)


class TermTests(unittest.TestCase):
    def test_no_colour_or_live_line_when_piped(self):
        t = term.Term(Stream())
        self.assertFalse(t.live or t.colour)
        self.assertEqual(t.paint("hi", "bold", "green"), "hi")

    def test_colour_on_a_terminal(self):
        with plain_env():
            t = term.Term(Stream(tty=True))
        self.assertTrue(t.live and t.colour)
        self.assertEqual(t.paint("hi", "bold", None, "green"), "\033[1;32mhi\033[0m")

    def test_no_color_and_dumb_terminals_are_respected(self):
        with plain_env(), mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            t = term.Term(Stream(tty=True))
        self.assertTrue(t.live)
        self.assertFalse(t.colour)
        with plain_env(), mock.patch.dict(os.environ, {"TERM": "dumb"}):
            t = term.Term(Stream(tty=True))
        self.assertFalse(t.live or t.colour)

    def test_ascii_when_the_output_cannot_encode_unicode(self):
        t = term.Term(Stream(encoding="ascii"))
        self.assertEqual(t.bar(5, 10), "#####-----")
        self.assertEqual(t.sym("✓", "ok"), "ok")

    def test_bars_are_drawn_to_an_eighth_of_a_cell(self):
        t = term.Term(Stream())
        self.assertEqual(t.bar(0, 20), "░" * 20)
        self.assertEqual(t.bar(10, 20), "█" * 20)
        self.assertEqual(t.bar(5, 20), "█" * 10 + "░" * 10)
        self.assertEqual(t.bar(7.9, 20), "█" * 15 + "▊" + "░" * 4)  # 15.8 cells
        self.assertEqual(len(t.bar(3.3, 20)), 20)


class ProgressTests(unittest.TestCase):
    def test_plain_output_gets_one_line_per_step(self):
        t = term.Term(Stream())
        with term.Progress(t, 2, 20) as bar:
            bar.step()
            bar.note("Writing your profile…")  # quiet when plain
            bar.step()
        self.assertEqual(t.out.getvalue(), "Scoring 1/2\nScoring 2/2\n")

    def test_live_line_redraws_in_place_and_clears_itself(self):
        with plain_env():
            t = term.Term(Stream(tty=True))
        with term.Progress(t, 2, 20) as bar:
            bar.step()
            time.sleep(0.25)
        out = t.out.getvalue()
        self.assertIn("\r\033[K", out)
        self.assertIn("1/2", out)
        self.assertNotIn("\n", out)  # one line, rewritten
        self.assertTrue(out.endswith("\r\033[K"))

    def test_time_left_uses_the_guess_until_a_step_is_timed(self):
        bar = term.Progress(term.Term(Stream()), 31, 20)
        self.assertEqual(bar._left(), " · 10 min left")
        bar.total = 1
        self.assertEqual(bar._left(), " · under a minute left")


class ScoreCardTests(unittest.TestCase):
    def card(self, axes, judged=12):
        public = {"axes": axes, "episodes": {"judged": judged}, "archetype": "The Planner", "days_seen": 30}
        screen = first_screen(public, {})
        t = term.Term(Stream())
        term.score_card(t, public, screen, "/tmp/r/report.html", opened=False)
        return t.out.getvalue(), screen

    def test_says_what_the_report_says(self):
        out, screen = self.card({"shipping": 7.9, "direction": 6.4, "craft": 4.6, "user_sense": 7.6,
                                 "foresight": 5.1})
        self.assertIn(screen["headline"], out)
        self.assertIn("The Planner · 12 pieces of work, 30 days", out)
        self.assertIn("Run AQ in two weeks: %s." % screen["goal"], out)
        next_line = next(line for line in out.splitlines() if "← next" in line)
        self.assertTrue(next_line.startswith("Craft"))
        self.assertIn("Strong", out)
        self.assertNotIn("Few pieces of work", out)
        self.assertFalse(any(line != line.rstrip() for line in out.splitlines()))

    def test_unscored_axis_and_low_confidence(self):
        out, _ = self.card({"shipping": 6.0, "direction": None, "craft": 4.0, "user_sense": 5.0,
                            "foresight": 5.5}, judged=3)
        self.assertIn("not scored", out)
        self.assertIn("Few pieces of work so far", out)


if __name__ == "__main__":
    unittest.main()
