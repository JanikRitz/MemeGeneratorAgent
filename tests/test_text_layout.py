import logging
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

from MemeEngine import MemeEngine
from RichTextRenderer import RichTextRenderer, resolve_font_size

ARIAL = r"C:\Windows\Fonts\arial.ttf"
TEXT = "This is a fairly long caption that wraps, jumping gypsy quality"


def ink_rows(canvas):
    return np.where(np.asarray(canvas)[:, :, 3].any(axis=1))[0]


@unittest.skipUnless(Path(ARIAL).exists(), "requires Arial")
class TextLayoutTests(unittest.TestCase):
    def setUp(self):
        self.renderer = RichTextRenderer(ARIAL)

    def tokens(self, text, size):
        return [{**token, "size": size} for token in self.renderer.parse_tokens(text)]

    def test_text_reported_as_fitting_stays_inside_the_padding(self):
        fitting = 0
        for height in range(120, 420, 7):
            canvas, metrics = self.renderer.generate_canvas(
                self.tokens(TEXT, 48), 420, height, padding=16, return_metrics=True)
            if metrics["overflowed"]:
                continue
            fitting += 1
            with self.subTest(height=height):
                self.assertLess(ink_rows(canvas).max(), height - 16 + 2)
        self.assertGreater(fitting, 0)

    def test_space_between_styled_spans_is_kept(self):
        def width(text):
            return self.renderer.generate_canvas(self.tokens(text, 40), 800, 100, return_metrics=True)[1]["max_line_width"]
        self.assertGreater(width("**one** *two*"), width("**one***two*") + 5)

    def test_bar_spans_the_width_at_the_requested_height(self):
        canvas, _ = self.renderer.generate_canvas(
            self.tokens("Hello", 30), 400, 600, padding=8, vertical_align=0.75, box="bar",
            background_fill="#00000099", shadow_enabled=False, stroke_width=0, return_metrics=True)
        rows = ink_rows(canvas)
        self.assertAlmostEqual((rows.min() + rows.max()) / 2, 450, delta=3)
        self.assertLess(rows.max() - rows.min(), 80)
        self.assertEqual(canvas.getpixel((0, 450))[3], 153)
        self.assertEqual(canvas.getpixel((399, 450))[3], 153)

    def test_line_boxes_follow_each_line(self):
        canvas, _ = self.renderer.generate_canvas(
            self.tokens("Hi\nA much longer line", 30), 400, 200, box="lines", background_fill="#ffffff",
            shadow_enabled=False, stroke_width=0, return_metrics=True)
        alpha = np.asarray(canvas)[:, :, 3] > 0
        rows = ink_rows(canvas)
        self.assertLess(alpha[rows.min() + 8].sum() * 2, alpha[rows.max() - 8].sum())

    def test_percentage_size_uses_the_shorter_side(self):
        self.assertEqual(resolve_font_size("5%", 1920, 1080), 54)
        self.assertEqual(resolve_font_size(40, 1920, 1080), 40)

    def test_word_wider_than_the_container_is_reported(self):
        _, metrics = self.renderer.generate_canvas(
            self.tokens("Incomprehensibilities", 80), 200, 400, return_metrics=True)
        self.assertTrue(metrics["overflowed"])

    def test_fit_canvas_shrinks_long_text_and_leaves_short_text_alone(self):
        with self.assertLogs("rich_text_renderer", level="WARNING"):
            canvas, metrics = self.renderer.fit_canvas(self.tokens(TEXT * 4, 64), 420, 200, padding=10)
        self.assertFalse(metrics["overflowed"])
        self.assertLess(ink_rows(canvas).max(), 200 - 10 + 2)
        with self.assertNoLogs("rich_text_renderer", level="WARNING"):
            self.renderer.fit_canvas(self.tokens("Hi", 40), 420, 200, padding=10)

    def test_side_panels_grow_without_a_trailing_newline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new("RGB", (640, 360), "white").save(root / "base.png")
            engine = MemeEngine(str(root), logging.getLogger("test"))
            for side in ("right", "bottom"):
                with self.subTest(side=side), self.assertNoLogs("rich_text_renderer", level="WARNING"):
                    engine.execute("add_text_side_box", {
                        "base_media_path": "base.png", "output_path": "out.png", "side": side,
                        "text_data": "\n".join([TEXT] * 4), "font_path": ARIAL, "font_size": 32,
                        "text_padding": 16, "stroke_width": 0, "shadow_enabled": False,
                        "background_color": "transparent", "text_vertical_align": "top",
                    })
                    with Image.open(root / f"side_box_{side}.png") as panel:
                        self.assertLess(ink_rows(panel).max(), panel.height - 16 + 2)


if __name__ == "__main__":
    unittest.main()
