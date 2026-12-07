"""Render fresh release proof using the installed engine and a synthetic transcript."""

import shutil
import sys
from pathlib import Path

from app.config import ROOT, load_settings
from app.hardware import inspect
from app.media import command, probe
from app.pipeline import Pipeline
from app.validation import Segment, Transcript, Word


def main(destination: Path) -> None:
    settings = load_settings(ROOT / "config/default.yaml", ROOT / "config/brand.yaml")
    settings.highlights.mode = "rules"
    settings.layout.mode = "original_fit"
    settings.render.width, settings.render.height = 540, 960
    settings.render.preset = "ultrafast"
    settings.edit.speed = 1.25
    settings.edit.zoom = True
    source = settings.paths.input / "Windows-smoke.mp4"
    pauses = "+".join(f"between(t,{5.22 + i * 6},{6.48 + i * 6})" for i in range(4))
    command(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "34", "-c:v", "libx264",
             "-preset", "ultrafast", "-af", f"volume=0:enable='{pauses}'", "-c:a", "aac", str(source)], timeout=120)

    lines = [
        "작은 습관이 중요한 이유는 반복하기 쉽기 때문입니다.",
        "하루에 한 페이지를 읽으면 부담이 상당히 줄어듭니다.",
        "반복을 쉽게 하려면 책을 눈에 잘 보이는 곳에 둡니다.",
        "이 방법은 읽는 시간을 일정하게 만들 수 있습니다.",
        "마지막으로 실천을 기록하면 변화를 확인할 수 있습니다.",
    ]
    segments = []
    for index, line in enumerate(lines):
        start = 0.5 + 6.0 * index
        parts = line.split()
        step = 4.7 / len(parts)
        words = [Word(start=start + i * step, end=start + (i + 1) * step,
                      text=(" " if i else "") + part, probability=0.97) for i, part in enumerate(parts)]
        segments.append(Segment(start=start, end=start + 4.7, text=line, avg_logprob=-0.16,
                                no_speech_prob=0.01, words=words))
    transcript = Transcript(language="ko", language_probability=0.99, model="synthetic-fixture",
                            device="cpu", compute_type="int8", source_duration=34, segments=segments)
    pipeline = Pipeline(settings, inspect(ROOT, settings.highlights.ollama_url))
    pipeline.asr.get = lambda *_: (transcript, False)
    report = pipeline.run(source)
    if report["status"] != "completed":
        raise RuntimeError(f"Installed pipeline returned {report['status']}: {report['error']}")
    timeline = report["clips"][0]["timeline"]
    if timeline["speed"] != 1.25 or len(timeline["spans"]) < 2:
        raise RuntimeError("The installed engine did not apply speed and silence cuts")
    job = Path(report["output"])
    media = probe(job / "short_01.mp4")
    if (media.width, media.height, media.codec) != (540, 960, "h264") or not media.audio_streams:
        raise RuntimeError("Rendered short did not pass the video and audio stream checks")
    for suffix in ("mp4", "srt"):
        shutil.copyfile(job / f"short_01.{suffix}", destination / f"test-short.{suffix}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
