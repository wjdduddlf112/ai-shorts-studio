import hashlib
import json
import math
import os
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".m4v", ".webm", ".avi"}
METHOD = Literal["ollama", "rules"]
SCREEN = Literal["face_focus", "presentation", "original_fit"]
TIMING = ConfigDict(allow_inf_nan=False)


class Word(BaseModel):
    model_config = TIMING
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    probability: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def order(self):
        if self.end < self.start:
            raise ValueError("Word ends before it starts")
        return self


class Segment(BaseModel):
    model_config = TIMING
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str
    avg_logprob: float
    no_speech_prob: float = Field(ge=0, le=1)
    words: list[Word]

    @model_validator(mode="after")
    def order(self):
        if self.end <= self.start:
            raise ValueError("Speech segment must have positive duration")
        return self


class Transcript(BaseModel):
    model_config = TIMING
    language: str
    language_probability: float = Field(ge=0, le=1)
    model: str
    device: str
    compute_type: str
    cuda_fallback_reason: str | None = None
    timing_source: Literal["whisper_words", "srt_segments"] = "whisper_words"
    source_duration: float = Field(gt=0)
    duration_after_vad: float | None = Field(default=None, ge=0)
    segments: list[Segment]


class Highlight(BaseModel):
    model_config = TIMING
    start: float
    end: float
    title: str
    publication_title: str = ""
    summary: str
    reason: str
    score: float = Field(ge=0, le=100)
    scores: dict[str, int] = Field(default_factory=dict)
    layout: SCREEN = "original_fit"
    hashtags: list[str] = Field(default_factory=list)
    method: METHOD


def file_snapshot(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def digest_file(path: Path) -> str:
    from app.cancel import current

    with path.open("rb") as handle:
        signal = current.get()
        if not signal:
            return hashlib.file_digest(handle, "sha256").hexdigest()
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            signal.check()
            digest.update(chunk)
        return digest.hexdigest()


def json_read(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def json_write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    tmp = Path(fd.name)
    try:
        with fd:
            json.dump(value, fd, ensure_ascii=False, indent=2, allow_nan=False)
            fd.write("\n")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def number(value, default: float = 0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (ValueError, TypeError):
        return default


def safe_stem(path: Path) -> str:
    return re.sub(r"[^\w-]+", "_", path.stem, flags=re.UNICODE).strip("_")[:65] or "video"
