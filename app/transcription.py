import hashlib
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from app.cancel import check, current
from app.config import ROOT, Settings
from app.cuda import CudaStatus
from app.hardware import Hardware, whisper_profile
from app.media import Media, extract_audio, stream_command
from app.validation import Segment, Transcript, Word, digest_file, json_read, json_write, number

LOGGER = logging.getLogger(__name__)
CACHE_VERSION = 2
LEGACY_OPTIONS = {"vad_threshold": 0.5, "vad_speech_pad_ms": 400,
                  "condition_on_previous_text": True, "glossary": []}


def prepare_model(model: str, directory: Path) -> str:
    from faster_whisper.utils import download_model
    from huggingface_hub.errors import LocalEntryNotFoundError

    path = Path(model)
    if path.is_absolute() or path.is_dir():
        for filename in ("model.bin", "config.json", "tokenizer.json"):
            if not (path / filename).is_file():
                raise ValueError(f"Local Faster-Whisper model is missing {filename} in {path}")
        return str(path)
    directory.mkdir(parents=True, exist_ok=True)
    options = {"cache_dir": str(directory), "use_auth_token": False}
    try:
        cached = download_model(model, local_files_only=True, **options)
        if all((Path(cached) / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
            return cached
    except LocalEntryNotFoundError:
        pass
    return download_model(model, **options)


def model_identity(model: str) -> str:
    model_bin = Path(model) / "model.bin"
    if not model_bin.is_file():
        return model
    # Include adjacent tokenizer files so a changed vocabulary invalidates old transcripts.
    entries = [(file.name, file.stat().st_size, file.stat().st_mtime_ns)
               for file in sorted(model_bin.parent.iterdir()) if file.is_file()]
    return f"{model}:{entries!r}"


class Transcriber:
    def __init__(self, settings: Settings, hardware: Hardware, progress: Callable[[float], None] | None = None):
        self.settings = settings
        self.hardware = hardware
        self.engine = None
        self.progress = progress
        self.model, self.device, self.compute = whisper_profile(settings, hardware)
        self.cuda_fallback_reason = (
            hardware.cuda.detail if settings.whisper.device == "cuda" and self.device == "cpu" else None
        )

    def _infer(self, wav: Path, duration: float, model_dir: str) -> Transcript:
        from faster_whisper import WhisperModel

        if self.engine is None:
            self.engine = WhisperModel(
                model_dir, device=self.device,
                compute_type=self.compute, local_files_only=True,
                cpu_threads=self.settings.whisper.cpu_threads or min(8, self.hardware.logical_cpus),
            )
        conf = self.settings.whisper
        stream, info = self.engine.transcribe(
            str(wav), language=conf.language, beam_size=conf.beam_size, word_timestamps=True,
            condition_on_previous_text=conf.condition_on_previous_text,
            hotwords=", ".join(conf.glossary) or None,
            vad_filter=True, vad_parameters={
                "threshold": conf.vad_threshold,
                "min_silence_duration_ms": conf.vad_min_silence_ms,
                "speech_pad_ms": conf.vad_speech_pad_ms,
            },
        )
        segments = []
        for raw in stream:
            check()
            start, end = max(0, number(raw.start)), min(duration, number(raw.end))
            if end <= start or not raw.text.strip():
                continue
            words = []
            for word in raw.words or []:
                a, b = max(start, number(word.start, start)), min(end, number(word.end, end))
                if b > a and word.word.strip():
                    words.append(Word(start=a, end=b, text=word.word, probability=min(1, max(0, word.probability))))
            segments.append(Segment(start=start, end=end, text=raw.text.strip(), words=words,
                                    avg_logprob=number(raw.avg_logprob),
                                    no_speech_prob=min(1, max(0, raw.no_speech_prob))))
            if self.progress:
                self.progress(min(1.0, end / duration))
        return Transcript(language=info.language, language_probability=info.language_probability,
                          model=self.model, device=self.device, compute_type=self.compute,
                          cuda_fallback_reason=self.cuda_fallback_reason,
                          source_duration=duration, duration_after_vad=info.duration_after_vad,
                          segments=segments)

    def _compute(self, wav: Path, duration: float) -> Transcript:
        model_dir = prepare_model(self.model, self.settings.paths.models) if self.engine is None else ""
        try:
            return self._infer(wav, duration, model_dir)
        except (RuntimeError, OSError) as exc:
            if self.device == "cpu":
                raise
            self.cuda_fallback_reason = f"{type(exc).__name__}: {exc}"
            LOGGER.warning("CUDA Whisper failed. Retrying with CPU int8: %s", self.cuda_fallback_reason)
            self.device, self.compute = "cpu", "int8"
            self.engine = None
        finally:
            if self.device == "cuda":
                self.engine = None
        return self._infer(wav, duration, model_dir)

    def _isolated(self, wav: Path, duration: float) -> Transcript:
        request, result = wav.with_name("request.json"), wav.with_name("result.json")
        json_write(request, {"settings": self.settings.model_dump(mode="json"), "hardware": self.hardware.data(),
                             "profile": [self.model, self.device, self.compute, self.cuda_fallback_reason],
                             "duration": duration})
        executable = Path(sys.executable)
        if executable.name.lower() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        stream_command([str(executable), "-X", "utf8", "-m", "app.transcription", str(request), str(wav), str(result)],
                       ROOT, 1, self.progress or (lambda _: None))
        transcript = Transcript.model_validate(json_read(result))
        self.device, self.compute = transcript.device, transcript.compute_type
        self.cuda_fallback_reason = transcript.cuda_fallback_reason
        return transcript

    def get(self, source: Path, info: Media, source_hash: str) -> tuple[Transcript, bool]:
        options = self.settings.whisper.model_dump(mode="json", exclude={"device", "cpu_threads", "srt_mode"})
        # Aliases affect subtitle review only. Reuse v1 caches when the inference options are equivalent.
        options["glossary"] = list(options["glossary"])
        if all(options[name] == value for name, value in LEGACY_OPTIONS.items()):
            key_options = {name: value for name, value in options.items() if name not in LEGACY_OPTIONS}
            version = 1
        else:
            key_options = options
            version = CACHE_VERSION
        key = {
            "version": version, "model": model_identity(self.model), "whisper": key_options,
            "audio_stream": info.audio_index,
        }
        revision = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]
        cache = self.settings.paths.cache / "transcripts" / source_hash / f"{revision}.json"
        if cache.is_file():
            try:
                return Transcript.model_validate(json_read(cache)), True
            except (ValueError, OSError):
                LOGGER.warning("Ignoring unreadable transcript cache: %s", cache)
        if info.audio_index is None:
            return Transcript(language=self.settings.whisper.language, language_probability=0,
                              model="none", device="none", compute_type="none", source_duration=info.duration,
                              duration_after_vad=0, segments=[]), False
        cache.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="audio-", dir=cache.parent) as temporary:
            wav = Path(temporary) / "speech.wav"
            extract_audio(source, wav, info)
            result = (self._isolated(wav, info.duration) if current.get() else self._compute(wav, info.duration))
        if digest_file(source) != source_hash:
            raise RuntimeError("Source changed during transcription. Retry after the copy is complete.")
        check()
        json_write(cache, result.model_dump(mode="json"))
        return result, False


if __name__ == "__main__":
    request, wav, output = map(Path, sys.argv[1:])
    data = json_read(request)
    hardware = data["hardware"]
    hardware["cuda"] = CudaStatus(**hardware["cuda"])
    worker = Transcriber(Settings.model_validate(data["settings"]), Hardware(**hardware),
                         lambda fraction: print(f"out_time_us={int(fraction * 1_000_000)}", flush=True))
    worker.model, worker.device, worker.compute, worker.cuda_fallback_reason = data["profile"]
    json_write(output, worker._compute(wav, data["duration"]).model_dump(mode="json"))
