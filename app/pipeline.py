import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.branding import plan_brand
from app.cancel import Cancelled, check, commit
from app.config import Settings
from app.hardware import Hardware, ollama_profile
from app.external_srt import read_srt, sidecar_for
from app.highlight import discover
from app import review_preferences
from app.layout import choose
from app.local_llm import Ollama
from app.media import probe
from app.renderer import render
from app.subtitle import cues_for, cues_from_tokens, font_name, line_capacity, tokens_for, write_cues
from app.subtitle_review import review_subtitles
from app.transcription import Transcriber, model_identity
from app.timeline import editing_plan
from app.title_candidates import title_candidates
from app.thumbnail import create_thumbnail
from app.validation import (
    Highlight, VIDEO_SUFFIXES, digest_file, file_lock, file_snapshot, json_read, json_write, safe_stem,
)

LOGGER = logging.getLogger(__name__)
PIPELINE_VERSION = 19
Progress = Callable[[int, str], None]


class JobBusy(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def videos_in(path: Path) -> list[Path]:
    return sorted((file for file in path.iterdir() if file.is_file() and not file.name.startswith(".")
                   and file.suffix.lower() in VIDEO_SUFFIXES), key=lambda p: p.name.casefold())


def select_reviewed_candidates(pool: list[Highlight], indices: list[int], limit: int) -> list[Highlight]:
    if (not isinstance(indices, list) or not 1 <= len(indices) <= limit
            or any(type(i) is not int or not 0 <= i < len(pool) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError("잘못된 쇼츠 후보 선택입니다.")
    return [pool[i] for i in indices]


class Pipeline:
    def __init__(self, settings: Settings, hardware: Hardware, progress: Progress | None = None):
        self.settings = settings
        self.hw = hardware
        self.progress = progress
        self.candidate_selector = None
        self.duration_hint = None
        self.asr = Transcriber(settings, hardware, self._speech_progress if progress else None)
        for path in (settings.paths.output, settings.paths.cache, settings.paths.logs):
            path.mkdir(parents=True, exist_ok=True)

    def _update(self, value: int, stage: str) -> None:
        check()
        if self.progress:
            self.progress(value, stage)

    def _speech_progress(self, fraction: float) -> None:
        self._update(8 + int(fraction * 33), "transcribe")

    def _revision(self, srt_hash: str | None = None, srt_mode: str | None = None) -> str:
        data = self.settings.model_dump(mode="json", exclude={"watch"})
        if srt_mode is not None:
            data["whisper"]["srt_mode"] = srt_mode
        model = ollama_profile(self.settings, self.hw)
        data["version"] = PIPELINE_VERSION
        if self.duration_hint:
            data["learned_duration_hint"] = self.duration_hint
        if self.candidate_selector is not None:
            data["manual_candidate_review"] = True
        if srt_hash is not None:
            data["external_srt_sha256"] = srt_hash
        data["whisper_resolved"] = model_identity(self.asr.model)
        uses_ollama = self.settings.highlights.mode != "rules" or self.settings.brand.review_with_ollama
        data["ollama_available"] = (model if uses_ollama
                                    and model in self.hw.ollama_models else None)
        data["brand_assets"] = {str(path): digest_file(path) for path in self.settings.brand.assets()}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]

    def _completed(self, directory: Path, digest: str, revision: str) -> bool:
        try:
            report = json_read(directory / "report.json")
            return (report["source_sha256"] == digest and report["revision"] == revision
                    and report["status"] in ("completed", "no_highlights")
                    and all((directory / name).is_file() for name in ("transcript.json", "highlights.json"))
                    and all((directory / file).stat().st_size > 0
                            for clip in report["clips"] for file in clip["files"]))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def run(self, source: Path, force: bool = False, *, srt_override: Path | str | None = None) -> dict:
        try:
            return self._run(source, force, srt_override)
        except Cancelled:
            report = {"source": str(source), "status": "cancelled", "error": None, "clips": [],
                      "finished_at_utc": utc_now()}
            json_write(self.settings.paths.logs / "jobs" / f"cancelled-{uuid4().hex}.json", report)
            return report

    def _run(self, source: Path, force: bool, srt_override: Path | str | None = None) -> dict:
        self._update(2, "inspect")
        source = source.resolve(strict=True)
        if not source.is_file() or source.suffix.lower() not in VIDEO_SUFFIXES:
            raise ValueError(f"Unsupported video file: {source}")
        folders = self.settings.paths
        if any(source.is_relative_to(folder) for folder in (folders.output, folders.cache, folders.logs)):
            raise ValueError("The source video must be outside the output, cache and log directories")
        snapshot = file_snapshot(source)
        digest = digest_file(source)
        if snapshot != file_snapshot(source):
            raise ValueError("Source changed while hashing. Retry after the copy completes.")
        if self.settings.highlights.mode == "auto" or self.settings.brand.review_with_ollama:
            installed = Ollama(self.settings.highlights.ollama_url).installed()
            self.hw = replace(self.hw, ollama_running=installed is not None, ollama_models=installed or [])
        mode = 'whisper' if srt_override == 'whisper' else self.settings.whisper.srt_mode
        srt = sidecar_for(source, mode, srt_override)
        raw_srt = srt.read_bytes() if srt is not None else None
        srt_hash = hashlib.sha256(raw_srt).hexdigest() if raw_srt is not None else None
        self.duration_hint = (review_preferences.hint(review_preferences.load(folders.cache))
                              if self.settings.highlights.learn_preferences else None)
        revision = self._revision(srt_hash, mode)
        registry = folders.cache / "jobs" / f"{digest}-{revision}.json"
        lock = file_lock(folders.cache / "locks" / f"{digest}.lock")
        try:
            lock.__enter__()
        except OSError as exc:
            raise JobBusy(f"Another process is already working on {source.name}") from exc
        try:
            report = self._locked(source, digest, snapshot, revision, registry, force or self.candidate_selector is not None, srt, raw_srt, mode)
            if report["status"] in ("completed", "no_highlights") and self.progress:
                self.progress(100, "done")
            return report
        finally:
            lock.__exit__(None, None, None)

    def _locked(self, source: Path, digest: str, snapshot: tuple, revision: str,
                registry: Path, force: bool, srt: Path | None = None, raw_srt: bytes | None = None, srt_mode: str | None = None) -> dict:
        folders = self.settings.paths
        base = f"{safe_stem(source)}--{digest[:14]}-{revision[:7]}"
        target = folders.output / base
        if registry.is_file() and not force:
            try:
                existing = folders.output / Path(json_read(registry)["directory"]).name
                if self._completed(existing, digest, revision):
                    return json_read(existing / "report.json") | {"skipped_duplicate": True}
            except (OSError, ValueError, KeyError, TypeError):
                LOGGER.warning("Ignoring invalid job registry: %s", registry)
        if not force and self._completed(target, digest, revision):
            json_write(registry, {"directory": target.name})
            return json_read(target / "report.json") | {"skipped_duplicate": True}

        attempt = uuid4().hex[:10]
        if target.exists():
            target = target.with_name(f"{base}-{attempt}")
        history = folders.logs / "jobs" / f"{base}-{attempt}.json"
        report = {"source": str(source), "source_sha256": digest, "revision": revision,
                  "output": str(target), "started_at_utc": utc_now(), "status": "running",
                  "error": None, "clips": []}
        clock = time.perf_counter()
        json_write(history, report)
        LOGGER.info("Processing %s", source)
        try:
            with TemporaryDirectory(prefix=".render-", dir=folders.output) as temporary:
                staging = Path(temporary)
                generated = staging / "result"
                generated.mkdir()
                self._generate(source, digest, generated, report, srt, raw_srt, srt_mode)
                if srt is not None and srt.read_bytes() != raw_srt:
                    raise ValueError("SRT가 처리 중 변경되었습니다. 다시 분석하세요.")
                if file_snapshot(source) != snapshot or digest_file(source) != digest:
                    raise ValueError("Source changed during processing. Retry after the copy completes.")
                report["status"] = "completed" if report["clips"] else "no_highlights"
                report["elapsed_seconds"] = round(time.perf_counter() - clock, 3)
                report["finished_at_utc"] = utc_now()
                json_write(generated / "report.json", report)
                with commit():
                    os.replace(generated, target)
            json_write(registry, {"directory": target.name})
            if self.settings.highlights.learn_preferences and report["status"] == "completed":
                feedback = report.get("highlights", {}).get("manual_review")
                if feedback:
                    try:
                        pool = [Highlight.model_validate(item) for item in report["highlights"]["candidate_pool"]]
                        review_preferences.record(folders.cache, pool, feedback["selected_indices"],
                                                  feedback["recommended_indices"])
                    except (OSError, ValueError, KeyError) as exc:
                        LOGGER.warning("Unable to save local selection preferences: %s", exc)
        except Cancelled:
            report.update(status="cancelled", error=None, clips=[], output=None, finished_at_utc=utc_now(),
                          elapsed_seconds=round(time.perf_counter() - clock, 3))
        except Exception as exc:
            report["status"] = "failed"
            report["elapsed_seconds"] = round(time.perf_counter() - clock, 3)
            report["finished_at_utc"] = utc_now()
            report["error"] = f"{type(exc).__name__}: {exc}"
            LOGGER.exception("Failed to process %s", source)
        json_write(history, report)
        return report

    def _generate(self, source: Path, digest: str, target: Path, report: dict,
                  srt: Path | None = None, raw_srt: bytes | None = None, srt_mode: str | None = None) -> None:
        info = probe(source)
        report["source_media"] = info.data()
        self._update(8, "external_srt" if raw_srt is not None else "transcribe")
        if raw_srt is not None:
            transcript = read_srt(raw_srt, info.duration, self.settings.whisper.language)
            cached = False
            (target / "external.srt").write_bytes(raw_srt)
        elif (srt_mode or self.settings.whisper.srt_mode) == "required":
            raise ValueError("외부 SRT가 필요합니다. 동일한 이름의 SRT를 넣거나 자막 파일을 직접 연결하세요.")
        else:
            transcript, cached = self.asr.get(source, info, digest)
        json_write(target / "transcript.json", transcript.model_dump(mode="json"))
        report["transcription"] = {"model": transcript.model, "device": transcript.device,
                                   "compute_type": transcript.compute_type, "cache_hit": cached,
                                   "cuda_fallback_reason": transcript.cuda_fallback_reason,
                                   "segment_count": len(transcript.segments),
                                   "timing_source": transcript.timing_source,
                                   "external_srt": str(srt) if srt else None,
                                   "external_srt_sha256": hashlib.sha256(raw_srt).hexdigest() if raw_srt is not None else None}
        self._update(43, "review")
        if raw_srt is not None:
            reviewed, corrections = transcript, []
        else:
            reviewed, corrections = review_subtitles(transcript, self.settings, self.hw)
        report["subtitle_review"] = corrections
        self._update(51, "highlight")
        analysis_started = time.monotonic()
        def analysis_progress(value: int, stage: str) -> None:
            elapsed = int(time.monotonic() - analysis_started)
            self._update(value, f"{stage} · 경과 {elapsed // 60}분 {elapsed % 60:02d}초")
        clips, review = discover(reviewed, self.settings, self.hw, progress=analysis_progress, **({"duration_hint": self.duration_hint} if self.duration_hint else {}))
        if self.candidate_selector is not None:
            pool = [Highlight.model_validate(item) for item in review.get("candidate_pool", [])]
            if pool:
                self._update(53, "candidate_review")
                recommended = [(clip.start, clip.end) for clip in clips]
                defaults = [i for i, clip in enumerate(pool) if (clip.start, clip.end) in recommended]
                limit = min(len(pool), self.settings.highlights.clip_limit or len(pool))
                indices = self.candidate_selector(source, tuple(clip.model_copy(deep=True) for clip in pool), tuple(defaults), limit)
                check()
                if indices is None:
                    raise Cancelled("후보 선택 취소")
                clips = select_reviewed_candidates(pool, indices, limit)
                review["manual_review"] = {"selected_indices": indices, "recommended_indices": defaults}
        report["highlights"] = review | {
            "methods": sorted({clip.method for clip in clips}),
            "reason": None if clips else ("no_speech" if not transcript.segments else "no_qualified_highlights"),
        }
        brand = self.settings.brand
        family = font_name(brand) if clips else None
        if clips and not family:
            raise ValueError("No Korean font found. Install Malgun Gothic or Noto Sans CJK KR, or set brand.font_name.")
        report["subtitle_font"] = family
        for index, clip in enumerate(clips, 1):
            name = f"short_{index:02}"
            self._update(56 + int(40 * (index - 1) / len(clips)), "titles")
            model = ollama_profile(self.settings, self.hw)
            titles = title_candidates(reviewed, clip, self.settings,
                                      model if model in self.hw.ollama_models else None,
                                      use_ai=self.settings.highlights.mode == "auto",
                                      progress=lambda stage: self._update(56 + int(40 * (index - 1) / len(clips)), f"쇼츠 {index}/{len(clips)} · {stage}"))
            json_write(target / f"{name}.titles.json", titles)
            if titles["candidates"]:
                best = titles["candidates"][0]
                clip.title, clip.publication_title = best["screen"], best["publication"]
            self._update(57 + int(40 * (index - 1) / len(clips)), "layout")
            plan = choose(source, info, clip.start, clip.end, self.settings.layout)
            clip.layout = plan.mode
            timeline = editing_plan(source, info, clip, transcript, self.settings.edit)
            capacity = line_capacity(brand)
            source_cues = cues_for(reviewed, clip, capacity)
            captions = (timeline.captions(source_cues) if raw_srt is not None else
                        cues_from_tokens(timeline.tokens(tokens_for(reviewed, clip)), capacity, timeline.duration))
            branding = plan_brand(source, clip.start, timeline, captions, brand, self.settings.render.fps)
            count = write_cues(captions, clip, target / name, brand, self.settings.render,
                               family, list(self.settings.whisper.glossary), emphasis=self.settings.edit.emphasis,
                               duration=timeline.duration, offset=branding.offset)
            json_write(target / f"{name}.source.json", {
                "options": self.settings.edit.model_dump(), "timeline": timeline.data(),
                "branding": branding.data(brand),
                "captions": [{"start": round(cue.start + clip.start, 3), "end": round(cue.end + clip.start, 3),
                              "text": "\n".join(cue.lines)} for cue in source_cues],
            })
            def encoding(fraction: float) -> None:
                self._update(57 + int(40 * (index - 1 + fraction) / len(clips)), "render")

            if self.progress:
                encoding(0)
            metadata = render(source, info, clip, plan, target, name, self.settings,
                              progress=encoding if self.progress else None, timeline=timeline, branding=branding)
            thumbnail = None
            try:
                thumbnail = create_thumbnail(source, clip.start + (clip.end - clip.start) * .35,
                                             clip.title, target / f"{name}.thumbnail.png", brand, family)
            except Cancelled:
                raise
            except Exception as exc:
                LOGGER.warning("Thumbnail generation failed: %s", exc)
            report["clips"].append({
                "thumbnail": thumbnail,
                "title": clip.title, "publication_title": clip.publication_title, "title_method": titles["method"],
                "title_fallback_reason": titles["fallback_reason"], "summary": clip.summary, "start": clip.start, "end": clip.end, "duration": branding.duration,
                "files": [name + suffix for suffix in (".mp4", ".srt", ".ass", ".source.json", ".titles.json")],
                "subtitle_cues": count, "layout": plan.mode, "layout_reason": plan.reason,
                "timeline": timeline.data(),
                "verified_output": metadata,
            })
        json_write(target / "highlights.json", [clip.model_dump(mode="json") for clip in clips])
        fonts = target / "fonts"
        if fonts.exists():
            shutil.rmtree(fonts)
