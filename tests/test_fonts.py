import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

import fonts
from RichTextRenderer import RichTextRenderer

ARIAL = r"C:\Windows\Fonts\arial.ttf"


class FontCatalogTests(unittest.TestCase):
    def test_names_and_weights_match_catalog_families(self):
        for name, expected in {
            "anton": ("anton", 400), "Bebas Neue": ("bebasneue", 400), "Montserrat-ExtraBold": ("montserrat", 800),
            "Poppins": ("poppins", 500), "Archivo Black": ("archivoblack", 400), "inter-semibold": ("inter", 600),
        }.items():
            with self.subTest(name=name):
                family, weight = fonts.match_family(name)
                self.assertEqual((family.name, weight), expected)
        for name in ("impact", "anton-bold", "Montserrat.ttf", ARIAL):
            with self.subTest(name=name):
                self.assertIsNone(fonts.match_family(name))

    def test_font_downloads_once_and_rejects_a_bad_checksum(self):
        good = fonts.FontFamily("sample", "", {"regular": ("sample/Sample.ttf", hashlib.sha256(b"font").hexdigest())})
        bad = fonts.FontFamily("broken", "", {"regular": ("broken/Broken.ttf", "0" * 64)})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MEME_FONT_DIR": directory}), \
                patch.object(fonts, "_download", return_value=b"font") as download:
            self.assertEqual(fonts.font_file(good).read_bytes(), b"font")
            fonts.font_file(good)
            self.assertEqual(download.call_count, 1)
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                fonts.font_file(bad)
            self.assertFalse((Path(directory) / "Broken.ttf").exists())

    def test_offline_download_names_the_font(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MEME_FONT_DIR": directory}), \
                patch.object(fonts, "_download", side_effect=OSError("offline")):
            with self.assertRaisesRegex(RuntimeError, "anton.*internet"):
                fonts.font_file(fonts.FONTS["anton"])


class EmojiTests(unittest.TestCase):
    def test_clusters_stay_together(self):
        text = "ok 😂 👨‍👩‍👧 👍🏽 🇺🇸 1️⃣ ❤️ 🏃🏽‍♀️ 10 #tag ™ ©"
        self.assertEqual(fonts.EMOJI.findall(text), ["😂", "👨‍👩‍👧", "👍🏽", "🇺🇸", "1️⃣", "❤️", "🏃🏽‍♀️"])

    def test_remote_names(self):
        self.assertTrue(fonts._emoji_remote("❤️").endswith("emoji_u2764.png"))
        self.assertTrue(fonts._emoji_remote("1️⃣").endswith("emoji_u0031_20e3.png"))
        self.assertTrue(fonts._emoji_remote("🇺🇸").endswith("/US.png"))

    @unittest.skipUnless(Path(ARIAL).exists(), "requires Arial")
    def test_emoji_is_drawn_in_color(self):
        with patch("RichTextRenderer.emoji_image", return_value=Image.new("RGBA", (128, 128), "#00ff00")):
            renderer = RichTextRenderer(ARIAL)
            canvas, metrics = renderer.generate_canvas(
                [{"text": "hi 😂", "size": 40}], 300, 100, padding=10, return_metrics=True)
        pixels = np.asarray(canvas)
        green = (pixels[:, :, 1] == 255) & (pixels[:, :, 0] == 0) & (pixels[:, :, 3] == 255)
        self.assertEqual(int(green.sum()), 44 * 44)
        self.assertFalse(metrics["overflowed"])


if __name__ == "__main__":
    unittest.main()
