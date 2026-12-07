"""Create one time map for FFmpeg cuts, speed and captions."""

import logging
import re
from dataclasses import asdict, dataclass, replace
from subprocess import TimeoutExpired

from app.config import AutoEdit
from app.highlight import TOKENS, closed_sentence, speech_units
from app.media import Media, MediaError, command
from app.subtitle import Cue, Token
from app.validation import Highlight, Transcript

LOGGER = logging.getLogger(__name__)
SILENCE = re.compile(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class Span:
    start: float
    end: float


@dataclass(frozen=True)
class Timeline:
    spans: tuple[Span, ...]
    speed: float = 1
    recommended: float = 1
    zoom: bool = False

    @property
    def duration(self) -> float:
        return sum(span.end - span.start for span in self.spans) / self.speed

    @property
    def transforms_time(self) -> bool:
        return len(self.spans) > 1 or self.speed != 1

    def intersections(self, start: float, end: float):
        offset = 0.0
        for span in self.spans:
            a, b = max(span.start, start), min(span.end, end)
            if b > a:
                yield offset + (a - span.start) / self.speed, offset + (b - span.start) / self.speed
            offset += (span.end - span.start) / self.speed

    def captions(self, cues: list[Cue]) -> list[Cue]:
        rendered = []
        for cue in cues:
            fragments = list(self.intersections(cue.start, cue.end))
            if fragments and fragments[-1][1] - fragments[0][0] >= 0.02:
                rendered.append(replace(cue, start=fragments[0][0], end=fragments[-1][1]))
        return rendered

    def tokens(self, tokens):
        for token in tokens:
            a, b = max(self.intersections(token.start, token.end), key=lambda pair: pair[1] - pair[0], default=(0, 0))
            if 0 < b - a and (b - a) * self.speed >= 0.6 * (token.end - token.start):
                yield Token(a, b, token.text)

    def data(self) -> dict:
        return asdict(self) | {"duration": self.duration}


def silence_ranges(stderr: str, duration: float) -> list[Span]:
    beginning = None
    ranges = []
    for marker, value in SILENCE.findall(stderr):
        if marker == "start":
            beginning = max(0, float(value))
        elif beginning is not None:
            ranges.append(Span(beginning, min(duration, float(value))))
            beginning = None
    if beginning is not None:
        ranges.append(Span(beginning, duration))
    return ranges


def editing_plan(source, info: Media, clip: Highlight, transcript: Transcript | None, options: AutoEdit) -> Timeline:
    duration = clip.end - clip.start
    units = [unit for unit in speech_units(transcript) if clip.start - 0.01 <= unit.start
             and unit.end <= clip.end + 0.01] if transcript else []
    voiced = sum(unit.end - unit.start for unit in units)
    syllables = sum(len(re.findall(r"[가-힣]", unit.text)) for unit in units)
    rate = syllables / voiced if voiced else 0
    recommended = 1.20 if 0 < rate < 4.2 else 1.10 if 0 < rate < 5.5 else 1.0
    if options.intensity == "off" or info.audio_index is None or len(units) < 2:
        return Timeline((Span(0, duration),), options.speed or (recommended if options.intensity != "off" else 1),
                        recommended, options.zoom)

    strong = options.intensity == "strong"
    minimum = 0.55 if strong else 0.90
    ranges = []
    if any(b.start - a.end > minimum for a, b in zip(units, units[1:])):
        try:
            stderr = command(["ffmpeg", "-nostdin", "-v", "info", "-ss", f"{clip.start:.6f}", "-i", str(source),
                              "-map", f"0:{info.audio_index}", "-vn", "-t", f"{duration:.6f}",
                              "-af", f"silencedetect=noise=-42dB:d={minimum}", "-f", "null", "-"],
                             timeout=60, stderr=True)
            ranges = silence_ranges(stderr, duration)
        except (MediaError, TimeoutExpired) as exc:
            LOGGER.warning("Skipping silence cuts: %s", exc)

    cuts = []
    padding = 0.12 if strong else 0.21
    for index, (previous, current) in enumerate(zip(units, units[1:]), 1):
        gap_start, gap_end = previous.end - clip.start, current.start - clip.start
        if closed_sentence(previous.text) or strong:
            for quiet in ranges:
                a, b = max(gap_start, quiet.start) + padding, min(gap_end, quiet.end) - padding
                if b - a >= 0.20:
                    cuts.append(Span(a, b))
        # Cut only an exact, complete adjacent restatement far enough from other speech.
        before = TOKENS.findall(previous.text.casefold())
        after = TOKENS.findall(current.text.casefold())
        next_start = units[index + 1].start if index + 1 < len(units) else clip.end
        if (before == after and len(after) >= 5 and closed_sentence(current.text)
                and 0.08 <= current.start - previous.end <= 2.0
                and next_start - current.end >= 0.08 and current.end - current.start <= 9):
            cuts.append(Span(current.start - clip.start - 0.025, current.end - clip.start + 0.025))

    spans = []
    cursor = 0.0
    removed = 0.0
    for cut in sorted(cuts, key=lambda item: item.start):
        if cut.start - cursor < 0.22 or duration - cut.end < 0.22 or len(spans) >= 16:
            continue
        if removed + cut.end - cut.start > duration * 0.40:
            continue
        spans.append(Span(cursor, cut.start))
        cursor = cut.end
        removed += cut.end - cut.start
    spans.append(Span(cursor, duration))
    return Timeline(tuple(spans), options.speed or recommended, recommended, options.zoom)
