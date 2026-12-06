import unittest

from aq import episodes, rubric

AXES = ("execution_leverage", "steering", "engineering_quality", "product_thinking", "planning")


class RubricTests(unittest.TestCase):
    def test_version_from_first_line(self):
        self.assertRegex(rubric.RUBRIC_VERSION, r"^\d+\.\d+$")
        first = rubric.rubric_text().splitlines()[0]
        self.assertEqual(first, "<!-- rubric-version: %s -->" % rubric.RUBRIC_VERSION)

    def test_bad_first_line_raises(self):
        with self.assertRaises(ValueError):
            rubric.parse_version("# no version here\n")

    def test_episodes_uses_rubric_version(self):
        self.assertIs(episodes.RUBRIC_VERSION, rubric.RUBRIC_VERSION)

    def test_archetypes_start_with_published_four(self):
        self.assertEqual(rubric.ARCHETYPES[:4], ["The Architect", "Quality Guardian", "Velocity Machine", "Night Owl"])
        self.assertGreaterEqual(len(rubric.ARCHETYPES), 8)
        self.assertEqual(len(set(rubric.ARCHETYPES)), len(rubric.ARCHETYPES))

    def test_every_axis_has_three_anchors(self):
        text = rubric.rubric_text()
        for axis in AXES:
            with self.subTest(axis):
                start = text.index("#### " + axis)
                section = text[start:text.index("####", start + 5)]
                for anchor in ("- **2**:", "- **5**:", "- **8**:"):
                    self.assertIn(anchor, section)

    def test_rules_present(self):
        text = rubric.rubric_text()
        self.assertIn("No evidence means 5, not 1", text)
        self.assertIn("Rate the person, not the agent", text)
        self.assertIn("night_share_22_to_3", text)

    def test_episode_rubric_leaves_out_report_part(self):
        part = rubric.episode_rubric_text()
        self.assertTrue(part.startswith("<!-- rubric-version: %s -->" % rubric.RUBRIC_VERSION))
        self.assertIn("#### planning", part)
        self.assertNotIn("#### Night Owl", part)
        self.assertNotIn("Part 2", part)


if __name__ == "__main__":
    unittest.main()
