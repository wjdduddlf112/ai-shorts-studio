import base64
import hashlib
import json
import os
import subprocess
import threading
from array import array
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

import pytest

from app.cancel import Cancellation, Cancelled

from app.config import AutoEdit
from app.layout import LayoutPlan
from app.media import command, probe
from app.renderer import render
from app.subtitle import Cue, cues_from_tokens, font_name, tokens_for, write_cues
from app.timeline import Span, Timeline, editing_plan
from app.validation import Highlight, Segment
from app.youtube_auth import GoogleAccount, Reply, Vault, YouTubeError, authorize
from app.youtube_download import download, video_id
from app.youtube_publish import Metadata, Post, Publisher


def test_timeline_ffmpeg_keeps_video_audio_and_subtitles_together(tmp_path, settings, korean_transcript):
    source = tmp_path / "무음이 있는 원본.mp4"
    video = [f"color=c={color}:s=320x180:r=30:d={seconds}" for color, seconds in (("red", 4), ("green", 3), ("blue", 5))]
    audio = ["sine=f=440:r=48000:d=4", "anullsrc=r=48000:cl=mono:d=3", "sine=f=650:r=48000:d=5"]
    inputs = [argument for stream in [*video, *audio] for argument in ("-f", "lavfi", "-i", stream)]
    command(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
             "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v];[3:a][4:a][5:a]concat=n=3:v=0:a=1[a]",
             "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac", str(source)])
    phrases = [(0, 3.8, "처음에는 이렇게 시작합니다."), (7.1, 11.8, "마지막으로 결과를 확인하면 됩니다.")]
    segments = [Segment(start=a, end=b, text=text, words=[], avg_logprob=-0.1, no_speech_prob=0.01)
                for a, b, text in phrases]
    transcript = korean_transcript.model_copy(update={"segments": segments, "source_duration": 12})
    clip = Highlight(start=0, end=12, title="동기화 테스트", summary="", reason="", score=90, method="rules")
    options = AutoEdit(speed=1.25, intensity="balanced", zoom=True, emphasis=False)
    info = probe(source)
    timeline = editing_plan(source, info, clip, transcript, options)
    assert len(timeline.spans) == 2
    assert 7 < timeline.duration < 8
    cues = timeline.captions([Cue(a, b, (text,)) for a, b, text in phrases])
    assert (cues[1].start, cues[1].end) == pytest.approx((3.62, 7.38), abs=0.12)
    settings.layout.background = "solid"
    family = font_name(settings.brand)
    assert family
    assert write_cues(cues, clip, tmp_path / "short", settings.brand, settings.render, family,
                      emphasis=options.emphasis, duration=timeline.duration) == 2
    assert r"{\1c" not in (tmp_path / "short.ass").read_text(encoding="utf-8-sig")
    result = render(source, info, clip, LayoutPlan("original_fit", "test"), tmp_path, "short", settings, timeline=timeline)
    assert result["duration"] == pytest.approx(timeline.duration, abs=0.06)
    assert float(result["audio_streams"][0]["duration"]) == pytest.approx(result["duration"], abs=0.075)

    def pixel(seconds):
        return subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(tmp_path / "short.mp4"),
                                        "-vf", "crop=2:2:180:320,scale=1:1", "-frames:v", "1", "-pix_fmt", "rgb24",
                                        "-f", "rawvideo", "-"])

    first, second = pixel(2.5), pixel(cues[1].start + 0.15)
    assert first[0] > 180 and first[2] < 50 and second[2] > 180 and second[0] < 50

    def frequency(seconds):
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(tmp_path / "short.mp4"),
                                        "-t", "0.2", "-map", "0:a", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
        signal = array("h", pcm)
        return sum(a < 0 <= b for a, b in zip(signal, signal[1:])) * 5

    assert frequency(2.5) == pytest.approx(440, abs=25)
    assert frequency(cues[1].start + 0.15) == pytest.approx(650, abs=25)


def test_cut_only_exact_adjacent_complete_repeat(tmp_path, korean_transcript):
    text = "이 방법을 적용하면 실제 결과를 확인할 수 있습니다."
    segments = [Segment(start=a, end=b, text=line, words=[], avg_logprob=-0.1, no_speech_prob=0)
                for a, b, line in [(0, 4, text), (4.2, 8.2, text), (8.4, 13, "결론을 정리하겠습니다.")]]
    clip = Highlight(start=0, end=13, title="테스트", summary="", reason="", score=77, method="rules")
    transcript = korean_transcript.model_copy(update={"segments": segments})
    from types import SimpleNamespace

    plan = editing_plan(tmp_path / "source.mp4", SimpleNamespace(audio_index=1), clip, transcript,
                        AutoEdit(speed=1, intensity="balanced"))
    assert len(plan.spans) == 2 and plan.duration < 9.1
    assert len(plan.captions([Cue(4.2, 8.2, (text,))])) == 0


def test_caption_tokens_keep_the_space_between_retimed_sentences(korean_transcript):
    segments = [Segment(start=a, end=b, text=text, words=[], avg_logprob=-0.1, no_speech_prob=0)
                for a, b, text in [(0, 0.8, "맞습니다."), (1.2, 2, "다음입니다.")]]
    transcript = korean_transcript.model_copy(update={"segments": segments})
    clip = Highlight(start=0, end=2, title="테스트", summary="", reason="", score=75, method="rules")
    timeline = Timeline((Span(0, 0.82), Span(1.18, 2)), speed=1.25)
    cues = cues_from_tokens(timeline.tokens(tokens_for(transcript, clip)), 28, timeline.duration)
    assert cues[0].lines == ("맞습니다. 다음입니다.",)


def test_youtube_download_validates_rights_and_resolves_single_url(tmp_path, monkeypatch):
    yt = pytest.importorskip("yt_dlp")
    ident = "abC_123-aBC"
    url = f"https://youtu.be/{ident}?si=test"
    assert video_id(f"https://www.youtube.com/shorts/{ident}") == ident
    for invalid in (f"https://www.youtube.com.evil/watch?v={ident}", "https://www.youtube.com/playlist?list=anything"):
        with pytest.raises(ValueError):
            video_id(invalid)
    with pytest.raises(ValueError, match="권한"):
        download(url, tmp_path, False, lambda *_: None)
    calls, progress = [], []

    class Downloader:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def download(self, urls):
            calls.extend(urls)
            self.options["progress_hooks"][0]({"status": "downloading", "total_bytes": 20, "downloaded_bytes": 10})
            Path(self.options["outtmpl"].replace("%(ext)s", "mp4")).write_bytes(b"test mp4")

    monkeypatch.setattr(yt, "YoutubeDL", Downloader)
    fixture = download(url, tmp_path, True, lambda *args: progress.append(args))
    assert fixture.read_bytes() == b"test mp4" and fixture.parent == tmp_path / "youtube"
    assert download(url, tmp_path, True, lambda *_: None) == fixture
    assert calls == [f"https://www.youtube.com/watch?v={ident}"] and progress[-1] == (100, "download")


def test_oauth_loopback_pkce_checks_state_and_local_vault(tmp_path):
    challenge, statuses = {}, []

    def browser(url):
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        challenge.update(query)

        def send_callbacks():
            redirect = query["redirect_uri"]
            try:
                urlopen(redirect + "?state=invalid&code=wrong", timeout=4)
            except HTTPError as exc:
                statuses.append(exc.code)
            with urlopen(redirect + "?" + urlencode({"state": query["state"], "code": "legitimate"}), timeout=4) as response:
                statuses.append(response.code)

        thread = threading.Thread(target=send_callbacks, daemon=True)
        thread.start()
        return True

    code, proof = authorize({"client_id": "fake.apps.googleusercontent.com"}, open_browser=browser, timeout=8)
    assert code == "legitimate" and statuses[0] == 400
    assert challenge["code_challenge_method"] == "S256"
    assert base64.urlsafe_b64encode(hashlib.sha256(proof["code_verifier"].encode()).digest()).rstrip(b"=").decode() == challenge["code_challenge"]
    vault = Vault(tmp_path / "vault")
    vault.write("account", {"refresh_token": "private-fixture-token"})
    assert vault.read("account")["refresh_token"] == "private-fixture-token"
    data = vault.root / "account.dat"
    if os.name == "nt":
        assert b"private-fixture-token" not in data.read_bytes()
    else:
        assert data.stat().st_mode & 0o777 == 0o600


def test_desktop_oauth_exchanges_code_selects_channel_and_revokes(tmp_path, monkeypatch):
    monkeypatch.setattr("app.youtube_auth.authorize", lambda _: ("example-code", {
        "redirect_uri": "http://127.0.0.1:12345/oauth/callback", "code_verifier": "example-verifier"}))
    client = tmp_path / "example-client.json"
    client.write_text(json.dumps({"installed": {"client_id": "client.apps.googleusercontent.com",
                                                  "client_secret": "fixture-client"}}), encoding="utf-8")
    requests = []

    class Transport:
        def request(self, method, url, headers=None, data=None):
            requests.append((method, url, headers, data))
            if url.endswith("/token"):
                assert parse_qs(data.decode())["code_verifier"] == ["example-verifier"]
                return Reply(200, {}, {"access_token": "access", "refresh_token": "refresh"})
            if method == "GET":
                assert headers["Authorization"] == "Bearer access"
                return Reply(200, {}, {"items": [{"id": "test-channel", "snippet": {"title": "채널"}}]})
            assert parse_qs(data.decode())["token"] == ["refresh"]
            return Reply(200, {}, {})

    vault = Vault(tmp_path / "protected")
    account = GoogleAccount(vault, Transport())
    assert account.connect(client) == {"id": "test-channel", "title": "채널"}
    assert vault.read("account")["refresh_token"] == "refresh"
    assert account.disconnect() and vault.read("account") == {}
    assert [request[0] for request in requests] == ["POST", "GET", "POST"]


def publisher_fixture(tmp_path, responses):
    class Transport:
        def __init__(self):
            self.calls = []

        def request(self, method, url, headers=None, data=None):
            self.calls.append((method, url, headers, data))
            if url.endswith("/token"):
                return Reply(200, {}, {"access_token": "temporary"})
            if method == "POST":
                return Reply(200, {"location": "https://www.googleapis.com/upload?upload_id=fake"}, {})
            return next(responses)

    transport = Transport()
    vault = Vault(tmp_path / "vault")
    vault.write("account", {"client_id": "fixture", "client_secret": "irrelevant", "refresh_token": "fixture",
                            "channel": {"id": "channel", "title": "Test channel"}})
    path = tmp_path / "test.mp4"
    path.write_bytes(b"abcdefghijkl")
    return path, Publisher(vault, transport, sleep=lambda _: None), transport


def test_scheduled_upload_recovers_progress_and_avoids_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr("app.youtube_publish.CHUNK", 4)
    first = Reply(308, {"range": "bytes=0-3"}, {})
    responses = iter([first, Reply(503, {}, {}), first, Reply(308, {"range": "bytes=0-7"}, {}),
                      Reply(201, {}, {"id": "abcdE123_-X"})])
    path, publisher, transport = publisher_fixture(tmp_path, responses)
    post = Post(metadata=Metadata(title="쇼츠", description="설명", hashtags=["#Shorts"]), made_for_kids=False,
                publish_at=datetime.now(timezone.utc) + timedelta(hours=2))
    progress = []
    receipt = publisher.publish(path, post, "channel", lambda *args: progress.append(args))
    assert receipt["video_id"] == "abcdE123_-X" and receipt["status"] == "published"
    init = json.loads(transport.calls[1][3])
    assert init["status"]["privacyStatus"] == "private" and init["status"]["publishAt"].endswith("Z")
    assert init["status"]["selfDeclaredMadeForKids"] is False and init["snippet"]["description"].endswith("#Shorts")
    assert any(call[2].get("Content-Range") == "bytes */12" for call in transport.calls if call[2])
    assert progress[-1] == (100, "upload") and len(publisher.history()) == 1
    previous = len(transport.calls)
    assert publisher.publish(path, post, "channel", lambda *_: None)["duplicate"]
    assert len(transport.calls) == previous


def test_expired_session_after_final_chunk_does_not_reupload(tmp_path):
    path, publisher, transport = publisher_fixture(tmp_path, iter([Reply(503, {}, {}), Reply(410, {}, {})]))
    post = Post(metadata=Metadata(title="중복 검사"), made_for_kids=True)
    with pytest.raises(YouTubeError):
        publisher.publish(path, post, "channel", lambda *_: None)
    assert publisher.history()[0]["status"] == "uncertain"
    previous = len(transport.calls)
    with pytest.raises(YouTubeError, match="불확실"):
        publisher.publish(path, post, "channel", lambda *_: None)
    assert len(transport.calls) == previous


def test_user_stopped_upload_resumes_without_creating_another_session(tmp_path, monkeypatch):
    monkeypatch.setattr("app.youtube_publish.CHUNK", 4)
    first = Reply(308, {"range": "bytes=0-3"}, {})
    path, publisher, transport = publisher_fixture(tmp_path, iter([
        first, first, Reply(308, {"range": "bytes=0-7"}, {}), Reply(201, {}, {"id": "abcdE123_-X"}),
    ]))
    signal = Cancellation()
    post = Post(metadata=Metadata(title="다시 시작"), made_for_kids=False)

    def stop_after_first_chunk(percent, _stage):
        if percent > 0:
            signal.request()

    with signal.scope(), pytest.raises(Cancelled):
        publisher.publish(path, post, "channel", stop_after_first_chunk)
    assert publisher.history()[0]["status"] == "cancelled"
    assert publisher.previous_post(path, "channel") == post
    assert publisher.publish(path, post, "channel", lambda *_: None)["status"] == "published"
    assert sum("uploadType=resumable" in call[1] for call in transport.calls) == 1


def test_manage_incomplete_request_keeps_duplicate_protection(tmp_path, monkeypatch):
    monkeypatch.setattr("app.youtube_publish.CHUNK", 4)
    path, publisher, transport = publisher_fixture(tmp_path, iter([
        Reply(308, {"range": "bytes=0-3"}, {}),
        Reply(308, {"range": "bytes=0-3"}, {}),
        Reply(308, {"range": "bytes=0-7"}, {}),
        Reply(201, {}, {"id": "abcdE123_-X", "status": {"privacyStatus": "private"}}),
    ]))
    post = Post(metadata=Metadata(title="기존 제목"), made_for_kids=False)
    signal = Cancellation()
    with signal.scope(), pytest.raises(Cancelled):
        publisher.publish(path, post, "channel", lambda percent, _: signal.request() if percent else None)
    row = publisher.history()[0]
    assert row["editable"] and publisher.pending_post(row["key"], row["revision"]) == post
    assert "session" not in row and "post" not in row
    changed = Post(metadata=Metadata(title="수정 제목", description="새 설명", hashtags=["#Shorts"]),
                   made_for_kids=True, publish_at=datetime.now(timezone.utc) + timedelta(hours=2))
    calls = len(transport.calls)
    publisher.update_pending(row["key"], row["revision"], changed)
    assert len(transport.calls) == calls
    record = publisher.upload_record(path, "channel")
    assert record["session"] is None and record["status"] == "retry"
    assert publisher.previous_post(path, "channel") == changed
    with pytest.raises(YouTubeError, match="변경"):
        publisher.remove_pending(row["key"], row["revision"])
    assert publisher.publish(path, changed, "channel", lambda *_: None)["status"] == "published"
    row = publisher.history()[0]
    assert not row["editable"]
    with pytest.raises(YouTubeError):
        publisher.remove_pending(row["key"], row["revision"])
    with pytest.raises(YouTubeError):
        publisher.update_pending(row["key"], row["revision"], post)
    publisher.hide_history(row["key"], row["revision"], True)
    assert publisher.history() == []
    assert publisher.publish(path, changed, "channel", lambda *_: None)["duplicate"]
    row = publisher.history(include_hidden=True)[0]
    publisher.hide_history(row["key"], row["revision"], False)
    assert len(publisher.history()) == 1


def test_remove_incomplete_but_not_ambiguous_request(tmp_path, monkeypatch):
    monkeypatch.setattr("app.youtube_publish.CHUNK", 4)
    path, publisher, transport = publisher_fixture(tmp_path, iter([Reply(308, {"range": "bytes=0-3"}, {})]))
    post = Post(metadata=Metadata(title="취소할 신청"), made_for_kids=False)
    signal = Cancellation()
    with signal.scope(), pytest.raises(Cancelled):
        publisher.publish(path, post, "channel", lambda percent, _: signal.request() if percent else None)
    row = publisher.history()[0]
    records = publisher.vault.read("uploads")
    records[row["key"]]["final_sent"] = True
    publisher.vault.write("uploads", records)
    blocked = publisher.history()[0]
    assert not blocked["editable"]
    with pytest.raises(YouTubeError):
        publisher.remove_pending(blocked["key"], blocked["revision"])
    with pytest.raises(YouTubeError):
        publisher.update_pending(blocked["key"], blocked["revision"], post)
    records = publisher.vault.read("uploads")
    records[row["key"]]["status"] = "uncertain"
    publisher.vault.write("uploads", records)
    blocked = publisher.history()[0]
    with pytest.raises(YouTubeError):
        publisher.hide_history(blocked["key"], blocked["revision"], True)
    # Safe incomplete state, after an explicit non-final server response.
    records[row["key"]].update(final_sent=False, status="retry")
    publisher.vault.write("uploads", records)
    row = publisher.history()[0]
    publisher.remove_pending(row["key"], row["revision"])
    assert publisher.history() == [] and path.read_bytes() == b"abcdefghijkl"
