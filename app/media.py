import json
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryFile

from app.validation import number

NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def command(args: list[str], cwd: Path | None = None, timeout: float | None = None, *,
            stderr: bool = False) -> str:
    try:
        result = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8",
                                errors="replace", timeout=timeout, check=False, creationflags=NO_CONSOLE)
    except FileNotFoundError as exc:
        raise MediaError(f"{args[0]} is missing from PATH") from exc
    if result.returncode:
        raise MediaError(f"{args[0]} exited {result.returncode}: {result.stderr.strip()[-3500:]}")
    return result.stderr if stderr else result.stdout


def encode_with_progress(args: list[str], directory: Path, duration: float,
                         update: Callable[[float], None]) -> None:
    args = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    with TemporaryFile() as errors:
        try:
            child = subprocess.Popen(args, cwd=directory, stdout=subprocess.PIPE, stderr=errors,
                                     encoding="utf-8", errors="replace", creationflags=NO_CONSOLE)
        except FileNotFoundError as exc:
            raise MediaError(f"{args[0]} is missing from PATH") from exc
        with child:
            reported = 0
            try:
                for line in child.stdout:
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us":
                        step = min(99, int(max(0, number(value)) / duration / 10000))
                        if step > reported:
                            reported = step
                            update(step / 100)
            except BaseException:
                child.kill()
                raise
        if child.returncode:
            errors.seek(max(0, errors.seek(0, 2) - 3500))
            raise MediaError(f"{args[0]} exited {child.returncode}: {errors.read().decode('utf-8', 'replace')}")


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
    )
    aspect = Fraction(*media.display_size)
    return replace(media, aspect_ratio=f"{aspect.numerator}:{aspect.denominator}")


def extract_audio(source: Path, output: Path, info: Media) -> None:
    command(["ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", "-start_at_zero", "-i", str(source),
             "-map", f"0:{info.audio_index}", "-vn", "-af", "aresample=async=1:first_pts=0",
             "-t", str(info.duration), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output)])
