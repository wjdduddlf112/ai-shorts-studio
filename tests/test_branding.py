import cmath
import math
import subprocess
import wave
from array import array
from pathlib import Path

import pytest

from app.branding import make_sound, plan_brand
from app.config import ROOT, Brand, load_settings
from app.layout import LayoutPlan
from app.media import command, probe
from app.renderer import render
from app.subtitle import Cue, font_name, write_cues
from app.timeline import Span, Timeline
from app.validation import Highlight


def test_old_shipped_brand_enables_title_without_changing_custom_config(tmp_path):
    original = (ROOT / "tests/fixtures/brand-v051.yaml").read_text(encoding="utf-8")
    legacy = tmp_path / "brand.yaml"
    old = original.replace("show_title: true", "show_title: false")
    legacy.write_bytes(old.replace("\n", "\r\n").encode())
    assert load_settings(ROOT / "config/default.yaml", legacy).brand.show_title
    assert b"show_title: false" in legacy.read_bytes()
    legacy.write_text(old.replace("title_size: 46", "title_size: 60"), encoding="utf-8")
    custom = load_settings(ROOT / "config/default.yaml", legacy).brand
    assert custom.show_title is False and custom.title_size == 60


def test_signature_and_cue_types_stay_on_the_retimed_clock(monkeypatch):
    timeline = Timeline((Span(0, 12), Span(13, 20)), speed=1.25)
    monkeypatch.setattr("app.branding.scene_changes", lambda *_: [6, 12.5])
    cues = [Cue(2, 2.8, ("핵심만 기억하세요.",)), Cue(4, 4.8, ("응답 중 37%입니다.",)),
            Cue(7, 7.8, ("알고 보니 반전이 있었습니다.",))]
    brand = Brand()
    brand.audio.automatic = True
    brand.audio.ending = True
    plan = plan_brand(Path("example.mp4"), 0, timeline, cues, brand, 30)
    times = [(effect.kind, effect.time) for effect in plan.effects]
    assert [kind for kind, _ in times] == ["start", "twist", "end"]
    assert times[1][1] == pytest.approx(7)
    assert times[-1][1] == pytest.approx(plan.duration - 0.54)


def make_video(path, color, duration, *, voice=False):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d={duration}"]
    if voice:
        args += ["-f", "lavfi", "-i", f"sine=f=440:r=48000:d={duration}", "-af", "volume=0:enable='between(t,6,9)'",
                 "-c:a", "aac", "-shortest"]
    command([*args, "-c:v", "libx264", "-preset", "ultrafast", str(path)])


def test_brand_render_muxes_rolls_shifts_subtitles_and_ducks_music(tmp_path, settings):
    source = tmp_path / "원본 영상.mp4"
    brand = settings.brand
    brand.intro, brand.outro = tmp_path / "인트로.mp4", tmp_path / "아웃트로.mp4"
    make_video(source, "blue", 12, voice=True)
    make_video(brand.intro, "red", 0.8)
    make_video(brand.outro, "green", 0.6)
    brand.audio.music = tmp_path / "배경 음악.wav"
    # A short bed must loop, including across the silent part of the source.
    command(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=1000:r=48000:d=0.9", str(brand.audio.music)])
    brand.audio.automatic = False
    brand.audio.ducking = 100
    brand.audio.music_db = -10
    brand.title_color = "#55EE99"
    brand.title_font_name = font_name(brand)
    brand.title_duration = 2.5
    brand.title_mode = "timed"
    brand.audio.effects["start"] = make_sound("start", tmp_path / "등록한 시작음.wav")
    with wave.open(str(brand.audio.effects["start"])) as generated:
        assert (generated.getnframes(), generated.getframerate()) == (25920, 48000)
    settings.render.normalize_audio = False
    settings.layout.background = "solid"
    clip = Highlight(start=0, end=12, title="상단 브랜드", summary="", score=80, reason="", method="rules")
    timeline = Timeline((Span(0, 2), Span(3, 8), Span(9, 12)), speed=1.25, zoom=True)
    cues = timeline.captions([Cue(5, 5.8, ("본문 자막입니다.",))])
    plan = plan_brand(source, 0, timeline, cues, brand, settings.render.fps)
    stem = tmp_path / "result"
    family = font_name(brand)
    assert family
    assert write_cues(cues, clip, stem, brand, settings.render, family, duration=timeline.duration, offset=plan.offset)
    assert "00:00:04,000 --> 00:00:04,640" in stem.with_suffix(".srt").read_text(encoding="utf-8-sig")
    ass = stem.with_suffix(".ass").read_text(encoding="utf-8-sig")
    assert "0:00:00.80,0:00:03.30,Title" in ass and "&H0099EE55" in ass
    info = render(source, probe(source), clip, LayoutPlan("original_fit", "test"), tmp_path, stem.name,
                  settings, timeline=timeline, branding=plan)
    assert info["branding"]["effects"][0] == {"kind": "start", "time": 0, "custom": True}
    assert info["duration"] == pytest.approx(9.4, abs=0.035)
    assert float(info["audio_streams"][0]["duration"]) == pytest.approx(info["duration"], abs=0.035)

    def frame(t):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(stem.with_suffix(".mp4")),
                                        "-vf", "crop=2:2:180:320,scale=1:1", "-frames:v", "1", "-pix_fmt", "rgb24",
                                        "-f", "rawvideo", "-"])

    for time, channel in ((0.2, 0), (4, 2), (9.1, 1)):
        rgb = frame(time)
        assert rgb[channel] > 110 and all(rgb[i] < 40 for i in range(3) if i != channel)

    def amplitude(t, frequency, duration=0.20):
        data = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(stem.with_suffix(".mp4")),
                                        "-t", str(duration), "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"])
        samples = array("h", data)
        return abs(sum(value * cmath.exp(-1j * math.tau * frequency * i / 8000) for i, value in enumerate(samples))) / len(samples)

    onset = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(stem.with_suffix(".mp4")),
                                     "-t", "0.32", "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"])
    assert max(map(abs, array("h", onset))) > 100
    assert amplitude(2.2, 440) > 300
    assert amplitude(5.6, 1000) >= 1.5 * amplitude(2.2, 1000)


def test_default_effects_are_signature_only(monkeypatch):
    brand = Brand()
    timeline = Timeline((Span(0, 20),))
    plan = plan_brand(Path("example.mp4"), 0, timeline, [Cue(5, 6, ("핵심",))], brand, 30)
    assert [event.kind for event in plan.effects] == ["start"]


def test_original_effects_are_deterministic_and_bounded(tmp_path):
    for kind in ("start", "end", "key", "stat", "twist", "transition"):
        path = make_sound(kind, tmp_path / (kind + ".wav"))
        original = path.read_bytes()
        assert make_sound(kind, path).read_bytes() == original
        with wave.open(str(path)) as sound:
            samples = array("h", sound.readframes(sound.getnframes()))
        assert len(samples) == 25920 and 1000 < max(map(abs, samples)) <= 16000
        assert samples[0] == 0 and abs(samples[-1]) < 10
