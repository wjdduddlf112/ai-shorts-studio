import re

import numpy as np
import pytest

from app.branding import plan_brand
from app.config import Brand, Render
from app.layout import LayoutPlan
from app.media import command, probe, run_process
from app.renderer import render
from app.subtitle import ASS_EVENTS, ass_header, Cue, font_name, title_ass, write_cues
from app.timeline import Span, Timeline
from app.title_layout import title_layout
from app.validation import Highlight


@pytest.mark.parametrize("size", [20, 100, 250])
def test_title_size_and_position_scale_at_other_resolutions(size):
    brand = Brand(title_size=size, title_auto_fit=False)
    assert title_layout("한글", brand).size == size
    for width, height in [(1080, 1920), (540, 960)]:
        spec = Render(width=width, height=height)
        style, events = title_ass("한글", brand, spec, "Malgun Gothic", 1.5, 13)
        assert f"Style: Title,Malgun Gothic,{round(size * width / 1080)}," in style
        assert re.search(r"0:00:01\.50,0:00:14\.49,Title", events)
        assert f",{round(195 * width / 1080)})" in events


def test_long_title_wraps_without_removing_words_or_ellipsis():
    text = "작은 습관으로 오랫동안 꾸준한 변화를 직접 만드는 방법을 함께 살펴봅니다"
    brand = Brand(title_size=250, title_margin_right=220)
    layout = title_layout(text, brand)
    assert 1 < len(layout.lines) <= 3 and layout.size < 250
    assert "".join("".join(layout.lines).split()) == "".join(text.split())
    with pytest.raises(ValueError, match="안전 영역"):
        title_layout(text, brand.model_copy(update={"title_auto_fit": False}))


def test_legacy_presets_and_new_title_modes():
    old = Brand.model_validate({"show_title": True, "title_size": 62, "title_duration": 8, "title_color": "#11AAFF"})
    assert (old.title_display, old.title_size, old.title_duration, old.title_color) == ("timed", 62, 8, "#11AAFF")
    assert Brand.model_validate_json(old.model_dump_json()).title_display == "timed"
    assert Brand.model_validate({"show_title": False, "title_duration": 3}).title_display == "off"
    assert Brand().title_display == "full" and Brand().title_size == 100
    spec = Render()
    assert "0:00:01.00,0:01:50.99" in title_ass("한글", Brand(title_mode="timed", title_duration=170), spec, "Arial", 1, 110)[1]
    assert "0:00:01.00,0:03:01.00" in title_ass("한글", Brand(title_mode="timed", title_duration=180), spec, "Arial", 1, 250)[1]
    assert title_ass("한글", Brand(title_mode="off"), spec, "Arial", 1, 30) == ("", "")


def test_1080p_title_render_matches_preview_and_avoids_bookends(tmp_path, settings):
    settings.render = Render(threads=2, preset="ultrafast", normalize_audio=False)
    brand = settings.brand
    brand.canvas_color = "#000000"
    brand.audio.automatic = brand.audio.signature = False
    brand.title_outline_color = "#000000"
    brand.title_color = "#FFFFFF"
    settings.layout.background = "solid"

    def footage(path, duration):
        command(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s=180x320:r=30:d={duration}",
                 "-c:v", "libx264", "-preset", "ultrafast", str(path)])
        return path

    source = footage(tmp_path / "원본.mp4", 3)
    brand.intro = footage(tmp_path / "도입.mp4", 0.6)
    brand.outro = footage(tmp_path / "종료.mp4", 0.8)
    clip = Highlight(start=0, end=3, title="한글 제목의 가독성과 배치 확인", summary="", reason="", score=80, method="rules")
    timeline = Timeline((Span(0, 3),))
    captions = [Cue(.2, 1.1, ("본문 자막",))]
    plan = plan_brand(source, 0, timeline, captions, brand, settings.render.fps)
    family = font_name(brand)
    assert family
    stem = tmp_path / "title"
    write_cues(captions, clip, stem, brand, settings.render, family, duration=timeline.duration, offset=plan.offset)
    srt = stem.with_suffix(".srt").read_text(encoding="utf-8-sig")
    ass = stem.with_suffix(".ass").read_text(encoding="utf-8-sig")
    assert "00:00:00,800 --> 00:00:01,700" in srt
    assert "0:00:00.60,0:00:03.59,Title" in ass
    result = render(source, probe(source), clip, LayoutPlan("original_fit", "test"), tmp_path, stem.name,
                    settings, branding=plan, timeline=timeline)
    assert (result["width"], result["height"], result["duration"]) == (1080, 1920, 4.4)

    def frame(args):
        pixels = run_process(["ffmpeg", "-v", "error", *args, "-frames:v", "1", "-threads", "1", "-pix_fmt", "gray",
                              "-f", "rawvideo", "-"], cwd=tmp_path)
        pixels.check_returncode()
        return np.frombuffer(pixels.stdout, dtype=np.uint8).reshape(480, 270)[:225] > 110

    output = stem.with_suffix(".mp4")
    filmed = lambda t: frame(["-ss", str(t), "-i", str(output), "-vf", "scale=270:480"])
    assert not filmed(.3).any() and not filmed(3.6).any() and not filmed(4).any()
    assert filmed(.6).any() and filmed(3.5).any()
    style, events = title_ass(clip.title, brand, settings.render, family, 0, 2)
    (tmp_path / "preview.ass").write_text(ass_header(settings.render) + style + ASS_EVENTS + events, encoding="utf-8-sig")
    preview = frame(["-f", "lavfi", "-i", "color=black:s=1080x1920", "-vf", "ass=preview.ass,scale=270:480"])
    actual = filmed(1)
    assert (preview & actual).sum() / (preview | actual).sum() > 0.95
