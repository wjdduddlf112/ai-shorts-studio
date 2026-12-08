import json
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryFile
from threading import Thread

from app.cancel import check, current
from app.validation import number

NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def command(args: list[str], cwd: Path | None = None, timeout: float | None = None, *,
            stderr: bool = False) -> str:
    result = run_process(args, cwd=cwd, timeout=timeout, encoding="utf-8", errors="replace")
    return media_output(args[0], result.returncode, result.stdout, result.stderr, stderr)


def run_process(args, cwd=None, timeout=None, **options):
    try:
        check()
        options = {"cwd": cwd, "creationflags": NO_CONSOLE, **options}
        if not current.get():
            return subprocess.run(args, capture_output=True, timeout=timeout, **options)
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as child:
            deadline = time.monotonic() + timeout if timeout is not None else None
            try:
                while True:
                    check()
                    allowance = min(0.15, deadline - time.monotonic()) if deadline is not None else 0.15
                    if allowance <= 0:
                        raise subprocess.TimeoutExpired(args, timeout)
                    try:
                        stdout, errors = child.communicate(timeout=allowance)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            except BaseException:
                stop_process(child)
                raise
            check()
            return subprocess.CompletedProcess(args, child.returncode, stdout, errors)
    except FileNotFoundError as exc:
        raise MediaError(f"{args[0]} is missing from PATH") from exc


def media_output(program, code, stdout, stderr, want_errors):
    if code:
        raise MediaError(f"{program} exited {code}: {stderr.strip()[-3500:]}")
    return stderr if want_errors else stdout


def stop_process(child):
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def encode_with_progress(args: list[str], directory: Path, duration: float,
                         update: Callable[[float], None]) -> None:
    args = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    stream_command(args, directory, duration, update)


def stream_command(args: list[str], directory: Path, duration: float,
                   update: Callable[[float], None]) -> None:
    check()
    interactive = current.get() is not None and Path(args[0]).stem.lower() == "ffmpeg"
    if interactive:
        args = [item for item in args if item != "-nostdin"]
    with TemporaryFile() as errors:
        try:
            child = subprocess.Popen(args, cwd=directory, stdin=subprocess.PIPE if interactive else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=errors,
                                     encoding="utf-8", errors="replace", creationflags=NO_CONSOLE)
        except FileNotFoundError as exc:
            raise MediaError(f"{args[0]} is missing from PATH") from exc
        lines = Queue()

        def read_lines():
            try:
                for line in child.stdout:
                    lines.put(line)
            finally:
                lines.put(None)

        reader = Thread(target=read_lines, daemon=True)
        reader.start()
        with child:
            reported = 0
            try:
                while True:
                    check()
                    try:
                        line = lines.get(timeout=0.15)
                    except Empty:
                        continue
                    if line is None:
                        break
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us":
                        step = min(99, int(max(0, number(value)) / duration / 10000))
                        if step > reported:
                            reported = step
                            update(step / 100)
                while child.poll() is None:
                    check()
                    time.sleep(0.05)
            except BaseException:
                if interactive and child.poll() is None:
                    try:
                        child.stdin.write("q\n")
                        child.stdin.flush()
                        child.wait(timeout=1.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                stop_process(child)
                raise
            finally:
                reader.join()
        check()
        if child.returncode:
            errors.seek(max(0, errors.seek(0, 2) - 3500))
            media_output(args[0], child.returncode, "", errors.read().decode("utf-8", "replace"), False)


def fps_of(value: str) -> float:
    try:
        return float(Fraction(value))
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return 0.0


@dataclass(frozen=True)
class Media:
    duration: float
    width: int
    height: int
    fps: float
    nominal_fps: float
    codec: str
    pixel_format: str
    aspect_ratio: str
    sample_aspect: float
    rotation: int
    video_index: int
    audio_streams: list[dict]
    format: str
    video_bitrate: int | None = None
    file_bitrate: int | None = None
    file_size_bytes: int | None = None

    @property
    def audio_index(self) -> int | None:
        default = next((item for item in self.audio_streams if item.get("disposition", {}).get("default")), None)
        stream = default or next(iter(self.audio_streams), None)
        return stream["index"] if stream else None

    @property
    def display_size(self) -> tuple[int, int]:
        width, height = self.width, self.height
        if self.rotation % 180:
            width, height = height, width
        return max(2, round(width * self.sample_aspect / 2) * 2), max(2, round(height / 2) * 2)

    def data(self) -> dict:
        return asdict(self) | {"selected_audio_index": self.audio_index, "display_size": self.display_size}


def probe(path: Path) -> Media:
    raw = json.loads(command(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                              "-of", "json", str(path)], timeout=45))
    streams = raw.get("streams", [])
    video = next((stream for stream in streams if stream["codec_type"] == "video"
                  and not stream.get("disposition", {}).get("attached_pic")), None)
    if not video or not video.get("width") or not video.get("height"):
        raise MediaError("No usable video stream")
    details = raw.get("format", {})
    video_start = number(video.get("start_time")) - number(details.get("start_time"))
    duration = number(video.get("duration")) or number(details.get("duration")) - max(0, video_start)
    if duration <= 0:
        raise MediaError("Could not determine video duration")
    rotation = next((item.get("rotation", 0) for item in video.get("side_data_list", [])
                     if item.get("side_data_type") == "Display Matrix"), video.get("tags", {}).get("rotate", 0))
    rotation = int(number(rotation))
    pixel_aspect = fps_of((video.get("sample_aspect_ratio") or "").replace(":", "/")) or 1.0
    if rotation % 180:
        pixel_aspect = 1 / pixel_aspect
    media = Media(
        duration=duration, width=video["width"], height=video["height"],
        fps=fps_of(video.get("avg_frame_rate", "")) or fps_of(video.get("r_frame_rate", "")),
        nominal_fps=fps_of(video.get("r_frame_rate", "")),
        codec=video.get("codec_name", ""), pixel_format=video.get("pix_fmt", ""),
        aspect_ratio="", sample_aspect=pixel_aspect, rotation=rotation, video_index=video["index"],
        audio_streams=[item for item in streams if item["codec_type"] == "audio"],
        format=details.get("format_name", ""),
        video_bitrate=int(number(video.get("bit_rate"))) or None,
        file_bitrate=int(number(details.get("bit_rate"))) or None,
        file_size_bytes=int(number(details.get("size"))) or None,
    )
    aspect = Fraction(*media.display_size)
    return replace(media, aspect_ratio=f"{aspect.numerator}:{aspect.denominator}")


def extract_audio(source: Path, output: Path, info: Media) -> None:
    command(["ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", "-start_at_zero", "-i", str(source),
             "-map", f"0:{info.audio_index}", "-vn", "-af", "aresample=async=1:first_pts=0",
             "-t", str(info.duration), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output)])
