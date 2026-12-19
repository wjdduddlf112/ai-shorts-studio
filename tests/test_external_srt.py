"""External subtitle input, source preservation and cache regression checks."""
from pathlib import Path

import pytest

from app.external_srt import read_srt
from app.pipeline import Pipeline
from app.subtitle import cues_for
from app.validation import Highlight, json_read


SRT = "1\n00:00:00,500 --> 00:00:02,000\n검수된 자막입니다.\n두 번째 줄\n\n2\n00:00:03,000 --> 00:00:04,000\n다음 문장입니다.\n"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp949"])
def test_srt_encodings_and_segment_timing(encoding):
    transcript = read_srt(SRT.encode(encoding), 5)
    assert transcript.timing_source == "srt_segments"
    assert all(not segment.words for segment in transcript.segments)
    assert transcript.segments[0].text == "검수된 자막입니다.\n두 번째 줄"
    clip = Highlight(start=1, end=3.5, title="제목", summary="", reason="", score=80, method="rules")
    cues = cues_for(transcript, clip, 24)
    assert [(cue.start, cue.end) for cue in cues] == [(0, 1), (2, 2.5)]
    assert cues[0].lines == ("검수된 자막입니다.", "두 번째 줄")


@pytest.mark.parametrize("text", ["", "bad", SRT.replace("00:00:04,000", "00:00:08,000"),
                                  SRT.replace("00:00:03,000", "00:00:01,000")])
def test_invalid_srt_rejected(text):
    with pytest.raises(ValueError):
        read_srt(text.encode(), 5)


def test_external_srt_pipeline_and_cache(settings, hardware, tmp_path, monkeypatch):
    from app import pipeline as module
    source = tmp_path / "원본.mp4"
    source.write_bytes(b"fixture video")
    srt = source.with_suffix(".srt")
    srt.write_bytes(SRT.encode("utf-8-sig"))
    class MediaStub:
        duration = 5
        def data(self):
            return {"duration": self.duration}
    monkeypatch.setattr(module, "probe", lambda _: MediaStub())
    monkeypatch.setattr(module, "discover", lambda transcript, *_, **kwargs: ([], {"mode": "rules"}))
    pipeline = Pipeline(settings, hardware)
    def unwanted(*args):
        pytest.fail("Whisper must not run for a valid external SRT")
    monkeypatch.setattr(pipeline.asr, "get", unwanted)
    first = pipeline.run(source)
    assert first["status"] == "no_highlights"
    assert first["transcription"]["timing_source"] == "srt_segments"
    assert first["transcription"]["external_srt"] == str(srt.resolve())
    assert (Path(first["output"]) / "external.srt").read_bytes() == srt.read_bytes()
    assert json_read(Path(first["output"]) / "transcript.json")["segments"][0]["words"] == []
    assert pipeline.run(source)["skipped_duplicate"]
    srt.write_bytes(SRT.replace("다음 문장", "수정된 문장").encode())
    second = pipeline.run(source)
    assert second["status"] == "no_highlights" and second["output"] != first["output"]
    srt.write_bytes(b"bad")
    assert pipeline.run(source)["status"] == "failed"
    srt.unlink()
    settings.whisper.srt_mode = "required"
    assert pipeline.run(source)["status"] == "failed"


def test_manual_srt_override_and_whisper_unlink(settings, hardware, tmp_path, monkeypatch, korean_transcript):
    from app import pipeline as module
    from app.external_srt import sidecar_for
    source = tmp_path / "원본.mp4"
    source.write_bytes(b"fixture video")
    auto = source.with_suffix(".srt")
    auto.write_bytes(SRT.encode())
    elsewhere = tmp_path / "subtitles"
    elsewhere.mkdir()
    manual = elsewhere / "교정본.SRT"
    manual.write_bytes(SRT.replace("다음 문장", "교정한 문장").encode("cp949"))
    assert sidecar_for(source, "prefer") == auto
    assert sidecar_for(source, "whisper", manual) == manual
    assert sidecar_for(source, "required", "whisper") is None

    class MediaStub:
        duration = 5
        def data(self):
            return {"duration": self.duration}
    monkeypatch.setattr(module, "probe", lambda _: MediaStub())
    monkeypatch.setattr(module, "discover", lambda transcript, *_, **kwargs: ([], {}))
    settings.whisper.srt_mode = "required"
    pipeline = Pipeline(settings, hardware)
    calls = []
    def transcribe(*args):
        calls.append(args[0])
        return korean_transcript, False
    monkeypatch.setattr(pipeline.asr, "get", transcribe)
    auto_result = pipeline.run(source)
    manual_result = pipeline.run(source, srt_override=manual)
    assert manual_result["status"] == "no_highlights"
    assert manual_result["output"] != auto_result["output"]
    assert manual_result["transcription"]["external_srt"] == str(manual.resolve())
    assert (Path(manual_result["output"]) / "external.srt").read_bytes() == manual.read_bytes()
    assert pipeline.run(source, srt_override=manual)["skipped_duplicate"]
    assert not calls
    forced = pipeline.run(source, srt_override="whisper")
    assert forced["status"] == "no_highlights"
    assert calls == [source.resolve()] and forced["transcription"]["external_srt"] is None
    manual.unlink()
    with pytest.raises(ValueError, match="연결된 SRT"):
        pipeline.run(source, srt_override=manual)
    assert auto.read_bytes() == SRT.encode()
