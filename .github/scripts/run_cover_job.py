from __future__ import annotations

import argparse
import http.server
import io
import json
import os
import shutil
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Annotated, Literal

import yaml
from PIL import Image, ImageChops, ImageColor, ImageStat
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import cover_generator as engine


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def percent(value: object) -> float:
    if isinstance(value, str) and value.endswith("%"):
        value = value[:-1]
    return float(value)


class TextStyle(Model):
    fill: Literal["gradient", "solid"] = "solid"
    stops: list[str] | None = None
    solid: str | None = None
    font_size: Annotated[float, Field(gt=0, le=100)]
    italic: bool = False
    shadow: bool = False
    outline: bool = False

    @field_validator("font_size", mode="before")
    @classmethod
    def parse_font_size(cls, value):
        return percent(value)

    @model_validator(mode="after")
    def valid_fill(self):
        if self.fill == "gradient":
            if self.solid is not None or not self.stops or len(self.stops) < 2:
                raise ValueError("gradient requires at least two stops and no solid colour")
            colors = self.stops
        else:
            if not self.solid or self.stops is not None:
                raise ValueError("solid fill requires solid colour and no stops")
            colors = [self.solid]
        for color in colors:
            ImageColor.getrgb(color)
        return self


class TextBlock(Model):
    text: Annotated[str, Field(min_length=1)]
    y: Annotated[float, Field(ge=0, le=100)]
    style: TextStyle
    layer: Literal["under-subject", "head-pass", "over-subject"]

    @field_validator("y", mode="before")
    @classmethod
    def parse_y(cls, value):
        return percent(value)


class Performer(Model):
    name: Annotated[str, Field(min_length=1)]
    image: str | None = None
    cutout_export: str | None = None

    @model_validator(mode="after")
    def export_requires_image(self):
        if self.cutout_export and not self.image:
            raise ValueError("cutout_export requires an image")
        return self


class Credits(Model):
    side_margin: Annotated[float, Field(ge=0, lt=50)] = 7.5
    heading_y: Annotated[float, Field(ge=0, le=90)] = 49
    images_top: Annotated[float, Field(ge=0, lt=100)] = 52

    @field_validator("side_margin", "heading_y", "images_top", mode="before")
    @classmethod
    def parse_percent(cls, value):
        return percent(value)

    @model_validator(mode="after")
    def valid_order(self):
        if self.images_top < self.heading_y:
            raise ValueError("images_top must not be above heading_y")
        return self


class Back(Model):
    synopsis: Annotated[str, Field(min_length=1)]
    synopsis_y: Annotated[float, Field(ge=0, le=100)] | None = None
    credits: Credits = Field(default_factory=Credits)

    @field_validator("synopsis_y", mode="before")
    @classmethod
    def parse_y(cls, value):
        return percent(value) if value is not None else None


class CoverJob(Model):
    video: Annotated[str, Field(min_length=1)]
    at: Annotated[float, Field(ge=0)]
    size: str = "1240x1754"
    bg: str = "#2b3a67"
    video_crop: str = "960x540:0:0"
    head_region: str | None = None
    no_cutout: bool = False
    title_blocks: Annotated[list[TextBlock], Field(min_length=1)]
    performers: Annotated[list[Performer], Field(min_length=1)]
    back: Back
    release_dir: str | None = None

    @model_validator(mode="after")
    def valid_geometry(self):
        try:
            engine.parse_size(self.size)
            engine.parse_video_crop(self.video_crop)
            if self.head_region:
                engine.parse_video_crop(self.head_region)
        except argparse.ArgumentTypeError as exc:
            raise ValueError(str(exc)) from exc
        ImageColor.getrgb(self.bg)
        return self


def resolve_path(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def load_job(path: Path) -> CoverJob:
    with path.open(encoding="utf-8") as handle:
        return CoverJob.model_validate(yaml.safe_load(handle))


def compare_images(new: Path, previous: Path) -> None:
    if not previous.exists():
        return
    with Image.open(new) as first, Image.open(previous) as second:
        if first.size != second.size:
            print(f"Previous cover {previous}: dimensions differ")
            return
        difference = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
        mean = sum(ImageStat.Stat(difference).mean) / 3
        print(f"Comparison with {previous}: mean absolute channel difference {mean:.4f}/255")


def render_job(path: Path, job: CoverJob) -> tuple[Path, Path]:
    folder = path.resolve().parent
    name = folder.name
    front, back = folder / f"{name}_front.png", folder / f"{name}_back.png"
    images = [
        (p.image if p.image and p.image.startswith(("http://", "https://"))
         else str(resolve_path(folder, p.image)) if p.image else "")
        for p in job.performers
    ]
    exports = [
        resolve_path(folder, p.cutout_export) if p.cutout_export else None
        for p in job.performers
    ]
    with tempfile.TemporaryDirectory(prefix="cover-job-") as directory:
        frame = Path(directory) / "frame.png"
        engine.extract_frame(resolve_path(folder, job.video), job.at, engine.parse_video_crop(job.video_crop), frame)
        engine.generate_covers(
            frame, front, back, size=engine.parse_size(job.size), background=job.bg,
            title_line=job.title_blocks[0].text, title_line2=None, title_accent="#e8a33d",
            title_blocks=[block.model_dump() for block in job.title_blocks],
            starring=[p.name for p in job.performers], performer_images=images,
            performer_cutout_outputs=exports, synopsis=job.back.synopsis,
            synopsis_y=job.back.synopsis_y, credits=job.back.credits.model_dump(), no_cutout=job.no_cutout,
            head_region=engine.parse_video_crop(job.head_region) if job.head_region else None,
        )
    if job.release_dir:
        destination = resolve_path(folder, job.release_dir)
        destination.mkdir(parents=True, exist_ok=True)
        for source in (front, back):
            target = destination / source.name
            if source.resolve() != target.resolve():
                compare_images(source, target)
                shutil.copy2(source, target)
    return front, back


def graphql(endpoint: str, query: str, variables: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    if os.getenv("STASH_API_KEY"):
        headers["ApiKey"] = os.environ["STASH_API_KEY"]
    request = urllib.request.Request(
        endpoint, data=json.dumps({"query": query, "variables": variables}).encode(), headers=headers
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    if result.get("errors"):
        raise RuntimeError(f"Stash GraphQL: {result['errors']}")
    return result["data"]


class CoverHandler(http.server.BaseHTTPRequestHandler):
    images: dict[str, Path] = {}

    def do_GET(self):
        path = self.images.get(self.path)
        if path is None:
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


def upload_stash(group_id: str, front: Path, back: Path, endpoint: str) -> None:
    from urllib.parse import urlparse

    host = urlparse(endpoint).hostname
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("temporary image server requires a local Stash endpoint")
    handler = type("JobCoverHandler", (CoverHandler,), {"images": {"/front.png": front, "/back.png": back}})
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            query = """mutation Update($input: GroupUpdateInput!) {
              groupUpdate(input: $input) { id front_image_path back_image_path }
            }"""
            result = graphql(endpoint, query, {"input": {
                "id": group_id, "front_image": base + "/front.png", "back_image": base + "/back.png"
            }})
            if not result.get("groupUpdate"):
                raise RuntimeError("Stash did not return an updated group")
            readback = graphql(endpoint, """query Group($id: ID!) {
              findGroup(id: $id) { id front_image_path back_image_path }
            }""", {"id": group_id}).get("findGroup")
            if not readback or readback["id"] != group_id or not all(
                readback.get(key) for key in ("front_image_path", "back_image_path")
            ):
                raise RuntimeError("Stash group image read-back failed")
            for key, source in (("front_image_path", front), ("back_image_path", back)):
                headers = {"ApiKey": os.environ["STASH_API_KEY"]} if os.getenv("STASH_API_KEY") else {}
                request = urllib.request.Request(readback[key], headers=headers)
                with urllib.request.urlopen(request, timeout=30) as response:
                    payload = response.read()
                with Image.open(io.BytesIO(payload)) as stored, Image.open(source) as expected:
                    if stored.size != expected.size or ImageChops.difference(
                        stored.convert("RGB"), expected.convert("RGB")
                    ).getbbox():
                        raise RuntimeError(f"Stash {key} read-back does not match the rendered image")
            print(f"Stash group {group_id} updated: {readback['front_image_path']} {readback['back_image_path']}")
        finally:
            server.shutdown()
            thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description="Render a YAML cover job.")
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--upload-stash", metavar="GROUP_ID")
    args = parser.parse_args()
    try:
        job = load_job(args.job)
        front, back = render_job(args.job, job)
        if args.upload_stash:
            endpoint = os.getenv("STASH_GRAPHQL_ENDPOINT") or os.getenv("STASH_URL")
            if not endpoint:
                raise ValueError("set STASH_GRAPHQL_ENDPOINT before uploading")
            upload_stash(args.upload_stash, front, back, endpoint)
    except (OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
