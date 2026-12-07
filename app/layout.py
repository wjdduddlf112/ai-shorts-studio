import logging
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from app.config import Layout, Region
from app.face_tracking import Scan, scan_faces, stabilized_points
from app.media import Media, MediaError
from app.validation import SCREEN

LOGGER = logging.getLogger(__name__)
FULL = Region(x=0, y=0, width=1, height=1)


@dataclass(frozen=True)
class LayoutPlan:
    mode: SCREEN
    reason: str
    points: list[tuple[float, float, float]] = field(default_factory=list)
    pip: Region | None = None
    slides: Region | None = None


def presentation_region(scan: Scan) -> Region | None:
    if not scan.stable:
        return None
    faces = scan.observations
    x, y = median(f.x for f in faces), median(f.y for f in faces)
    w, h = median(f.width for f in faces), median(f.height for f in faces)
    if not (x < 0.18 or x > 0.82) or not (y < 0.24 or y > 0.76) or w > 0.14 or h > 0.26:
        return None
    if any(abs(f.x - x) > 0.07 or abs(f.y - y) > 0.09 for f in faces):
        return None
    left = max(0, min(f.x - 1.35 * f.width for f in faces))
    right = min(1, max(f.x + 1.35 * f.width for f in faces))
    top = max(0, min(f.y - f.height for f in faces))
    bottom = min(1, max(f.y + 1.5 * f.height for f in faces))
    horizontal = left if x > 0.5 else 1 - right
    vertical = top if y > 0.5 else 1 - bottom
    if max(horizontal, vertical) < 0.76 or (right - left) * (bottom - top) > 0.14:
        return None
    return Region(x=left, y=top, width=right - left, height=bottom - top)


def choose(source: Path, info: Media, start: float, end: float, settings: Layout) -> LayoutPlan:
    fit = LayoutPlan("original_fit", "No stable foreground region for the entire clip")
    if settings.mode == "original_fit":
        return LayoutPlan("original_fit", "Configured layout")
    if settings.mode in ("auto", "presentation") and settings.pip_region:
        return LayoutPlan("presentation", "Configured PIP and slide regions",
                          pip=settings.pip_region, slides=settings.slides_region or FULL)
    try:
        scan = scan_faces(source, info, start, end)
    except (MediaError, RuntimeError, ImportError) as exc:
        LOGGER.warning("Face detection unavailable. Using original fit: %s", exc)
        return LayoutPlan("original_fit", f"Face detection unavailable: {exc}")
    if not scan.stable:
        return fit
    w, h = info.display_size
    if settings.mode in ("auto", "presentation") and w > h:
        pip = presentation_region(scan)
        if pip:
            return LayoutPlan("presentation", "Stable corner face with the complete source kept above it",
                              pip=pip, slides=settings.slides_region or FULL)
    faces = scan.observations
    if settings.mode == "face_focus" or (
        settings.mode == "auto" and 0.26 <= median(f.x for f in faces) <= 0.74
        and median(f.height for f in faces) >= 0.24
        # Leave ample space beside the face inside the portrait crop.
        and median(f.width for f in faces) < min(1, h * 9 / (16 * w)) * 0.72
    ):
        return LayoutPlan("face_focus", "Stable dominant face", stabilized_points(faces))
    return fit
