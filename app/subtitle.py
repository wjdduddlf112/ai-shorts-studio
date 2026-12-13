import logging
import math
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from app.config import Brand, Render
from app.hardware import optional_command
from app.highlight import keywords
from app.title_layout import title_layout, width as text_width
from app.validation import Highlight, Transcript

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Token:
    start: float
    end: float
    text: str


def cells(value: str) -> int:
    return sum(0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
               for char in value)


def font_name(brand: Brand) -> str | None:
    if brand.font_name != "auto":
        return brand.font_name
    if os.name == "nt":
        import winreg

        candidates = ("Malgun Gothic", "Noto Sans KR", "Noto Sans CJK KR", "NanumGothic", "Gulim")
        records = []
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                folder = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
                with winreg.OpenKey(hive, folder) as key:
                    records.extend(winreg.EnumValue(key, index)[0]
                                   for index in range(winreg.QueryInfoKey(key)[1]))
            except OSError:
                continue
        if (Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "malgun.ttf").is_file():
            return "Malgun Gothic"
        return next((family for family in candidates if any(family in entry for entry in records)), None)
    command = ["fc-list", ":lang=ko", "family"]
    if brand.font_dir and shutil.which("fc-scan"):
        custom = optional_command(["fc-scan", "--format", "%{family}\n", str(brand.font_dir)])
    else:
        custom = ""
    families = [part.strip() for line in (custom + "\n" + optional_command(command)).splitlines()
                for part in line.split(",") if part.strip()]
    return next((name for name in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic", "Malgun Gothic")
                 if name in families), next(iter(families), None))


def tokens_for(transcript: Transcript, clip: Highlight):
    for segment in sorted(transcript.segments, key=lambda item: item.start):
        start, end = max(segment.start, clip.start), min(segment.end, clip.end)
        if end <= start:
            continue
        words_text = " ".join("".join(w.text for w in segment.words).split())
        if segment.words and words_text == " ".join(segment.text.split()):
            first = True
            for word in segment.words:
                a, b = max(word.start, start), min(word.end, end)
                if b > a:
                    text = " " + word.text.lstrip() if first else word.text
                    yield Token(a - clip.start, b - clip.start, text)
                    first = False
        else:
            # Real Whisper normally supplies word timings. Avoid assigning unobserved
            # word timings to a partial segment if they are absent or disagree.
            if start > segment.start + 0.02 or end < segment.end - 0.02:
                continue
            pieces = re.findall(r"\s*\S+", segment.text)
            for index, part in enumerate(pieces):
                a = start + (end - start) * index / len(pieces)
                b = start + (end - start) * (index + 1) / len(pieces)
                yield Token(a - clip.start, b - clip.start, " " + part if index == 0 else part)


def split_long(token: Token, cap: int):
    remaining = token.text.strip()
    leading = " " if token.text[:1].isspace() else ""
    if cells(remaining) <= cap:
        yield Token(token.start, token.end, leading + remaining)
        return
    count = len(remaining)
    offset = 0
    piece = ""
    duration = token.end - token.start
    for char in remaining:
        if cells(piece + char) > cap:
            yield Token(token.start + duration * offset / count,
                        token.start + duration * (offset + len(piece)) / count, leading + piece)
            offset += len(piece)
            leading, piece = "", ""
        piece += char
    if piece:
        yield Token(token.start + duration * offset / count, token.end, leading + piece)


def caption_lines(tokens: list[Token], cap: int) -> tuple[str, ...] | None:
    text = "".join(token.text for token in tokens).strip()
    if cells(text) <= cap:
        return (text,)
    splits = []
    for index in range(1, len(tokens)):
        head = "".join(token.text for token in tokens[:index]).strip()
        tail = "".join(token.text for token in tokens[index:]).strip()
        left, right = cells(head), cells(tail)
        if 0 < left <= cap and 0 < right <= cap:
            break_penalty = 8 if not tokens[index].text[:1].isspace() else 0
            splits.append((abs(left - right) + break_penalty, head, tail))
    if splits:
        _, head, tail = min(splits)
        return head, tail
    return None


def cues_for(transcript: Transcript, clip: Highlight, cap: int) -> list[Cue]:
    if transcript.timing_source == "srt_segments":
        return [Cue(max(segment.start, clip.start) - clip.start,
                    min(segment.end, clip.end) - clip.start, tuple(segment.text.splitlines()))
                for segment in transcript.segments
                if min(segment.end, clip.end) - max(segment.start, clip.start) >= 0.02]
    return cues_from_tokens(tokens_for(transcript, clip), cap, clip.end - clip.start)


def cues_from_tokens(tokens, cap: int, duration: float) -> list[Cue]:
    pending = (part for token in tokens for part in split_long(token, cap))
    cues = []
    group: list[Token] = []
    lines = ()
    for token in pending:
        if not token.text.strip():
            continue
        packed = caption_lines([*group, token], cap)
        if group:
            elapsed = group[-1].end - group[0].start
            if (packed is None or token.end - group[0].start > 4.2 or token.start - group[-1].end > 0.60
                    or (elapsed >= 1.20 and lines[-1].rstrip()[-1:] in ".?!。？！")):
                end = min(max(group[-1].end + 0.14, group[0].start + 0.55), token.start)
                cues.append(Cue(group[0].start, end, lines))
                group = []
                packed = (token.text.strip(),)
        group.append(token)
        lines = packed or (token.text.strip(),)
    if group:
        end = min(max(group[-1].end + 0.14, group[0].start + 0.55), duration)
        cues.append(Cue(group[0].start, end, lines))
    return [cue for cue in cues if cue.end - cue.start >= 0.02]


def clock(seconds: float, ass: bool) -> str:
    unit = 100 if ass else 1000
    value = max(0, round(seconds * unit))
    hours, leftover = divmod(value, unit * 3600)
    minutes, leftover = divmod(leftover, unit * 60)
    whole, fraction = divmod(leftover, unit)
    if ass:
        return f"{hours}:{minutes:02}:{whole:02}.{fraction:02}"
    return f"{hours:02}:{minutes:02}:{whole:02},{fraction:03}"


def color(value: str) -> str:
    hex_rgb = value.lstrip("#")
    return "&H00" + hex_rgb[4:6] + hex_rgb[2:4] + hex_rgb[0:2]


def ass_text(value: str) -> str:
    # Full-width equivalents keep literal ASS metacharacters visible.
    return value.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"})).replace("\n", " ")


def accented(value: str, selected: list[str], brand: Brand) -> str:
    escaped = ass_text(value)
    terms = sorted({ass_text(word.strip()) for word in selected if word.strip()}, key=len, reverse=True)
    if not terms:
        return escaped
    pattern = r"(?<!\w)(?:" + "|".join(re.escape(word) for word in terms) + r")(?!\w)"
    return re.sub(pattern, lambda match: (r"{\1c" + color(brand.accent_color) + "&}" + match[0]
                                         + r"{\1c" + color(brand.text_color) + "&}"),
                  escaped, count=1, flags=re.IGNORECASE)


def line_capacity(brand: Brand) -> int:
    return max(10, min(brand.max_line_cells, int((1080 - brand.margin_left - brand.margin_right)
                                              / (brand.font_size * 0.55))))


def write_subtitles(transcript: Transcript, clip: Highlight, stem: Path, brand: Brand,
                    render: Render, family: str, glossary: list[str] | None = None) -> int:
    cues = cues_for(transcript, clip, line_capacity(brand))
    return write_cues(cues, clip, stem, brand, render, family, glossary)


ASS_STYLES = ("[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
              "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
              "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
ASS_EVENTS = "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"


def ass_header(render: Render) -> str:
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {render.width}\nPlayResY: {render.height}"
            "\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n" + ASS_STYLES)


def title_ass(text: str, brand: Brand, render: Render, family: str, offset: float, duration: float) -> tuple[str, str]:
    if brand.title_display == "off" or not text.strip():
        return "", ""
    plan = title_layout(text, brand)
    ratio = render.width / 1080
    font = brand.title_font_name or family
    colors = (f"{color(brand.title_color or brand.text_color)},{color(brand.accent_color)},"
              f"{color(brand.title_outline_color or brand.outline_color)}")
    style = (f"Style: Title,{font},{round(plan.size * ratio)},{colors},&H80000000,{(-1 if brand.title_bold else 0)},"
             f"0,0,0,100,100,0,0,1,{plan.outline * ratio:.2f},{brand.shadow * ratio:.2f},{plan.align},0,0,0,1\n")
    visible = min(brand.title_duration, duration) if brand.title_display == "timed" else duration
    # Concat can round the first outro timestamp down by a microsecond before libass converts to milliseconds.
    guard = .001 if visible == duration else 0
    end = math.floor((offset + visible - guard) * 100 + 1e-7) / 100
    events = []
    for index, text_line in enumerate(plan.lines):
        x = round(plan.x * ratio)
        y = round((plan.top + index * plan.spacing) * ratio)
        event = r"{\pos(" + f"{x},{y}" + r")}"
        events.append(f"Dialogue: 0,{clock(offset, True)},{clock(end, True)},Title,,0,0,0,,{event}{ass_text(text_line)}\n")
    return style, "".join(events)


def stage_fonts(brand: Brand, directory: Path) -> str:
    if not brand.font_dir:
        return ""
    fonts = directory / "fonts"
    fonts.mkdir(exist_ok=True)
    for file in brand.font_dir.iterdir():
        if file.is_file() and file.suffix.lower() in {".ttf", ".ttc", ".otf"}:
            target = fonts / file.name
            if not target.exists():
                shutil.copyfile(file, target)
    return ":fontsdir=fonts"


def caption_layout(lines: tuple[str, ...], brand: Brand, render: Render) -> tuple[tuple[str, ...], int]:
    """Fit at most two lines without deleting text or changing cue timing.

    Work in output pixels so rounding, margins, outline and shadow are accounted
    for. The conservative width estimate is shared with the title layout.
    """
    ratio = render.width / 1080
    base = max(1, round(brand.font_size * ratio))
    available = (render.width - round(brand.margin_left * ratio) - round(brand.margin_right * ratio)
                 - 2 * math.ceil((brand.outline_width + brand.shadow + 8) * ratio))
    if available <= 0:
        raise ValueError("발화 자막의 좌우 여백을 줄여 주세요.")
    # Account for full-width ASS escape replacements and bold/custom fonts.
    def measure(line):
        return text_width(ass_text(line)) * 1.08

    original = tuple(" ".join(line.split()) for line in lines if line.strip())
    if not original:
        return ("",), base
    if len(original) <= 2 and all(measure(line) * base <= available for line in original):
        return original, base

    text = " ".join(original)
    if measure(text) * base <= available:
        return (text,), base
    # Prefer natural word boundaries, but handle unbroken Korean and long URLs.
    # Build cumulative widths once, rather than repeatedly measuring a long cue.
    widths = [0.0]
    for char in text:
        widths.append(widths[-1] + measure(char))
    cuts = [i for i in range(1, len(text)) if not unicodedata.combining(text[i])
            and text[i] != "\u200d" and text[i - 1] != "\u200d"]
    if not cuts:
        candidates = (text,)
    else:
        def cost(i):
            return max(widths[i], widths[-1] - widths[i])

        natural = [i for i in cuts if text[i].isspace()]
        best = min(cuts, key=cost)
        if natural:
            word = min(natural, key=cost)
            # Prefer an intact word if it fits or requires only slightly more scaling.
            if cost(word) * base <= available or cost(word) <= cost(best) * 1.12:
                best = word
        candidates = (text[:best].rstrip(), text[best:].lstrip())
    peak = max(measure(line) for line in candidates)
    size = min(base, math.floor(available / max(peak, 0.01)))
    if size < 1:
        raise ValueError("발화 자막이 너무 깁니다. 자막을 여러 구간으로 분할해 주세요.")
    return candidates, size


def write_cues(cues: list[Cue], clip: Highlight, stem: Path, brand: Brand,
               render: Render, family: str, glossary: list[str] | None = None, *,
               emphasis: bool = True, duration: float | None = None, offset: float = 0) -> int:
    ratio = render.width / 1080
    body_duration = duration if duration is not None else clip.end - clip.start
    # ASS has centisecond precision. Keep its final frame inside the body at a bookend cut.
    ass_limit = math.floor((offset + body_duration - .001) * 100 + 1e-7) / 100
    title_style, title_events = title_ass(clip.title, brand, render, family, offset, body_duration)
    fitted = [(cue, *caption_layout(cue.lines, brand, render)) for cue in cues]
    with stem.with_suffix(".srt").open("w", encoding="utf-8-sig", newline="\n") as file:
        for index, (cue, lines, _) in enumerate(fitted, 1):
            file.write(f"{index}\n{clock(offset + cue.start, False)} --> {clock(offset + cue.end, False)}\n"
                       + "\n".join(lines) + "\n\n")
    effect = f"1,{brand.outline_width * ratio:.1f},{brand.shadow * ratio:.1f}"
    left, right = round(brand.margin_left * ratio), round(brand.margin_right * ratio)
    with stem.with_suffix(".ass").open("w", encoding="utf-8-sig", newline="\n") as file:
        common = f"{color(brand.text_color)},{color(brand.accent_color)},{color(brand.outline_color)}"
        flags = -1 if brand.bold else 0
        file.write(ass_header(render))
        file.write(f"Style: Caption,{family},{round(brand.font_size * ratio)},{common},&H80000000,{flags},0,0,0,"
                   f"100,100,0,0,{effect},2,{left},{right},{round(brand.margin_bottom * ratio)},1\n")
        file.write(title_style + ASS_EVENTS + title_events)
        terms = brand.keywords or [*(glossary or []), *(tag.lstrip("#") for tag in clip.hashtags)]
        # Keep the sidecar SRT and title even when speech captions are not burned in.
        for cue, lines, size in fitted if render.burn_captions else []:
            parts = []
            used_accent = False
            for line in lines:
                raw = ass_text(line)
                marked = raw if used_accent or not emphasis else accented(line, terms or keywords(line), brand)
                used_accent |= marked != raw
                parts.append(marked)
            value = r"\N".join(parts)
            if size < max(1, round(brand.font_size * ratio)):
                value = r"{\fs" + str(size) + "}" + value
            end = min(ass_limit, offset + cue.end)
            file.write(f"Dialogue: 0,{clock(offset + cue.start, True)},{clock(end, True)},Caption,,0,0,0,,{value}\n")
    return len(cues)
