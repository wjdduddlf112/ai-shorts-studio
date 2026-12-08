import ctypes
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.pipeline import JobBusy, Pipeline, videos_in
from app.cancel import Cancelled, current
from app.validation import file_snapshot, json_read, json_write

LOGGER = logging.getLogger(__name__)


def readable_without_writer(path: Path) -> bool:
    if os.name != "nt":
        return True
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    # Share reads and deletes, but refuse existing or concurrent writer handles during this probe.
    handle = create(str(path), 0x80000000, 0x1 | 0x4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        return False
    close(handle)
    return True


@dataclass
class Observed:
    snapshot: tuple
    unchanged_since: float
    attempted: bool = False


class Watcher:
    def __init__(self, pipeline: Pipeline):
        self.pipeline = pipeline
        self.input = pipeline.settings.paths.input
        self.conf = pipeline.settings.watch
        self.observed: dict[Path, Observed] = {}
        self.suppression_file = pipeline.settings.paths.cache / "watch-cancelled.json"
        try:
            self.suppressed = json_read(self.suppression_file)
            if not isinstance(self.suppressed, dict):
                self.suppressed = {}
        except (OSError, ValueError):
            self.suppressed = {}

    def poll(self, paths: list[Path], now: float, on_source: Callable[[Path], None] | None = None) -> list[dict]:
        self.observed = {path: self.observed[path] for path in paths if path in self.observed}
        reports = []
        signal = current.get()
        for path in paths:
            if signal and signal.requested:
                break
            try:
                snapshot = file_snapshot(path)
            except OSError:
                continue
            previous = self.observed.get(path)
            if previous is None or previous.snapshot != snapshot:
                self.observed[path] = Observed(snapshot, now)
                continue
            if (previous.attempted or not snapshot[2] or now - previous.unchanged_since < self.conf.stable_seconds
                    or not readable_without_writer(path)):
                continue
            key = str(path.resolve())
            if self.suppressed.get(key) == list(snapshot):
                previous.attempted = True
                continue
            try:
                if on_source:
                    on_source(path)
                report = self.pipeline.run(path)
            except JobBusy:
                continue
            except Cancelled:
                report = {"source": str(path), "status": "cancelled", "error": None}
            except (OSError, ValueError, RuntimeError) as exc:
                LOGGER.error("Watch could not process %s: %s", path, exc)
                report = {"source": str(path), "status": "failed", "error": str(exc)}
            previous.attempted = True
            if report["status"] == "cancelled":
                self.suppressed[key] = list(snapshot)
                json_write(self.suppression_file, self.suppressed)
            LOGGER.info("Watch result %s for %s%s", report["status"], path.name,
                        " (duplicate)" if report.get("skipped_duplicate") else "")
            reports.append(report)
        return reports

    def run(self, once: bool = False) -> int:
        self.input.mkdir(parents=True, exist_ok=True)
        LOGGER.info("Watching %s", self.input)
        initial = videos_in(self.input) if once else []
        failed = False
        while True:
            paths = videos_in(self.input)
            if once:
                paths = [path for path in paths if path in initial]
            reports = self.poll(paths, time.monotonic())
            failed |= any(report["status"] == "failed" for report in reports)
            if once and all(self.observed.get(path) and (self.observed[path].attempted
                                                        or self.observed[path].snapshot[2] == 0) for path in paths):
                return int(failed)
            time.sleep(self.conf.poll_seconds)
