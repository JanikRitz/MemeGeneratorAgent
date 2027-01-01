import argparse
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cover_generator
from cover_generator import (
    fit_size,
    gradient_background,
    load_performer_image,
    parse_size,
    parse_video_crop,
    split_second_title,
    subject_layout,
    wrap_text,
)


def test_parse_size_and_reject_invalid_dimensions():
    assert parse_size("1240X1754") == (1240, 1754)
    with pytest.raises(argparse.ArgumentTypeError, match="positive"):
        parse_size("0x1754")
    with pytest.raises(argparse.ArgumentTypeError, match="WIDTHxHEIGHT"):
        parse_size("poster")


def test_parse_video_crop():
    assert parse_video_crop("960x540:0:12") == (960, 540, 0, 12)
    with pytest.raises(argparse.ArgumentTypeError, match="nonnegative"):
        parse_video_crop("960x540:-1:0")


def test_fit_size_preserves_aspect_ratio_and_margin():
    fitted = fit_size((1920, 1080), (1240, 1754), 68)
    assert fitted == (1104, 621)
    assert fitted[0] <= 1240 - 2 * 68
    assert fitted[1] <= 1754 - 2 * 68


def test_wrap_text_respects_width_and_keeps_explicit_paragraph_breaks():
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    font = ImageFont.load_default()
    lines = wrap_text(draw, "A short line with a\nsecond paragraph", font, 70)
    assert lines == ["A short line", "with a", "second", "paragraph"]
    assert all(draw.textbbox((0, 0), line, font=font)[2] <= 70 for line in lines)


def test_subject_layout_uses_height_and_centers_below_title():
    (width, height), (left, top) = subject_layout((960, 540), (1240, 1754), 68)
    assert height == 1754 - 68
    assert width / height == pytest.approx(960 / 540, abs=0.001)
    assert left + width / 2 == pytest.approx(1240 / 2, abs=1)
    assert top == 0
    assert top + height == 1754 - 68


def test_gradient_is_slightly_lighter_at_top():
    image = gradient_background((2, 3), "#2b3a67")
    assert image.getpixel((0, 0)) == (47, 63, 112)
    assert image.getpixel((0, 2)) == (42, 56, 100)
    assert image.getpixel((0, 0)) == image.getpixel((1, 0))
    assert image.getpixel((0, 2)) == image.getpixel((1, 2))


def test_second_title_splits_last_two_words_without_losing_punctuation():
    assert split_second_title("She went down for him.") == ("She went down", "for him.")
    assert split_second_title("Hello there") == ("Hello", "there")
    assert split_second_title("Hello") == ("Hello", None)


def test_front_draws_opaque_primary_over_body_but_under_head(tmp_path, monkeypatch):
    observed_centers = []
    monkeypatch.setattr(
        cover_generator, "load_font",
        lambda size, **kwargs: (ImageFont.load_default(size=size), "Test font"),
    )

    def fake_title(image, lines, font, center_y, top_color, bottom_color, **kwargs):
        observed_centers.append(center_y)
        ImageDraw.Draw(image).rectangle((0, center_y - 10, image.width - 1, center_y + 10), fill=(255, 200, 0, 255))

    monkeypatch.setattr(cover_generator, "_draw_gradient_lines", fake_title)
    frame = tmp_path / "frame.png"
    Image.new("RGB", (100, 100), "red").save(frame)
    front = tmp_path / "front.png"
    cover_generator.generate_covers(
        frame, front, tmp_path / "back.png", size=(320, 500),
        background="#2b3a67", title_line="Title", title_line2=None,
        title_accent="#e8a33d", starring=["Actor"], performer_images=[],
        synopsis="A synopsis.", no_cutout=True, head_region=(30, 50, 35, 0),
    )
    assert observed_centers == [round(500 * 0.225)]
    with Image.open(front) as image:
        assert image.getpixel((20, 120)) == (255, 200, 0)
        assert image.getpixel((160, 120)) == (255, 0, 0)


def test_performer_image_is_background_removed_and_cropped(monkeypatch):
    import io
    import sys
    from types import SimpleNamespace
    import urllib.request

    source = Image.new("RGB", (40, 20), "red")
    buffer = io.BytesIO()
    source.save(buffer, format="PNG")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return buffer.getvalue()

    def remove_background(image):
        cutout = Image.new("RGBA", image.size, (255, 0, 0, 0))
        ImageDraw.Draw(cutout).ellipse((2, 2, 37, 17), fill=(255, 0, 0, 255))
        return cutout

    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: Response())
    monkeypatch.setitem(sys.modules, "rembg", SimpleNamespace(remove=remove_background))
    result = load_performer_image("http://example.test/portrait", timeout=10)
    assert result.size == (36, 16)
    assert result.getpixel((18, 8))[3] == 255


def test_failed_performer_image_falls_back_to_credits_text(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cover_generator, "load_performer_image", lambda url, timeout: (_ for _ in ()).throw(OSError("offline"))
    )
    monkeypatch.setattr(
        cover_generator, "load_font",
        lambda size, **kwargs: (ImageFont.load_default(size=size), "Test font"),
    )
    frame = tmp_path / "frame.png"
    Image.new("RGB", (320, 180), "gray").save(frame)
    cover_generator.generate_covers(
        frame, tmp_path / "front.png", tmp_path / "back.png",
        size=(320, 500), background="#2b3a67", title_line="Title",
        title_line2=None, title_accent="#e8a33d", starring=["Actor"],
        performer_images=["http://example.test/portrait"], synopsis="A synopsis.",
        no_cutout=True,
    )
    assert (tmp_path / "back.png").is_file()


def test_performer_cutout_is_saved_only_when_destination_is_missing(tmp_path, monkeypatch):
    cutout_path = tmp_path / "library" / "performer.png"
    monkeypatch.setattr(
        cover_generator, "load_performer_image",
        lambda url, timeout: Image.new("RGBA", (30, 60), (255, 0, 0, 255)),
    )
    monkeypatch.setattr(
        cover_generator, "load_font",
        lambda size, **kwargs: (ImageFont.load_default(size=size), "Test font"),
    )
    frame = tmp_path / "frame.png"
    Image.new("RGB", (320, 180), "gray").save(frame)
    options = dict(
        size=(320, 500), background="#2b3a67", title_line="Title",
        title_line2=None, title_accent="#e8a33d", starring=["Actor"],
        performer_images=["http://example.test/portrait"], synopsis="A synopsis.",
        performer_cutout_outputs=[cutout_path], no_cutout=True,
    )
    cover_generator.generate_covers(frame, tmp_path / "front.png", tmp_path / "back.png", **options)
    saved = cutout_path.read_bytes()
    cover_generator.generate_covers(frame, tmp_path / "front.png", tmp_path / "back.png", **options)
    assert cutout_path.read_bytes() == saved
    with Image.open(cutout_path) as image:
        assert image.size == (30, 60)


def test_back_synopsis_is_centered_and_starring_stays_at_bottom(tmp_path, monkeypatch):
    centers = []
    draw_lines = cover_generator._draw_centered_lines

    def record_lines(draw, lines, font, center_y, *args, **kwargs):
        centers.append(center_y)
        return draw_lines(draw, lines, font, center_y, *args, **kwargs)

    monkeypatch.setattr(cover_generator, "_draw_centered_lines", record_lines)
    monkeypatch.setattr(
        cover_generator, "load_font",
        lambda size, **kwargs: (ImageFont.load_default(size=size), "Test font"),
    )
    frame = tmp_path / "frame.png"
    Image.new("RGB", (960, 540), "gray").save(frame)
    cover_generator.generate_covers(
        frame, tmp_path / "front.png", tmp_path / "back.png",
        size=(1240, 1754), background="#2b3a67", title_line="Title",
        title_line2=None, title_accent="#e8a33d", starring=["Actor"],
        performer_images=[], synopsis="A short synopsis.", no_cutout=True,
    )
    assert centers[0] > centers[1]
    assert centers[1] == round(1754 * 0.49) // 2
