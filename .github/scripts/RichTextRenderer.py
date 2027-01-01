import functools
import html
import logging
import math
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont

try:
    from fonts import EMOJI, FontFamily, emoji_image, font_file
except ImportError:
    from .fonts import EMOJI, FontFamily, emoji_image, font_file


def resolve_font_size(value: Any, width: int, height: int) -> int:
    """Resolve a pixel size, or a percentage of the media's shorter side such as '5%'."""
    if isinstance(value, str) and value.endswith("%"):
        return max(1, round(min(width, height) * float(value[:-1]) / 100))
    return int(value)


def vertical_gradient(width: int, height: int, colors: Sequence[Tuple[int, int, int]]) -> Image.Image:
    """Blend evenly spaced colors from top to bottom."""
    column = Image.new("RGB", (1, height))
    for y in range(height):
        position = y / max(1, height - 1) * (len(colors) - 1)
        index = min(int(position), len(colors) - 2)
        column.putpixel((0, y), tuple(
            round(first + (last - first) * (position - index)) for first, last in zip(colors[index], colors[index + 1])
        ))
    return column.resize((width, height), Image.Resampling.NEAREST)


class RichTextRenderer:
    def __init__(self, default_font_path=r"C:\\Windows\\Fonts\\COMIC.ttf", default_size=40, family: FontFamily | None = None, weight: int = 400):
        self.default_font_path = Path(default_font_path)
        self.default_size = default_size
        self.family = family
        self.weight = weight
        self.logger = logging.getLogger("rich_text_renderer")
        self._missing_variant_warned: set = set()

    @functools.lru_cache(maxsize=128)
    def _font_path_for_style(self, bold: bool, italic: bool) -> Path:
        if self.family is not None:
            return font_file(self.family, bold, italic)

        if not bold and not italic:
            return self.default_font_path

        # Try to find a variant of the same font family by common filename suffixes.
        # This keeps Impact as Impact (no variants exist → falls back to Impact itself)
        # while Arial correctly resolves to arialbd/ariali/arialbi.
        stem = self.default_font_path.stem.lower()
        folder = self.default_font_path.parent
        suffix = self.default_font_path.suffix

        if bold and italic:
            variant_suffixes = ["bi", "z", "bolditalic"]
            variable_inserts = ["bold-italic", "bolditalic"]
        elif bold:
            variant_suffixes = ["bd", "b", "bold"]
            variable_inserts = ["bold"]
        else:
            variant_suffixes = ["i", "italic"]
            variable_inserts = ["italic"]

        for s in variant_suffixes:
            candidate = folder / (stem + s + suffix)
            if candidate.exists():
                return candidate

        # Fallback: resolve style variants by family + traits for fonts whose
        # files are named with spaced style labels (e.g. "Montserrat Bold Italic").
        style_tokens = {
            "thin",
            "extralight",
            "light",
            "regular",
            "medium",
            "semibold",
            "semi",
            "bold",
            "extrabold",
            "extra",
            "black",
            "italic",
            "oblique",
            "variablefont",
            "wght",
            "wdth",
            "opsz",
        }

        def _tokenize(name: str) -> List[str]:
            return [t for t in re.split(r"[\s_-]+", name.lower()) if t]

        def _family_key(name: str) -> str:
            tokens = _tokenize(name)
            while tokens and tokens[-1] in style_tokens:
                tokens.pop()
            return "".join(tokens)

        def _style_traits(name: str) -> Tuple[int, bool]:
            normalized = " ".join(_tokenize(name))
            is_italic = "italic" in normalized or "oblique" in normalized

            if "black" in normalized:
                weight = 900
            elif "extra bold" in normalized or "extrabold" in normalized:
                weight = 800
            elif "semi bold" in normalized or "semibold" in normalized:
                weight = 600
            elif "bold" in normalized:
                weight = 700
            elif "medium" in normalized:
                weight = 500
            elif "extra light" in normalized or "extralight" in normalized:
                weight = 200
            elif "light" in normalized:
                weight = 300
            elif "thin" in normalized:
                weight = 100
            else:
                weight = 400

            return weight, is_italic

        family_key = _family_key(stem)
        if family_key:
            target_weight = 700 if bold else 400
            target_italic = bool(italic)
            best_candidate: Path | None = None
            best_score: int | None = None

            for candidate_path in folder.iterdir():
                if not candidate_path.is_file():
                    continue
                if candidate_path.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
                    continue
                if _family_key(candidate_path.stem) != family_key:
                    continue

                cand_weight, cand_italic = _style_traits(candidate_path.stem)
                score = abs(cand_weight - target_weight)
                if cand_italic != target_italic:
                    score += 500
                if candidate_path.suffix.lower() != suffix.lower():
                    score += 20

                if best_score is None or score < best_score:
                    best_score = score
                    best_candidate = candidate_path

            if best_candidate is not None:
                return best_candidate

        # Also try inserting the style label before "-variablefont" in the stem.
        # This handles fonts like Montserrat whose italic variant is named
        # "Montserrat-Italic-VariableFont_wght.ttf" rather than appending a suffix.
        variable_marker = "-variablefont"
        if variable_marker in stem:
            for insert in variable_inserts:
                new_stem = stem.replace(variable_marker, f"-{insert}{variable_marker}", 1)
                for candidate_path in folder.iterdir():
                    if candidate_path.suffix.lower() == suffix.lower() and candidate_path.stem.lower() == new_stem:
                        return candidate_path

        style_label = "bold+italic" if bold and italic else ("bold" if bold else "italic")
        warn_key = (self.default_font_path.name, style_label)
        if warn_key not in self._missing_variant_warned:
            self._missing_variant_warned.add(warn_key)
            self.logger.warning(
                "No %s variant found for font '%s' -- falling back to default font. "
                "Bold/italic will not be visually distinct. "
                "To enable styled variants, use a font that ships with variant files (e.g. arial.ttf).",
                style_label,
                self.default_font_path.name,
            )
        # No variant found for this font family — stay consistent with the default font.
        return self.default_font_path

    @functools.lru_cache(maxsize=256)
    def _load_font(self, bold: bool, italic: bool, size: int):
        font_path = self._font_path_for_style(bold, italic)
        try:
            font = ImageFont.truetype(str(font_path), size)
            if self.family is not None and self.family.variable:
                weight = (900 if self.weight >= 700 else 700) if bold else self.weight
                wanted = {b"Weight": weight, b"Optical size": size, b"Slant": -6 if italic else 0}
                font.set_variation_by_axes([
                    min(axis["maximum"], max(axis["minimum"], wanted.get(axis["name"], axis["default"])))
                    for axis in font.get_variation_axes()
                ])
            return font
        except OSError:
            self.logger.warning(
                "Failed to load font '%s' at size %s — falling back to Pillow default font.",
                font_path,
                size,
            )
            return ImageFont.load_default(size=size)

    def _split_words(self, text: str) -> List[str]:
        # [ \t]* on BOTH sides: optional leading whitespace (preserves inter-token boundary
        # spaces), optional trailing whitespace (consumed so the next word starts clean).
        # Newlines are captured as standalone tokens and never consumed by \s*.
        return re.findall(r"[ \t]*\S+[ \t]*|\n|[ \t]+", text)

    def _runs(self, text: str) -> List[Tuple[str, Image.Image | None]]:
        """Split text into plain runs and emoji images."""
        runs: List[Tuple[str, Image.Image | None]] = []
        position = 0
        for match in EMOJI.finditer(text):
            image = emoji_image(match.group())
            if image is None:
                continue
            if match.start() > position:
                runs.append((text[position:match.start()], None))
            runs.append((match.group(), image))
            position = match.end()
        if position < len(text):
            runs.append((text[position:], None))
        return runs

    @staticmethod
    def _emoji_box(image: Image.Image, font, size: int) -> Tuple[int, int, int]:
        """Return width, height and top offset of an emoji sitting on the text line."""
        height = max(1, round(size * 1.1))
        width = max(1, round(image.width * height / image.height))
        return width, height, round(font.getmetrics()[0] + size * 0.17 - height)

    def _measure(self, draw, text: str, font, size: int, stroke: int, shadow: Tuple[int, int]) -> Tuple[int, int, int]:
        """Return the advance width and the top/bottom extent of a piece of text."""
        # The reference glyphs keep line spacing even when a line has no descenders.
        _, top, _, bottom = draw.textbbox((0, 0), "Hgy", font=font, stroke_width=stroke)
        width = 0.0
        for run, image in self._runs(text):
            if image is None:
                bbox = draw.textbbox((0, 0), run, font=font, stroke_width=stroke)
                width += draw.textlength(run, font=font)
                top, bottom = min(top, bbox[1]), max(bottom, bbox[3])
            else:
                run_width, run_height, run_top = self._emoji_box(image, font, size)
                width += run_width
                top, bottom = min(top, run_top), max(bottom, run_top + run_height)
        return math.ceil(width), int(top + min(0, shadow[1])), int(bottom + max(0, shadow[1]))

    def _draw_text(self, canvas, draw, x: float, y: float, chunk: Dict, stroke: int, stroke_fill, shadow: Tuple[int, int] | None, shadow_fill, gradient_draw=None) -> None:
        font, style = chunk["font"], chunk["style"]
        for run, image in self._runs(chunk["text"]):
            if image is not None:
                width, height, top = self._emoji_box(image, font, style["size"])
                canvas.alpha_composite(image.resize((width, height), Image.Resampling.LANCZOS), (max(0, round(x)), max(0, round(y + top))))
                x += width
                continue
            if shadow is not None:
                draw.text((x + shadow[0], y + shadow[1]), run, font=font, fill=shadow_fill)
            if gradient_draw is None or style["own_color"]:
                draw.text((x, y), run, font=font, fill=style["color"], stroke_width=stroke, stroke_fill=stroke_fill)
            else:
                if stroke:
                    draw.text((x, y), run, font=font, fill=stroke_fill, stroke_width=stroke, stroke_fill=stroke_fill)
                gradient_draw.text((x, y), run, font=font, fill=255)
            x += draw.textlength(run, font=font)

    def _to_rgba(self, color: Any, default: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
        if isinstance(color, str):
            value = color.strip().lower()
            if value == "transparent":
                return 0, 0, 0, 0
            try:
                parsed = ImageColor.getcolor(color.strip(), "RGBA")
                return int(parsed[0]), int(parsed[1]), int(parsed[2]), int(parsed[3])
            except ValueError:
                return default
        if isinstance(color, (tuple, list)):
            if len(color) == 4:
                return int(color[0]), int(color[1]), int(color[2]), int(color[3])
            if len(color) == 3:
                return int(color[0]), int(color[1]), int(color[2]), 255
        return default

    def _markdown_tokens(self, text_string: str) -> List[Dict]:
        tokens: List[Dict] = []
        current = {"bold": False, "italic": False, "color": None}
        i = 0
        buffer = []

        def flush_buffer():
            if buffer:
                tokens.append(
                    {
                        "text": "".join(buffer),
                        "bold": current["bold"],
                        "italic": current["italic"],
                        "color": current["color"],
                    }
                )
                buffer.clear()

        while i < len(text_string):
            if text_string[i : i + 2] == "**":
                flush_buffer()
                current["bold"] = not current["bold"]
                i += 2
                continue
            if text_string[i] == "*":
                flush_buffer()
                current["italic"] = not current["italic"]
                i += 1
                continue

            color_open = re.match(
                r"\[color\s*=\s*(#[0-9a-fA-F]{3,8}|[a-zA-Z]+)\]",
                text_string[i:],
            )
            if color_open:
                flush_buffer()
                # Convert the color value to RGBA format
                current["color"] = self._to_rgba(color_open.group(1), (255, 255, 255, 255))
                i += len(color_open.group(0))
                continue

            if text_string[i : i + 8].lower() == "[/color]":
                flush_buffer()
                current["color"] = None
                i += 8
                continue

            buffer.append(text_string[i])
            i += 1

        flush_buffer()
        return tokens

    def _html_tokens(self, text_string: str) -> List[Dict]:
        class _InlineHTMLParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tokens: List[Dict] = []
                self.stack = [{"bold": False, "italic": False, "color": None}]

            def _style(self):
                return self.stack[-1].copy()

            def handle_starttag(self, tag, attrs):
                style = self._style()
                attrs_map = {k.lower(): v for k, v in attrs}
                tag = tag.lower()
                if tag in {"b", "strong"}:
                    style["bold"] = True
                if tag in {"i", "em"}:
                    style["italic"] = True
                if tag == "span":
                    inline_style = attrs_map.get("style", "")
                    color_match = re.search(r"color\s*:\s*([^;]+)", inline_style, re.IGNORECASE)
                    if color_match:
                        style["color"] = color_match.group(1).strip()
                self.stack.append(style)

            def handle_endtag(self, _tag):
                if len(self.stack) > 1:
                    self.stack.pop()

            def handle_data(self, data):
                if not data:
                    return
                style = self._style()
                self.tokens.append(
                    {
                        "text": html.unescape(data),
                        "bold": style["bold"],
                        "italic": style["italic"],
                        "color": style["color"],
                    }
                )

        parser = _InlineHTMLParser()
        parser.feed(text_string)
        return parser.tokens

    def parse_tokens(self, text_string):
        if "<" in text_string and ">" in text_string:
            return self._html_tokens(text_string)
        return self._markdown_tokens(text_string)

    def fit_canvas(self, tokens, width: int, height: int, min_size: int = 12, **options):
        """Render tokens, shrinking the font until the text fits the container."""
        canvas, metrics = self.generate_canvas(tokens, width, height, return_metrics=True, **options)
        sizes = [int(token.get("size", self.default_size)) for token in tokens if token.get("text")]
        if not metrics["overflowed"] or not sizes:
            return canvas, metrics

        largest = max(sizes)

        def render(size: int):
            scaled = [
                {**token, "size": max(1, round(int(token.get("size", self.default_size)) * size / largest))}
                for token in tokens
            ]
            return self.generate_canvas(scaled, width, height, return_metrics=True, **options)

        low, high = min(min_size, largest), largest - 1
        chosen = low
        canvas, metrics = render(low)
        if not metrics["overflowed"]:
            while low <= high:
                size = (low + high) // 2
                candidate = render(size)
                if candidate[1]["overflowed"]:
                    high = size - 1
                else:
                    canvas, metrics = candidate
                    chosen = size
                    low = size + 1
        self.logger.warning("Text did not fit %sx%s: font size reduced from %s to %s", width, height, largest, chosen)
        return canvas, metrics

    @staticmethod
    def _draw_boxes(canvas: Image.Image, boxes: List[Tuple[float, float, float, float]], radius: int, color: Tuple[int, int, int, int]) -> None:
        scale = 2
        mask = Image.new("L", (canvas.width * scale, canvas.height * scale), 0)
        mask_draw = ImageDraw.Draw(mask)
        for box in boxes:
            mask_draw.rounded_rectangle([round(value * scale) for value in box], radius * scale, fill=color[3])
        layer = Image.new("RGBA", canvas.size, (*color[:3], 255))
        layer.putalpha(mask.resize(canvas.size, Image.Resampling.LANCZOS))
        canvas.alpha_composite(layer)

    def generate_canvas(
        self,
        structured_text,
        container_width,
        container_height,
        horizontal_align: str = "center",
        vertical_align: str | float = "center",
        padding: int = 24,
        line_spacing: int = None,
        paragraph_spacing: int = None,
        paragraph_indent_px: int = 0,
        line_height: float = 1.0,
        stroke_width: int = 3,
        stroke_fill: str = "#000000",
        shadow_enabled: bool | str = True,
        shadow_offset: Tuple[int, int] = (2, 2),
        shadow_fill: Any = (0, 0, 0, 180),
        background_fill: Any = (0, 0, 0, 0),
        text_color: Any = "#FFFFFF",
        gradient: List[str] | None = None,
        box: str = "fill",
        return_metrics: bool = False,
    ):
        background_rgba = self._to_rgba(background_fill, (0, 0, 0, 0))
        canvas = Image.new(
            "RGBA",
            (container_width, container_height),
            background_rgba if box == "fill" else (0, 0, 0, 0),
        )
        draw = ImageDraw.Draw(canvas)

        stroke_width = max(0, int(stroke_width))
        soft_shadow = shadow_enabled == "soft"
        shadow = (int(shadow_offset[0]), int(shadow_offset[1])) if shadow_enabled and not soft_shadow else None
        shadow_rgba = self._to_rgba(shadow_fill, (0, 0, 0, 180))
        line_height = max(0.6, float(line_height))

        font_sizes = [int(token.get("size", self.default_size)) for token in structured_text if token.get("text")]
        avg_font_size = max(8, int(sum(font_sizes) / len(font_sizes))) if font_sizes else self.default_size
        box_pad = 0 if box == "fill" else round(avg_font_size * (0.45 if box == "bar" else 0.28))
        padding += box_pad
        edge = stroke_width + (abs(shadow[0]) if shadow else 0)
        max_width = max(1, int(container_width - 2 * (padding + edge)))
        if line_spacing is None:
            line_spacing = max(2, int(round(avg_font_size * 0.16)))
        if paragraph_spacing is None:
            paragraph_spacing = max(line_spacing * 2, int(round(avg_font_size * 0.5)))

        segments = []
        for token in structured_text:
            text = token.get("text", "")
            if not text:
                continue

            style = {
                "color": token.get("color") or text_color,
                "own_color": bool(token.get("color")),
                "bold": bool(token.get("bold", False)),
                "italic": bool(token.get("italic", False)),
                "size": int(token.get("size", self.default_size)),
            }

            for part in self._split_words(text):
                if part == "\n":
                    segments.append({"newline": True})
                else:
                    segments.append({"text": part, "style": style})

        lines: List[List[Dict]] = [[]]
        line_widths: List[int] = [0]
        line_heights: List[int] = [avg_font_size]
        line_tops: List[int] = [0]
        line_bottoms: List[int] = [avg_font_size]
        line_break_after: List[str] = ["end"]
        line_start_reason: List[str] = ["start"]
        explicit_break_count = 0
        wrap_break_count = 0

        for segment in segments:
            if segment.get("newline"):
                explicit_break_count += 1
                line_break_after[-1] = "explicit"
                lines.append([])
                line_widths.append(0)
                line_heights.append(avg_font_size)
                line_tops.append(0)
                line_bottoms.append(avg_font_size)
                line_break_after.append("end")
                line_start_reason.append("explicit")
                continue

            style = segment["style"]
            font = self._load_font(style["bold"], style["italic"], style["size"])
            seg_text = segment["text"]
            seg_w, seg_top, seg_bottom = self._measure(draw, seg_text, font, style["size"], stroke_width, shadow or (0, 0))

            current_idx = len(lines) - 1
            line_limit = max_width - (int(paragraph_indent_px) if line_start_reason[current_idx] == "explicit" else 0)
            trailing = font.getlength(seg_text) - font.getlength(seg_text.rstrip())
            if line_widths[current_idx] + seg_w - trailing > line_limit and line_widths[current_idx] > 0:
                wrap_break_count += 1
                line_break_after[-1] = "wrap"
                lines.append([])
                line_widths.append(0)
                line_heights.append(avg_font_size)
                line_tops.append(0)
                line_bottoms.append(avg_font_size)
                line_break_after.append("end")
                line_start_reason.append("wrap")
                current_idx += 1

            # Strip leading space on regular/wrapped line starts, but preserve
            # user-entered indentation after explicit newlines.
            if (
                line_widths[current_idx] == 0
                and seg_text
                and seg_text[0] in (" ", "\t")
                and line_start_reason[current_idx] != "explicit"
            ):
                seg_text = seg_text.lstrip(" \t")
                seg_w, seg_top, seg_bottom = self._measure(draw, seg_text, font, style["size"], stroke_width, shadow or (0, 0))
            if not seg_text:
                continue

            lines[current_idx].append({"text": seg_text, "style": style, "font": font, "w": seg_w})
            line_widths[current_idx] += seg_w
            if len(lines[current_idx]) == 1:
                line_tops[current_idx] = seg_top
                line_bottoms[current_idx] = seg_bottom
            else:
                line_tops[current_idx] = min(line_tops[current_idx], seg_top)
                line_bottoms[current_idx] = max(line_bottoms[current_idx], seg_bottom)
            line_heights[current_idx] = max(1, int(line_bottoms[current_idx] - line_tops[current_idx]))

        total_text_height = 0
        for idx, line_h in enumerate(line_heights):
            if idx < len(lines) - 1:
                # line_height scales the advance to the next line, not the ink height of the last line
                total_text_height += max(1, int(round(line_h * line_height)))
                gap = paragraph_spacing if line_break_after[idx] == "explicit" else line_spacing
                total_text_height += gap
            else:
                # Last line: use full ink height — line_height only affects spacing between lines
                total_text_height += line_h

        if vertical_align == "bottom":
            y = max(padding, container_height - padding - total_text_height)
        elif vertical_align == "top":
            y = padding
        elif isinstance(vertical_align, (int, float)):
            lowest = container_height - padding - total_text_height
            y = max(padding, min(lowest, round(container_height * vertical_align - total_text_height / 2)))
        else:
            y = max(padding, int((container_height - total_text_height) / 2))

        def visible_width(index: int) -> float:
            if not lines[index]:
                return 0.0
            last = lines[index][-1]
            trailing = last["font"].getlength(last["text"]) - last["font"].getlength(last["text"].rstrip())
            return line_widths[index] - trailing

        overflowed = (
            total_text_height > container_height - 2 * padding
            or any(visible_width(index) > max_width for index in range(len(lines)))
        )
        placements: List[Tuple[int, float, int]] = []

        for idx in range(len(lines)):
            line_w = visible_width(idx)
            line_h = line_heights[idx]
            explicit_line_indent = int(paragraph_indent_px) if line_start_reason[idx] == "explicit" else 0

            if horizontal_align == "right":
                x = max(padding + edge, container_width - padding - edge - line_w - explicit_line_indent)
            elif horizontal_align == "left":
                x = padding + edge + explicit_line_indent
            else:
                x = max(padding + edge, int((container_width - line_w) / 2) + explicit_line_indent)

            placements.append((idx, x, y))

            if idx == len(lines) - 1:
                continue

            gap = paragraph_spacing if line_break_after[idx] == "explicit" else line_spacing
            next_y = y + max(1, int(round(line_h * line_height))) + gap
            if next_y > container_height - padding:
                break
            y = next_y

        rendered_lines = len(placements)
        if box == "bar":
            last, _, last_y = placements[-1]
            boxes = [(0, placements[0][2] - box_pad, container_width, last_y + line_heights[last] + box_pad)]
            self._draw_boxes(canvas, boxes, 0, background_rgba)
        elif box == "lines":
            boxes = [
                (x - box_pad, y - box_pad, x + visible_width(idx) + box_pad, y + line_heights[idx] + box_pad)
                for idx, x, y in placements if lines[idx]
            ]
            self._draw_boxes(canvas, boxes, round(avg_font_size * 0.28), background_rgba)

        layered = soft_shadow or bool(gradient)
        text_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0)) if layered else canvas
        text_draw = ImageDraw.Draw(text_layer) if layered else draw
        gradient_mask = Image.new("L", canvas.size, 0) if gradient else None
        gradient_draw = ImageDraw.Draw(gradient_mask) if gradient_mask is not None else None
        for idx, x, y in placements:
            for chunk in lines[idx]:
                self._draw_text(text_layer, text_draw, x, y - line_tops[idx], chunk, stroke_width, stroke_fill, shadow, shadow_rgba, gradient_draw)
                x += chunk["w"]

        if gradient_mask is not None:
            last, _, last_y = placements[-1]
            top = placements[0][2]
            fill = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            colors = [self._to_rgba(color, (255, 255, 255, 255))[:3] for color in gradient]
            fill.paste(vertical_gradient(canvas.width, max(1, last_y + line_heights[last] - top), colors), (0, int(top)))
            fill.putalpha(gradient_mask)
            text_layer.alpha_composite(fill)
        if soft_shadow:
            blurred = text_layer.getchannel("A").filter(ImageFilter.GaussianBlur(max(3, avg_font_size // 20)))
            shade = Image.new("RGBA", canvas.size, (*shadow_rgba[:3], 255))
            shade.putalpha(blurred)
            canvas.alpha_composite(shade)
        if layered:
            canvas.alpha_composite(text_layer)

        metrics = {
            "overflowed": overflowed,
            "rendered_lines": rendered_lines,
            "total_lines": len(lines),
            "truncated_lines": max(0, len(lines) - rendered_lines),
            "max_line_width": int(max(line_widths) if line_widths else 0),
            "text_width": math.ceil(max(visible_width(index) for index in range(len(lines)))),
            "text_total_height": int(total_text_height),
            "line_spacing": int(line_spacing),
            "paragraph_spacing": int(paragraph_spacing),
            "paragraph_indent_px": int(paragraph_indent_px),
            "line_height": float(line_height),
            "wrap_break_count": int(wrap_break_count),
            "explicit_break_count": int(explicit_break_count),
        }

        if return_metrics:
            return canvas, metrics
        return canvas