import subprocess
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from app.cancel import check
from app.media import Media, MediaError, run_process

SAMPLE_RATE = 2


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
        faces = self.observations
        if len(faces) < max(3, self.frame_count * 0.65) or self.crowded_frames >= self.frame_count * 0.12:
            return False
        if faces[0].time > 1.5 or (self.frame_count - 1) / SAMPLE_RATE - faces[-1].time > 1.5:
            return False
        return all(b.time - a.time <= 2 and consistent(a, b) for a, b in zip(faces, faces[1:]))


def consistent(first: Face, last: Face) -> bool:
    dt = last.time - first.time
    return (abs(first.x - last.x) <= max(first.width, last.width, 0.06) + 0.11 * dt
            and abs(first.y - last.y) <= max(first.height, last.height, 0.07) + 0.10 * dt
            and 0.57 <= first.height / last.height <= 1.75)


def scan_faces(source: Path, info: Media, start: float, end: float) -> Scan:
    import cv2
    import numpy as np

    width, height = info.display_size
    scale = min(1, 512 / max(width, height))
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-ss", f"{start:.6f}", "-i", str(source),
           "-t", f"{end - start:.6f}", "-map", f"0:{info.video_index}", "-an",
           "-filter_threads", "1", "-vf", f"fps={SAMPLE_RATE},scale={w}:{h},format=gray",
           "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
    try:
        result = run_process(cmd, timeout=120)
        result.check_returncode()
        raw = result.stdout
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
        check()
        try:
            faces = detector.detectMultiScale(cv2.equalizeHist(frame), scaleFactor=1.12, minNeighbors=5,
                                              minSize=(18, 18))
        except cv2.error as exc:
            raise MediaError(f"OpenCV face detection failed: {exc}") from exc
        if len(faces) != 1:
            crowd += int(len(faces) > 1)
            continue
        x, y, fw, fh = faces[0]
        observations.append(Face(index / SAMPLE_RATE, (x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h))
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
            dx, dy = x - previous_x, y - previous_y
            x = previous_x + (max(-limit, min(limit, dx * 0.48)) if abs(dx) > 0.008 else 0)
            y = previous_y + (max(-limit, min(limit, dy * 0.48)) if abs(dy) > 0.008 else 0)
        output.append((face.time, x, y))
    # Keep a one-second path. FFmpeg interpolates between these points each frame.
    return output[::2] + ([] if len(output) % 2 else output[-1:])
