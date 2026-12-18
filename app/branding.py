"""Plan branded media once and assemble it on the final output clock."""

import logging
import math
import re
import random
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from subprocess import TimeoutExpired

from app.config import Brand, Render, Sound
from app.media import Media, MediaError, command, probe
from app.subtitle import Cue
from app.timeline import Timeline
from app.validation import VIDEO_SUFFIXES

LOGGER = logging.getLogger(__name__)
AUDIO_TYPES = {".wav", ".mp3", ".flac", ".ogg", ".opus", ".aac", ".m4a", ".aiff"}
CLUES: tuple[tuple[Sound, re.Pattern], ...] = (
    ("twist", re.compile(r"반전|뜻밖|놀랍|의외|사실은|알고 보니|plot twist|surprisingly", re.I)),
    ("stat", re.compile(r"\d[\d,.]*\s*(?:%|퍼센트|배|명|건|만원|억)|설문|통계|percent|survey", re.I)),
    ("key", re.compile(r"핵심|결론|중요|기억하세요|정리하면|takeaway|remember", re.I)),
)
# Original CC0 percussive sound design: filtered noise and damped low impacts.
EFFECT_LENGTH = 0.54
STEREO = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


@dataclass(frozen=True)
class Bookend:
    path: Path
    media: Media
    frames: int


@dataclass(frozen=True)
class Effect:
    kind: Sound
    time: float


@dataclass(frozen=True)
class BrandPlan:
    fps: int
    body_frames: int
    intro: Bookend | None
    outro: Bookend | None
    effects: tuple[Effect, ...]

    @property
    def offset(self) -> float:
        return self.intro.frames / self.fps if self.intro else 0

    @property
    def body(self) -> float:
        return self.body_frames / self.fps

    @property
    def duration(self) -> float:
        return self.offset + self.body + (self.outro.frames / self.fps if self.outro else 0)

    def data(self, brand: Brand) -> dict:
        return {"intro_seconds": self.offset, "body_seconds": self.body,
                "outro_seconds": self.outro.frames / self.fps if self.outro else 0,
                "duration": self.duration, "top_title": brand.title_display != "off", "title_mode": brand.title_display,
                "music": bool(brand.audio.music), "ducking": brand.audio.ducking,
                "effects": [{"kind": event.kind, "time": round(event.time, 3),
                             "custom": event.kind in brand.audio.effects} for event in self.effects]}


def bookend(path: Path | None, fps: int) -> Bookend | None:
    if path is None:
        return None
    if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
        raise ValueError(f"인트로·아웃트로 영상 파일을 확인하세요. {path}")
    info = probe(path)
    if not math.isfinite(info.duration) or info.duration > 30:
        raise ValueError(f"인트로·아웃트로는 30초 이하의 영상을 선택하세요. {path.name}")
    return Bookend(path, info, max(1, round(info.duration * fps)))


def scene_changes(source: Path, start: float, duration: float) -> list[float]:
    try:
        log = command(["ffmpeg", "-nostdin", "-v", "info", "-ss", f"{start:.6f}", "-t", f"{duration:.6f}",
                       "-i", str(source), "-an", "-vf", "scale=192:-2,fps=8,select='gt(scene,0.50)',metadata=print",
                       "-f", "null", "-"], timeout=35, stderr=True)
        return [float(time) for time in re.findall(r"pts_time:(\d+(?:\.\d+)?)", log)][:24]
    except (MediaError, TimeoutExpired):
        LOGGER.info("Scene scan unavailable; using timeline cuts for transition sounds")
        return []


def plan_brand(source: Path, clip_start: float, timeline: Timeline, cues: list[Cue],
               brand: Brand, fps: int) -> BrandPlan:
    intro, outro = bookend(brand.intro, fps), bookend(brand.outro, fps)
    body_frames = max(1, math.ceil(timeline.duration * fps - 1e-7))
    base = BrandPlan(fps, body_frames, intro, outro, ())
    events: list[Effect] = []
    if brand.audio.signature:
        events.append(Effect("start", 0))
    if brand.audio.ending and base.duration >= EFFECT_LENGTH * 2:
        events.append(Effect("end", base.duration - EFFECT_LENGTH))
    if brand.audio.automatic and timeline.duration >= 2:
        candidates = []
        for cue in cues:
            text = " ".join(cue.lines)
            for priority, (kind, pattern) in enumerate(CLUES):
                if pattern.search(text):
                    candidates.append((priority, Effect(kind, base.offset + cue.start)))
                    break
        cursor = base.offset
        for span in timeline.spans[:-1]:
            cursor += (span.end - span.start) / timeline.speed
            candidates.append((3, Effect("transition", cursor)))
        for point in scene_changes(source, clip_start, timeline.spans[-1].end):
            marked = next(timeline.intersections(point, point + 0.01), None)
            if marked:
                candidates.append((3, Effect("transition", base.offset + marked[0])))
        initial = len(events)
        for _, event in sorted(candidates, key=lambda item: (item[0], item[1].time)):
            separated = all(abs(event.time - existing.time) >=
                            (8.0 if existing.kind not in ("start", "end") else 2.0)
                            for existing in events)
            if event.time + EFFECT_LENGTH <= base.offset + base.body and separated:
                events.append(event)
                if len(events) - initial == 2:
                    break
    return BrandPlan(fps, body_frames, intro, outro, tuple(sorted(events, key=lambda event: event.time)))


def make_sound(kind: Sound, path: Path) -> Path:
    frames = round(48000 * EFFECT_LENGTH)
    samples = array("h")
    rng = random.Random(84)
    low = 0.0
    smooth = 0.0
    for index in range(frames):
        t = index / 48000
        noise = rng.uniform(-1, 1)
        low += .045 * (noise - low)
        smooth += .22 * (noise - smooth)
        attack = min(1.0, t / .006)
        tail = min(1.0, max(0.0, (EFFECT_LENGTH - t) / .04))
        if kind in ("start", "transition"):
            length = .32 if kind == "start" else .42
            env = math.sin(math.pi * t / length) ** 2 if t < length else 0
            value = 1.8 * (smooth - low) * env
        elif kind in ("key", "stat"):
            value = .65 * (smooth - low) * math.exp(-t / .035)
            value += .35 * math.sin(math.tau * 145 * t) * math.exp(-t / .025)
        else:
            decay = .085 if kind == "start" else .06
            value = .65 * math.sin(math.tau * (95 * t + 3 * (1 - math.exp(-t / .035)))) * math.exp(-t / decay)
            value += .65 * (smooth - low) * math.exp(-t / .045)
            value += .3 * low * math.exp(-t / .12)
        samples.append(round(16000 * max(-1.0, min(1.0, value * attack * tail))))
    with wave.open(str(path), "wb") as target:
        target.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        target.writeframes(samples.tobytes())
    return path


def audio_path(path: Path) -> str:
    if not path.is_file() or path.suffix.lower() not in AUDIO_TYPES:
        raise ValueError(f"브랜드 음원 파일을 확인하세요. {path}")
    return str(path.resolve())


def precise_audio(seconds: float) -> str:
    return f"{STEREO},apad,atrim=end_sample={round(seconds * 48000)},asetpts=N/SR/TB"


def assemble(args: list[str], graph: list[str], next_input: int, video: str, audio: str | None,
             plan: BrandPlan, brand: Brand, conf: Render, directory: Path, fit_filter: str) -> tuple[str, str | None]:
    bookends = bool(plan.intro or plan.outro)
    needs_audio = bool(audio or plan.effects or brand.audio.music or
                       any(item and item.media.audio_index is not None for item in (plan.intro, plan.outro)))
    if bookends:
        video_tracks, audio_tracks = [], []
        for label, segment in (("intro", plan.intro), ("body", None), ("outro", plan.outro)):
            if label != "body" and segment is None:
                continue
            frames = segment.frames if segment else plan.body_frames
            video_stream, audio_stream = video, audio
            if segment:
                args.extend(["-i", str(segment.path.resolve())])
                width, height = segment.media.display_size
                graph.append(f"[{next_input}:{segment.media.video_index}]scale={width}:{height}:flags=lanczos,setsar=1,"
                             f"{fit_filter},fps={conf.fps}[{label}_fit]")
                video_stream = f"{label}_fit"
                audio_stream = (f"{next_input}:{segment.media.audio_index}"
                                if segment.media.audio_index is not None else None)
                next_input += 1
            graph.append(f"[{video_stream}]tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={frames},"
                         f"setpts=PTS-STARTPTS,setsar=1,format=yuv420p[{label}_video]")
            video_tracks.append(f"[{label}_video]")
            if needs_audio:
                source = f"[{audio_stream}]" if audio_stream else "anullsrc=r=48000:cl=stereo,"
                graph.append(f"{source}{precise_audio(frames / conf.fps)}[{label}_audio]")
                audio_tracks.append(f"[{label}_audio]")
        graph.append(f"{''.join(video_tracks)}concat=n={len(video_tracks)}:v=1:a=0[sequence]")
        video = "sequence"
        if audio_tracks:
            graph.append(f"{''.join(audio_tracks)}concat=n={len(audio_tracks)}:v=0:a=1[voice]")
            audio = "voice"
    if not (plan.effects or brand.audio.music):
        return video, audio

    baseline = f"[{audio}]" if audio else "anullsrc=r=48000:cl=stereo,"
    graph.append(f"{baseline}{precise_audio(plan.duration)}[main_audio]")
    tracks = ["[main_audio]"]
    if brand.audio.music:
        args.extend(["-stream_loop", "-1", "-i", audio_path(brand.audio.music)])
        fade = min(0.45, plan.duration / 4)
        graph.append(f"[{next_input}:a:0]{precise_audio(plan.duration)},volume={brand.audio.music_db:g}dB,"
                     f"afade=t=in:d={fade:.4f},afade=t=out:st={plan.duration-fade:.4f}:d={fade:.4f}[music]")
        next_input += 1
        if audio and brand.audio.ducking:
            graph.extend(["[main_audio]asplit[foreground][speech_key]",
                          f"[music][speech_key]sidechaincompress=threshold=0.025:ratio={1 + brand.audio.ducking * .11:g}:"
                          "attack=18:release=300[ducked]"])
            tracks = ["[foreground]", "[ducked]"]
        else:
            tracks.append("[music]")
    if plan.effects:
        sound_dir = directory / ".studio-sounds"
        sound_dir.mkdir(exist_ok=True)
        for kind in dict.fromkeys(event.kind for event in plan.effects):
            custom = brand.audio.effects.get(kind)
            file = audio_path(custom) if custom else str(make_sound(kind, sound_dir / f"{kind}.wav"))
            args.extend(["-i", file])
            timings = [event.time for event in plan.effects if event.kind == kind]
            source = f"[{next_input}:a:0]"
            if len(timings) > 1:
                inputs = [f"[{kind}_input{i}]" for i in range(len(timings))]
                graph.append(f"{source}asplit={len(inputs)}{''.join(inputs)}")
            else:
                inputs = [source]
            for index, (input_label, time) in enumerate(zip(inputs, timings)):
                effect = f"[{kind}{index}]"
                graph.append(f"{input_label}{STEREO},apad,atrim=duration={EFFECT_LENGTH},asetpts=PTS-STARTPTS,"
                             f"afade=t=out:st=0.50:d=0.04,volume={brand.audio.effects_db:g}dB,"
                             f"adelay={round(time * 1000)}:all=1{effect}")
                tracks.append(effect)
            next_input += 1
    graph.append(f"{''.join(tracks)}amix=inputs={len(tracks)}:duration=first:normalize=0,"
                 "alimiter=limit=0.95:level=false:latency=true[mix]")
    return video, "mix"
