from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from compact_compiler import VIDEO_SUFFIXES, CompactCompiler, ExecutionPlan, PlannedStep, scratch_directory
from compact_jobs import Encoding, Model, Nonempty, Nonnegative, Positive, Quality, Source, Text

LONGEST_UNTRIMMED_SECONDS = 60


class ChatMessage(Model):
    from_: Nonempty = Field(alias="from", description="Sender name; 'me' is the phone's owner")
    text: Text | None = Field(None, description="Plain text; emoji are supported, markup is not")
    media: Source | None = Field(None, description="Image, GIF or video")
    open: bool = Field(False, description="Open the media fullscreen, play it, then close it")
    start: Nonnegative | None = Field(None, description="Video start in seconds")
    end: Positive | None = Field(None, description="Video end in seconds")
    show: Positive | None = Field(None, description="Seconds an opened image stays on screen")
    mute: bool = False
    backdrop: Literal["blur", "black"] | None = None
    time: Nonempty | None = Field(None, description="Time shown by WhatsApp and Snapchat; later messages inherit it")
    day: Nonempty | None = Field(None, description="Centered date or time label above this message")
    pause: Nonnegative | None = Field(None, description="Seconds to rest on this message instead of the reading time")

    @model_validator(mode="after")
    def valid_content(self):
        if self.text is None and self.media is None:
            raise ValueError("a message needs text or media")
        if self.media is None and (self.open or any(value is not None for value in (self.start, self.end, self.show, self.backdrop))):
            raise ValueError("open, start, end, show and backdrop require media")
        if self.end is not None and self.end <= (self.start or 0):
            raise ValueError("end must be greater than start")
        return self


class ChatJob(Model):
    format: Literal["chat/v1"]
    theme: Literal["imessage", "whatsapp", "snapchat"] = "imessage"
    output: Nonempty
    messages: Annotated[list[ChatMessage], Field(min_length=1)]
    contact: Nonempty | None = Field(None, description="Name in the header; defaults to the first sender other than 'me'")
    avatar: Source | None = None
    dark: bool = False
    clock: Nonempty = "9:41"
    backdrop: Literal["blur", "black"] = Field("blur", description="Fill around opened media that does not match the screen shape")
    speed: Positive = Field(1.0, description="Reading and scrolling speed; does not change video playback")
    width: Annotated[int, Field(ge=240, le=2160, multiple_of=2)] = 720
    height: Annotated[int, Field(ge=426, le=3840, multiple_of=2)] = 1280
    quality: Quality | None = None
    encode: Encoding = Field(default_factory=Encoding)

    @model_validator(mode="after")
    def tall_enough(self):
        if self.height < self.width * 1.2:
            raise ValueError("height must be at least 1.2 times the width")
        return self


def compile_chat(compiler: CompactCompiler, job: ChatJob, preview: bool = False, overrides: dict | None = None) -> ExecutionPlan:
    output = Path(job.output)
    output = (output if output.is_absolute() else compiler.root / output).resolve()
    if output.suffix.lower() not in VIDEO_SUFFIXES:
        raise ValueError("output: a chat needs a video extension such as .mp4")
    actual_output = output.with_suffix(".png") if preview else output
    compiler.job = job
    compiler.overrides = {key: value for key, value in (overrides or {}).items() if value is not None}

    paths: list[str] = []
    avatar = None
    if job.avatar is not None:
        media = compiler.source(job.avatar, "avatar")
        if media.is_video:
            raise ValueError("avatar: must be a still image")
        avatar = len(paths)
        paths.append(media.path)

    messages = []
    for index, message in enumerate(job.messages):
        entry = {**message.model_dump(exclude={"media"}, exclude_none=True, by_alias=True)}
        if message.media is not None:
            label = f"messages[{index}].media"
            media = compiler.source(message.media, label)
            start, end = message.start or 0.0, message.end
            if not media.is_video and (message.start is not None or end is not None):
                raise ValueError(f"{label}: start and end only apply to video; use show for images")
            if media.is_video and media.duration is not None:
                if start >= media.duration or (end is not None and end > media.duration + 0.001):
                    raise ValueError(f"{label}: start/end must lie within the {media.duration:.2f}s video")
                if message.open and end is None and media.duration - start > LONGEST_UNTRIMMED_SECONDS:
                    raise ValueError(f"{label}: would play for {media.duration - start:.0f}s; add start and end")
            entry["media"] = len(paths)
            paths.append(media.path)
        messages.append(entry)

    if any(output == Path(path) or actual_output == Path(path) for path in paths):
        raise ValueError("output: must not overwrite an input source")
    others = list(dict.fromkeys(message.from_ for message in job.messages if message.from_ != "me"))
    params = {
        "output_path": str(actual_output), "clip_paths": paths, "avatar": avatar, "messages": messages,
        "contact": job.contact or (", ".join(others) if others else "Me"), "group": len(others) > 1,
        **job.model_dump(include={"theme", "dark", "clock", "backdrop", "speed", "width", "height"}),
        **compiler.encoding(job, output.suffix.lower()),
    }
    return ExecutionPlan(
        output=str(actual_output), scratch=str(scratch_directory(output, job)),
        steps=[PlannedStep(source="chat", operation="render_chat", params=params)], sources=sorted(set(paths)),
    )
