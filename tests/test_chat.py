import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

import chat_renderer
from chat_jobs import ChatJob, compile_chat
from compact_compiler import CompactCompiler
from job_files import load_job_file
from MemeEngine import MemeEngine
from RichTextRenderer import RichTextRenderer

ROOT = Path(__file__).resolve().parents[1]
ARIAL = r"C:\Windows\Fonts\arial.ttf"


def chat(messages, **options):
    return ChatJob.model_validate({"format": "chat/v1", "output": "out.mp4", "messages": messages, **options})


class ChatValidationTests(unittest.TestCase):
    def test_examples_validate(self):
        paths = list((ROOT / "config/examples").glob("chat_*.yaml"))
        self.assertGreaterEqual(len(paths), 2)
        for path in paths:
            with self.subTest(path=path.name):
                ChatJob.model_validate(load_job_file(path))

    def test_invalid_messages_are_rejected(self):
        for message in (
            {"from": "me"},
            {"from": "me", "text": "hi", "open": True},
            {"from": "me", "media": "a.mp4", "start": 3, "end": 2},
            {"from": "me", "text": "hi", "colour": "red"},
        ):
            with self.subTest(message=message), self.assertRaises(ValueError):
                chat([message])

    def test_long_video_needs_a_range_when_opened(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "long.mp4").touch()
            compiler = CompactCompiler(root, MemeEngine(str(root), logging.getLogger("test")), resolve=lambda value: value,
                                       probe=lambda path: dict(is_video=True, width=640, height=360, duration_sec=900))
            with self.assertRaisesRegex(ValueError, r"messages\[0\]\.media.*add start and end"):
                compile_chat(compiler, chat([{"from": "me", "media": "long.mp4", "open": True}]))
            plan = compile_chat(compiler, chat([{"from": "me", "media": "long.mp4", "open": True, "start": 5, "end": 8}]))
            self.assertEqual(plan.steps[0].operation, "render_chat")


@unittest.skipUnless(Path(ARIAL).exists(), "requires Arial")
class ChatRenderingTests(unittest.TestCase):
    def setUp(self):
        fake = patch.object(chat_renderer, "RichTextRenderer", lambda **_: RichTextRenderer(ARIAL))
        fake.start()
        self.addCleanup(fake.stop)

    def view(self, messages, stills=(), **options):
        job = chat(messages, width=360, height=640, **options)
        params = {**job.model_dump(include={"theme", "dark", "clock", "backdrop", "speed", "width", "height"}),
                  "avatar": None, "contact": "Alex", "group": False,
                  "messages": [message.model_dump(exclude_none=True, by_alias=True) for message in job.messages]}
        for message in params["messages"]:
            if "media" in message:
                message["media"] = int(message["media"])
        return chat_renderer.ChatView(params, list(stills), set())

    def test_every_message_is_visible_when_the_chat_rests_on_it(self):
        for theme in ("imessage", "whatsapp", "snapchat"):
            with self.subTest(theme=theme):
                view = self.view([{"from": "me" if index % 2 else "Alex", "text": f"message {index} " * 6} for index in range(20)], theme=theme)
                segments = view.timeline(lambda message: 1)
                self.assertGreater(view.max_scroll, 0)
                self.assertEqual(round(segments[-1].scroll), view.max_scroll)
                holds = [segment for segment in segments if segment.kind == "hold"][1:-1]
                self.assertEqual(len(holds), len(view.items))
                for item, segment in zip(view.items, holds):
                    self.assertGreaterEqual(item.top, segment.scroll - 1)
                    self.assertLessEqual(item.bottom, segment.scroll + view.view_height + 1)

    def test_snapchat_lines_follow_sender_blocks(self):
        view = self.view([
            {"from": "Alex", "text": "one", "time": "4:54 PM"}, {"from": "Alex", "media": "0"},
            {"from": "me", "text": "two"}, {"from": "me", "text": "three", "time": "4:59 PM"},
        ], stills=[Image.new("RGB", (90, 160), "#00ff00")], theme="snapchat")
        x = view.px(11)
        blue, red = (14, 173, 255), (242, 60, 87)
        first, media, mine, later = view.items
        for y in range(first.bottom - 5, media.bottom):
            self.assertEqual(view.content.getpixel((x, y)), blue)
        for item in (mine, later):
            self.assertEqual(view.content.getpixel((x, item.bottom - 2)), red)
            self.assertEqual(view.content.getpixel((x, item.top - 3)), (255, 255, 255))
        self.assertEqual(media.media_box[0], view.px(20))
        self.assertEqual(view.content.getpixel((media.media_box[0] + 20, media.media_box[1] + 20)), (0, 255, 0))

    def test_opened_media_uses_the_requested_backdrop(self):
        still = Image.new("RGB", (160, 90), (200, 40, 40))
        for backdrop, expected in (("black", 0), ("blur", 140)):
            with self.subTest(backdrop=backdrop):
                view = self.view([{"from": "Alex", "text": "x"}], backdrop=backdrop)
                item = chat_renderer.Item({"media": 0}, 0, 100, (10, 10, 170, 100))
                frame = view.opened(item, 0, still, 1.0)
                self.assertAlmostEqual(frame.getpixel((180, 5))[0], expected, delta=3)
                self.assertAlmostEqual(frame.getpixel((180, 320))[0], 200, delta=3)

    def test_full_render_plays_media_with_its_audio(self):
        from moviepy import AudioClip, ColorClip, VideoFileClip
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with AudioClip(lambda time: 0.3 * np.sin(440 * 2 * np.pi * time), duration=1, fps=44100) as audio:
                with ColorClip((160, 90), color=(0, 220, 0), duration=1).with_audio(audio) as clip:
                    clip.write_videofile(str(root / "clip.mp4"), fps=10, codec="libx264", audio_codec="aac", logger=None)
            engine = MemeEngine(str(root), logging.getLogger("test"))
            job = chat([{"from": "Alex", "text": "look", "pause": 0.5}, {"from": "Alex", "media": "clip.mp4", "open": True, "pause": 0.5}],
                       width=240, height=426, encode={"threads": 1, "preset": "ultrafast"})
            result = compile_chat(CompactCompiler(root, engine), job).execute(engine, release=True, no_cache=True)
            with VideoFileClip(result) as clip:
                self.assertEqual(tuple(clip.size), (240, 426))
                self.assertAlmostEqual(clip.duration, 0.5 + 0.5 + 0.5 + 0.3 + 1 + 0.3 + 0.4 + 1.2, delta=0.1)
                self.assertGreater(clip.get_frame(2.3)[213, 120, 1], 180)
                self.assertGreater(np.abs(clip.audio.get_frame(np.linspace(2.1, 2.5, 200))).max(), 0.1)
                self.assertLess(np.abs(clip.audio.get_frame(np.linspace(0.2, 1.2, 200))).max(), 0.02)


if __name__ == "__main__":
    unittest.main()
