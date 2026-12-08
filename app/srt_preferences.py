"""Persist only explicit per-video subtitle choices; never modify source files."""
import json
from pathlib import Path

from app.validation import file_snapshot

KEY = "video-srt-links-v1"


def source_version(source: Path) -> tuple[int, int]:
    # File identity is path + size + modification time, not a full content hash.
    # Avoid reading potentially multi-gigabyte originals on the GUI thread.
    return file_snapshot(source)[2:]


def load_links(raw: str) -> tuple[dict[Path, Path | str], dict[Path, tuple[int, int]]]:
    links = {}
    versions = {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return links, versions
    if not isinstance(data, dict):
        return links, versions
    for source, value in data.items():
        if not isinstance(value, dict) or not isinstance(source, str):
            continue
        override = value.get("override")
        version = value.get("source_version")
        if (not Path(source).is_absolute() or not isinstance(override, str)
                or not isinstance(version, list) or len(version) != 2
                or any(type(item) is not int for item in version)):
            continue
        if override != "whisper" and (not Path(override).is_absolute() or Path(override).suffix.lower() != ".srt"):
            continue
        path = Path(source)
        links[path] = "whisper" if override == "whisper" else Path(override)
        versions[path] = tuple(version)
    return links, versions


def dump_links(links: dict[Path, Path | str], versions: dict[Path, tuple[int, int]]) -> str:
    return json.dumps({str(source): {"override": str(override), "source_version": versions[source]}
                       for source, override in links.items()}, ensure_ascii=False, sort_keys=True)


def needs_relink(source: Path, versions: dict[Path, tuple[int, int]]) -> bool:
    if source not in versions:
        return False
    try:
        return source_version(source) != versions[source]
    except OSError:
        return True
