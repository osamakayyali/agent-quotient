import unittest
import xml.etree.ElementTree as ET

from aq.figure import ORDER, anatomy_svg

NAMES = {"execution_leverage": "Execution leverage", "steering": "Steering",
         "engineering_quality": "Engineering quality", "product_thinking": "Product thinking",
         "planning": "Planning"}
SCORES = dict(zip(ORDER, [5.6, 7.2, 8.2, 6.8, 8.1]))


def groups(svg):
    root = ET.fromstring(svg)
    return [g for g in root.iter("g") if g.get("class") == "cyl"]


class AnatomyFigureTest(unittest.TestCase):
    def test_parses_with_five_cylinders_in_order(self):
        svg = anatomy_svg(SCORES, NAMES)
        root = ET.fromstring(svg)
        self.assertEqual(root.tag, "svg")
        self.assertEqual(root.get("role"), "img")
        self.assertTrue(root.get("viewBox"))
        cyls = groups(svg)
        self.assertEqual([g.get("data-axis") for g in cyls], ORDER)
        self.assertEqual(cyls[0].get("data-tip"), "Execution leverage: 5.6 out of 10 (Solid)")
        self.assertEqual(cyls[2].get("data-tip"), "Engineering quality: 8.2 out of 10 (Strong)")
        self.assertEqual(cyls[4].get("data-tip"), "Planning: 8.1 out of 10 (Strong)")
        for g in cyls:
            self.assertEqual(g.get("tabindex"), "0")
            self.assertEqual(g.find("title").text, g.get("data-tip"))
        self.assertIn("Planning 8.1 out of 10", root.get("aria-label"))

    def test_levels_and_colours(self):
        svg = anatomy_svg(dict(zip(ORDER, [2.1, 3.5, 6.5, 9.0, 9.4])), NAMES)
        tips = [g.get("data-tip") for g in groups(svg)]
        self.assertIn("(Starting out)", tips[0])
        self.assertIn("(Solid)", tips[1])
        self.assertIn("(Strong)", tips[2])
        self.assertIn("(Exceptional)", tips[3])
        for n in range(1, 5):
            self.assertIn("var(--lvl-%d" % n, svg)

    def test_none_is_not_scored(self):
        svg = anatomy_svg(dict(SCORES, steering=None), NAMES)
        cyl = groups(svg)[1]
        self.assertEqual(cyl.get("data-tip"), "Steering: not scored")
        self.assertIn("not scored", "".join(cyl.itertext()))
        self.assertIn('stroke-dasharray', ET.tostring(cyl, encoding="unicode"))

    def test_names_are_escaped(self):
        svg = anatomy_svg(SCORES, dict(NAMES, planning="Plan <b>& go"))
        self.assertNotIn("<b>", svg)
        self.assertIn("Plan &lt;b&gt;&amp; go", svg)
        self.assertEqual(groups(svg)[4].get("data-tip"), "Plan <b>& go: 8.1 out of 10 (Strong)")

    def test_self_contained(self):
        svg = anatomy_svg(SCORES, NAMES)
        self.assertNotIn("<script", svg.lower())
        self.assertNotIn("http", svg)
        self.assertNotIn("foreignObject", svg)
        self.assertNotIn("href", svg)

    def test_deterministic(self):
        self.assertEqual(anatomy_svg(SCORES, NAMES), anatomy_svg(dict(SCORES), dict(NAMES)))

    def test_out_of_range_and_missing_scores(self):
        svg = anatomy_svg({"execution_leverage": -4, "steering": 0, "engineering_quality": 99,
                           "product_thinking": float("nan")}, {})
        tips = [g.get("data-tip") for g in groups(svg)]
        self.assertEqual(tips[0], "Execution leverage: 1.0 out of 10 (Starting out)")
        self.assertEqual(tips[2], "Engineering quality: 10.0 out of 10 (Exceptional)")
        self.assertEqual(tips[3], "Product thinking: not scored")
        self.assertEqual(tips[4], "Planning: not scored")


if __name__ == "__main__":
    unittest.main()
