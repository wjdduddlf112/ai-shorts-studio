"""Render fresh release proof using the installed engine and a synthetic transcript."""

import json
import shutil
import sys
from pathlib import Path

from app.branding import make_sound
from app.config import ROOT, load_settings
from app.hardware import inspect
from app.media import command, probe
from app.pipeline import Pipeline
from app.subtitle import font_name
from app.validation import Segment, Transcript, Word


def card(folder: Path, name: str, duration: float, color: str, text: str, family: str) -> Path:
    overlay = folder / f"{name}.ass"
    overlay.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 540
PlayResY: 960
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Header,{family},34,&H00D4F6E8,&H00D4F6E8,&H0015281D,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,28,28,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:04.00,Header,,0,0,0,,AI SHORTS STUDIO\\N{{\\fs22}}{text}
""", encoding="utf-8-sig")
    video = folder / f"{name}.mp4"
    pattern = f"drawbox=x=242:y=405:w=56:h=4:color=0x75D8B3:t=fill,ass={overlay.name}"
    command(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=0x{color}:s=540x960:r=30:d={duration}",
             "-vf", pattern, "-c:v", "libx264", "-preset", "ultrafast", str(video)], cwd=folder, timeout=30)
    return video


def main(destination: Path) -> None:
    settings = load_settings(ROOT / "config/default.yaml", ROOT / "config/brand.yaml")
    settings.highlights.mode = "rules"
    settings.layout.mode = "original_fit"
    settings.render.width, settings.render.height = 1080, 1920
    settings.render.preset = "ultrafast"
    settings.edit.speed = 1.25
    settings.edit.zoom = True
    if settings.brand.title_display != "full" or settings.brand.title_size != 100:
        raise RuntimeError("The stock brand must use a 100 px full-body title after installation or upgrade")
    assets = settings.paths.cache / "brand-smoke"
    assets.mkdir(parents=True, exist_ok=True)
    family = font_name(settings.brand)
    if not family:
        raise RuntimeError("A Korean font is required for the installed branding proof")
    settings.brand.intro = card(assets, "intro", 1.1, "132D33", "작은 습관의 힘", family)
    settings.brand.outro = card(assets, "outro", 0.9, "1B2940", "오늘 한 페이지부터", family)
    settings.brand.title_color = "#BFF7E2"
    settings.brand.audio.music_db = -16
    settings.brand.audio.music = assets / "bed.wav"
    command(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
             "aevalsrc=0.055*sin(2*PI*130.81*t)+0.045*sin(2*PI*196*t):s=48000:d=4", str(settings.brand.audio.music)])
    settings.brand.audio.effects["start"] = make_sound("start", assets / "custom-start.wav")
    source = settings.paths.input / "Windows-smoke.mp4"
    pauses = "+".join(f"between(t,{5.22 + i * 6},{6.48 + i * 6})" for i in range(4))
    command(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "34", "-c:v", "libx264",
             "-preset", "ultrafast", "-af", f"volume=0:enable='{pauses}'", "-c:a", "aac", str(source)], timeout=120)

    lines = [
        "작은 습관의 핵심은 반복하기 쉬운 행동부터 시작하는 것입니다.",
        "가상 설문에선 참여자의 37퍼센트가 한 페이지부터 시작했습니다.",
        "그런데 반전은 책을 눈에 잘 보이는 곳에 두면 더 쉽게 읽는다는 점입니다.",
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
    if (media.width, media.height, media.codec) != (1080, 1920, "h264") or not media.audio_streams:
        raise RuntimeError("Rendered short did not pass the video and audio stream checks")
    actual = report["clips"][0]["verified_output"]["branding"]
    events = {effect["kind"] for effect in actual["effects"]}
    if actual["title_mode"] != "full" or not actual["music"] or events != {"start"} or not actual["effects"][0]["custom"]:
        raise RuntimeError(f"Expected branding did not render: {actual}")
    if abs(actual["intro_seconds"] - 1.1) > 0.01 or abs(actual["outro_seconds"] - 0.9) > 0.01:
        raise RuntimeError("The installed engine did not retain both branded segments")
    for suffix in ("mp4", "srt", "ass"):
        shutil.copyfile(job / f"short_01.{suffix}", destination / f"test-short.{suffix}")
    (destination / "brand-report.json").write_text(json.dumps(actual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
