"""Explicit, checksum-verified downloads from this project's GitHub Releases."""
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.cancel import check, commit

REPO = "wjdduddlf112/ai-shorts-studio"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
BASE = f"https://github.com/{REPO}/releases"
SOURCE_VERSION = "0.8.1"
MAX_INSTALLER = 150 * 1024 * 1024
HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
VERSION = re.compile(r"v?(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")


def version_key(value: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(value.strip())
    if not match:
        raise ValueError("지원하지 않는 버전 형식입니다.")
    return tuple(map(int, match.groups()))


def installed_version(root: Path) -> str:
    marker = root / ".studio-installed"
    if not marker.is_file():
        return SOURCE_VERSION
    version = marker.read_text(encoding="ascii").strip()
    version_key(version)
    return version


@dataclass(frozen=True)
class Release:
    version: str
    size: int

    @property
    def tag(self):
        return "v" + ".".join(map(str, version_key(self.version)))

    @property
    def filename(self):
        return f"AI-Shorts-Studio-{self.tag[1:]}-win-x64.exe"

    @property
    def page(self):
        return f"{BASE}/tag/{self.tag}"

    @property
    def download(self):
        return f"{BASE}/download/{self.tag}/{self.filename}"


def trusted_url(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname in HOSTS and not parts.username
            and not parts.password and parts.port in (None, 443))


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted_url(newurl):
            raise ValueError("신뢰할 수 없는 업데이트 다운로드 주소입니다.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url):
    check()
    if not trusted_url(url):
        raise ValueError("잘못된 업데이트 주소입니다.")
    request = Request(url, headers={"User-Agent": "AI-Shorts-Studio", "Accept": "application/json" if url == API else "*/*"})
    try:
        return build_opener(ReleaseRedirect()).open(request, timeout=15)
    except (HTTPError, URLError, OSError) as exc:
        raise RuntimeError("GitHub 업데이트 서버에 연결하지 못했습니다. 인터넷 연결을 확인하세요.") from exc


def latest_release(current: str, opener=open_url) -> Release | None:
    version_key(current)
    with opener(API) as response:
        raw = response.read(1024 * 1024 + 1)
    check()
    if len(raw) > 1024 * 1024:
        raise ValueError("업데이트 정보가 너무 큽니다.")
    data = json.loads(raw)
    tag = data.get("tag_name", "")
    if data.get("draft") or data.get("prerelease") or not isinstance(tag, str) or not VERSION.fullmatch(tag):
        raise ValueError("정식 버전 정보를 확인할 수 없습니다.")
    if version_key(tag) <= version_key(current):
        return None
    release = Release(tag.removeprefix("v"), 0)
    assets = {asset.get("name"): asset for asset in data.get("assets", []) if isinstance(asset, dict)}
    exe = assets.get(release.filename, {})
    checksum = assets.get(release.filename + ".sha256", {})
    size = exe.get("size")
    if (type(size) is not int or not 0 < size <= MAX_INSTALLER
            or exe.get("browser_download_url") != release.download
            or checksum.get("browser_download_url") != release.download + ".sha256"):
        raise ValueError("검증 가능한 Windows 설치 파일을 찾을 수 없습니다.")
    return Release(release.version, size)


def download_installer(release: Release, folder: Path, progress=None, opener=open_url) -> Path:
    if not 0 < release.size <= MAX_INSTALLER:
        raise ValueError("설치 파일 크기가 올바르지 않습니다.")
    folder = folder.resolve(strict=True)
    destination = folder / release.filename
    if destination.exists():
        raise ValueError("같은 이름의 설치 파일이 있습니다. 다른 폴더를 선택하거나 기존 파일을 옮기세요.")
    with opener(release.download + ".sha256") as response:
        raw = response.read(4097)
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+" + re.escape(release.filename) + r"\s*", raw.decode("ascii"))
    if len(raw) > 4096 or not match:
        raise ValueError("설치 파일 SHA-256 정보를 읽을 수 없습니다.")
    expected = match[1].lower()
    digest = hashlib.sha256()
    count = 0
    temp = None
    try:
        with NamedTemporaryFile(dir=folder, prefix=".studio-update-", suffix=".part", delete=False) as output:
            temp = Path(output.name)
            with opener(release.download) as response:
                while True:
                    check()
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > release.size:
                        raise ValueError("설치 파일 크기가 릴리스 정보와 다릅니다.")
                    output.write(chunk)
                    digest.update(chunk)
                    if progress:
                        progress(min(99, count * 100 // release.size), "update_download")
        if count != release.size or digest.hexdigest() != expected:
            raise ValueError("설치 파일 SHA-256 검증에 실패했습니다. 파일을 저장하지 않았습니다.")
        with commit():
            # Exclusive creation via hard link, or Windows no-overwrite rename on filesystems without hard links.
            if os.name == "nt":
                temp.rename(destination)
            else:
                os.link(temp, destination)
        if progress:
            progress(100, "update_download")
        return destination
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
