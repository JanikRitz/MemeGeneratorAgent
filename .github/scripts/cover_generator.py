from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

import fonts


DEFAULT_CROP = (960, 540, 0, 0)
MARGIN_RATIO = 0.055


def parse_size(value: str) -> tuple[int, int]:
    try:
        width_text, height_text = value.lower().split("x", 1)
        width, height = int(width_text), int(height_text)
    except (ValueError, AttributeError) as exc:
        raise argparse.ArgumentTypeError("size must be formatted as WIDTHxHEIGHT") from exc
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("cover dimensions must be positive")
    return width, height


def parse_video_crop(value: str) -> tuple[int, int, int, int]:
    try:
        dimensions, x_text, y_text = value.lower().split(":")
        width_text, height_text = dimensions.split("x", 1)
        width, height, x, y = int(width_text), int(height_text), int(x_text), int(y_text)
    except (ValueError, AttributeError) as exc:
        raise argparse.ArgumentTypeError("video crop must be formatted as WIDTHxHEIGHT:X:Y") from exc
    if width <= 0 or height <= 0 or x < 0 or y < 0:
        raise argparse.ArgumentTypeError("crop dimensions must be positive and offsets nonnegative")
    return width, height, x, y


def fit_size(
    image_size: tuple[int, int], target_size: tuple[int, int], margin: int
) -> tuple[int, int]:
    image_width, image_height = image_size
    target_width, target_height = target_size
    if min(image_width, image_height, target_width, target_height) <= 0:
        raise ValueError("image and target dimensions must be positive")
    if margin < 0 or 2 * margin >= min(target_width, target_height):
        raise ValueError("margin must leave room inside the target")
    scale = min(
        (target_width - 2 * margin) / image_width,
        (target_height - 2 * margin) / image_height,
    )
    return max(1, round(image_width * scale)), max(1, round(image_height * scale))


def subject_layout(
    image_size: tuple[int, int], cover_size: tuple[int, int], margin: int, title_bottom: int
) -> tuple[tuple[int, int], tuple[int, int]]:
    image_width, image_height = image_size
    width, height = cover_size
    free_top = title_bottom + margin
    free_height = height - margin - free_top
    if min(image_width, image_height, width, height, free_height) <= 0 or margin < 0:
        raise ValueError("subject layout requires positive dimensions and space below the title")
    subject_height = max(1, min(round(height * 0.70), free_height))
    subject_width = max(1, round(image_width * subject_height / image_height))
    # Height drives the layout; wide subjects can extend past the side edges.
    return (subject_width, subject_height), (
        (width - subject_width) // 2, free_top + (free_height - subject_height) // 2
    )


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    if max_width <= 0:
        raise ValueError("text width must be positive")
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        line = ""
        for word in words:
            pieces: list[str] = []
            while draw.textbbox((0, 0), word, font=font)[2] > max_width:
                split_at = max(1, len(word) // 2)
                while split_at > 1 and draw.textbbox((0, 0), word[:split_at], font=font)[2] > max_width:
                    split_at -= 1
                pieces.append(word[:split_at])
                word = word[split_at:]
            pieces.append(word)
            for piece in pieces:
                candidate = f"{line} {piece}".strip()
                if line and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                    lines.append(line)
                    line = piece
                else:
                    line = candidate
        lines.append(line)
    return lines


def _system_font_candidates(bold: bool, italic: bool) -> tuple[str, ...]:
    names = (
        ("arialbi.ttf", "Arial Bold Italic"),
        ("arialbd.ttf", "Arial Bold"),
        ("ariali.ttf", "Arial Italic"),
        ("arial.ttf", "Arial"),
    )
    preferred = "arialbi.ttf" if bold and italic else "arialbd.ttf" if bold else "ariali.ttf" if italic else "arial.ttf"
    windows = Path(r"C:\Windows\Fonts")
    candidates = [windows / preferred]
    candidates.extend(windows / filename for filename, _ in names if filename != preferred)
    candidates.extend(
        Path(path)
        for path in (
            "/usr/share/fonts/truetype/msttcorefonts/Arial_Bold_Italic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf" if bold and italic else "",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        if path
    )
    return tuple(str(path) for path in candidates)


def load_font(size: int, *, bold: bool = False, italic: bool = False, heavy: bool = False) -> tuple[ImageFont.ImageFont, str]:
    if heavy:
        try:
            return ImageFont.truetype(str(fonts.font_file(fonts.FONTS["archivoblack"])), size), "Archivo Black"
        except (KeyError, OSError, RuntimeError) as exc:
            print(f"Warning: Archivo Black unavailable ({exc}); using a system heavy sans font.")
    for path in _system_font_candidates(bold, italic):
        if Path(path).is_file():
            return ImageFont.truetype(path, size), Path(path).stem
    try:
        family = fonts.FONTS["montserrat"]
        path = fonts.font_file(family, bold=bold, italic=italic)
        font = ImageFont.truetype(str(path), size)
        if family.variable:
            axes = font.get_variation_axes()
            values = [axis["default"] for axis in axes]
            for index, axis in enumerate(axes):
                if axis.get("tag") == "wght":
                    values[index] = 800 if bold else 400
            font.set_variation_by_axes(values)
        return font, "Montserrat"
    except (KeyError, OSError, RuntimeError, AttributeError, ValueError):
        return ImageFont.load_default(size=size), "Pillow default"


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    return draw.textbbox((0, 0), text, font=font)[2]


def _fit_font(
    text: str,
    max_width: int,
    initial_size: int,
    loader: Callable[[int], tuple[ImageFont.ImageFont, str]],
    draw: ImageDraw.ImageDraw,
) -> tuple[ImageFont.ImageFont, str, int]:
    size = initial_size
    while size > 8:
        font, name = loader(size)
        if _text_width(draw, text, font) <= max_width:
            return font, name, size
        size -= max(1, size // 30)
    font, name = loader(max(8, size))
    return font, name, max(8, size)


def _draw_centered_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    font: ImageFont.ImageFont,
    center_y: int,
    canvas_width: int,
    fill: str,
    *,
    stroke_width: int = 0,
    stroke_fill: str = "#000000",
    spacing: int = 4,
) -> tuple[int, int]:
    boxes = [draw.textbbox((0, 0), line, font=font, stroke_width=stroke_width) for line in lines]
    heights = [box[3] - box[1] for box in boxes]
    total_height = sum(heights) + spacing * max(0, len(lines) - 1)
    y = round(center_y - total_height / 2)
    top = y
    for line, box, line_height in zip(lines, boxes, heights):
        width = box[2] - box[0]
        x = round((canvas_width - width) / 2) - box[0]
        draw.text(
            (x, y - box[1]), line, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill
        )
        y += line_height + spacing
    return top, y - spacing


def _cutout(frame: Image.Image, no_cutout: bool) -> Image.Image:
    if no_cutout:
        return frame.convert("RGBA")
    try:
        from rembg import remove as remove_background
    except ImportError as exc:
        raise RuntimeError("rembg is not installed; install requirements.txt or pass --no-cutout") from exc
    result = remove_background(frame.convert("RGBA"))
    if isinstance(result, Image.Image):
        return result.convert("RGBA")
    raise RuntimeError("rembg returned an unsupported image result")


def extract_frame(
    video: Path, at: float, crop: tuple[int, int, int, int], output: Path
) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg was not found on PATH")
    width, height, x, y = crop
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(video),
        "-vf", f"crop={width}:{height}:{x}:{y}", "-frames:v", "1", "-y", str(output),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip() or str(exc)
        raise RuntimeError(f"Could not extract frame from {video}: {message}") from exc


def generate_covers(
    frame_path: Path,
    out_front: Path,
    out_back: Path,
    *,
    size: tuple[int, int],
    background: str,
    title_line: str,
    title_line2: str | None,
    title_accent: str,
    starring: str,
    synopsis: str,
    no_cutout: bool = False,
) -> None:
    width, height = size
    bg = ImageColor.getrgb(background)
    accent = ImageColor.getrgb(title_accent)
    with Image.open(frame_path) as source:
        subject = _cutout(source.convert("RGBA"), no_cutout)
    subject_bounds = subject.getchannel("A").getbbox()
    if subject_bounds is None:
        raise ValueError("subject cutout is empty")
    subject = subject.crop(subject_bounds)

    margin = round(min(width, height) * MARGIN_RATIO)
    front = Image.new("RGBA", size, (*bg[:3], 255))
    draw = ImageDraw.Draw(front)
    title_margin = round(width * 0.035)
    title_font, title_family, _ = _fit_font(
        title_line, width - 2 * title_margin, round(width * 0.135),
        lambda font_size: load_font(font_size, heavy=True), draw,
    )
    title_box = draw.textbbox((0, 0), title_line, font=title_font)
    title_bottom = title_margin + title_box[3] - title_box[1]
    subject_size, (left, top) = subject_layout(subject.size, size, margin, title_bottom)
    subject = subject.resize(subject_size, Image.Resampling.LANCZOS)
    front.alpha_composite(subject, (left, top))
    title_x = (width - (title_box[2] - title_box[0])) // 2 - title_box[0]
    draw.text((title_x, title_margin - title_box[1]), title_line, font=title_font, fill=accent)
    used_fonts = [title_family]

    if title_line2:
        line_font, line_family = load_font(round(width * 0.092), bold=True, italic=True)
        line_width = width - 2 * title_margin
        line_lines = wrap_text(draw, title_line2, line_font, line_width)
        while len(line_lines) * round(width * 0.12) > height * 0.34 and line_font.size > 12:
            line_font, line_family = load_font(line_font.size - 2, bold=True, italic=True)
            line_lines = wrap_text(draw, title_line2, line_font, line_width)
        line_center = top + subject.height // 2
        shadow = Image.new("RGBA", size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        _draw_centered_lines(
            shadow_draw, line_lines, line_font, line_center + 5, width, "#000000",
            stroke_width=max(1, line_font.size // 24), spacing=max(3, line_font.size // 10),
        )
        front.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(max(2, line_font.size // 18))))
        draw = ImageDraw.Draw(front)
        _draw_centered_lines(
            draw, line_lines, line_font, line_center, width, "#ffffff",
            stroke_width=max(2, line_font.size // 30), stroke_fill="#17213f",
            spacing=max(3, line_font.size // 10),
        )
        used_fonts.append(line_family)

    out_front.parent.mkdir(parents=True, exist_ok=True)
    front.convert("RGB").save(out_front, format="PNG")

    back = Image.new("RGB", size, bg[:3])
    draw = ImageDraw.Draw(back)
    back_margin = round(width * 0.075)
    star_loader = lambda font_size: load_font(font_size, bold=True, italic=True)
    star_font, star_family, _ = _fit_font(
        f"Starring: {starring}", width - 2 * back_margin, round(width * 0.06), star_loader, draw
    )
    star_lines = wrap_text(draw, f"Starring: {starring}", star_font, width - 2 * back_margin)
    _draw_centered_lines(
        draw, star_lines, star_font, height - margin - star_font.size, width, "#ffffff",
        stroke_width=max(1, star_font.size // 32), stroke_fill="#17213f",
        spacing=max(3, star_font.size // 9),
    )

    synopsis_area = round(height * 0.30)
    synopsis_size = round(width * 0.047)
    synopsis_font, synopsis_family = load_font(synopsis_size)
    synopsis_lines = wrap_text(draw, synopsis, synopsis_font, width - 2 * back_margin)
    while (
        (len(synopsis_lines) * (synopsis_font.size + max(3, synopsis_font.size // 5))) > synopsis_area
        and synopsis_font.size > 10
    ):
        synopsis_font, synopsis_family = load_font(synopsis_font.size - 2)
        synopsis_lines = wrap_text(draw, synopsis, synopsis_font, width - 2 * back_margin)
    _draw_centered_lines(
        draw, synopsis_lines, synopsis_font, height // 2, width, "#ffffff",
        spacing=max(4, synopsis_font.size // 5),
    )
    out_back.parent.mkdir(parents=True, exist_ok=True)
    back.save(out_back, format="PNG")
    print(f"Fonts used: title={', '.join(dict.fromkeys(used_fonts))}, back={star_family}, synopsis={synopsis_family}")
    print(f"Front cover: {out_front}")
    print(f"Back cover: {out_back}")


class _OnceAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string} may only be specified once")
        setattr(namespace, self.dest, values)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate front and back group covers from a captioned clip.")
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--at", type=float, required=True, help="Frame time in seconds")
    parser.add_argument("--out-front", type=Path, required=True)
    parser.add_argument("--out-back", type=Path, required=True)
    parser.add_argument("--size", type=parse_size, default=parse_size("1240x1754"))
    parser.add_argument("--bg", default="#2b3a67", help="Flat background color")
    parser.add_argument("--video-crop", type=parse_video_crop, default=DEFAULT_CROP, metavar="WxH:X:Y")
    parser.add_argument("--title-line", required=True, action=_OnceAction)
    parser.add_argument("--title-line2", action=_OnceAction)
    parser.add_argument("--title-accent", default="#e8a33d")
    parser.add_argument("--starring", required=True)
    parser.add_argument("--synopsis", required=True)
    parser.add_argument("--no-cutout", action="store_true", help="Keep the rectangular video frame")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.at < 0:
        parser.error("--at must be nonnegative")
    with tempfile.TemporaryDirectory(prefix="cover-generator-") as temporary_directory:
        frame_path = Path(temporary_directory) / "frame.png"
        try:
            extract_frame(args.video, args.at, args.video_crop, frame_path)
            generate_covers(
                frame_path, args.out_front, args.out_back,
                size=args.size, background=args.bg, title_line=args.title_line,
                title_line2=args.title_line2, title_accent=args.title_accent,
                starring=args.starring, synopsis=args.synopsis, no_cutout=args.no_cutout,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
