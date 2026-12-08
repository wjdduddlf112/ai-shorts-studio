"""Read user-supplied SubRip cues without inventing word timing."""
import re
from pathlib import Path

from app.cancel import check
from app.validation import Segment, Transcript

TIMING = re.compile(r"(\d{2,}:\d{2}:\d{2}[,.]\d{3})[ \t]+-->[ \t]+(\d{2,}:\d{2}:\d{2}[,.]\d{3})")


def sidecar_for(source: Path, mode: str, override: Path | str | None = None) -> Path | None:
    """None uses global policy, 'whisper' disables SRT, Path explicitly selects a file."""
    if override == "whisper":
        return None
    if override is not None:
        path = Path(override)
        if path.suffix.lower() != ".srt" or not path.is_file():
            raise ValueError(f"연결된 SRT 파일을 찾을 수 없습니다: {path}")
        return path.resolve()
    if mode == "whisper":
        return None
    path = source.with_suffix(".srt")
    if path.exists():
        return path
    matches = [item for item in source.parent.iterdir()
               if item.is_file() and item.suffix.lower() == ".srt" and item.stem.casefold() == source.stem.casefold()]
    if len(matches) > 1:
        raise ValueError("동일한 이름의 SRT 후보가 여러 개 있습니다. 자막 파일을 직접 선택하세요.")
    return matches[0] if matches else None


def seconds(value: str) -> float:
    h, m, rest = value.split(":")
    s, ms = re.split("[,.]", rest)
    if int(m) >= 60 or int(s) >= 60:
        raise ValueError("SRT 시간 형식이 잘못되었습니다.")
    return (int(h) * 3600000 + int(m) * 60000 + int(s) * 1000 + int(ms)) / 1000


def decode_srt(raw: bytes) -> str:
    encodings = ("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp949")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeError:
            pass
    raise ValueError("SRT 인코딩을 읽을 수 없습니다. UTF-8 또는 CP949로 저장하세요.")


def read_srt(raw: bytes, duration: float, language: str = "ko") -> Transcript:
    text = decode_srt(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or "\x00" in text:
        raise ValueError("SRT 파일이 비어 있거나 손상되었습니다.")
    segments = []
    for block in re.split(r"\n[ \t]*\n+", text):
        check()
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit():
            raise ValueError("SRT 번호 또는 자막 내용이 잘못되었습니다.")
        timing = TIMING.fullmatch(lines[1].strip())
        if not timing:
            raise ValueError("SRT 시작/종료 시각 형식이 잘못되었습니다.")
        start, end = map(seconds, timing.groups())
        caption = "\n".join(lines[2:])
        if not caption.strip() or not start < end <= duration + 0.02:
            raise ValueError("SRT 자막 길이 또는 영상 범위가 잘못되었습니다.")
        end = min(end, duration)
        if end <= start or (segments and start < segments[-1].end):
            raise ValueError("SRT 자막 시간이 겹치거나 순서가 잘못되었습니다.")
        segments.append(Segment(start=start, end=end, text=caption, words=[],
                                avg_logprob=0, no_speech_prob=0))
    return Transcript(language=language, language_probability=0, model="external-srt",
                      device="external", compute_type="none", source_duration=duration,
                      segments=segments, timing_source="srt_segments")
