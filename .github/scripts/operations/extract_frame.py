from __future__ import annotations

from typing import Any, Dict

from moviepy import VideoFileClip
from PIL import Image

from .base import OperationContext, OperationHandler
from .registry import register_operation


@register_operation
class ExtractFrameOperation(OperationHandler):
    name = "extract_frame"

    def validate(self, params: Dict[str, Any]) -> None:
        missing = [name for name in ("input_path", "at_sec", "output_path") if name not in params]
        if missing:
            raise ValueError(f"Missing required params: {', '.join(missing)}")

    def execute(self, engine: Any, params: Dict[str, Any], context: OperationContext) -> str:
        self.validate(params)
        output = engine.resolve_output_path(params["output_path"])
        with VideoFileClip(str(engine.resolve_path(params["input_path"]))) as clip:
            frame = Image.fromarray(clip.get_frame(params["at_sec"]))
        engine._save_image(
            frame, output, image_quality=params.get("image_quality"),
            png_compress_level=params.get("png_compress_level"), optimize=params.get("optimize"),
        )
        return str(output)
