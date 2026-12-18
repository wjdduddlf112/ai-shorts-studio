"""Open existing pipeline results and render a new version of a single clip."""

import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.branding import plan_brand
from app.cancel import Cancelled, check, commit
from app.config import AutoEdit, Brand, Settings, TitleMode
from app.layout import choose
from app.media import probe
from app.pipeline import Progress
from app.renderer import render
from app.subtitle import (
    Cue, Token, caption_lines, cells, cues_for, font_name, line_capacity, split_long, write_cues,
)
from app.timeline import editing_plan
from app.validation import Highlight, Transcript, digest_file, file_lock, file_snapshot, json_read, json_write

LayoutMode = Literal["auto", "face_focus", "presentation", "original_fit"]
STAMP = re.compile(r"(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})")
STEM = re.compile(r"short_\d{2,}")


class Caption(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def order(self):
        if self.end <= self.start or not self.text.strip():
            raise ValueError("자막에는 내용과 올바른 시작·종료 시각이 필요합니다.")
        return self


def split_caption(caption: Caption) -> tuple[Caption, Caption]:
    """Split at a word boundary where possible; estimated time, not speech alignment."""
    text = caption.text.strip()
    if len(text) < 2 or caption.end - caption.start < 0.04:
        raise ValueError("자막 문구 또는 시간이 너무 짧아 분할할 수 없습니다.")
    boundaries = [match.start() for match in re.finditer(r"\s+", text)
                  if text[:match.start()].strip() and text[match.end():].strip()]
    index = min(boundaries, key=lambda i: abs(i - len(text) / 2)) if boundaries else len(text) // 2
    left, right = text[:index].rstrip(), text[index:].lstrip()
    ratio = cells(left) / max(1, cells(left) + cells(right))
    middle = round(max(caption.start + 0.02, min(caption.end - 0.02,
                   caption.start + (caption.end - caption.start) * ratio)), 3)
    if not caption.start < middle < caption.end:
        raise ValueError("자막 시간이 너무 짧아 분할할 수 없습니다.")
    return Caption(start=caption.start, end=middle, text=left), Caption(start=middle, end=caption.end, text=right)


def merge_captions(captions: list[Caption]) -> Caption:
    if len(captions) < 2 or any(a.end > b.start for a, b in zip(captions, captions[1:])):
        raise ValueError("시간 순서대로 인접한 자막 두 개 이상을 선택하세요.")
    return Caption(start=captions[0].start, end=captions[-1].end,
                   text=" ".join(" ".join(caption.text.split()) for caption in captions))


def replace_caption_text(captions: list[Caption], old: str, new: str) -> tuple[list[Caption], int]:
    if not old:
        raise ValueError("찾을 문구를 입력하세요.")
    count = sum(caption.text.count(old) for caption in captions)
    return [Caption(start=caption.start, end=caption.end, text=caption.text.replace(old, new))
            for caption in captions], count


class Edit(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    title: str = Field(min_length=1)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    layout: LayoutMode = "auto"
    show_title: bool | None = None  # v0.5.1 edit files
    title_mode: TitleMode | None = None
    title_duration: float | None = Field(None, ge=1, le=180)
    publication_title: str = Field("", max_length=100)
    burn_captions: bool | None = None  # None inherits the common render setting.
    captions: list[Caption]
    options: AutoEdit = Field(default_factory=lambda: AutoEdit(intensity="off", speed=1))

    @model_validator(mode="after")
    def validate_timeline(self):
        if not self.title.strip() or any(char in self.title for char in "\r\n\0"):
            raise ValueError("제목은 한 줄로 입력하세요.")
        if any(char in self.publication_title for char in "<>\r\n\0"):
            raise ValueError("YouTube 게시 제목에 사용할 수 없는 문자가 있습니다.")
        if self.end - self.start < 0.2:
            raise ValueError("종료 시각은 시작 시각보다 0.2초 이상 뒤여야 합니다.")
        if any(left.end > right.start + 0.0001 for left, right in zip(self.captions, self.captions[1:])):
            raise ValueError("자막 시각을 순서대로 배치하고 겹치는 구간을 수정하세요.")
        return self


@dataclass(frozen=True)
class Clip:
    job: Path
    source: Path
    source_hash: str
    source_duration: float
    stem: str
    highlight: Highlight

    @property
    def versions(self) -> Path:
        return self.job / "edits" / self.stem

    def latest(self) -> Path:
        if self.versions.is_dir():
            for directory in sorted(self.versions.glob("v*"), reverse=True):
                if (directory / "edit.json").is_file() and (directory / (self.stem + ".mp4")).is_file():
                    return directory
        return self.job


ARCHIVE_FILE = ".hidden-clips.json"


def hidden_stems(job: Path) -> set[str]:
    """Only visibility is changed; generated files and job reports remain intact."""
    try:
        value = json_read(job / ARCHIVE_FILE)
    except FileNotFoundError:
        return set()
    if not isinstance(value, list) or any(not isinstance(stem, str) or not STEM.fullmatch(stem) for stem in value):
        raise ValueError("제거 목록을 읽을 수 없습니다.")
    return set(value)


def set_hidden(output: Path, clips: list[Clip], hidden: bool) -> None:
    """Atomically change one job's list visibility without touching source or media."""
    if not clips:
        return
    job = clips[0].job
    root = output.resolve()
    if (job.is_symlink() or job.resolve().parent != root
            or any(clip.job != job or not STEM.fullmatch(clip.stem) for clip in clips)):
        raise ValueError("선택한 결과 폴더를 확인하세요.")
    with file_lock(job / ".visibility.lock"):
        current = hidden_stems(job)
        stems = {clip.stem for clip in clips}
        updated = current | stems if hidden else current - stems
        json_write(job / ARCHIVE_FILE, sorted(updated))


def jobs_in(output: Path, *, include_hidden: bool = False) -> list[tuple[Path, list[Clip]]]:
    if not output.is_dir():
        return []
    jobs = []
    for directory in output.iterdir():
        if not directory.is_dir() or directory.name.startswith("."):
            continue
        try:
            report = json_read(directory / "report.json")
            if report["status"] != "completed":
                continue
            source = Path(report["source"])
            duration = float(report["source_media"]["duration"])
            highlights = json_read(directory / "highlights.json")
            # If visibility metadata is damaged, keep the videos visible rather than
            # silently losing access. Mutations still refuse to overwrite bad metadata.
            try:
                hidden = hidden_stems(directory) if not include_hidden else set()
            except (OSError, ValueError):
                hidden = set()
            clips = []
            for item, data in zip(report["clips"], highlights):
                video = next((name for name in item["files"] if name.endswith(".mp4")), "")
                stem = Path(video).stem
                if video == stem + ".mp4" and STEM.fullmatch(stem) and stem not in hidden and (directory / video).is_file():
                    clips.append(Clip(directory, source, report["source_sha256"], duration, stem,
                                      Highlight.model_validate(data)))
            if clips:
                jobs.append((str(report.get("finished_at_utc", "")), directory, clips))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return [(directory, clips) for _, directory, clips in sorted(jobs, reverse=True)]


def parse_time(value: str) -> float:
    match = STAMP.fullmatch(value)
    if not match:
        raise ValueError("올바르지 않은 SRT 시각입니다.")
    h, m, s, ms = map(int, match.groups())
    return h * 3600 + m * 60 + s + ms / 1000


def title_design(brand: Brand, mode: TitleMode | None, duration: float | None = None,
                 legacy: bool | None = None) -> Brand:
    mode = ("timed" if legacy else "off") if mode is None and legacy is not None else mode
    if mode is None:
        return brand
    return brand.model_copy(update={"title_mode": mode, "show_title": mode != "off",
                                    "title_duration": duration if duration is not None else brand.title_duration})


def read_edit(clip: Clip, directory: Path) -> Edit:
    if directory != clip.job:
        data = json_read(directory / "edit.json")
        if "publication_title" not in data:
            data["publication_title"] = data["title"].replace("<", "").replace(">", "")[:100]
        return Edit.model_validate(data)
    highlight = clip.highlight
    source = directory / f"{clip.stem}.source.json"
    if source.is_file():
        data = json_read(source)
        return Edit(title=highlight.title, publication_title=highlight.publication_title, start=highlight.start, end=highlight.end, layout=highlight.layout,
                    captions=data["captions"], options=data["options"])
    captions = []
    path = directory / (clip.stem + ".srt")
    if path.is_file():
        for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
            lines = block.splitlines()
            if len(lines) < 3 or " --> " not in lines[1]:
                continue
            start, end = map(parse_time, lines[1].split(" --> ", 1))
            captions.append(Caption(start=round(start + highlight.start, 3),
                                    end=round(end + highlight.start, 3), text="\n".join(lines[2:])))
    return Edit(title=highlight.title, start=highlight.start, end=highlight.end,
                layout=highlight.layout, captions=captions)


def source_captions(clip: Clip, start: float, end: float, settings: Settings) -> list[Caption]:
    transcript = Transcript.model_validate(json_read(clip.job / "transcript.json"))
    highlight = clip.highlight.model_copy(update={"start": start, "end": end})
    return [Caption(start=round(cue.start + start, 3), end=round(cue.end + start, 3),
                    text="\n".join(cue.lines))
            for cue in cues_for(transcript, highlight, line_capacity(settings.brand))]


def edited_cues(edit: Edit, cap: int) -> list[Cue]:
    cues = []
    for caption in edit.captions:
        start, end = max(caption.start, edit.start), min(caption.end, edit.end)
        if end - start < 0.02:
            continue
        manual = tuple(line.strip() for line in caption.text.splitlines())
        if 1 < len(manual) <= 2 and all(line and cells(line) <= cap for line in manual):
            cues.append(Cue(start - edit.start, end - edit.start, manual))
            continue
        groups: list[tuple[str, ...]] = []
        current: list[Token] = []
        for value in re.findall(r"\s*\S+", " ".join(caption.text.split())):
            for token in split_long(Token(0, 1, value), cap):
                if current and caption_lines([*current, token], cap) is None:
                    groups.append(caption_lines(current, cap))
                    current = []
                current.append(token)
        if current:
            groups.append(caption_lines(current, cap))
        widths = [cells(" ".join(lines)) for lines in groups]
        elapsed = 0
        for width, lines in zip(widths, groups):
            a = start + (end - start) * elapsed / sum(widths) - edit.start
            elapsed += width
            b = start + (end - start) * elapsed / sum(widths) - edit.start
            if b - a < 0.02:
                raise ValueError("자막 구간을 늘리거나 문장을 여러 자막으로 나누세요.")
            cues.append(Cue(a, b, lines))
    return cues


def render_edit(clip: Clip, edit: Edit, settings: Settings, progress: Progress | None = None) -> Path:
    try:
        return _render_edit(clip, edit, settings, progress)
    except Cancelled:
        json_write(settings.paths.logs / "edits" / f"cancelled-{uuid4().hex}.json", {
            "source": str(clip.source), "clip": clip.stem, "status": "cancelled",
            "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        raise


def _render_edit(clip: Clip, edit: Edit, settings: Settings, progress: Progress | None) -> Path:
    def update(value: int, stage: str) -> None:
        check()
        if progress:
            progress(value, stage)

    update(3, "inspect")
    if not clip.source.is_file():
        raise ValueError("원본 영상이 없어 편집본을 만들 수 없습니다.")
    snapshot = file_snapshot(clip.source)
    if digest_file(clip.source) != clip.source_hash or file_snapshot(clip.source) != snapshot:
        raise ValueError("원본 영상이 달라졌습니다. 먼저 다시 분석하세요.")
    info = probe(clip.source)
    if edit.end > info.duration + 0.001:
        raise ValueError(f"종료 시각은 원본 길이 {info.duration:.3f}초 이내여야 합니다.")
    settings = settings.model_copy(deep=True)
    settings.layout.mode = edit.layout
    if edit.burn_captions is not None:
        settings.render.burn_captions = edit.burn_captions
    settings.brand = title_design(settings.brand, edit.title_mode, edit.title_duration, edit.show_title)
    family = font_name(settings.brand)
    if not family:
        raise ValueError("한글 자막용 폰트를 설치하거나 설정에서 선택하세요.")

    update(12, "layout")
    plan = choose(clip.source, info, edit.start, edit.end, settings.layout)
    highlight = clip.highlight.model_copy(update={"title": edit.title, "start": edit.start,
                                                  "end": edit.end, "layout": plan.mode})
    transcript_file = clip.job / "transcript.json"
    transcript = (Transcript.model_validate(json_read(transcript_file)) if transcript_file.is_file() else None)
    timeline = editing_plan(clip.source, info, highlight, transcript, edit.options)
    clip.versions.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    target = clip.versions / f"v{stamp}-{uuid4().hex[:8]}"
    with file_lock(clip.versions / ".lock"):
        with TemporaryDirectory(prefix=".render-", dir=clip.versions) as temp:
            generated = Path(temp) / "result"
            generated.mkdir()
            captions = timeline.captions(edited_cues(edit, line_capacity(settings.brand)))
            branding = plan_brand(clip.source, edit.start, timeline, captions, settings.brand, settings.render.fps)
            count = write_cues(captions, highlight, generated / clip.stem, settings.brand,
                               settings.render, family, list(settings.whisper.glossary),
                               emphasis=edit.options.emphasis, duration=timeline.duration, offset=branding.offset)
            update(20, "render")
            metadata = render(clip.source, info, highlight, plan, generated, clip.stem, settings,
                              metadata_title=edit.title, timeline=timeline, branding=branding,
                              progress=(lambda value: update(20 + int(76 * value), "render")) if progress else None)
            if file_snapshot(clip.source) != snapshot:
                raise ValueError("렌더링 중 원본 영상이 바뀌었습니다.")
            json_write(generated / "edit.json", edit.model_dump(mode="json"))
            json_write(generated / "report.json", {
                "source": str(clip.source), "source_sha256": clip.source_hash, "subtitle_cues": count,
                "clip": highlight.model_dump(mode="json"), "layout_reason": plan.reason,
                "timeline": timeline.data(),
                "burn_captions": settings.render.burn_captions,
                "verified_output": metadata,
            })
            if (generated / "fonts").exists():
                shutil.rmtree(generated / "fonts")
            with commit():
                os.replace(generated, target)
    if progress:
        progress(100, "done")
    return target
