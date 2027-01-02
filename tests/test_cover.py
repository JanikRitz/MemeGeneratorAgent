import base64
import contextlib
import io
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

import run_meme_job
from compact_compiler import CompactCompiler
from compact_jobs import Presets, validate_job
from cover_jobs import CoverJob, compile_cover, publish_cover
from job_files import load_job_file
from MemeEngine import MemeEngine
from operations import cutout_media, segment_media
from RichTextRenderer import RichTextRenderer
from stash_client import StashClient

ROOT = Path(__file__).resolve().parents[1]
ARIAL = r"C:\Windows\Fonts\arial.ttf"


def cover(**fields):
    return CoverJob.model_validate({"format": "cover/v1", "size": "320x500", "font": "Arial", **fields})


def front(**fields):
    return {"output": "front.png", "subject": "subject.png", **fields}


class CoverValidationTests(unittest.TestCase):
    def test_example_validates(self):
        CoverJob.model_validate(load_job_file(ROOT / "config/examples/cover_front_back.yaml"))

    def test_invalid_jobs_are_rejected(self):
        for fields in (
            {},
            {"front": front(texts=[{"text": "x", "layer": "behind-head"}])},
            {"front": front(head={"left": 0.5, "right": 0.5, "top": 0, "bottom": 1})},
            {"back": {"output": "b.png", "text": "x"}, "group": "stash:scene:1"},
            {"back": {"output": "b.png", "performers": ["http://localhost/performer/1/image"]}},
            {"back": {"output": "b.png", "text": "x"}, "size": "0x500"},
            {"front": front(), "video": "old-format.mp4"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                cover(**fields)

    def test_bottom_margin_bounds(self):
        for value in (-0.25, 0.5):
            with self.subTest(bottom_margin=value):
                cover(front=front(bottom_margin=value))
        for value in (-0.251, 0.501):
            with self.subTest(bottom_margin=value), self.assertRaises(ValueError):
                cover(front=front(bottom_margin=value))

    def test_invalid_subject_alignment_is_rejected(self):
        with self.assertRaises(ValueError):
            cover(front=front(subject_align="middle"))

    def test_background_colors_are_validated(self):
        for background in ("not-a-color", [], ["red"], ["red", ""], ["red", "not-a-color"]):
            with self.subTest(background=background), self.assertRaises(ValueError):
                cover(front=front(), background=background)
        cover(front=front(), background=["red", "#00ff00", "blue"])


@unittest.skipUnless(Path(ARIAL).exists(), "requires Arial")
class CoverTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.engine = MemeEngine(str(self.root), logging.getLogger("test"))
        Image.new("RGB", (100, 100), "red").save(self.root / "subject.png")

    def compile(self, job, **options):
        return compile_cover(CompactCompiler(self.root, self.engine), job, **options)

    def render(self, job, **options):
        plan = self.compile(job, **options)
        plan.execute(self.engine, release=True, no_cache=True)
        return plan

    def stash(self, synopsis="From Stash", performers=2, image_path=None):
        stash = MagicMock()
        stash.get_group_cover_info.return_value = {
            "synopsis": synopsis, "performers": [{"id": str(index), "name": f"P{index}"} for index in range(performers)]}
        stash.get_performer_card.side_effect = lambda value: {"id": value, "name": f"P{value}", "image_path": image_path}
        return stash

    def test_shading_comes_from_presets(self):
        def corners(**fields):
            presets = Presets.model_validate({"shading": {"mine": [0.5, 1, 2]}})
            job = cover(background="#404040", back={"output": "back.png", "text": "."}, **fields)
            compile_cover(CompactCompiler(self.root, self.engine, presets=presets), job).execute(self.engine, release=True, no_cache=True)
            with Image.open(self.root / "back.png") as image:
                return image.getpixel((0, 0))[0], image.getpixel((0, 499))[0]
        self.assertEqual(corners(shading="mine"), (32, 128))
        self.assertEqual(corners(shading="flat"), (64, 64))
        with self.assertRaisesRegex(ValueError, "unknown shading 'nope'; available: .*mine"):
            corners(shading="nope")

    def test_color_list_background_renders_gradient_without_shading(self):
        for colors, expected in (
            (["#5e6171", "#1b2d44"], [(94, 97, 113), (27, 45, 68)]),
            (["red", "lime", "blue"], [(255, 0, 0), (0, 0, 255)]),
        ):
            with self.subTest(colors=colors):
                self.render(cover(background=colors, shading="flat", back={"output": "back.png", "text": "."}))
                with Image.open(self.root / "back.png") as image:
                    for y, color in zip((0, 499), expected):
                        self.assertEqual(image.crop((0, y, image.width, y + 1)).getcolors(), [(image.width, color)])
                    if len(colors) == 3:
                        self.assertEqual(image.getpixel((0, 249)), (1, 254, 0))

    def test_group_fills_in_only_what_the_job_leaves_out(self):
        job = cover(group="stash:group:7", back={"output": "back.png"})
        stash = self.stash()
        texts = [item["text"] for item in self.compile(job, stash=stash).steps[-1].params["overlays"]]
        self.assertEqual(texts, ["From Stash", "*Starring:*", "*P0*", "*P1*"])
        stash.get_group_cover_info.assert_called_once_with("7")

        job = cover(group="stash:group:7", back={"output": "back.png", "text": "Mine", "performers": []})
        stash = self.stash()
        texts = [item["text"] for item in self.compile(job, stash=stash).steps[-1].params["overlays"]]
        self.assertEqual(texts, ["Mine"])
        stash.get_group_cover_info.assert_not_called()

    def test_group_without_usable_details_gives_a_clear_error(self):
        job = cover(group="stash:group:7", back={"output": "back.png"})
        with self.assertRaisesRegex(ValueError, "needs text, performers"):
            self.compile(job, stash=self.stash(synopsis="", performers=0))
        with self.assertRaisesRegex(ValueError, "has 9 performers"):
            self.compile(job, stash=self.stash(performers=9))

    def fake_sam(self):
        def predict(model, path, box):
            with Image.open(path) as picture:
                mask = Image.new("L", picture.size, 0)
            ImageDraw.Draw(mask).rectangle(box, fill=255)
            return mask
        return patch.object(segment_media, "predict_box", side_effect=predict)

    def test_segment_covers_only_the_text_behind_it(self):
        segments = [{"name": "head", "hints": [{"box": [0.4, 0.2, 0.6, 0.8]}]}]
        behind = {"text": ".", "behind": ["head"], "background": "#ffff00", "color": "#ffff00", "shadow": False}
        over = {"text": ".", "background": "#0000ff", "color": "#0000ff", "shadow": False}
        points = ((20, 250), (160, 250), (300, 250), (160, 450))
        red, yellow, blue = (255, 0, 0), (255, 255, 0), (0, 0, 255)
        for texts, expected in (([behind], [yellow, red, yellow, yellow]), ([behind, over], [blue] * 4)):
            with self.fake_sam():
                self.render(cover(front=front(segments=segments, texts=texts)))
            with Image.open(self.root / "front.png") as image:
                self.assertEqual([image.getpixel(point) for point in points], expected)

    def test_changing_text_reuses_the_segment(self):
        segments = [{"name": name, "hints": [{"box": [0.4, 0.2, 0.6, 0.8]}]} for name in ("head", "unused")]
        with self.fake_sam() as sam:
            for text in ("One", "Two"):
                job = cover(front=front(segments=segments, texts=[{"text": text, "behind": ["head"]}]))
                self.compile(job).execute(self.engine, release=True)
            self.assertEqual(sam.call_count, 1)

    def test_segment_mask_follows_the_cutout_and_must_find_something(self):
        picture = Image.new("RGBA", (100, 100), (255, 0, 0, 0))
        picture.paste((255, 0, 0, 255), (0, 0, 50, 100))
        picture.save(self.root / "half.png")
        params = {"input_path": "half.png", "output_path": str(self.root / "mask.png"), "model": "test"}
        with self.fake_sam():
            self.engine.execute("segment_media", {**params, "boxes": [[0.2, 0.2, 0.8, 0.8]]})
            with Image.open(self.root / "mask.png") as mask:
                self.assertEqual((mask.size, mask.getpixel((35, 50)), mask.getpixel((65, 50))), ((100, 100), 255, 0))
            with self.assertRaisesRegex(ValueError, "nothing was found"):
                self.engine.execute("segment_media", {**params, "boxes": [[0.7, 0.2, 0.9, 0.8]]})

    def test_unknown_segment_hint_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown front segment"):
            cover(front=front(texts=[{"text": "Title", "behind": ["face"]}]))

    def test_text_layers_stack_around_the_subject_and_head(self):
        colors = {"behind-subject": "#00ff00", "behind-head": "#ffff00", "front": "#0000ff"}
        head = {"left": 0.3, "right": 0.7, "top": 0.3, "bottom": 0.7}
        pixels = {}
        for layer, color in colors.items():
            self.render(cover(front=front(head=head, texts=[
                {"text": ".", "layer": layer, "background": color, "color": color, "shadow": False}])))
            with Image.open(self.root / "front.png") as image:
                pixels[layer] = image.getpixel((20, 250)), image.getpixel((160, 250))
        red = (255, 0, 0)
        self.assertEqual(pixels["behind-subject"], (red, red))
        self.assertEqual(pixels["behind-head"], ((255, 255, 0), red))
        self.assertEqual(pixels["front"], ((0, 0, 255), (0, 0, 255)))

    def test_headroom_moves_subject_top_without_changing_bottom(self):
        red, black = (255, 0, 0), (0, 0, 0)
        for fields, expected in (({}, [red, red, red, red, black]),
                                 ({"headroom": 0.2}, [black, black, red, red, black])):
            with self.subTest(fields=fields):
                self.render(cover(front=front(**fields), background="#000000", shading="flat"))
                with Image.open(self.root / "front.png") as image:
                    self.assertEqual([image.getpixel((160, y)) for y in (0, 99, 100, 481, 482)], expected)
        for value in (-0.01, 0.51):
            with self.subTest(headroom=value), self.assertRaises(ValueError):
                cover(front=front(headroom=value))
        cover(front=front(headroom=0.5))

    def test_bottom_margin_sets_front_picture_area_inset(self):
        top = round(0.12 * 500)
        for fields, expected_height in (({"bottom_margin": 0}, 500 - top),
                                        ({}, 500 - round(320 * 0.055) - top)):
            with self.subTest(fields=fields):
                plan = self.compile(cover(front=front(headroom=0.12, **fields)))
                area = plan.steps[-1].params["pictures"][0]["area"]
                self.assertEqual(area[3], expected_height)
        for margin in (-0.1, -0.25):
            with self.subTest(bottom_margin=margin):
                plan = self.compile(cover(front=front(headroom=0.12, bottom_margin=margin)))
                area = plan.steps[-1].params["pictures"][0]["area"]
                self.assertEqual(area[1] + area[3], 500 - round(margin * 500))

    def test_subject_alignment(self):
        Image.new("RGB", (40, 100), "red").save(self.root / "subject.png")
        for fields, bounds in (({}, (63, 0, 256, 482)),
                               ({"subject_align": "center"}, (63, 0, 256, 482)),
                               ({"subject_align": "left"}, (0, 0, 193, 482)),
                               ({"subject_align": "right"}, (127, 0, 320, 482))):
            with self.subTest(fields=fields):
                self.render(cover(front=front(**fields), background="#000000", shading="flat"))
                with Image.open(self.root / "front.png") as image:
                    self.assertEqual(image.getbbox(), bounds)

    def test_segment_mask_follows_subject_alignment(self):
        Image.new("RGB", (40, 100), "red").save(self.root / "subject.png")
        segments = [{"name": "head", "hints": [{"box": [0.4, 0.2, 0.6, 0.8]}]}]
        text = {"text": ".", "behind": ["head"], "background": "#ffff00", "color": "#ffff00", "shadow": False}
        for align, inside, outside in (("left", 96, 223), ("right", 223, 96)):
            with self.subTest(align=align), self.fake_sam():
                self.render(cover(front=front(subject_align=align, segments=segments, texts=[text])))
                with Image.open(self.root / "front.png") as image:
                    self.assertEqual(image.getpixel((inside, 250)), (255, 0, 0))
                    self.assertEqual(image.getpixel((outside, 250)), (255, 255, 0))

    def test_video_subject_needs_a_frame(self):
        from moviepy import ColorClip
        with ColorClip((64, 48), color=(0, 200, 0), duration=1) as clip:
            clip.write_videofile(str(self.root / "clip.mp4"), fps=10, codec="libx264", audio=False, logger=None)
        with self.assertRaisesRegex(ValueError, "add a frame step"):
            self.compile(cover(front=front(subject="clip.mp4")))
        with self.assertRaisesRegex(ValueError, "must lie within"):
            self.compile(cover(front=front(subject={"input": "clip.mp4", "steps": [{"op": "frame", "at": 5}]})))
        self.render(cover(front=front(subject={"input": "clip.mp4", "steps": [{"op": "frame", "at": 0.5}]})))
        with Image.open(self.root / "front.png") as image:
            self.assertGreater(image.getpixel((160, 250))[1], 180)

    def test_preview_writes_one_sheet_and_leaves_the_covers_alone(self):
        job = cover(front=front(), back={"output": "back.png", "text": "Hello"})
        plan = self.render(job, preview=True)
        self.assertEqual(plan.outputs, [str((self.root / "front-preview.png").resolve())])
        with Image.open(plan.outputs[0]) as image:
            self.assertEqual(image.size, (640, 500))
        self.assertFalse((self.root / "front.png").exists())
        self.assertFalse((self.root / "back.png").exists())

    def test_cutout_is_cached_and_keeps_transparent_pictures(self):
        def remove(image):
            result = Image.new("RGBA", image.size, (0, 0, 0, 0))
            ImageDraw.Draw(result).rectangle((20, 10, 59, 89), fill=(255, 0, 0, 255))
            return result
        job = {"format": "meme/v1", "input": "subject.png", "output": "person.png", "steps": [{"op": "cutout"}]}
        with patch.object(cutout_media, "remove_background", side_effect=remove) as remover:
            for _ in range(2):
                CompactCompiler(self.root, self.engine).compile(validate_job(job)).execute(self.engine, release=True)
            self.assertEqual(remover.call_count, 1)
            with Image.open(self.root / "person.png") as image:
                self.assertEqual((image.mode, image.size), ("RGBA", (40, 80)))
            padded = Image.new("RGBA", (60, 100), (0, 0, 0, 0))
            padded.paste((0, 0, 255, 255), (10, 10, 50, 90))
            padded.save(self.root / "library.png")
            job.update(input="library.png", output="again.png")
            CompactCompiler(self.root, self.engine).compile(validate_job(job)).execute(self.engine, release=True)
            self.assertEqual(remover.call_count, 1)
        with Image.open(self.root / "again.png") as image:
            self.assertEqual(image.size, (40, 80))

    def test_cutout_rejects_outputs_without_transparency(self):
        for preview in (False, True):
            with self.assertRaisesRegex(ValueError, "transparency"):
                CompactCompiler(self.root, self.engine).compile(validate_job(
                    {"format": "meme/v1", "input": "subject.png", "output": "person.jpg", "steps": [{"op": "cutout"}]}), preview=preview)

    def test_explicit_color_replaces_a_style_gradient(self):
        def text_params(presets=None, **fields):
            compiler = CompactCompiler(self.root, self.engine, presets=presets)
            plan = compile_cover(compiler, cover(front=front(texts=[{"text": "x", **fields}])))
            return plan.steps[-1].params["overlays"][0]
        self.assertIn("gradient", text_params())
        self.assertNotIn("gradient", text_params(color="#ffffff"))
        presets = Presets.model_validate({"styles": {"cover-title": {"color": "#ffffff"}}})
        self.assertNotIn("gradient", text_params(presets))

    def test_gradient_runs_down_the_text_and_respects_color_tags(self):
        renderer = RichTextRenderer(ARIAL)
        def draw(text):
            tokens = [{**token, "size": 80} for token in renderer.parse_tokens(text)]
            return np.asarray(renderer.generate_canvas(tokens, 300, 120, stroke_width=0, shadow_enabled=False, gradient=["#ff0000", "#0000ff"]))
        pixels = draw("HHH")
        rows = np.where((pixels[..., 3] == 255).any(axis=1))[0]
        upper, lower = (pixels[row][pixels[row][:, 3] == 255][0] for row in (rows[2], rows[-3]))
        self.assertGreater(upper[0], upper[2])
        self.assertGreater(lower[2], lower[0])
        tagged = draw("[color=#00ff00]HHH[/color]")
        self.assertTrue((tagged[tagged[..., 3] == 255][:, 1] == 255).all())

    def test_publish_uploads_rendered_sides_to_the_group(self):
        stash = StashClient("http://stash.invalid/graphql")
        stash.client = MagicMock()
        job = cover(group="stash:group:7", front=front())
        publish_cover(job, [str(self.root / "subject.png")], stash)
        values = stash.client.execute.call_args.kwargs["variable_values"]["input"]
        self.assertEqual(set(values), {"id", "front_image"})
        header, _, payload = values["front_image"].partition(",")
        self.assertEqual(header, "data:image/png;base64")
        self.assertEqual(base64.b64decode(payload), (self.root / "subject.png").read_bytes())

    def test_runner_publishes_only_on_request(self):
        path = self.root / "cover.yaml"
        path.write_text("format: cover/v1\nsize: 320x500\nfont: Arial\ngroup: stash:group:7\n"
                        "front:\n  output: front.png\n  subject: subject.png\n", encoding="utf-8")
        arguments = ["run_meme_job.py", str(path), "--project-root", str(self.root), "--release"]
        for extra, calls in (([], 0), (["--publish"], 1)):
            with patch.object(run_meme_job, "publish_cover") as publish, patch.object(sys, "argv", arguments + extra), \
                    contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                run_meme_job.main()
            self.assertEqual(publish.call_count, calls)
            self.assertEqual(output.getvalue().strip(), str((self.root / "front.png").resolve()))


class StashPerformerTests(unittest.TestCase):
    def test_performer_image_is_downloaded_with_the_api_key(self):
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(buffer, format="JPEG")
        stash = StashClient("http://stash.invalid/graphql", api_key="secret")
        stash.client = MagicMock()
        stash.client.execute.return_value = {"findPerformer": {"id": "79", "name": "A", "image_path": "http://stash.invalid/performer/79/image?t=1"}}
        with tempfile.TemporaryDirectory() as directory, patch("stash_client.requests.get") as get:
            get.return_value.content = buffer.getvalue()
            path = Path(stash.download_performer_image("79", Path(directory)))
            self.assertEqual(path.name, "performer-79.jpeg")
            self.assertEqual(path.read_bytes(), buffer.getvalue())
            self.assertEqual(get.call_args.kwargs["headers"], {"ApiKey": "secret"})

    def test_placeholder_image_counts_as_no_image(self):
        stash = StashClient("http://stash.invalid/graphql")
        stash.client = MagicMock()
        stash.client.execute.return_value = {"findPerformer": {"id": "1", "name": "A", "image_path": "http://stash.invalid/performer/1/image?t=1&default=true"}}
        self.assertIsNone(stash.get_performer_card("1")["image_path"])


if __name__ == "__main__":
    unittest.main()
