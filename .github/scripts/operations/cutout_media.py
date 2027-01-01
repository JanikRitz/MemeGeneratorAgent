from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict

from PIL import Image, ImageOps

from .base import OperationContext, OperationHandler
from .registry import register_operation


CUTOUT_MODEL = "bria-rmbg"


@lru_cache(maxsize=1)
def cutout_session() -> Any:
    try:
        from rembg import new_session
    except ImportError as exc:
        raise RuntimeError("cutout requires rembg; run: uv pip install -r requirements.txt") from exc
    return new_session(CUTOUT_MODEL)


def remove_background(image: Image.Image) -> Image.Image:
    session = cutout_session()
    from rembg import remove

    return remove(image, session=session)


@register_operation
class CutoutMediaOperation(OperationHandler):
    name = "cutout_media"

    def validate(self, params: Dict[str, Any]) -> None:
        missing = [name for name in ("input_path", "output_path") if name not in params]
        if missing:
            raise ValueError(f"Missing required params: {', '.join(missing)}")

    def execute(self, engine: Any, params: Dict[str, Any], context: OperationContext) -> str:
        self.validate(params)
        output = engine.resolve_output_path(params["output_path"])
        with Image.open(engine.resolve_path(params["input_path"])) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
        already_cut = image.getchannel("A").getextrema()[0] == 0
        if not already_cut:
            image = remove_background(image).convert("RGBA")
        bounds = image.getchannel("A").point(lambda value: 255 if value > 8 else 0).getbbox()
        if bounds is None:
            raise ValueError("cutout found no foreground subject")
        engine._save_image(
            image.crop(bounds), output, image_quality=params.get("image_quality"),
            png_compress_level=params.get("png_compress_level"), optimize=params.get("optimize"),
        )
        return str(output)
