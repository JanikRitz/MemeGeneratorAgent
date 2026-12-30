from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from fonts import FONTS
from RichTextRenderer import RichTextRenderer

SUPERSAMPLE = 3
SENDER_COLORS = ("#d6336c", "#1c7ed6", "#2b8a3e", "#e8590c", "#7048e8", "#0c8599")
OPEN_SECONDS = 0.3


@dataclass(frozen=True)
class Theme:
    font: str
    background: str
    header: str
    header_text: str
    accent: str
    received: str
    received_text: str
    sent: str
    sent_text: str
    muted: str
    field: str
    text_size: float


THEMES = {
    ("imessage", False): Theme("inter", "#ffffff", "#f6f6f6", "#000000", "#007aff", "#e9e9eb", "#000000", "#007aff", "#ffffff", "#8e8e93", "#ffffff", 16.5),
    ("imessage", True): Theme("inter", "#000000", "#161617", "#ffffff", "#0a84ff", "#262629", "#ffffff", "#0a84ff", "#ffffff", "#8e8e93", "#1c1c1e", 16.5),
    ("whatsapp", False): Theme("roboto", "#efeae2", "#008069", "#ffffff", "#00a884", "#ffffff", "#111b21", "#d9fdd3", "#111b21", "#667781", "#ffffff", 16),
    ("whatsapp", True): Theme("roboto", "#0b141a", "#1f2c34", "#e9edef", "#00a884", "#1f2c34", "#e9edef", "#005c4b", "#e9edef", "#8696a0", "#1f2c34", 16),
    ("snapchat", False): Theme("nunitosans", "#ffffff", "#ffffff", "#16191c", "#0eadff", "#ffffff", "#16191c", "#ffffff", "#16191c", "#8f959b", "#ffffff", 17),
    ("snapchat", True): Theme("nunitosans", "#121212", "#121212", "#f5f5f5", "#0eadff", "#121212", "#f5f5f5", "#121212", "#f5f5f5", "#8f959b", "#1e1e1e", 17),
}
SNAP_ME = "#f23c57"


@dataclass
class Item:
    message: dict[str, Any]
    top: int
    bottom: int
    media_box: tuple[int, int, int, int] | None = None


@dataclass
class Segment:
    kind: str
    start: float
    duration: float
    scroll: float
    target: float = 0.0
    item: Item | None = None

    @property
    def end(self) -> float:
        return self.start + self.duration


def ease(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


def shape(size: tuple[int, int], color: str, draw_mask: Callable[[ImageDraw.ImageDraw, int], None]) -> Image.Image:
    """Draw an antialiased single-color shape; coordinates are multiplied by the given scale."""
    mask = Image.new("L", (size[0] * SUPERSAMPLE, size[1] * SUPERSAMPLE), 0)
    draw_mask(ImageDraw.Draw(mask), SUPERSAMPLE)
    image = Image.new("RGBA", size, color)
    image.putalpha(mask.resize(size, Image.Resampling.LANCZOS))
    return image


def rounded(image: Image.Image, radius: float) -> Image.Image:
    result = image.convert("RGBA")
    mask = shape(image.size, "#000000", lambda draw, s: draw.rounded_rectangle(
        (0, 0, image.width * s - 1, image.height * s - 1), radius * s, fill=255))
    result.putalpha(mask.getchannel("A"))
    return result


def curve(start, control, end, steps: int = 12) -> list[tuple[float, float]]:
    return [
        tuple((1 - t) ** 2 * start[axis] + 2 * (1 - t) * t * control[axis] + t * t * end[axis] for axis in (0, 1))
        for t in (index / steps for index in range(steps + 1))
    ]


def ring(x: float, y: float, radius: float) -> list[tuple[float, float]]:
    return [(x + radius * math.cos(step * math.pi / 18), y + radius * math.sin(step * math.pi / 18)) for step in range(37)]


class ChatView:
    """Lays out a conversation once, then draws any moment of scrolling through it."""

    def __init__(self, params: dict[str, Any], stills: list[Image.Image], videos: set[int]):
        self.width, self.height = params["width"], params["height"]
        self.unit = self.width / 390
        self.app = params["theme"]
        self.theme = THEMES[(self.app, params["dark"])]
        self.params = params
        self.stills = stills
        self.videos = videos
        self.renderers = {weight: RichTextRenderer(family=FONTS[self.theme.font], weight=weight) for weight in (400, 500, 600, 800)}
        self.header = self._header()
        self.footer = self._footer()
        self.view_height = self.height - self.header.height - self.footer.height
        self.content, self.items = self._layout()
        self.max_scroll = max(0, self.content.height - self.view_height)
        self._last: tuple[int, Image.Image] | None = None

    def px(self, points: float) -> int:
        return max(1, round(points * self.unit))

    def text(self, value: str, points: float, color: str, on: str, max_width: int | None = None, weight: int = 400) -> Image.Image:
        renderer = self.renderers[weight]
        size = self.px(points)
        tokens = [{"text": value, "size": size}]
        spacing = self.px(4 if self.app == "snapchat" else 1)
        options = dict(
            horizontal_align="left", vertical_align="top", padding=0, stroke_width=0, shadow_enabled=False, text_color=color,
            background_fill=on, line_spacing=spacing, paragraph_spacing=spacing, return_metrics=True,
        )
        limit = max_width or self.width * 4
        _, metrics = renderer.generate_canvas(tokens, limit, size, **options)
        # A word or link wider than the bubble shrinks instead of being clipped.
        if metrics["text_width"] > limit and points > 6:
            return self.text(value, points * max(0.5, limit / metrics["text_width"]) * 0.98, color, on, max_width, weight)
        return renderer.generate_canvas(tokens, max(1, metrics["text_width"]), metrics["text_total_height"], **options)[0]

    def one_line(self, value: str, points: float, color: str, on: str, max_width: int, weight: int = 400) -> Image.Image:
        image = self.text(value, points, color, on, weight=weight)
        while image.width > max_width and len(value) > 1:
            value = value.rstrip("…")[:-1].rstrip() + "…"
            image = self.text(value, points, color, on, weight=weight)
        return image

    def lines(self, size: tuple[int, int], color: str, paths: list[list[tuple[float, float]]], thickness: float) -> Image.Image:
        def draw_mask(draw, s):
            stroke = max(1, round(thickness * self.unit * s))
            for path in paths:
                points = [(x * self.unit * s, y * self.unit * s) for x, y in path]
                draw.line(points, fill=255, width=stroke, joint="curve")
                for x, y in (points[0], points[-1]):
                    draw.ellipse((x - stroke / 2, y - stroke / 2, x + stroke / 2, y + stroke / 2), fill=255)
        return shape(size, color, draw_mask)

    def disc(self, diameter: int, color: str) -> Image.Image:
        return shape((diameter, diameter), color, lambda draw, s: draw.ellipse((0, 0, diameter * s - 1, diameter * s - 1), fill=255))

    def avatar(self, points: float) -> Image.Image:
        diameter = self.px(points)
        if self.params["avatar"] is not None:
            return rounded(ImageOps.fit(self.stills[self.params["avatar"]], (diameter, diameter), Image.Resampling.LANCZOS), diameter / 2)
        image = self.disc(diameter, "#9aa0ab")
        letter = self.text(self.params["contact"][0].upper(), points * 0.45, "#ffffff", "#9aa0ab", weight=600)
        image.paste(letter, ((diameter - letter.width) // 2, (diameter - letter.height) // 2))
        return image

    def _header(self) -> Image.Image:
        theme, px = self.theme, self.px
        apple = self.app == "imessage"
        header = Image.new("RGBA", (self.width, px({"imessage": 132, "whatsapp": 98, "snapchat": 90}[self.app])), theme.header)
        clock = self.text(self.params["clock"], 15, theme.header_text, theme.header, weight=600)
        header.paste(clock, (px(18 if self.app == "whatsapp" else 28), px(22.5) - clock.height // 2))
        battery = shape((px(28), px(13)), theme.header_text, lambda draw, s: (
            draw.rounded_rectangle((0, 0, px(24) * s, px(13) * s - 1), px(3.5) * s, outline=255, width=max(1, px(1) * s)),
            draw.rounded_rectangle((px(2.5) * s, px(2.5) * s, px(17) * s, px(13) * s - px(2.5) * s), px(1.5) * s, fill=255),
            draw.rectangle((px(25.5) * s, px(4.5) * s, px(27) * s, px(8.5) * s), fill=255),
        ))
        header.alpha_composite(battery, (self.width - px(50), px(16)))
        signal = shape((px(20), px(13)), theme.header_text, lambda draw, s: [
            draw.rounded_rectangle((px(bar * 5) * s, px(9 - bar * 3) * s, px(bar * 5 + 3) * s, px(13) * s - 1), px(1) * s, fill=255)
            for bar in range(4)
        ])
        header.alpha_composite(signal, (self.width - px(78), px(16)))

        back = self.lines((px(14), px(22)), theme.accent if apple else theme.header_text, [[(11, 2), (3, 11), (11, 20)]], 2.4)
        if apple:
            avatar = self.avatar(50)
            header.alpha_composite(back, (px(14), px(66)))
            header.alpha_composite(avatar, ((self.width - avatar.width) // 2, px(46)))
            name = self.one_line(self.params["contact"], 12, theme.header_text, theme.header, px(240))
            header.paste(name, ((self.width - name.width) // 2, px(104)))
            header.paste(Image.new("RGBA", (self.width, px(0.6)), "#8e8e9366"), (0, header.height - px(0.6)))
            camera = self.lines((px(34), px(22)), theme.accent, [
                [(3, 4), (21, 4), (21, 18), (3, 18), (3, 4)], [(24, 9), (31, 5), (31, 17), (24, 13)]], 2)
            header.alpha_composite(camera, (self.width - px(50), px(66)))
        elif self.app == "snapchat":
            avatar = self.avatar(36)
            header.alpha_composite(back, (px(18), px(51)))
            header.alpha_composite(avatar, (px(56), px(62) - avatar.height // 2))
            name = self.one_line(self.params["contact"], 18, theme.header_text, theme.header, px(195), weight=800)
            header.paste(name, (px(104), px(62) - name.height // 2))
            handset = [(4, 2), (7.5, 2), (9.5, 7.5), (7.5, 10)] + curve((7.5, 10), (9.5, 14.5), (14, 16.5))
            handset += [(16.5, 14.5), (22, 16.5), (22, 20)] + curve((22, 20), (21.5, 22), (19.5, 22)) + curve((19.5, 22), (3, 20.5), (2, 4)) + [(4, 2)]
            header.alpha_composite(self.lines((px(24), px(24)), theme.header_text, [handset], 1.8), (px(309), px(50)))
            camera = self.lines((px(28), px(24)), theme.header_text, [
                [(4, 5), (17, 5), (19, 7), (19, 17), (17, 19), (4, 19), (2, 17), (2, 7), (4, 5)], [(19, 11), (25, 7), (25, 17), (19, 13)]], 1.8)
            header.alpha_composite(camera, (px(352), px(50)))
            header.alpha_composite(Image.new("RGBA", (self.width, px(0.6)), "#8e8e9355"), (0, header.height - px(0.6)))
        else:
            avatar = self.avatar(38)
            header.alpha_composite(back, (px(10), px(59)))
            header.alpha_composite(avatar, (px(32), px(51)))
            name = self.one_line(self.params["contact"], 17, theme.header_text, theme.header, px(210), weight=600)
            header.paste(name, (px(82), px(70) - name.height // 2))
            for dot in range(3):
                header.alpha_composite(self.disc(px(4), theme.header_text), (self.width - px(22), px(62 + dot * 6.5)))
        return header

    def _snap_footer(self) -> Image.Image:
        theme, px = self.theme, self.px
        footer = Image.new("RGBA", (self.width, px(70)), theme.background)
        middle = px(27)

        def place(image: Image.Image, center: float) -> None:
            footer.alpha_composite(image, (px(center) - image.width // 2, middle - image.height // 2))

        place(self.disc(px(36), theme.header_text), 26)
        place(self.lines((px(24), px(24)), theme.background, [
            [(4, 7), (8, 7), (9.5, 4.5), (14.5, 4.5), (16, 7), (20, 7), (21, 8), (21, 18), (20, 19), (4, 19), (3, 18), (3, 8), (4, 7)],
            ring(12, 12.5, 3.5)], 2), 26)
        size = (px(221), px(38))
        line = px(1)
        place(shape(size, "#8e8e93", lambda draw, s: draw.rounded_rectangle(
            (0, 0, size[0] * s - 1, size[1] * s - 1), size[1] * s / 2, fill=90)), 161.5)
        inner = (size[0] - 2 * line, size[1] - 2 * line)
        place(shape(inner, theme.field, lambda draw, s: draw.rounded_rectangle(
            (0, 0, inner[0] * s - 1, inner[1] * s - 1), inner[1] * s / 2, fill=255)), 161.5)
        hint = self.text("Send a chat", 16, theme.muted, theme.field, weight=500)
        footer.paste(hint, (px(65), middle - hint.height // 2))
        icon = (px(24), px(24))
        capsule = curve((9, 6), (9, 2.5), (12, 2.5)) + curve((12, 2.5), (15, 2.5), (15, 6)) + curve((15, 11), (15, 14.5), (12, 14.5)) + curve((12, 14.5), (9, 14.5), (9, 11)) + [(9, 6)]
        cradle = curve((5.5, 11), (5.5, 18), (12, 18)) + curve((12, 18), (18.5, 18), (18.5, 11))
        place(self.lines(icon, theme.header_text, [capsule, cradle, [(12, 18), (12, 21.5)]], 1.6), 251)
        place(self.lines(icon, theme.header_text, [
            ring(12, 12, 10), curve((7, 14), (12, 20), (17, 14)), [(8.7, 9), (8.7, 9.6)], [(15.3, 9), (15.3, 9.6)]], 1.8), 291)
        place(self.lines(icon, theme.header_text, [
            [(9, 3), (20, 3), (21.5, 4.5), (21.5, 19), (20, 20.5), (9, 20.5), (7.5, 19), (7.5, 4.5), (9, 3)],
            [(4.5, 5.5), (2, 7), (4.5, 19)], [(10.5, 16.5), (13.5, 12.5), (15.5, 15), (17, 13.5), (18.5, 16.5)]], 1.8), 330)
        pin = [point for point in ring(12, 10, 8) if point[1] <= 13]
        pin.sort(key=lambda point: math.atan2(point[0] - 12, 10 - point[1]))
        place(self.lines(icon, theme.header_text, [[(12, 22.5), *pin, (12, 22.5)], ring(12, 10, 2.8)], 1.8), 367)
        return footer

    def _footer(self) -> Image.Image:
        if self.app == "snapchat":
            return self._snap_footer()
        theme, px = self.theme, self.px
        apple = self.app == "imessage"
        base = theme.header if apple else theme.background
        footer = Image.new("RGBA", (self.width, px(78 if apple else 62)), base)
        left, right = (px(52), self.width - px(14)) if apple else (px(8), self.width - px(62))
        size = (right - left, px(38 if apple else 46))
        top = px(8)
        radius = size[1] / 2
        if apple:
            border = shape(size, "#8e8e93", lambda draw, s: draw.rounded_rectangle((0, 0, size[0] * s - 1, size[1] * s - 1), radius * s, fill=110))
            footer.alpha_composite(border, (left, top))
            inset = px(1)
            inner = (size[0] - 2 * inset, size[1] - 2 * inset)
        else:
            inset, inner = 0, size
        field = shape(inner, theme.field, lambda draw, s: draw.rounded_rectangle((0, 0, inner[0] * s - 1, inner[1] * s - 1), radius * s, fill=255))
        footer.alpha_composite(field, (left + inset, top + inset))
        hint = self.text("iMessage" if apple else "Message", 16, theme.muted, theme.field)
        footer.paste(hint, (left + px(16), top + (size[1] - hint.height) // 2))
        if apple:
            footer.alpha_composite(self.disc(px(32), theme.received), (px(11), px(11)))
            footer.alpha_composite(self.lines((px(32), px(32)), theme.muted, [[(16, 9), (16, 23)], [(9, 16), (23, 16)]], 2.2), (px(11), px(11)))
        else:
            footer.alpha_composite(self.disc(px(46), theme.accent), (self.width - px(54), top))
            microphone = shape((px(46), px(46)), "#ffffff", lambda draw, s: draw.rounded_rectangle(
                (px(19.5) * s, px(12) * s, px(26.5) * s, px(26) * s), px(3.5) * s, fill=255))
            microphone.alpha_composite(self.lines((px(46), px(46)), "#ffffff", [
                curve((15.5, 22), (16, 30), (23, 30.5)) + curve((23, 30.5), (30, 30), (30.5, 22)), [(23, 30.5), (23, 34.5)]], 2))
            footer.alpha_composite(microphone, (self.width - px(54), top))
        return footer

    def bubble(self, width: int, height: int, color: str, mine: bool, tail: bool) -> tuple[Image.Image, int]:
        """Return the bubble image and the margin on each side that is reserved for its tail."""
        u, margin = self.unit, self.px(9)
        apple = self.app == "imessage"
        radius = min(height / 2, (18 if apple else 9) * u)

        def draw_mask(draw, s):
            right = margin + width
            draw.rounded_rectangle((margin * s, 0, right * s - 1, height * s - 1), radius * s, fill=255)
            if tail and apple:
                points = curve((right, height - 16 * u), (right, height - 4 * u), (right + 6 * u, height - 0.5))
                points += curve((right + 6 * u, height - 0.5), (right - 3 * u, height), (right - 12 * u, height - 5 * u))
                draw.polygon([(x * s, y * s) for x, y in points], fill=255)
            elif tail:
                points = [(right - 10 * u, 0), (right + 7 * u, 0), (right + 7 * u, 1.5 * u), (right - 1, 11 * u), (right - 10 * u, 11 * u)]
                draw.polygon([(x * s, y * s) for x, y in points], fill=255)

        image = shape((width + 2 * margin, height), color, draw_mask)
        return (image if mine else ImageOps.mirror(image)), margin

    def thumbnail(self, index: int) -> Image.Image:
        still = self.stills[index]
        factor = min(self.width * 0.62 / still.width, self.view_height * 0.48 / still.height)
        image = still.resize((max(1, round(still.width * factor)), max(1, round(still.height * factor))), Image.Resampling.LANCZOS).convert("RGBA")
        if index in self.videos:
            size = min(self.px(52), image.width, image.height)
            button = shape((size, size), "#000000", lambda draw, s: draw.ellipse((0, 0, size * s - 1, size * s - 1), fill=140))
            button.alpha_composite(shape((size, size), "#ffffff", lambda draw, s: draw.polygon(
                [(size * s * x, size * s * y) for x, y in ((0.39, 0.29), (0.39, 0.71), (0.73, 0.5))], fill=255)))
            image.alpha_composite(button, ((image.width - size) // 2, (image.height - size) // 2))
        return rounded(image, self.px({"imessage": 18, "whatsapp": 7, "snapchat": 9}[self.app]))

    def _stamp(self, time: str | None, mine: bool, on: str) -> Image.Image | None:
        if self.app != "whatsapp" or time is None:
            return None
        label = self.text(time, 11, self.theme.muted, on)
        if not mine:
            return label
        ticks = self.lines((self.px(18), self.px(11)), "#53bdeb", [[(1.5, 6), (4.5, 9), (11, 2)], [(7.5, 8), (8.5, 9), (15, 2)]], 1.5)
        stamp = Image.new("RGBA", (label.width + self.px(3) + ticks.width, max(label.height, ticks.height)), on)
        stamp.paste(label, (0, (stamp.height - label.height) // 2))
        stamp.alpha_composite(ticks, (label.width + self.px(3), (stamp.height - ticks.height) // 2))
        return stamp

    def _body(self, message: dict[str, Any], mine: bool, tail: bool, time: str | None) -> tuple[Image.Image, int, tuple[int, int, int, int] | None]:
        """Return a message's image, its tail margin, and where its media sits inside the image."""
        theme, px = self.theme, self.px
        color, text_color = (theme.sent, theme.sent_text) if mine else (theme.received, theme.received_text)
        thumb = self.thumbnail(message["media"]) if "media" in message else None
        text = message.get("text")
        if self.app == "snapchat":
            parts = [thumb] if thumb is not None else []
            if text is not None:
                parts.append(self.text(text, theme.text_size, text_color, theme.background, self.width - px(32), weight=500))
            gap = px(6)
            result = Image.new("RGBA", (max(part.width for part in parts), sum(part.height for part in parts) + gap * (len(parts) - 1)), (0, 0, 0, 0))
            y = 0
            for part in parts:
                result.alpha_composite(part, (0, y))
                y += part.height + gap
            return result, 0, (0, 0, thumb.width, thumb.height) if thumb is not None else None
        if self.app == "imessage":
            parts = []
            if thumb is not None:
                parts.append((thumb, 0))
            if text is not None:
                label = self.text(text, theme.text_size, text_color, color, round(self.width * 0.68))
                body, margin = self.bubble(max(label.width + 2 * px(13), px(38)), label.height + 2 * px(8), color, mine, tail)
                body.paste(label, ((body.width - label.width) // 2, px(8)))
                parts.append((body, margin))
            margin = max(part_margin for _, part_margin in parts)
            inner = max(image.width - 2 * part_margin for image, part_margin in parts)
            gap = px(3)
            result = Image.new("RGBA", (inner + 2 * margin, sum(image.height for image, _ in parts) + gap * (len(parts) - 1)), (0, 0, 0, 0))
            y, box = 0, None
            for image, part_margin in parts:
                x = margin - part_margin + ((inner - (image.width - 2 * part_margin)) if mine else 0)
                result.alpha_composite(image, (x, y))
                if image is thumb:
                    box = (x, y, x + image.width, y + image.height)
                y += image.height + gap
            return result, margin, box

        stamp = self._stamp(time, mine, color)
        pad, gap = px(10), px(8)
        limit = thumb.width - px(12) if thumb is not None else round(self.width * 0.72)
        label = self.text(text, theme.text_size, text_color, color, limit) if text is not None else None
        stamp_width = stamp.width if stamp is not None else 0
        content_width = label.width if label is not None else 0
        beside = stamp is not None and (label is None or label.height < px(theme.text_size * 1.7)) and content_width + gap + stamp_width <= limit
        if beside:
            content_width += (gap if label is not None else 0) + stamp_width
        content_width = max(content_width, stamp_width)
        text_height = max(label.height if label is not None else 0, stamp.height if beside else 0)
        if stamp is not None and not beside:
            text_height += stamp.height + px(2)
        frame = px(4)
        width = thumb.width + 2 * frame if thumb is not None else content_width + 2 * pad
        media_height = thumb.height + frame if thumb is not None else 0
        height = media_height + (text_height + 2 * px(7) if text_height else frame)
        body, margin = self.bubble(width, height, color, mine, tail)
        box = None
        if thumb is not None:
            box = (margin + frame, frame, margin + frame + thumb.width, frame + thumb.height)
            body.alpha_composite(thumb, box[:2])
        if label is not None:
            body.paste(label, (margin + pad, media_height + px(7)))
        if stamp is not None:
            body.paste(stamp, (margin + width - pad - stamp.width, height - px(6) - stamp.height))
        return body, margin, box

    def _layout(self) -> tuple[Image.Image, list[Item]]:
        theme, px = self.theme, self.px
        messages = self.params["messages"]
        senders = list(dict.fromkeys(message["from"] for message in messages if message["from"] != "me"))
        placed: list[tuple[Image.Image, int, int]] = []
        items: list[Item] = []
        y, time = px(12), None
        snap = self.app == "snapchat"
        snap_colors = (theme.accent, *SENDER_COLORS[2:])
        for index, message in enumerate(messages):
            mine = message["from"] == "me"
            previous_time, time = time, message.get("time", time)
            following = messages[index + 1] if index + 1 < len(messages) else None
            first = index == 0 or messages[index - 1]["from"] != message["from"] or "day" in message or (snap and time != previous_time)
            last = following is None or following["from"] != message["from"] or "day" in following
            gap = px((13 if snap else 9) if first else (8 if snap else 2.5)) if index else 0
            y += gap
            top = y
            if "day" in message:
                pill = self.app == "whatsapp"
                on = theme.received if pill else theme.background
                label = self.one_line(message["day"].upper() if snap else message["day"], 12, theme.muted, on, px(300), weight=600)
                y += px(6)
                if pill:
                    size = (label.width + px(20), label.height + px(10))
                    plate = rounded(Image.new("RGB", size, on), px(8))
                    placed.append((plate, (self.width - size[0]) // 2, y))
                    y += px(5)
                placed.append((label, (self.width - label.width) // 2, y))
                y += label.height + px(14 if pill else 9)
            color = SNAP_ME if mine else snap_colors[senders.index(message["from"]) % len(snap_colors)]
            if snap and first:
                label = self.one_line(message["from"].upper(), 12, color, theme.background, px(270), weight=800)
                placed.append((label, px(11), y))
                if time is not None:
                    stamp = self.text(time, 11, theme.muted, theme.background, weight=500)
                    placed.append((stamp, self.width - px(11) - stamp.width, y + (label.height - stamp.height) // 2))
                y += label.height + px(8)
            elif self.params["group"] and not mine and first:
                color = SENDER_COLORS[senders.index(message["from"]) % len(SENDER_COLORS)]
                label = self.one_line(message["from"], 12, color, theme.background, px(280), weight=600)
                placed.append((label, px(20), y))
                y += label.height + px(3)
            body, margin, box = self._body(message, mine, last if self.app == "imessage" else first, time)
            if snap:
                x = px(20)
                line_top = y if first else y - gap
                placed.append((Image.new("RGBA", (px(2), y + body.height - line_top), color), px(11), line_top))
            else:
                x = self.width - px(14) - body.width + margin if mine else px(14) - margin
            placed.append((body, x, y))
            media_box = (x + box[0], y + box[1], x + box[2], y + box[3]) if box else None
            y += body.height
            items.append(Item(message, top, y, media_box))
        content = Image.new("RGBA", (self.width, max(y + px(12), self.view_height)), theme.background)
        for image, x, top in placed:
            content.alpha_composite(image, (max(0, x), top), (max(0, -x), 0))
        return content.convert("RGB"), items

    def timeline(self, play_seconds: Callable[[dict[str, Any]], float]) -> list[Segment]:
        speed = self.params["speed"]
        segments: list[Segment] = []
        clock, scroll = 0.0, 0.0

        def add(kind: str, duration: float, target: float | None = None, item: Item | None = None) -> None:
            nonlocal clock, scroll
            if duration <= 0:
                return
            segments.append(Segment(kind, clock, duration, scroll, scroll if target is None else target, item))
            clock += duration
            scroll = segments[-1].target

        add("hold", 0.5 / speed)
        for item in self.items:
            if item.bottom > scroll + self.view_height:
                target = max(item.top - self.view_height * 0.3, item.bottom + self.px(12) - self.view_height)
                target = min(self.max_scroll, max(scroll, target))
                add("scroll", (0.35 + 0.5 * (target - scroll) / self.view_height) / speed, target)
            opened = item.message.get("open", False)
            reading = 0.7 if "text" not in item.message else min(6.0, 0.6 + 0.045 * len(item.message["text"]))
            add("hold", item.message.get("pause", reading / speed))
            if opened:
                add("open", OPEN_SECONDS, item=item)
                add("play", play_seconds(item.message), item=item)
                add("close", OPEN_SECONDS, item=item)
                add("hold", 0.4 / speed)
        add("hold", 1.2 / speed)
        return segments

    def screen(self, scroll: float) -> Image.Image:
        offset = round(scroll)
        if self._last is None or self._last[0] != offset:
            image = Image.new("RGB", (self.width, self.height), self.theme.background)
            image.paste(self.content.crop((0, offset, self.width, offset + self.view_height)), (0, self.header.height))
            image.paste(self.header.convert("RGB"), (0, 0))
            image.paste(self.footer.convert("RGB"), (0, self.height - self.footer.height))
            self._last = (offset, image)
        return self._last[1]

    def opened(self, item: Item, scroll: float, frame: Image.Image, amount: float) -> Image.Image:
        """Draw media growing from its bubble (amount 0) to fullscreen (amount 1)."""
        size = (self.width, self.height)
        factor = min(self.width / frame.width, self.height / frame.height)
        full_width, full_height = min(self.width, round(frame.width * factor)), min(self.height, round(frame.height * factor))
        left, top = (self.width - full_width) // 2, (self.height - full_height) // 2
        if (item.message.get("backdrop") or self.params["backdrop"]) == "black" or (full_width, full_height) == size:
            backdrop = Image.new("RGB", size, "black")
        else:
            small = ImageOps.fit(frame, (max(1, self.width // 8), max(1, self.height // 8)), Image.Resampling.BILINEAR)
            small = small.filter(ImageFilter.GaussianBlur(self.height / 8 / 40)).point(lambda value: round(value * 0.7))
            backdrop = small.resize(size, Image.Resampling.BICUBIC)
        base = backdrop if amount >= 1 else Image.blend(self.screen(scroll), backdrop, amount)
        offset = self.header.height - round(scroll)
        x0, y0, x1, y1 = item.media_box
        begin = (x0, y0 + offset, x1, y1 + offset)
        box = [round(a + (b - a) * amount) for a, b in zip(begin, (left, top, left + full_width, top + full_height))]
        target = (max(1, box[2] - box[0]), max(1, box[3] - box[1]))
        base.paste(ImageOps.fit(frame, target, Image.Resampling.BILINEAR if amount < 1 else Image.Resampling.LANCZOS), (box[0], box[1]))
        return base

    def frame(self, segment: Segment, time: float, media_frame: Callable[[dict[str, Any], float], Image.Image]) -> Image.Image:
        elapsed = time - segment.start
        progress = ease(elapsed / segment.duration)
        if segment.kind == "scroll":
            return self.screen(segment.scroll + (segment.target - segment.scroll) * progress)
        if segment.kind == "hold":
            return self.screen(segment.scroll)
        amount = {"open": progress, "play": 1.0, "close": 1.0 - progress}[segment.kind]
        position = {"open": 0.0, "play": elapsed, "close": math.inf}[segment.kind]
        return self.opened(segment.item, segment.scroll, media_frame(segment.item.message, position), amount)
