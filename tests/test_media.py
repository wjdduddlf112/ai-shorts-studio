import json
import shutil
from pathlib import Path

import pytest

from app.config import Region
from app.highlight import discover
from app.layout import LayoutPlan
from app.media import command, probe
from app.pipeline import Pipeline
from app.renderer import render
from app.subtitle import font_name, write_subtitles
from app.validation import digest_file, json_read
from app.watcher import Watcher


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.fail("FFmpeg and FFprobe are required for integration tests")
    path = tmp_path_factory.mktemp("합성 영상") / "발표 테스트.mkv"
    command(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30",
             "-f", "lavfi", "-i", "sine=f=390:r=48000", "-t", "34",
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)])
    return path


def require_font(settings):
    family = font_name(settings.brand)
    if not family:
        pytest.fail("A Korean font is required to verify subtitle burn-in")
    return family


@pytest.mark.parametrize("mode", ["face_focus", "presentation", "original_fit"])
def test_renderer_ffprobe(tmp_path, settings, hardware, korean_transcript, synthetic, mode):
    family = require_font(settings)
    src = probe(synthetic)
    assert src.aspect_ratio == "16:9"
    assert src.audio_index is not None
    clip = discover(korean_transcript, settings, hardware)[0][0]
    if mode == "face_focus":
        plan = LayoutPlan(mode, "test", [(0, 0.48, 0.43), (2, 0.56, 0.43), (7, 0.43, 0.42)])
    elif mode == "presentation":
        plan = LayoutPlan(mode, "test", pip=Region(x=0.66, y=0.5, width=0.34, height=0.5),
                          slides=Region(x=0, y=0, width=0.66, height=1))
    else:
        plan = LayoutPlan(mode, "test")
    assert write_subtitles(korean_transcript, clip, tmp_path / "short_01", settings.brand, settings.render, family)
    result = render(synthetic, src, clip, plan, tmp_path, "short_01", settings)
    assert (result["width"], result["height"], result["nominal_fps"]) == (360, 640, 30.0)
    assert result["fps"] == pytest.approx(30.0, abs=0.1)
    assert result["codec"] == "h264" and result["pixel_format"] == "yuv420p"
    assert result["audio_streams"][0]["codec_name"] == "aac"
    quality = result["render_quality"]
    assert (quality["crf"], quality["preset"]) == (settings.render.crf, settings.render.preset)
    assert quality["foreground_scaler"] == "lanczos" and quality["elapsed_seconds"] >= 0
    assert quality["layout"]["mode"] == mode
    assert quality["source_media"]["file_size_bytes"] == synthetic.stat().st_size
    assert result["file_size_bytes"] == (tmp_path / "short_01.mp4").stat().st_size
    assert result["file_bitrate"] > 0
    json.dumps(result, allow_nan=False)
    assert any("flags=lanczos" in item for item in quality["video_filters"])


def test_caption_overlay_toggle_preserves_srt_and_title(tmp_path, settings, hardware, korean_transcript, synthetic):
    family = require_font(settings)
    clip = discover(korean_transcript, settings, hardware)[0][0]
    settings.brand.show_title = True
    settings.brand.title_mode = "full"
    normal = tmp_path / "normal"
    hidden = tmp_path / "hidden"
    assert settings.render.burn_captions is True
    count = write_subtitles(korean_transcript, clip, normal, settings.brand, settings.render, family)
    assert count > 0
    assert any(",Caption," in line for line in normal.with_suffix(".ass").read_text(encoding="utf-8-sig").splitlines() if line.startswith("Dialogue:"))
    settings.render.burn_captions = False
    assert write_subtitles(korean_transcript, clip, hidden, settings.brand, settings.render, family) == count
    assert hidden.with_suffix(".srt").read_bytes() == normal.with_suffix(".srt").read_bytes()
    events = [line for line in hidden.with_suffix(".ass").read_text(encoding="utf-8-sig").splitlines() if line.startswith("Dialogue:")]
    assert events and all(",Title," in line for line in events)
    result = render(synthetic, probe(synthetic), clip, LayoutPlan("original_fit", "test"), tmp_path, "hidden", settings)
    assert result["codec"] == "h264" and result["render_quality"]["burn_captions"] is False


@pytest.mark.parametrize("width,height", [(1080, 1920), (1440, 2560)])
def test_output_resolution_with_scaled_subtitles(tmp_path, settings, hardware, korean_transcript, synthetic, width, height):
    family = require_font(settings)
    clip = discover(korean_transcript, settings, hardware)[0][0]
    clip = clip.model_copy(update={"end": clip.start + 1.0})
    settings.render = type(settings.render).model_validate(settings.render.model_dump() | {
        "width": width, "height": height, "preset": "ultrafast", "normalize_audio": False, "burn_captions": True})
    settings.brand.show_title = True
    settings.brand.title_mode = "full"
    stem = tmp_path / "resolution"
    write_subtitles(korean_transcript, clip, stem, settings.brand, settings.render, family)
    ass = stem.with_suffix(".ass").read_text(encoding="utf-8-sig")
    assert f"PlayResX: {width}" in ass and f"PlayResY: {height}" in ass
    assert f"Style: Caption,{family},{round(settings.brand.font_size * width / 1080)}," in ass
    assert any(",Title," in line for line in ass.splitlines() if line.startswith("Dialogue:"))
    result = render(synthetic, probe(synthetic), clip, LayoutPlan("original_fit", "test"), tmp_path, stem.name, settings)
    assert (result["width"], result["height"]) == (width, height)
    assert result["codec"] == "h264" and result["pixel_format"] == "yuv420p"


def test_watch_waits_for_copy_and_skips_same_content(tmp_path, settings, hardware, korean_transcript,
                                                  synthetic, monkeypatch):
    require_font(settings)
    settings.layout.mode = "original_fit"
    settings.watch.stable_seconds = 3
    settings.paths.input.mkdir()
    file = settings.paths.input / "원본 영상.mkv"
    raw = synthetic.read_bytes()
    file.write_bytes(raw[:4096])
    watcher = Watcher(Pipeline(settings, hardware))
    calls = []

    def transcribe(source, info, digest):
        calls.append(digest)
        return korean_transcript, False

    monkeypatch.setattr(watcher.pipeline.asr, "get", transcribe)
    assert watcher.poll([file], 0) == []
    assert watcher.poll([file], 2) == []
    with file.open("ab") as handle:
        handle.write(raw[4096:])
    assert watcher.poll([file], 3) == []
    assert watcher.poll([file], 5) == []
    first = watcher.poll([file], 6)[0]
    assert first["status"] == "completed"
    assert first["clips"][0]["subtitle_cues"] > 0
    assert digest_file(file) == digest_file(synthetic)
    report = json_read(Path(first["output"]) / "report.json")
    assert report["highlights"]["methods"] == ["rules"]
    copy = settings.paths.input / "duplicate.mkv"
    shutil.copyfile(file, copy)
    assert watcher.poll([file, copy], 7) == []
    duplicate = watcher.poll([file, copy], 10)[0]
    assert duplicate["output"] == first["output"] and duplicate["skipped_duplicate"]
    assert len(calls) == 1


def test_invalid_input_leaves_failure_log(settings, hardware, tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"bad mp4")
    result = Pipeline(settings, hardware).run(bad)
    assert result["status"] == "failed" and "ffprobe" in result["error"]
    assert bad.read_bytes() == b"bad mp4"
    assert list((settings.paths.logs / "jobs").glob("*.json"))
    assert not list(settings.paths.output.iterdir())
