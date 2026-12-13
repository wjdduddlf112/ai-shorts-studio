"""Regression for long external and edited captions at the final ASS boundary."""
import re

import numpy as np
import pytest

from app.config import Brand, Render
from app.external_srt import read_srt
from app.media import run_process
from app.subtitle import Cue, caption_layout, cues_for, font_name, write_cues
from app.validation import Highlight


def clip():
    return Highlight(start=0, end=4, title="제목", summary="", reason="", score=80, method="rules")


@pytest.mark.parametrize("width,height", [(1080, 1920), (1440, 2560)])
@pytest.mark.parametrize("text", [
    "이것은 화면의 좌우를 넘어가는 긴 한글 자막입니다",
    "한글자막이띄어쓰기없이길게이어지는문장을그대로보여줍니다",
    "한국사 이야기와 당시 사람들의 선택을 함께 이해하면 역사라는 과목이 왜 재미있는지 알 수 있습니다",
    "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW",
])
def test_external_long_cue_is_fitted_without_timing_or_text_loss(tmp_path, width, height, text):
    original = f"1\n00:00:00,500 --> 00:00:03,500\n{text}\n".encode()
    transcript = read_srt(original, 4)
    brand = Brand(title_mode="off", text_color="#FFFFFF", font_size=72)
    render = Render(width=width, height=height)
    cues = cues_for(transcript, clip(), 24)
    assert cues[0].lines == (text,)
    lines, size = caption_layout(cues[0].lines, brand, render)
    assert len(lines) == 2
    assert "".join("".join(lines).split()) == "".join(text.split())
    assert 1 <= size <= round(brand.font_size * width / 1080)
    stem = tmp_path / "long"
    write_cues(cues, clip(), stem, brand, render, "Malgun Gothic", emphasis=False)
    srt = stem.with_suffix(".srt").read_text(encoding="utf-8-sig")
    assert srt.splitlines()[1] == "00:00:00,500 --> 00:00:03,500"
    assert tuple(srt.splitlines()[2:4]) == lines
    assert transcript.segments[0].text == text
    ass = stem.with_suffix(".ass").read_text(encoding="utf-8-sig")
    event = next(line for line in ass.splitlines() if line.startswith("Dialogue:"))
    assert r"\N" in event and "0:00:00.50,0:00:03.50" in event
    if size < round(brand.font_size * width / 1080):
        assert r"{\fs" + str(size) + "}" in event


def test_short_and_manual_two_line_captions_stay_unchanged():
    brand, render = Brand(), Render()
    for lines in [("짧은 문장",), ("첫째 줄", "둘째 줄")]:
        assert caption_layout(lines, brand, render) == (lines, brand.font_size)


@pytest.mark.parametrize("width,height", [(1080, 1920), (1440, 2560)])
def test_long_caption_actual_libass_frame_inside_margins(tmp_path, width, height):
    brand = Brand(title_mode="off", font_size=85, text_color="#FFFFFF",
                  outline_color="#000000", accent_color="#FFFFFF")
    render = Render(width=width, height=height)
    family = font_name(brand)
    assert family
    text = "긴 한국어 자막도 화면 바깥에서 잘리지 않도록 두 줄로 배치합니다"
    stem = tmp_path / "safe"
    write_cues([Cue(0.2, 3.8, (text,))], clip(), stem, brand, render, family, emphasis=False)
    result = run_process(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                          f"color=black:s={width}x{height}:r=10:d=1",
                          "-ss", "0.5", "-vf", "ass=safe.ass",
                          "-frames:v", "1", "-threads", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                         cwd=tmp_path)
    result.check_returncode()
    pixels = np.frombuffer(result.stdout, dtype=np.uint8).reshape(height, width)
    y, x = np.where(pixels > 110)
    assert len(x) > 100
    assert x.min() >= round(brand.margin_left * width / 1080) - 3
    assert x.max() < width - round(brand.margin_right * width / 1080) + 3
    # The visible rows should form two bands separated by a gap.
    active = np.flatnonzero((pixels > 110).any(axis=1))
    assert np.max(np.diff(active)) > 2
