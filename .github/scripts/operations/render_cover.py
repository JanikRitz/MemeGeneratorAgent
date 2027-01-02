from __future__ import annotations

from typing import Any, Dict

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter

from RichTextRenderer import resolve_font_size, vertical_gradient

from .base import OperationContext, OperationHandler
from .registry import register_operation


def shaded_background(width: int, height: int, color: str | list[str], shading: list[float]) -> Image.Image:
    if isinstance(color, list):
        shades = [ImageColor.getrgb(stop)[:3] for stop in color]
    else:
        base = ImageColor.getrgb(color)[:3]
        shades = [(
            min(255, round(base[0] * factor)),
            min(255, round(base[1] * factor)),
            min(255, round(base[2] * factor)),
        ) for factor in shading]
    return vertical_gradient(width, height, shades).convert("RGBA")


def place_picture(size: tuple[int, int], picture: Image.Image, area: list[int], fit: str, align: str = "center") -> Image.Image:
    """Return a full-size layer with the picture aligned to the bottom of its area."""
    left, top, width, height = area
    scale = height / picture.height
    if fit == "contain":
        scale = min(scale, width / picture.width)
    picture = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    offset = {"left": 0, "center": (width - picture.width) // 2, "right": width - picture.width}[align]
    layer.paste(picture, (left + offset, top + height - picture.height))
    return layer


def head_mask(subject: Image.Image, head: list[int]) -> Image.Image:
    ellipse = Image.new("L", subject.size, 0)
    ImageDraw.Draw(ellipse).ellipse(head, fill=255)
    softened = ellipse.filter(ImageFilter.GaussianBlur(max(1, subject.width // 400)))
    return ImageChops.multiply(subject.getchannel("A"), softened)


@register_operation
class RenderCoverOperation(OperationHandler):
    name = "render_cover"

    def validate(self, params: Dict[str, Any]) -> None:
        missing = [name for name in ("clip_paths", "width", "height", "background", "shading", "pictures", "overlays", "output_path") if name not in params]
        if missing:
            raise ValueError(f"Missing required params: {', '.join(missing)}")

    def execute(self, engine: Any, params: Dict[str, Any], context: OperationContext) -> str:
        self.validate(params)
        output = engine.resolve_output_path(params["output_path"])
        size = width, height = params["width"], params["height"]
        cover = shaded_background(width, height, params["background"], params["shading"])
        pictures = Image.new("RGBA", size, (0, 0, 0, 0))
        for path, picture in zip(params["clip_paths"], params["pictures"]):
            with Image.open(engine.resolve_path(path)) as image:
                pictures.alpha_composite(place_picture(size, image.convert("RGBA"), picture["area"], picture["fit"], picture.get("align", "center")))

        layers = {name: Image.new("RGBA", size, (0, 0, 0, 0)) for name in ("behind-subject", "behind-head", "front")}
        mask_paths = params["clip_paths"][len(params["pictures"]):]
        masks = {name: self._mask(engine.resolve_path(path), size, params["pictures"][0])
                 for name, path in zip(params.get("segments", []), mask_paths)}
        for overlay in params["overlays"]:
            left, top, area_width, area_height = overlay["area"]
            text = Image.new("RGBA", size, (0, 0, 0, 0))
            text.paste(self._text(engine, overlay, width, height, area_width, area_height), (left, top))
            for name in overlay.get("behind") or []:
                text.putalpha(ImageChops.multiply(text.getchannel("A"), ImageChops.invert(masks[name])))
            layers[overlay["layer"]].alpha_composite(text)
        if params.get("head"):
            text = layers["behind-head"]
            visible = ImageChops.invert(head_mask(pictures, params["head"]))
            text.putalpha(ImageChops.multiply(text.getchannel("A"), visible))

        for layer in (layers["behind-subject"], pictures, layers["behind-head"], layers["front"]):
            cover.alpha_composite(layer)
        engine._save_image(
            cover.convert("RGB"), output, image_quality=params.get("image_quality"),
            png_compress_level=params.get("png_compress_level"), optimize=params.get("optimize"),
        )
        return str(output)

    @staticmethod
    def _mask(path: Any, size: tuple[int, int], picture: Dict[str, Any]) -> Image.Image:
        with Image.open(path) as mask:
            layer = Image.new("RGBA", mask.size, (0, 0, 0, 0))
            layer.putalpha(mask.convert("L"))
        return place_picture(size, layer, picture["area"], picture["fit"], picture.get("align", "center")).getchannel("A")

    @staticmethod
    def _text(engine: Any, overlay: Dict[str, Any], width: int, height: int, area_width: int, area_height: int) -> Image.Image:
        renderer = engine._get_renderer(overlay.get("font_path"))
        tokens = renderer.parse_tokens(overlay["text"])
        for token in tokens:
            token["size"] = resolve_font_size(overlay["font_size"], width, height)
        canvas, _ = renderer.fit_canvas(
            tokens, area_width, area_height,
            horizontal_align=overlay["text_align"], vertical_align=overlay["text_vertical_align"],
            padding=overlay["text_padding"], stroke_width=overlay["stroke_width"], stroke_fill=overlay["stroke_fill"],
            shadow_enabled=overlay["shadow_enabled"], background_fill=overlay["background_color"],
            text_color=overlay.get("text_color", "#ffffff"), gradient=overlay.get("gradient"), box=overlay.get("box", "fill"),
            line_height=overlay["line_height"], paragraph_spacing=overlay.get("paragraph_spacing"),
            paragraph_indent_px=overlay["paragraph_indent_px"],
        )
        return canvas
