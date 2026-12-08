"""Fixed reference-pixel geometry shared by preview and output ASS."""

import unicodedata
from dataclasses import dataclass

from app.config import Brand

TITLE_BOTTOM = 900
MODES = {"full": "본편 전체 표시", "timed": "지정 시간 동안 표시", "off": "표시 안 함"}
ALIGNMENT = {"left": (7, "왼쪽"), "center": (8, "가운데"), "right": (9, "오른쪽")}


@dataclass(frozen=True)
class TitleLayout:
    lines: tuple[str, ...]
    size: int
    x: float
    top: int
    spacing: float
    align: int
    outline: float


def width(text: str) -> float:
    return sum(0 if unicodedata.combining(char) or char == "\u200d" else
               0.36 if char.isspace() else 1.09 if unicodedata.east_asian_width(char) in ("W", "F") else
               1.10 if char in "MW@%" else 0.85 for char in text)


def wrap(text: str, capacity: float) -> tuple[str, ...]:
    lines = []
    remaining = " ".join(text.split())
    while remaining:
        end = 0
        for index in range(1, len(remaining) + 1):
            if width(remaining[:index]) > capacity:
                break
            end = index
        if not end:
            return ()
        if end < len(remaining) and remaining[end] != " ":
            boundary = remaining.rfind(" ", 0, end)
            if boundary > 0:
                end = boundary
            while end < len(remaining) and unicodedata.combining(remaining[end]):
                end += 1
        lines.append(remaining[:end].strip())
        if len(lines) == 4:
            break
        remaining = remaining[end:].lstrip()
    return tuple(lines)


def title_layout(text: str, brand: Brand) -> TitleLayout:
    outline = brand.title_outline_width if brand.title_outline_width is not None else brand.outline_width
    left = brand.title_margin_left + outline + 4
    right = 1080 - brand.title_margin_right - outline - 4
    align, _ = ALIGNMENT[brand.title_alignment]
    x = {7: left, 8: (left + right) / 2, 9: right}[align]
    size = brand.title_size
    # A bounded search keeps even a long, unbroken Korean title responsive while editing.
    low, high = (20 if brand.title_auto_fit else size), size
    best = None
    while low <= high:
        candidate = (low + high) // 2
        lines = wrap(text, (right - left) / candidate)
        line_height = candidate * 1.18
        spacing = line_height + brand.title_line_spacing
        if (lines and len(lines) <= 3 and brand.title_margin_top + outline + line_height
                + (len(lines) - 1) * spacing <= TITLE_BOTTOM):
            best = TitleLayout(lines, candidate, x, brand.title_margin_top, spacing, align, outline)
            low = candidate + 1
        else:
            high = candidate - 1
    if best is None:
        raise ValueError("타이틀이 상단 안전 영역에 들어가지 않습니다. 자동 맞춤을 켜거나 크기·여백·위치를 조정하세요.")
    return best
