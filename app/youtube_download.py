"""Download a single, user-authorized YouTube video into the local input library."""

import os
import re
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from app.cancel import check, commit
from app.validation import file_lock

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def video_id(value: str) -> str:
    address = urlsplit(value.strip())
    if (address.scheme not in {"http", "https"} or address.hostname not in YOUTUBE_HOSTS
            or address.username or address.password or address.port is not None):
        raise ValueError("YouTube 동영상 주소를 입력하세요.")
    parts = address.path.strip("/").split("/")
    if address.hostname == "youtu.be" and len(parts) == 1:
        candidate = parts[0]
    elif parts == ["watch"]:
        values = parse_qs(address.query).get("v", [])
        candidate = values[0] if len(values) == 1 else ""
    elif len(parts) == 2 and parts[0] in ("shorts", "live", "embed"):
        candidate = parts[1]
    else:
        candidate = ""
    if not VIDEO_ID.fullmatch(candidate):
        raise ValueError("동영상 한 개의 주소를 입력하세요.")
    return candidate


class QuietDownloadLog:
    def debug(self, _message):
        pass

    warning = error = debug


def download(url: str, input_folder: Path, rights_confirmed: bool, progress) -> Path:
    if not rights_confirmed:
        raise ValueError("소유권 또는 다운로드 권한을 먼저 확인하세요.")
    ident = video_id(url)
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    folder = input_folder / "youtube"
    output = folder / f"youtube-{ident}.mp4"
    with file_lock(folder / f".{ident}.lock"):
        if output.is_file() and output.stat().st_size > 0:
            progress(100, "download")
            return output
        with TemporaryDirectory(prefix=".download-", dir=folder) as temporary:
            stage = Path(temporary) / "source.mp4"

            def received(event):
                check()
                total = event.get("total_bytes") or event.get("total_bytes_estimate")
                if event["status"] == "downloading" and total:
                    progress(min(90, 5 + int(85 * event["downloaded_bytes"] / total)), "download")

            def postprocess(event):
                check()
                if event["status"] == "started":
                    progress(91, "download_merge")

            executable = Path(sys.executable).with_name("deno.exe" if os.name == "nt" else "deno")
            runtime = str(executable) if executable.is_file() else shutil.which("deno")

            def match(info, *, incomplete=False):
                if info.get("live_status") in ("is_live", "is_upcoming"):
                    raise DownloadError("라이브 방송이 끝난 뒤 다시 시도하세요.")

            options = {
                "ignoreconfig": True, "noplaylist": True, "logger": QuietDownloadLog(),
                "format": "bv*[ext=mp4][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]",
                "merge_output_format": "mp4", "outtmpl": str(stage.with_suffix(".%(ext)s")),
                "progress_hooks": [received], "socket_timeout": 25, "retries": 3, "fragment_retries": 3,
                "postprocessor_hooks": [postprocess],
                "js_runtimes": {"deno": {"path": runtime} if runtime else {}},
                "match_filter": match,
            }
            progress(1, "download")
            try:
                with YoutubeDL(options) as downloader:
                    downloader.download([f"https://www.youtube.com/watch?v={ident}"])
            except DownloadError as exc:
                raise RuntimeError(f"YouTube 다운로드 실패 · {str(exc).splitlines()[0][:350]}") from None
            if not stage.is_file() or stage.stat().st_size == 0:
                raise RuntimeError("다운로드 결과 MP4가 없습니다.")
            with commit():
                os.replace(stage, output)
    progress(100, "download")
    return output
