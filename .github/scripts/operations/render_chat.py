from __future__ import annotations

from bisect import bisect_right
from contextlib import ExitStack
from typing import Any, Dict

import numpy as np
from moviepy import CompositeAudioClip, VideoClip, VideoFileClip
from PIL import Image, ImageOps

from chat_renderer import ChatView

from .base import OperationContext, OperationHandler
from .registry import register_operation

FPS = 30
PREVIEW_FRAMES = 12


@register_operation
class RenderChatOperation(OperationHandler):
    name = "render_chat"

    def validate(self, params: Dict[str, Any]) -> None:
        missing = [name for name in ("messages", "clip_paths", "output_path") if name not in params]
        if missing:
            raise ValueError(f"Missing required params: {', '.join(missing)}")

    def execute(self, engine: Any, params: Dict[str, Any], context: OperationContext) -> str:
        self.validate(params)
        output = engine.resolve_output_path(params["output_path"])
        starts = {message["media"]: message.get("start", 0.0) for message in params["messages"] if "media" in message}
        with ExitStack() as resources:
            clips: dict[int, VideoFileClip] = {}
            stills: list[Image.Image] = []
            for index, value in enumerate(params["clip_paths"]):
                path = engine.resolve_path(value)
                if engine._is_video(path):
                    clips[index] = resources.enter_context(VideoFileClip(str(path)))
                    stills.append(Image.fromarray(clips[index].get_frame(starts[index])).convert("RGB"))
                else:
                    with Image.open(path) as image:
                        stills.append(ImageOps.exif_transpose(image).convert("RGB"))

            def play_seconds(message: dict[str, Any]) -> float:
                clip = clips.get(message["media"])
                if clip is None:
                    return message.get("show", 2.5)
                return min(message.get("end", clip.duration), clip.duration) - message.get("start", 0.0)

            def media_frame(message: dict[str, Any], position: float) -> Image.Image:
                clip = clips.get(message["media"])
                if clip is None or position <= 0:
                    return stills[message["media"]]
                last = max(0.0, play_seconds(message) - 1 / (clip.fps or FPS))
                return Image.fromarray(clip.get_frame(message.get("start", 0.0) + min(position, last))).convert("RGB")

            view = ChatView(params, stills, set(clips))
            segments = view.timeline(play_seconds)
            begins = [segment.start for segment in segments]
            duration = segments[-1].end

            def draw(time: float) -> Image.Image:
                return view.frame(segments[max(0, bisect_right(begins, time) - 1)], time, media_frame)

            if context.preview_only_override:
                output = output.with_suffix(".png")
                self._contact_sheet(segments, draw).save(output)
                return str(output)

            video = VideoClip(lambda time: np.asarray(draw(time)), duration=duration)
            resources.callback(video.close)
            sounds = []
            for segment in segments:
                if segment.kind != "play" or segment.item.message.get("mute", False):
                    continue
                message = segment.item.message
                clip = clips.get(message["media"])
                start = message.get("start", 0.0)
                if clip is None or clip.audio is None or start >= clip.audio.duration:
                    continue
                sounds.append(clip.audio.subclipped(start, min(start + segment.duration, clip.audio.duration)).with_start(segment.start))
            if sounds:
                video = video.with_audio(CompositeAudioClip(sounds).with_duration(duration))
            engine._write_video(
                video, output, fps=FPS, video_codec=params.get("video_codec") or "libx264",
                video_crf=params.get("video_crf"), video_preset=params.get("video_preset"),
                video_bitrate=params.get("video_bitrate"), audio_bitrate=params.get("audio_bitrate"), threads=params.get("threads"),
            )
        return str(output)

    @staticmethod
    def _contact_sheet(segments, draw) -> Image.Image:
        moments, previous = [], None
        for segment in segments:
            state = (segment.kind, round(segment.scroll))
            if segment.kind == "play" or (segment.kind == "hold" and state != previous):
                moments.append(segment.start + segment.duration / 2)
                previous = state
        if len(moments) > PREVIEW_FRAMES:
            moments = [moments[round(index * (len(moments) - 1) / (PREVIEW_FRAMES - 1))] for index in range(PREVIEW_FRAMES)]
        frames = [draw(moment) for moment in moments]
        columns = min(4, len(frames))
        rows = (len(frames) + columns - 1) // columns
        width, height = frames[0].width // 2, frames[0].height // 2
        sheet = Image.new("RGB", (columns * (width + 8) - 8, rows * (height + 8) - 8), "#808080")
        for index, frame in enumerate(frames):
            sheet.paste(frame.resize((width, height), Image.Resampling.LANCZOS), ((index % columns) * (width + 8), (index // columns) * (height + 8)))
        return sheet
