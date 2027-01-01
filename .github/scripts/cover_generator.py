from __future__ import annotations

import argparse
import http.client
import io
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont, UnidentifiedImageError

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
    image_size: tuple[int, int], cover_size: tuple[int, int], margin: int
) -> tuple[tuple[int, int], tuple[int, int]]:
    image_width, image_height = image_size
    width, height = cover_size
    if min(image_width, image_height, width, height) <= 0 or margin < 0 or margin >= height:
        raise ValueError("subject layout requires positive dimensions and a valid bottom margin")
    subject_height = max(1, height - margin)
    subject_width = max(1, round(image_width * subject_height / image_height))
    return (subject_width, subject_height), (
        (width - subject_width) // 2, height - margin - subject_height
    )


def gradient_background(size: tuple[int, int], color: str) -> Image.Image:
    width, height = size
    if width <= 0 or height <= 0:
        raise ValueError("background dimensions must be positive")
    base = ImageColor.getrgb(color)[:3]
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        amount = y / max(1, height - 1)
        factor = 1.09 - 0.12 * amount
        row_color = tuple(max(0, min(255, round(channel * factor))) for channel in base)
        draw.line((0, y, width - 1, y), fill=row_color)
    return image


def load_performer_image(url: str, timeout: float = 10) -> Image.Image:
    if url.startswith(("http://", "https://")):
        with urllib.request.urlopen(url, timeout=timeout) as response:
            image_data = response.read()
    else:
        image_data = Path(url).read_bytes()
    with Image.open(io.BytesIO(image_data)) as image:
        image.load()
        image = image.convert("RGBA")
    try:
        from rembg import remove as remove_background
    except ImportError as exc:
        raise RuntimeError("rembg is required to remove performer image backgrounds") from exc
    result = remove_background(image)
    if not isinstance(result, Image.Image):
        raise RuntimeError("rembg returned an unsupported performer image result")
    cutout = result.convert("RGBA")
    alpha = cutout.getchannel("A")
    bounds = alpha.point(lambda value: 255 if value > 8 else 0).getbbox()
    if bounds is None:
        raise ValueError("performer cutout is empty")
    return cutout.crop(bounds)


def _alpha_composite_clipped(base: Image.Image, overlay: Image.Image, position: tuple[int, int]) -> None:
    x, y = position
    left, top = max(0, x), max(0, y)
    right, bottom = min(base.width, x + overlay.width), min(base.height, y + overlay.height)
    if left >= right or top >= bottom:
        return
    visible = overlay.crop((left - x, top - y, right - x, bottom - y))
    base.alpha_composite(visible, (left, top))


def _draw_gradient_lines(
    image: Image.Image,
    lines: list[str],
    font: ImageFont.ImageFont,
    center_y: int,
    top_color: tuple[int, int, int],
    bottom_color: tuple[int, int, int],
    *,
    spacing: int,
    outline: int,
    middle_color: tuple[int, int, int] | None = None,
    stops: list[tuple[int, int, int]] | None = None,
    shadow_enabled: bool = True,
) -> None:
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)
    boxes = [draw.textbbox((0, 0), line, font=font, stroke_width=outline) for line in lines]
    heights = [box[3] - box[1] for box in boxes]
    total_height = sum(heights) + spacing * max(0, len(lines) - 1)
    y = round(center_y - total_height / 2)
    top = y
    for line, box, line_height in zip(lines, boxes, heights):
        text_width = box[2] - box[0]
        x = round((image.width - text_width) / 2) - box[0]
        draw.text(
            (x, y - box[1]), line, font=font, fill=255,
            stroke_width=outline, stroke_fill=255,
        )
        y += line_height + spacing
    bottom = max(top + 1, y - spacing)

    if shadow_enabled:
        shadow = mask.filter(ImageFilter.GaussianBlur(max(3, font.size // 20)))
        shadow_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        shadow_layer.putalpha(shadow)
        image.alpha_composite(shadow_layer)

    gradient = Image.new("RGBA", image.size, (0, 0, 0, 0))
    gradient_draw = ImageDraw.Draw(gradient)
    for row in range(max(0, top), min(image.height, bottom)):
        amount = (row - top) / max(1, bottom - top - 1)
        if stops:
            point = amount * (len(stops) - 1)
            index = min(int(point), len(stops) - 2)
            start, end, position = stops[index], stops[index + 1], point - index
        elif middle_color is None:
            start, end, position = top_color, bottom_color, amount
        elif amount <= 0.5:
            start, end, position = top_color, middle_color, amount * 2
        else:
            start, end, position = middle_color, bottom_color, (amount - 0.5) * 2
        color = tuple(round(first + (last - first) * position) for first, last in zip(start, end))
        gradient_draw.line((0, row, image.width - 1, row), fill=(*color, 255))
    gradient.putalpha(mask)
    image.alpha_composite(gradient)


def split_second_title(text: str) -> tuple[str, str | None]:
    words = text.split()
    if len(words) < 2:
        return " ".join(words), None
    split = max(1, len(words) - 2)
    return " ".join(words[:split]), " ".join(words[split:])


def head_cutout(subject: Image.Image, region: tuple[int, int, int, int]) -> Image.Image:
    width, height, x, y = region
    mask = Image.new("L", subject.size, 0)
    ImageDraw.Draw(mask).ellipse((x, y, x + width - 1, y + height - 1), fill=255)
    head = subject.copy()
    head.putalpha(ImageChops.multiply(subject.getchannel("A"), mask))
    return head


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
    starring: list[str],
    performer_images: list[str],
    synopsis: str,
    performer_cutout_outputs: list[Path | None] | None = None,
    no_cutout: bool = False,
    head_region: tuple[int, int, int, int] | None = None,
    title_blocks: list[dict] | None = None,
    synopsis_y: float | None = None,
    credits: dict | None = None,
) -> None:
    width, height = size
    accent = ImageColor.getrgb(title_accent)
    with Image.open(frame_path) as source:
        subject = _cutout(source.convert("RGBA"), no_cutout)
    subject_bounds = subject.getchannel("A").getbbox()
    if subject_bounds is None:
        raise ValueError("subject cutout is empty")
    subject = subject.crop(subject_bounds)
    if head_region is None:
        head_region = (
            max(1, round(subject.width * 0.62)), max(1, round(subject.height * 0.86)),
            round(subject.width * 0.30), round(subject.height * 0.09),
        )
        print("Head region is estimated; use --head-region to adjust it.")
    else:
        region_width, region_height, region_x, region_y = head_region
        head_region = (
            region_width, region_height, region_x - subject_bounds[0], region_y - subject_bounds[1]
        )
    head = head_cutout(subject, head_region)

    if not starring or any(not name.strip() for name in starring):
        raise ValueError("provide at least one nonempty performer name")
    if len(performer_images) > len(starring):
        raise ValueError("provide no more performer images than performer names")
    performer_cutout_outputs = performer_cutout_outputs or []
    if len(performer_cutout_outputs) > len(performer_images):
        raise ValueError("provide no more cutout output paths than performer image URLs")

    margin = round(min(width, height) * MARGIN_RATIO)
    front = gradient_background(size, background).convert("RGBA")
    draw = ImageDraw.Draw(front)
    title_margin = round(width * 0.035)
    title_font, title_family, _ = _fit_font(
        title_line, width - 2 * title_margin, round(width * 0.135),
        lambda font_size: load_font(font_size, heavy=True), draw,
    )
    subject_size, (left, top) = subject_layout(subject.size, size, margin)
    subject = subject.resize(subject_size, Image.Resampling.LANCZOS)
    head = head.resize(subject_size, Image.Resampling.LANCZOS)
    text_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    title_center = round(height * 0.225)
    title_lines = wrap_text(draw, title_line, title_font, width - 2 * title_margin)
    _draw_gradient_lines(
        text_layer, title_lines, title_font, title_center,
        tuple(min(255, round(channel * 1.10)) for channel in accent),
        tuple(round(channel * 0.80) for channel in accent),
        spacing=max(3, title_font.size // 10), outline=max(2, title_font.size // 50),
    )
    used_fonts = [title_family]

    if title_line2:
        line_width = width - 2 * title_margin
        silver_text, black_text = split_second_title(title_line2)
        line_font, line_family, _ = _fit_font(
            silver_text, line_width, round(width * 0.13),
            lambda font_size: load_font(font_size, bold=True, italic=True), draw,
        )
        subtitle_layer = Image.new("RGBA", size, (0, 0, 0, 0))
        silver_center = round(height * 0.81)
        _draw_gradient_lines(
            subtitle_layer, [silver_text], line_font, silver_center,
            (205, 210, 216), (145, 150, 155), middle_color=(255, 255, 255),
            spacing=max(3, line_font.size // 10), outline=max(2, line_font.size // 30),
        )
        if black_text:
            black_font, _, _ = _fit_font(
                black_text, line_width, max(8, round(line_font.size * 0.68)),
                lambda font_size: load_font(font_size, bold=True, italic=True), draw,
            )
            silver_box = draw.textbbox((0, 0), silver_text, font=line_font, stroke_width=max(2, line_font.size // 30))
            black_box = draw.textbbox((0, 0), black_text, font=black_font, stroke_width=max(1, black_font.size // 35))
            black_center = silver_center + (silver_box[3] - silver_box[1]) // 2 + max(4, round(height * 0.01)) + (black_box[3] - black_box[1]) // 2
            _draw_gradient_lines(
                subtitle_layer, [black_text], black_font, black_center,
                (0, 0, 0), (0, 0, 0),
                spacing=0, outline=max(1, black_font.size // 35),
            )
        used_fonts.append(line_family)

    if title_blocks is not None:
        layers = {key: Image.new("RGBA", size, (0, 0, 0, 0)) for key in
                  ("under-subject", "head-pass", "over-subject")}
        for block in title_blocks:
            style = block["style"]
            italic = style.get("italic", False)
            font_size = max(1, round(width * style["font_size"] / 100))
            font, _, _ = _fit_font(
                block["text"], width - 2 * title_margin, font_size,
                lambda n: load_font(n, bold=italic, italic=italic, heavy=not italic), draw,
            )
            outline = (max(2, font.size // (30 if italic and style.get("fill") == "gradient" else
                                              35 if italic else 50)) if style.get("outline", False) else 0)
            lines = wrap_text(draw, block["text"], font, width - 2 * title_margin)
            boxes = [draw.textbbox((0, 0), line, font=font, stroke_width=outline) for line in lines]
            spacing = max(3, font.size // 10) if len(lines) > 1 else 0
            block_height = sum(box[3] - box[1] for box in boxes) + spacing * (len(lines) - 1)
            center = round(height * block["y"] / 100) + block_height // 2
            colors = style.get("stops") if style.get("fill") == "gradient" else [style["solid"]] * 2
            colors = [ImageColor.getrgb(color)[:3] for color in colors]
            _draw_gradient_lines(
                layers[block["layer"]], lines, font, center, colors[0], colors[-1],
                spacing=spacing, outline=outline, stops=colors, shadow_enabled=style.get("shadow", False),
            )
        front.alpha_composite(layers["under-subject"])
        _alpha_composite_clipped(front, subject, (left, top))
        front.alpha_composite(layers["head-pass"])
    else:
        _alpha_composite_clipped(front, subject, (left, top))
        front.alpha_composite(text_layer)
    head_layer = Image.new("RGBA", size, (0, 0, 0, 0))
    _alpha_composite_clipped(head_layer, head, (left, top))
    head_mask = head_layer.getchannel("A")
    head_text_overlap = ImageChops.multiply(head_mask, text_layer.getchannel("A"))
    head_layer.putalpha(ImageChops.lighter(head_mask, head_text_overlap))
    front.alpha_composite(head_layer)
    if title_blocks is not None:
        front.alpha_composite(layers["over-subject"])
    elif title_line2:
        front.alpha_composite(subtitle_layer)
    out_front.parent.mkdir(parents=True, exist_ok=True)
    front.convert("RGB").save(out_front, format="PNG")

    back = gradient_background(size, background).convert("RGBA")
    draw = ImageDraw.Draw(back)
    credits = credits or {}
    back_margin = round(width * credits.get("side_margin", 7.5) / 100)
    loaded_images: list[Image.Image | None] = []
    for index, name in enumerate(starring):
        if index >= len(performer_images) or not performer_images[index]:
            loaded_images.append(None)
            continue
        url = performer_images[index]
        try:
            performer = load_performer_image(url, timeout=10)
        except (
            OSError, ValueError, urllib.error.URLError, UnidentifiedImageError, http.client.HTTPException
        ) as exc:
            print(f"Warning: could not load performer image for {name!r} from {url!r}: {exc}")
            loaded_images.append(None)
            continue
        if index < len(performer_cutout_outputs) and performer_cutout_outputs[index] is not None:
            output_path = performer_cutout_outputs[index]
            if output_path.exists():
                print(f"Performer cutout already exists; keeping it: {output_path}")
            else:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with output_path.open("xb") as handle:
                        performer.save(handle, format="PNG")
                except FileExistsError:
                    print(f"Performer cutout already exists; keeping it: {output_path}")
                else:
                    print(f"Saved performer cutout: {output_path}")
        loaded_images.append(performer)

    column_width = (width - 2 * back_margin) / len(starring)
    name_loader = lambda font_size: load_font(font_size, bold=True, italic=True)
    performer_fonts: list[tuple[ImageFont.ImageFont, str]] = []
    for name in starring:
        performer_fonts.append(_fit_font(
            name, max(1, round(column_width - 12)), round(width * 0.043), name_loader, draw
        )[:2])
    available_name_height = max(font.size for font, _ in performer_fonts)
    heading_font, heading_family, _ = _fit_font(
        "Starring:", width - 2 * back_margin, round(width * 0.045),
        name_loader, draw,
    )
    gap = max(8, round(width * 0.018))
    names_top = height - margin - available_name_height
    avatar_top = round(height * credits.get("images_top", 52) / 100)
    avatar_bottom = names_top - gap
    avatar_area_height = max(1, avatar_bottom - avatar_top)
    credits_top = round(height * credits.get("heading_y", 49) / 100)
    heading_center = credits_top + heading_font.size // 2
    _draw_centered_lines(
        draw, ["Starring:"], heading_font, heading_center, width, "#ffffff",
        stroke_width=max(1, heading_font.size // 32), stroke_fill="#17213f",
    )
    for index, image in enumerate(loaded_images):
        if image is not None:
            cell_width = max(1, round(column_width - gap))
            image_size = fit_size(image.size, (cell_width, avatar_area_height), 0)
            performer = image.resize(image_size, Image.Resampling.LANCZOS)
            center_x = round(back_margin + (index + 0.5) * column_width)
            _alpha_composite_clipped(
                back, performer, (center_x - performer.width // 2, avatar_bottom - performer.height)
            )
    names_center = names_top + available_name_height // 2
    for index, (name, (name_font, _)) in enumerate(zip(starring, performer_fonts)):
        center_x = round(back_margin + (index + 0.5) * column_width)
        name_width = _text_width(draw, name, name_font)
        draw.text(
            (center_x - name_width // 2, names_center - name_font.size // 2),
            name, font=name_font, fill="#ffffff", stroke_width=max(1, name_font.size // 32),
            stroke_fill="#17213f",
        )

    synopsis_area = max(1, credits_top - 2 * margin)
    synopsis_size = round(width * 0.047)
    synopsis_font, synopsis_family = load_font(synopsis_size)
    synopsis_lines = wrap_text(draw, synopsis, synopsis_font, width - 2 * back_margin)
    while (
        (len(synopsis_lines) * (synopsis_font.size + max(3, synopsis_font.size // 5))) > synopsis_area
        and synopsis_font.size > 10
    ):
        synopsis_font, synopsis_family = load_font(synopsis_font.size - 2)
        synopsis_lines = wrap_text(draw, synopsis, synopsis_font, width - 2 * back_margin)
    synopsis_center = credits_top // 2 if synopsis_y is None else round(height * synopsis_y / 100)
    _draw_centered_lines(
        draw, synopsis_lines, synopsis_font, synopsis_center, width, "#ffffff",
        spacing=max(4, synopsis_font.size // 5),
    )
    out_back.parent.mkdir(parents=True, exist_ok=True)
    back.convert("RGB").save(out_back, format="PNG")
    print(
        f"Fonts used: title={', '.join(dict.fromkeys(used_fonts))}, "
        f"credits={heading_family}, synopsis={synopsis_family}"
    )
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
    parser.add_argument(
        "--head-region", type=parse_video_crop, metavar="WxH:X:Y",
        help="Elliptical head region in cropped video-frame pixels (default: estimated)",
    )
    parser.add_argument("--title-line", required=True, action=_OnceAction)
    parser.add_argument("--title-line2", action=_OnceAction)
    parser.add_argument("--title-accent", default="#e8a33d")
    parser.add_argument("--starring", required=True, action="append", help="Performer name; repeat for multiple performers")
    parser.add_argument(
        "--performer-image", action="append", default=[],
        help="Performer image URL paired by order with --starring; repeat as needed",
    )
    parser.add_argument(
        "--performer-cutout-output", type=Path, action="append", default=[],
        help="Save a fetched transparent performer cutout here if the file does not exist",
    )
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
                starring=args.starring, performer_images=args.performer_image,
                synopsis=args.synopsis, performer_cutout_outputs=args.performer_cutout_output,
                no_cutout=args.no_cutout, head_region=args.head_region,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
