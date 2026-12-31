import argparse
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cover_generator
from cover_generator import fit_size, parse_size, parse_video_crop, subject_layout, wrap_text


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
    (width, height), (left, top) = subject_layout((960, 540), (1240, 1754), 68, 180)
    assert height == round(1754 * 0.70)
    assert width / height == pytest.approx(960 / 540, abs=0.001)
    assert left + width / 2 == pytest.approx(1240 / 2, abs=1)
    assert top >= 180 + 68
    assert top + height <= 1754 - 68
    assert top + height / 2 == pytest.approx((180 + 68 + 1754 - 68) / 2, abs=1)


def test_subject_layout_limits_height_to_free_space():
    (_, height), (_, top) = subject_layout((200, 400), (1240, 1754), 68, 600)
    assert top == 668
    assert top + height == 1754 - 68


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
        title_line2=None, title_accent="#e8a33d", starring="Actor",
        synopsis="A short synopsis.", no_cutout=True,
    )
    assert centers == [1754 - 68 - round(1240 * 0.06), 1754 // 2]
