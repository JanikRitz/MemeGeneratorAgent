from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

from PIL import Image, ImageChops, ImageFilter

from .base import OperationContext, OperationHandler
from .registry import register_operation


@lru_cache(maxsize=1)
def sam_session(model: str) -> Any:
    try:
        from rembg import new_session
    except ImportError as exc:
        raise RuntimeError("segments require rembg; run: uv pip install -r requirements.txt") from exc
    return new_session("sam", sam_model=model, sam_quant=True)


def predict_box(model: str, path: Path, box: list[int]) -> Image.Image:
    with Image.open(path) as picture:
        return sam_session(model).predict(picture, sam_prompt=[{"type": "rectangle", "data": box}])[0].convert("L")


@register_operation
class SegmentMediaOperation(OperationHandler):
    name = "segment_media"

    def validate(self, params: Dict[str, Any]) -> None:
        missing = [name for name in ("input_path", "model", "boxes", "output_path") if name not in params]
        if missing:
            raise ValueError(f"Missing required params: {', '.join(missing)}")

    def execute(self, engine: Any, params: Dict[str, Any], context: OperationContext) -> str:
        self.validate(params)
        source = engine.resolve_path(params["input_path"])
        output = engine.resolve_output_path(params["output_path"])
        with Image.open(source) as picture:
            alpha = picture.convert("RGBA").getchannel("A")
        width, height = alpha.size
        mask = Image.new("L", alpha.size, 0)
        for left, top, right, bottom in params["boxes"]:
            box = [round(left * width), round(top * height), round(right * width), round(bottom * height)]
            mask = ImageChops.lighter(mask, predict_box(params["model"], source, box))
        # SAM masks have pinholes and jagged edges.
        mask = mask.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9)).filter(ImageFilter.GaussianBlur(1))
        mask = ImageChops.multiply(mask, alpha)
        if mask.getextrema()[1] < 128:
            raise ValueError("nothing was found inside the box")
        mask.save(output)
        return str(output)
