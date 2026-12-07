import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from app.media import Media, MediaError

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Face:
    time: float
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Scan:
    observations: list[Face]
    frame_count: int
    crowded_frames: int

    @property
    def stable(self) -> bool:
        return (self.frame_count > 0 and len(self.observations) >= max(3, self.frame_count * 0.60)
                and self.crowded_frames < self.frame_count * 0.16
                and max((b.time - a.time for a, b in zip(self.observations, self.observations[1:])),
                        default=0) <= 3)


def scan_faces(source: Path, info: Media, start: float, end: float) -> Scan:
    import cv2
    import numpy as np

    width, height = info.display_size
    scale = min(1, 512 / max(width, height))
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    rate = 2
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", f"{start:.6f}", "-i", str(source),
           "-t", f"{end - start:.6f}", "-map", f"0:{info.video_index}", "-an",
           "-filter_threads", "1", "-vf", f"fps={rate},scale={w}:{h},format=gray",
           "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=120, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise MediaError(f"Could not decode frames for face detection: {exc}") from exc
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if detector.empty():
        raise RuntimeError("OpenCV frontal face classifier is missing")
    cv2.setNumThreads(1)
    crowd = 0
    observations = []
    count = len(raw) // (w * h)
    for index, frame in enumerate(np.frombuffer(raw[:count * w * h], dtype=np.uint8).reshape(-1, h, w)):
        faces = detector.detectMultiScale(cv2.equalizeHist(frame), scaleFactor=1.12, minNeighbors=5,
                                          minSize=(22, 22))
        if len(faces) != 1:
            crowd += int(len(faces) > 1)
            continue
        x, y, fw, fh = faces[0]
        observations.append(Face(index / rate, (x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h))
    return Scan(observations, count, crowd)


def stabilized_points(faces: list[Face]) -> list[tuple[float, float, float]]:
    if not faces:
        return []
    output = []
    for index, face in enumerate(faces):
        neighbors = faces[max(0, index - 2):index + 3]
        x, y = median(point.x for point in neighbors), median(point.y for point in neighbors)
        if output:
            previous_time, previous_x, previous_y = output[-1]
            limit = min(0.14, max(0.018, (face.time - previous_time) * 0.10))
            x = previous_x + max(-limit, min(limit, (x - previous_x) * 0.48))
            y = previous_y + max(-limit, min(limit, (y - previous_y) * 0.48))
        output.append((face.time, x, y))
    # Keep a one-second path. FFmpeg interpolates between these points each frame.
    return output[::2] + ([] if len(output) % 2 else output[-1:])
