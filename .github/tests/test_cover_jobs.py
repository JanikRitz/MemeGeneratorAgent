import sys
import urllib.request
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cover_generator
import run_cover_job


def job_data():
    return {
        "video": "input.mp4", "at": 1, "size": "320x500",
        "title_blocks": [{
            "text": "Title", "y": "20%",
            "style": {"fill": "gradient", "stops": ["#ffffff", "#000000"], "font_size": "10%"},
            "layer": "head-pass",
        }],
        "performers": [{"name": "Actor"}],
        "back": {"synopsis": "Synopsis", "synopsis_y": "25%"},
    }


def test_job_parses_percentages_and_rejects_bad_fields():
    job = run_cover_job.CoverJob.model_validate(job_data())
    assert job.title_blocks[0].y == 20
    assert job.title_blocks[0].style.font_size == 10
    assert job.back.synopsis_y == 25
    invalid = job_data()
    invalid["title_blocks"][0]["style"]["stops"] = ["#ffffff"]
    with pytest.raises(ValidationError, match="two stops"):
        run_cover_job.CoverJob.model_validate(invalid)
    invalid = job_data()
    invalid["size"] = "0x500"
    with pytest.raises(ValidationError, match="positive"):
        run_cover_job.CoverJob.model_validate(invalid)


def test_configured_blocks_respect_layer_order(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cover_generator, "load_font",
        lambda size, **kwargs: (ImageFont.load_default(size=size), "Test"),
    )
    colors = {"under": (0, 255, 0, 255), "middle": (255, 255, 0, 255),
              "over": (0, 0, 255, 255), "legacy": (0, 0, 0, 0)}

    def fake_text(image, lines, font, center_y, top_color, bottom_color, **kwargs):
        ImageDraw.Draw(image).rectangle((0, 80, 319, 140), fill=colors[lines[0]])

    monkeypatch.setattr(cover_generator, "_draw_gradient_lines", fake_text)
    frame = tmp_path / "frame.png"
    Image.new("RGB", (100, 100), "red").save(frame)
    blocks = [
        {"text": "under", "y": 20, "layer": "under-subject",
         "style": {"solid": "#00ff00", "font_size": 10}},
        {"text": "middle", "y": 20, "layer": "head-pass",
         "style": {"solid": "#ffff00", "font_size": 10}},
        {"text": "over", "y": 20, "layer": "over-subject",
         "style": {"solid": "#0000ff", "font_size": 10}},
    ]
    front = tmp_path / "front.png"
    def render(entries):
        cover_generator.generate_covers(
            frame, front, tmp_path / "back.png", size=(320, 500), background="#2b3a67",
            title_line="legacy", title_line2=None, title_accent="#e8a33d",
            starring=["Actor"], performer_images=[], synopsis="Synopsis", no_cutout=True,
            head_region=(30, 50, 35, 0), title_blocks=entries,
        )
        return Image.open(front).copy()

    only_under = render(blocks[:1])
    assert only_under.getpixel((20, 120)) == (255, 0, 0)
    head_pass = render(blocks[:2])
    assert head_pass.getpixel((20, 120)) == (255, 255, 0)
    assert head_pass.getpixel((160, 120)) == (255, 0, 0)
    over = render(blocks)
    assert over.getpixel((160, 120)) == (0, 0, 255)


def test_stash_upload_serves_both_images_and_checks_readback(tmp_path, monkeypatch):
    front, back = tmp_path / "front.png", tmp_path / "back.png"
    Image.new("RGB", (4, 4), "red").save(front)
    Image.new("RGB", (4, 4), "blue").save(back)
    called = []

    def fake_graphql(endpoint, query, variables):
        called.append(variables)
        if "input" in variables:
            data = variables["input"]
            with urllib.request.urlopen(data["front_image"], timeout=5) as response:
                assert response.read() == front.read_bytes()
            with urllib.request.urlopen(data["back_image"], timeout=5) as response:
                assert response.read() == back.read_bytes()
            return {"groupUpdate": {"id": "230"}}
        return {"findGroup": {
            "id": "230", "front_image_path": front.as_uri(), "back_image_path": back.as_uri()
        }}

    monkeypatch.setattr(run_cover_job, "graphql", fake_graphql)
    run_cover_job.upload_stash("230", front, back, "http://localhost:9999/graphql")
    assert len(called) == 2
