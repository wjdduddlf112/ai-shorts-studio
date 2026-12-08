import hashlib
import io
import json

import pytest

from app.cancel import Cancellation, Cancelled
from app.updater import API, Release, installed_version, latest_release, download_installer, trusted_url, version_key


def fixture_release(data=b"installer fixture"):
    release = Release("0.7.2", len(data))
    meta = {"tag_name": release.tag, "draft": False, "prerelease": False, "assets": [
        {"name": release.filename, "size": len(data), "browser_download_url": release.download},
        {"name": release.filename + ".sha256", "browser_download_url": release.download + ".sha256"}]}
    return release, meta


def test_release_check_and_installed_marker(tmp_path):
    release, meta = fixture_release()
    (tmp_path / ".studio-installed").write_text("0.7.0", encoding="ascii")
    assert installed_version(tmp_path) == "0.7.0"
    def opener(url):
        assert url == API
        return io.BytesIO(json.dumps(meta).encode())
    assert latest_release("0.7.0", opener) == release
    assert latest_release("0.7.2", opener) is None
    assert latest_release("0.8.0", opener) is None
    assert version_key("v0.10.0") > version_key("0.9.9")
    meta["assets"][0]["browser_download_url"] = "https://example.com/installer.exe"
    with pytest.raises(ValueError):
        latest_release("0.7.0", opener)
    assert not trusted_url("https://github.com.evil.invalid/")
    assert not trusted_url("http://github.com/")
    assert not trusted_url("https://github.com@evil.invalid/")
    assert trusted_url("https://release-assets.githubusercontent.com/example")


def test_verified_installer_and_no_overwrite(tmp_path):
    data = b"installer fixture"
    release, _ = fixture_release(data)
    def opener(url):
        if url.endswith(".sha256"):
            return io.BytesIO(f"{hashlib.sha256(data).hexdigest()}  {release.filename}\n".encode())
        assert url == release.download
        return io.BytesIO(data)
    progress = []
    path = download_installer(release, tmp_path, lambda *args: progress.append(args), opener)
    assert path.read_bytes() == data
    assert progress[-1] == (100, "update_download")
    with pytest.raises(ValueError):
        download_installer(release, tmp_path, opener=opener)
    assert path.read_bytes() == data
    assert not list(tmp_path.glob("*.part"))


def test_bad_checksum_and_cancel_leave_no_installer(tmp_path):
    data = b"installer fixture"
    release, _ = fixture_release(data)
    def opener(url):
        if url.endswith(".sha256"):
            return io.BytesIO(f"{'0' * 64}  {release.filename}\n".encode())
        return io.BytesIO(data)
    with pytest.raises(ValueError, match="SHA-256"):
        download_installer(release, tmp_path, opener=opener)
    assert not list(tmp_path.iterdir())
    signal = Cancellation()
    with signal.scope():
        with pytest.raises(Cancelled):
            download_installer(release, tmp_path, lambda *_: signal.request(), opener)
    assert not list(tmp_path.iterdir())
