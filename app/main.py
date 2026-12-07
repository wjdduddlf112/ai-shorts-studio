import argparse
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from app.config import ROOT, load_settings
from app.hardware import inspect, ollama_profile, whisper_profile
from app.pipeline import Pipeline, videos_in
from app.subtitle import font_name
from app.transcription import prepare_model
from app.watcher import Watcher

LOGGER = logging.getLogger(__name__)


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(description="AI Shorts Studio")
    cli.add_argument("--config", type=Path, default=ROOT / "config" / "default.yaml")
    cli.add_argument("--brand", type=Path, default=ROOT / "config" / "brand.yaml")
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Inspect hardware, FFmpeg, fonts and local models")
    sub.add_parser("prepare", help="Download or verify the selected Faster-Whisper model")
    process = sub.add_parser("process", help="Process a video or all videos directly inside a folder")
    process.add_argument("input", type=Path)
    process.add_argument("--force", action="store_true", help="Generate a new result and reuse cached transcription")
    watch = sub.add_parser("watch", help="Wait for stable videos in the configured input folder")
    watch.add_argument("--once", action="store_true", help="Process the startup batch, then exit")
    return cli


def emit(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def main(argv=None) -> int:
    if os.name == "nt" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = load_settings(args.config, args.brand)
        hardware = inspect(ROOT, settings.highlights.ollama_url)
        model, device, compute = whisper_profile(settings, hardware)
        if args.command == "doctor":
            info = hardware.data()
            info.update(whisper={"model": model, "device": device, "compute_type": compute},
                        suggested_ollama_model=ollama_profile(settings, hardware),
                        ollama_url=settings.highlights.ollama_url,
                        ffmpeg_path=shutil.which("ffmpeg"), ffprobe_path=shutil.which("ffprobe"),
                        korean_font=font_name(settings.brand))
            emit(info)
            return int(not all((hardware.ffmpeg, hardware.ffprobe, hardware.libass, hardware.libx264)))
        if args.command == "prepare":
            emit({"model": model, "path": prepare_model(model, settings.paths.models)})
            return 0
        if not all((hardware.ffmpeg, hardware.ffprobe, hardware.libass, hardware.libx264)):
            raise ValueError("FFmpeg and FFprobe must be on PATH with the ass filter and libx264 encoder")
        settings.paths.logs.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(settings.paths.logs / "studio.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(handler)
        pipeline = Pipeline(settings, hardware)
        if args.command == "watch":
            return Watcher(pipeline).run(args.once)
        work = videos_in(args.input) if args.input.is_dir() else [args.input]
        if not work:
            raise ValueError(f"No supported video files in {args.input}")
        reports = []
        for source in work:
            try:
                reports.append(pipeline.run(source, args.force))
            except (OSError, RuntimeError, ValueError) as exc:
                LOGGER.error("Could not process %s: %s", source, exc)
                reports.append({"source": str(source), "status": "failed", "error": str(exc)})
        emit(reports if args.input.is_dir() else reports[0])
        return int(any(report["status"] == "failed" for report in reports))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        LOGGER.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
