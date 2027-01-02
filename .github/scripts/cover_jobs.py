from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated, Literal

from PIL import ImageColor
from pydantic import Field, model_validator

from compact_compiler import IMAGE_SUFFIXES, CompactCompiler, ExecutionPlan, PlannedStep, scratch_directory
from compact_jobs import Appearance, Branch, Cutout, Encoding, Model, Nonempty, Quality, Source, Text
from config_preparation import connect_stash

MAX_PERFORMERS = 6
SAM_MODEL = "sam_vit_h_4b8939"

CoverShare = Annotated[float, Field(ge=-1, le=2)]
PictureShare = Annotated[float, Field(ge=0, le=1)]
GroupReference = Annotated[str, Field(pattern=r"^stash:group:\d+$")]
PerformerReference = Annotated[str, Field(pattern=r"^stash:performer:\d+$")]


class CoverText(Appearance):
    text: Text
    layer: Literal["behind-subject", "behind-head", "front"] = "front"
    behind: Annotated[list[Nonempty], Field(min_length=1)] | None = Field(None, description="Names from front.segments that cover this text")

    @model_validator(mode="after")
    def behind_or_layer(self):
        if self.behind and self.layer != "front":
            raise ValueError("use either behind or layer, not both")
        return self


class CoverSegmentHint(Model):
    box: Annotated[list[PictureShare], Field(min_length=4, max_length=4)] = Field(
        description="Left, top, right, bottom of the whole part, as shares of the subject picture after its steps")

    @model_validator(mode="after")
    def valid_box(self):
        left, top, right, bottom = self.box
        if left >= right or top >= bottom:
            raise ValueError("segment hint box requires left < right and top < bottom")
        return self


class CoverSegment(Model):
    name: Nonempty
    hints: Annotated[list[CoverSegmentHint], Field(min_length=1)]


class Head(Model):
    """Edges of an oval around the head, as shares of the cover; values outside 0 to 1 lie off the cover."""

    left: CoverShare
    right: CoverShare
    top: CoverShare
    bottom: CoverShare

    @model_validator(mode="after")
    def valid_edges(self):
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("head requires left < right and top < bottom")
        return self


class Front(Model):
    output: Nonempty
    subject: Source | Branch
    headroom: Annotated[float, Field(ge=0, le=0.5)] = Field(0.0, description="Empty space above the subject, as a share of the cover height")
    bottom_margin: Annotated[float, Field(ge=-0.25, le=0.5)] | None = Field(None, description="Empty space below the subject, as a share of the cover height; negative values bleed the subject past the bottom edge, growing the picture area below the canvas; defaults to 0.055")
    subject_align: Literal["left", "center", "right"] = Field("center", description="Horizontal alignment of the subject within the cover")
    head: Head | None = None
    segments: Annotated[list[CoverSegment], Field(min_length=1)] | None = None
    texts: list[CoverText] = Field(default_factory=list)

    @model_validator(mode="after")
    def head_for_layer(self):
        if self.head is None and any(text.layer == "behind-head" for text in self.texts):
            raise ValueError("layer behind-head requires front.head")
        segment_names = {segment.name for segment in self.segments or []}
        unknown = sorted({name for text in self.texts for name in (text.behind or []) if name not in segment_names})
        if unknown:
            raise ValueError(f"unknown front segment(s): {', '.join(unknown)}")
        if len(segment_names) != len(self.segments or []):
            raise ValueError("front segment names must be unique")
        return self


class Performer(Model):
    name: Nonempty
    image: Source | None = None


class Back(Appearance):
    output: Nonempty
    text: Text | None = Field(None, description="Defaults to the synopsis of the Stash group")
    heading: Nonempty = "Starring:"
    performers: Annotated[list[PerformerReference | Performer], Field(max_length=MAX_PERFORMERS)] | None = Field(
        None, description="Defaults to the performers in the Stash group's scenes; [] shows none")


class CoverJob(Model):
    format: Literal["cover/v1"]
    group: GroupReference | None = Field(None, description="Stash group that fills in the back and receives --publish")
    size: Annotated[str, Field(pattern=r"^\d{3,4}x\d{3,4}$")] = "1240x1754"
    background: Nonempty | Annotated[list[Nonempty], Field(min_length=2)] = "#2b3a67"
    shading: Nonempty = Field("default", description="Background shading preset from config/presets.yaml")
    front: Front | None = None
    back: Back | None = None
    font: Nonempty | None = None
    quality: Quality | None = None
    encode: Encoding = Field(default_factory=Encoding)

    @model_validator(mode="after")
    def valid_cover(self):
        if self.front is None and self.back is None:
            raise ValueError("a cover needs front, back or both")
        for color in [self.background] if isinstance(self.background, str) else self.background:
            ImageColor.getrgb(color)
        return self


def compile_cover(compiler: CompactCompiler, job: CoverJob, preview: bool = False, overrides: dict | None = None, stash=None) -> ExecutionPlan:
    width, height = map(int, job.size.split("x"))
    short = min(width, height)
    if job.shading not in compiler.shading:
        raise ValueError(f"unknown shading {job.shading!r}; available: {', '.join(compiler.shading)}")
    margin, side_margin, line = round(short * 0.055), round(width * 0.075), round(short * 0.06)
    outputs: dict[str, Path] = {}
    for side in ("front", "back"):
        part = getattr(job, side)
        if part is not None:
            output = Path(part.output)
            outputs[side] = (output if output.is_absolute() else compiler.root / output).resolve()
            if output.suffix.lower() not in IMAGE_SUFFIXES:
                raise ValueError(f"{side}.output: a cover needs an image extension such as .png")
    if len(set(outputs.values())) != len(outputs):
        raise ValueError("back.output: must differ from front.output")

    first = next(iter(outputs.values()))
    sheet = first.with_name(f"{first.stem}-preview.png")
    compiler.job, compiler.preview = job, False
    compiler.overrides = {key: value for key, value in (overrides or {}).items() if value is not None}
    compiler.media_cache.clear()
    scratch = scratch_directory(first, job)
    finals = [sheet] if preview else list(outputs.values())
    plan = compiler.plan = ExecutionPlan(output=str(finals[-1]), scratch=str(scratch), outputs=[str(path) for path in finals])

    def overlay(entry: Appearance, style: str, label: str, text: str, area: list[int], layer: str = "front", behind: list[str] | None = None) -> dict:
        try:
            return {**compiler.text(entry, Appearance(style=style)), "text": text, "area": area, "layer": layer, "behind": behind}
        except Exception as exc:
            raise ValueError(f"{label}: {exc}") from exc

    def render(side: str, images: list[str], pictures: list[dict], overlays: list[dict], head: list[int] | None = None) -> None:
        target = outputs[side] if not preview else sheet if len(outputs) == 1 else scratch / f"{side}.png"
        plan.steps.append(PlannedStep(source=side, operation="render_cover", params={
            "output_path": str(target), "clip_paths": images, "width": width, "height": height,
            "background": job.background, "shading": compiler.shading[job.shading], "pictures": pictures, "overlays": overlays, "head": head,
            **compiler.encoding(job, target.suffix.lower()),
        }))

    def still(source, label: str):
        media = compiler.source(source, label)
        if media.is_video:
            raise ValueError(f"{label}: must be a still image")
        return media

    if job.front is not None:
        subject = job.front.subject
        label = "front.subject"
        if isinstance(subject, Branch):
            media = compiler.source(subject.input, label)
            for index, step in enumerate(subject.steps):
                media = compiler.compile_step(step, media, f"{label}.steps[{index}]", original=subject.input if index == 0 else None)
        else:
            media = compiler.source(subject, label)
        if media.is_video:
            raise ValueError(f"{label}: is a video; add a frame step to pick one picture")
        head = job.front.head
        used = {name for text in job.front.texts for name in text.behind or []}
        masks: dict[str, str] = {}
        for index, segment in enumerate(job.front.segments or []):
            if segment.name in used:
                masks[segment.name] = str(scratch / f"segment-{index}.png")
                plan.steps.append(PlannedStep(source=f"front.segments[{index}] {segment.name}", operation="segment_media", params={
                    "input_path": media.path, "output_path": masks[segment.name], "model": SAM_MODEL,
                    "boxes": [hint.box for hint in segment.hints],
                }))
        top = round(job.front.headroom * height)
        bottom_margin = round(job.front.bottom_margin * height) if job.front.bottom_margin is not None else margin
        render(
            "front", [media.path, *masks.values()], [{"area": [0, top, width, height - bottom_margin - top], "fit": "height", "align": job.front.subject_align}],
            [overlay(text, "cover-title", f"front.texts[{index}]", text.text, [0, 0, width, height], text.layer, text.behind)
             for index, text in enumerate(job.front.texts)],
            [round(head.left * width), round(head.top * height), round(head.right * width), round(head.bottom * height)] if head else None,
        )
        plan.steps[-1].params["segments"] = list(masks)

    if job.back is not None:
        text, performers = job.back.text, job.back.performers
        if job.group is not None and (text is None or performers is None):
            stash = stash or connect_stash()
            group = stash.get_group_cover_info(job.group.rpartition(":")[2])
            if text is None:
                text = "\n".join(group["synopsis"].splitlines()) or None
                if text is None:
                    logging.getLogger("meme_engine").warning("%s has no synopsis; set back.text to add one", job.group)
            if performers is None:
                performers = [f"stash:performer:{performer['id']}" for performer in group["performers"]]
                if len(performers) > MAX_PERFORMERS:
                    raise ValueError(f"back.performers: {job.group} has {len(performers)} performers; list up to {MAX_PERFORMERS} here")
        if not text and not performers:
            raise ValueError("back: needs text, performers or a Stash group that has them")

        images, pictures, overlays = [], [], []
        credits_top = round(height * 0.49) if performers else height
        if text:
            area = [side_margin, margin, width - 2 * side_margin, credits_top - 2 * margin]
            overlays.append(overlay(job.back, "cover-text", "back", text, area))
        if performers:
            overlays.append(overlay(Appearance(), "cover-credits", "back.heading", f"*{job.back.heading}*",
                                    [side_margin, credits_top, width - 2 * side_margin, line]))
        column = (width - 2 * side_margin) // max(1, len(performers or []))
        pictures_top, names_top, gap = credits_top + line, height - margin - line, round(short * 0.018)
        for index, performer in enumerate(performers or []):
            label = f"back.performers[{index}]"
            left = side_margin + index * column
            if isinstance(performer, str):
                stash = stash or connect_stash()
                card = stash.get_performer_card(performer.rpartition(":")[2])
                name, image = card["name"], performer if card["image_path"] else None
            else:
                name, image = performer.name, performer.image
            if image is not None:
                images.append(compiler.compile_step(Cutout(op="cutout"), still(image, label), label).path)
                pictures.append({"area": [left + gap // 2, pictures_top, column - gap, names_top - pictures_top], "fit": "contain"})
            overlays.append(overlay(Appearance(), "cover-credits", label, f"*{name}*", [left, names_top, column, line]))
        render("back", images, pictures, overlays)

    if preview and len(outputs) == 2:
        plan.steps.append(PlannedStep(source="preview", operation="stack_media", params={
            "path1": str(scratch / "front.png"), "path2": str(scratch / "back.png"),
            "orientation": "horizontal", "output_path": str(sheet),
        }))
    plan.sources = sorted({media.path for media in compiler.media_cache.values()})
    for output in {*outputs.values(), *finals}:
        if str(output) in plan.sources:
            raise ValueError(f"output: {output} must not overwrite an input source")
    return plan


def publish_cover(job: CoverJob, outputs: list[str], stash=None) -> None:
    sides = [side for side in ("front", "back") if getattr(job, side) is not None]
    (stash or connect_stash()).update_group_images(job.group.rpartition(":")[2], **dict(zip(sides, map(Path, outputs))))
