"""Exercise the desktop with local fixtures and one real selected-clip render."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPointF, QSettings, QTimer, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app import desktop
from app.cancel import check
from app.desktop_brand import BrandDialog, BrandPresets
from app.config import Region
from app.desktop_widgets import SettingsDialog, apply_preferences
from app.desktop_youtube import DownloadDialog, PublishDialog
from app.editing import Edit, Caption, edited_cues, replace_caption_text
from app.media import command, probe
from app.validation import digest_file, json_read, json_write
from app.youtube_publish import Metadata


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    desktop.configure_application(app)
    yield app
    QTest.qWait(50)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def window(qapp, settings, tmp_path, monkeypatch):
    # Playback has its own process and event loop. Editor and worker tests do not
    # need to initialize a native decoder for every window.
    class PreviewStub(QWidget):
        def show_video(self, path):
            self.path = path

        def release(self):
            pass

    monkeypatch.setattr(desktop, "Preview", PreviewStub)
    result = desktop.StudioWindow(settings, QSettings(str(tmp_path / "desktop.ini"), QSettings.Format.IniFormat))
    result.show()
    yield result
    if result.task:
        assert result.task.wait(15000)
        qapp.processEvents()
    result.drafts.clear()
    result.close()
    QTest.qWait(75)
    result.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()


def until(condition, timeout=7500):
    limit = time.monotonic() + timeout / 1000
    while not condition() and time.monotonic() < limit:
        QTest.qWait(20)
    assert condition()


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    source = tmp_path_factory.mktemp("preview") / "preview.mp4"
    command(["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
             "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4",
             "-f", "lavfi", "-i", "sine=f=440:r=48000:d=4",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(source)])
    return source


def put_job(settings, tmp_path, film, korean_transcript):
    source = tmp_path / "원본 [테스트].mp4"
    shutil.copyfile(film, source)
    job = settings.paths.output / "example"
    job.mkdir(parents=True)
    report_clips, highlights = [], []
    for index in (1, 2):
        stem = f"short_{index:02}"
        title = f"한국어 쇼츠 {index}"
        shutil.copyfile(film, job / (stem + ".mp4"))
        (job / (stem + ".srt")).write_text("1\n00:00:00,500 --> 00:00:02,000\n기존 자막입니다.\n",
                                         encoding="utf-8-sig")
        report_clips.append({"title": title, "files": [stem + ".mp4", stem + ".srt"]})
        highlights.append({"start": 0, "end": 4, "title": title, "summary": "",
                           "reason": "", "score": 80, "method": "rules", "layout": "original_fit"})
    json_write(job / "report.json", {"status": "completed", "source": str(source),
                                    "source_sha256": digest_file(source), "source_media": {"duration": 4},
                                    "output": str(job), "clips": report_clips})
    json_write(job / "highlights.json", highlights)
    json_write(job / "transcript.json", korean_transcript.model_dump(mode="json"))
    return source, job


def test_drop_folder_dedup_and_background_progress(window, tmp_path, monkeypatch):
    source = tmp_path / "첫 영상.mp4"
    source.touch()
    folder = tmp_path / "폴더"
    folder.mkdir()
    second = folder / "둘째.mkv"
    second.touch()
    (folder / "ignore.txt").touch()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (source, folder, source)])
    event = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)
    assert event.isAccepted() and list(window.queue) == [source, second]
    starts = []
    values = []

    def fake_pipeline(_settings, progress):
        def run(path):
            starts.append(path)
            progress(8, "transcribe")
            progress(60, "render")
            progress(100, "done")
            return {"status": "no_highlights"}
        return SimpleNamespace(run=run)

    monkeypatch.setattr(desktop, "build_pipeline", fake_pipeline)
    window.progress.valueChanged.connect(values.append)
    window.start_button.click()
    until(lambda: window.task is None)
    assert starts == [source, second]
    assert 8 in values and 60 in values and window.progress.value() == 100
    assert "추천 구간 없음" in window.queue[source].text()


def test_preview_displays_video_frames(tmp_path, film):
    second = tmp_path / "다른 영상.mp4"
    shutil.copyfile(film, second)
    # Run the real decoder on a normal QApplication loop. This also checks that
    # switching sources and exiting after playback release the native resources.
    script = """
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from app.desktop_widgets import Preview

application = QApplication([])
preview = Preview()
preview.show()
preview.show_video(Path(sys.argv[1]))
stage = 0

def check():
    global stage
    if preview.canvas.image.isNull() or abs(preview.player.duration() - 4000) > 40:
        return
    if stage == 0:
        stage = 1
        preview.show_video(Path(sys.argv[2]))
    elif stage == 1:
        stage = 2
        preview.player.setPosition(1200)
    elif preview.slider.value() >= 1000:
        if preview.audio_available:
            preview.sound.click()
            assert preview.audio.isMuted()
        else:
            assert not preview.sound.isEnabled()
        timer.stop()
        preview.release()
        preview.close()
        application.exit(0)

timer = QTimer()
timer.timeout.connect(check)
timer.start(30)
QTimer.singleShot(8000, lambda: application.exit(1))
sys.exit(application.exec())
"""
    result = subprocess.run([sys.executable, "-c", script, str(film), str(second)], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=15)
    assert result.returncode == 0, result.stderr


def test_switching_drafts_and_rendering_one_edited_clip(window, settings, tmp_path, film, korean_transcript):
    source, job = put_job(settings, tmp_path, film, korean_transcript)
    settings.layout.pip_region = Region(x=0.6, y=0.08, width=0.35, height=0.45)
    originals = {path: digest_file(path) for path in (source, job / "short_01.mp4", job / "short_02.mp4")}
    window.refresh_results()
    editor = window.editor
    editor.title.setText("정확한 편집 제목")
    editor.publication_title.setText("별도의 게시 제목")
    editor.start.setValue(0.75)
    editor.end.setValue(3.25)
    editor.cues.item(0, 2).setText("검증용 수정 자막")
    editor.title_mode.setCurrentIndex(editor.title_mode.findData("full"))
    editor.mode.setCurrentIndex(editor.mode.findData("presentation"))
    window.clips.setCurrentRow(1)
    assert editor.title.text() == "한국어 쇼츠 2"
    window.clips.setCurrentRow(0)
    assert editor.title.text() == "정확한 편집 제목"
    assert editor.publication_title.text() == "별도의 게시 제목"
    assert editor.cues.item(0, 2).text() == "검증용 수정 자막"
    assert editor.mode.currentData() == "presentation"

    editor.render_button.click()
    until(lambda: window.task is None, timeout=20000)
    versions = list((job / "edits" / "short_01").glob("v*"))
    assert len(versions) == 1
    output = versions[0]
    video = output / "short_01.mp4"
    clip_report = json_read(output / "report.json")
    assert clip_report["clip"]["title"] == "정확한 편집 제목"
    assert clip_report["clip"]["layout"] == "presentation"
    assert probe(video).duration == pytest.approx(2.5, abs=0.08)
    assert "00:00:00,000 --> 00:00:01,250" in (output / "short_01.srt").read_text(encoding="utf-8-sig")
    subtitle = (output / "short_01.ass").read_text(encoding="utf-8-sig")
    assert "검증용 수정 자막" in re.sub(r"\{[^{}]*\}", "", subtitle)
    assert "정확한 편집 제목" in command(["ffprobe", "-v", "error", "-show_entries", "format_tags=title",
                                           "-of", "json", str(video)])
    assert not (job / "edits" / "short_02").exists()
    assert {path: digest_file(path) for path in originals} == originals
    assert window.active_directory == output and not window.drafts
    assert json_read(output / "edit.json")["publication_title"] == "별도의 게시 제목"


def test_preferences_preserve_existing_config_and_validate_colors(window, settings, monkeypatch):
    dialog = SettingsDialog(settings)
    dialog.text_color.setText("wrong")
    dialog.accept()
    assert dialog.error.text()

    def configure(self):
        self.model.setCurrentText("small")
        self.srt_mode.setCurrentIndex(self.srt_mode.findData("required"))
        self.device.setCurrentIndex(self.device.findData("cpu"))
        self.size.setValue(74)
        self.accent_color.setText("#88EECC")
        self.quality.setCurrentIndex(self.quality.findData("maximum"))
        self.burn_captions.setChecked(False)
        self.resolution.setCurrentIndex(self.resolution.findData("1440x2560"))
        self.accept()
        return self.result()

    monkeypatch.setattr(SettingsDialog, "exec", configure)
    window.settings_button.click()
    saved = apply_preferences(settings, json.loads(window.store.value("preferences")))
    assert (saved.whisper.model, saved.whisper.device, saved.brand.font_size) == ("small", "cpu", 74)
    assert saved.brand.accent_color == "#88EECC" and saved.paths == settings.paths
    assert (saved.render.crf, saved.render.preset) == (16, "slow")
    assert saved.render.burn_captions is False
    assert saved.whisper.srt_mode == "required"
    assert (saved.render.width, saved.render.height) == (1440, 2560)
    custom = SettingsDialog(settings)
    try:
        assert custom.quality.currentData() == "custom"
        assert custom.resolution.currentData() == f"{settings.render.width}x{settings.render.height}"
        assert (custom.values()["render"]["width"], custom.values()["render"]["height"]) == (settings.render.width, settings.render.height)
        assert custom.values()["render"]["preset"] == settings.render.preset
        assert custom.values()["render"]["crf"] == settings.render.crf
    finally:
        custom.deleteLater()


def test_watch_reuses_stability_checks_and_stops(window, settings, monkeypatch):
    settings.watch.stable_seconds = 0.1
    settings.watch.poll_seconds = 0.25
    settings.paths.input.mkdir()
    pending = settings.paths.input / "영상.mp4"
    pending.write_bytes(b"copied")
    calls = []

    def fake_pipeline(config, progress):
        def run(path):
            calls.append(path)
            return {"source": str(path), "status": "no_highlights"}
        return SimpleNamespace(settings=config, progress=progress, run=run)

    monkeypatch.setattr(desktop, "build_pipeline", fake_pipeline)
    window.watch_button.click()
    until(lambda: calls == [pending])
    window.watch_button.click()
    until(lambda: window.task is None)
    assert not window.timer.isActive() and calls == [pending]


def test_edited_caption_keeps_words_when_reflowing():
    data = Edit(title="제목", start=10, end=14, captions=[
        Caption(start=10, end=14, text="길게 입력한 여러 단어를 빠뜨리지 않고 자막 여러 줄에 배치합니다."),
    ])
    cues = edited_cues(data, 12)
    assert len(cues) > 1 and all(len(cue.lines) <= 2 for cue in cues)
    assert "".join("".join(cue.lines).replace(" ", "") for cue in cues) == data.captions[0].text.replace(" ", "")
    assert cues[0].start == 0 and cues[-1].end == 4


def test_youtube_upload_button_and_local_readiness(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    account = {}
    monkeypatch.setattr(window, "show_publish_issues", lambda issues: window.set_status(" · ".join(message for _, message in issues), True))
    monkeypatch.setattr(window.publisher.vault, "read", lambda name: account if name == "account" else {})
    window.update_buttons()
    window.resize(1060, 700)
    QTest.qWait(30)
    assert window.publish_button.isVisible() and window.publish_button.height() >= 46
    assert window.publish_button.text() == "YouTube 업로드"
    assert window.publish_button.isEnabled()
    window.publish_button.click()
    assert "쇼츠를 먼저 선택" in window.status.text()

    _, job = put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    assert "채널을 연결" in window.publish_status.text()
    window.publish_button.click()
    assert "채널을 연결" in window.status.text()
    assert window.task is None

    account["channel"] = {"id": "UC-test", "title": "테스트 채널"}
    window.update_buttons()
    assert "게시 정보 확인 가능" in window.publish_status.text()

    original = window.editor.title.text()
    window.editor.title.setText(original + " 수정")
    assert "재렌더링" in window.publish_status.text()
    window.publish_button.click()
    assert "재렌더링" in window.status.text() and window.task is None
    window.editor.title.setText(original)
    assert "게시 정보 확인 가능" in window.publish_status.text()

    path = job / (window.active.stem + ".mp4")
    path.unlink()
    window.publish_button.click()
    assert "MP4 파일" in window.status.text() and window.task is None

    shutil.copyfile(film, path)
    launches = []
    monkeypatch.setattr(window, "launch", lambda work, on_result=None: launches.append((work, on_result)))
    window.publish_button.click()
    assert len(launches) == 1 and callable(launches[0][1])


def test_youtube_dialogs_require_consent_and_audience(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    assert window.posting.get("enabled") is not True
    download = DownloadDialog(window)
    publish = PublishDialog(Metadata(title="검증용 쇼츠"), "검증 초안", {"title": "검증 채널"}, window)
    try:
        download.url.setText("https://youtu.be/abC_123-aBC")
        download.accept()
        assert not download.result()
        download.confirm.setChecked(True)
        download.accept()
        assert download.result()
        publish.privacy.setCurrentIndex(publish.privacy.findData("public"))
        publish.schedule.setChecked(True)
        assert not publish.privacy.isEnabled() and publish.privacy.currentData() == "private"
        publish.accept()
        assert publish.result_post is None
        assert publish.fix_button.text() == "시청 대상 선택하기"
        assert publish.invalid_field is publish.audience
        publish.audience.setCurrentIndex(publish.audience.findData(False))
        publish.accept()
        assert publish.result_post.made_for_kids is False and publish.result_post.publish_at is not None
    finally:
        download.deleteLater()
        publish.deleteLater()


def test_channel_brand_presets_restore_and_preserve_distinct_styles(window, tmp_path, monkeypatch):
    from app.branding import make_sound

    custom = make_sound("key", tmp_path / "내 효과음.wav")

    def save_first(dialog):
        assert dialog.title_mode.currentData() == "full"
        dialog.name.setText("강의 채널")
        dialog.title_color.setText("#00CCAA")
        dialog.sounds["key"].set_path(custom)
        dialog.duck.setValue(82)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(BrandDialog, "exec", save_first)
    window.brand_button.click()
    assert window.settings.brand.audio.effects["key"] == custom

    def save_second(dialog):
        dialog.selected.setCurrentIndex(dialog.selected.findData(""))
        dialog.name.setText("인터뷰 채널")
        dialog.title_mode.setCurrentIndex(dialog.title_mode.findData("off"))
        dialog.title_color.setText("#FECA77")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(BrandDialog, "exec", save_second)
    window.brand_button.click()
    saved = BrandPresets.model_validate_json(window.store.value("brand-presets"))
    assert saved.active == "인터뷰 채널" and not window.settings.brand.show_title
    assert saved.entries["강의 채널"].audio.ducking == 82

    def restore(dialog):
        dialog.selected.setCurrentIndex(dialog.selected.findData("강의 채널"))
        assert dialog.title_color.text() == "#00CCAA"
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(BrandDialog, "exec", restore)
    window.brand_button.click()
    assert window.settings.brand.show_title and window.settings.brand.audio.effects["key"] == custom


def wait_for_stop(task):
    assert task.cancellation.event.wait(12)
    check()


def choose_in_modal(text, expected):
    boxes = []

    def click():
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            QTimer.singleShot(5, click)
            return
        boxes.append(dialog.text())
        next(button for button in dialog.buttons() if button.text() == text).click()

    QTimer.singleShot(0, click)
    return boxes, expected


def test_stop_confirmation_and_new_work_after_cancel(window, settings, monkeypatch):
    assert not window.stop_button.isEnabled()
    window.launch(wait_for_stop)
    assert window.stop_button.isEnabled()
    boxes, expected = choose_in_modal("계속 진행", "현재 진행 중인 작업이 중단됩니다. 작업을 중단하시겠습니까?")
    window.stop_button.click()
    assert boxes == [expected] and window.task and not window.task.cancellation.requested
    task = window.task
    boxes, expected = choose_in_modal("작업 중단", expected)
    window.stop_button.click()
    assert boxes == [expected] and task.cancellation.requested
    assert not window.stop_button.isEnabled()
    until(lambda: window.task is None)
    assert window.status.text() == "사용자 중단"
    monkeypatch.setattr(window.publisher, "publish", lambda *args: pytest.fail("cancelled work must not upload"))
    prefs = {"enabled": True, "channel_id": "fixture", "made_for_kids": False}
    window.auto_post(task, {"status": "completed"}, settings, prefs)
    completed = []
    window.launch(lambda _: 7, completed.append)
    until(lambda: completed == [7])


def test_close_during_work_confirm_exit_or_cancel(window):
    window.launch(wait_for_stop)
    task = window.task
    wording = "현재 진행 중인 작업이 중단됩니다. 프로그램을 종료하시겠습니까?"
    boxes, expected = choose_in_modal("취소", wording)
    window.close()
    assert boxes == [expected] and window.isVisible() and window.task is task
    assert not task.cancellation.requested
    boxes, expected = choose_in_modal("종료", wording)
    window.close()
    until(lambda: window.task is None and not window.isVisible())
    assert boxes == [expected]


def test_title_preview_reacts_without_rerendering(window, settings, tmp_path, film, korean_transcript):
    put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    window.title_preview_button.setChecked(True)
    until(lambda: not window.title_preview.pixmap.isNull(), timeout=10000)
    previous = window.title_preview.pixmap.toImage()
    window.editor.title.setText("새로운 표시 제목을 확인합니다")
    until(lambda: not window.title_preview.pixmap.isNull()
          and window.title_preview.pixmap.toImage() != previous, timeout=10000)
    assert not window.active.versions.exists()


def test_title_candidate_selection_uses_saved_data(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    from app.validation import json_write
    from PySide6.QtWidgets import QInputDialog
    _, job = put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    clip = window.active
    path = job / f"{clip.stem}.titles.json"
    json_write(path, {"start": window.editor.start.value(), "end": window.editor.end.value(),
                      "method": "ollama", "fallback_reason": None,
                      "candidates": [{"screen": "새 화면 제목", "publication": "새 게시 제목", "evidence": "근거"}]})
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    window.title_candidates_button.click()
    assert window.editor.title.text() == "새 화면 제목"
    assert window.editor.publication_title.text() == "새 게시 제목"
    assert window.task is None and (clip.job, clip.stem) in window.drafts


def test_upload_resolution_actions_and_remote_preflight(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from app.youtube_auth import YouTubeError, NetworkError

    account = {}
    monkeypatch.setattr(window.publisher.vault, "read", lambda name: account if name == "account" else {})
    called = []
    monkeypatch.setattr(window, "youtube_channel", lambda: called.append("channel"))
    monkeypatch.setattr(window, "rerender", lambda: called.append("render"))
    selected = {"name": "채널 연결하기"}
    seen = []
    def execute(dialog):
        seen.append(dialog.informativeText())
        selected["button"] = next(button for button in dialog.buttons() if button.text() == selected["name"])
        return 0
    monkeypatch.setattr(QMessageBox, "exec", execute)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda dialog: selected["button"])
    window.publish_button.click()
    assert called == ["channel"]
    assert "쇼츠를 먼저 선택" in seen[-1] and "채널을 연결" in seen[-1]

    _, job = put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    original = window.editor.title.text()
    window.editor.title.setText(original + " 수정")
    selected["name"] = "재렌더링하기"
    window.publish_button.click()
    assert called[-1] == "render" and "재렌더링" in seen[-1] and "채널을 연결" in seen[-1]
    window.editor.title.setText(original)

    account["channel"] = {"id": "UC-test", "title": "테스트 채널"}
    window.update_buttons()
    launches = []
    monkeypatch.setattr(window, "launch", lambda work, on_result=None: launches.append((work, on_result)))
    monkeypatch.setattr(window.publisher, "publish", lambda *args: pytest.fail("Preflight must not upload"))
    record = {"status": "published"}
    monkeypatch.setattr(window.publisher, "upload_record", lambda *args: record)
    def unauthorized(*args):
        raise YouTubeError("invalid grant")
    monkeypatch.setattr(window.publisher.account, "access", unauthorized)
    task = SimpleNamespace(progress=SimpleNamespace(emit=lambda *args: None))
    window.publish_button.click()
    assert len(launches) == 1
    work, confirm = launches[0]
    assert work(task)["issues"][0][0] == "history"
    record["status"] = "uncertain"
    assert work(task)["issues"][0][0] == "history"
    record.clear()
    assert work(task)["issues"][0][0] == "reconnect"
    def offline(*args):
        raise NetworkError("offline")
    monkeypatch.setattr(window.publisher.account, "access", offline)
    assert work(task)["issues"][0][0] == "retry"
    monkeypatch.setattr(window.publisher.account, "access", lambda *args: "mock-token")
    monkeypatch.setattr(window.publisher, "previous_post", lambda *args: None)
    monkeypatch.setattr(window, "publishing_metadata", lambda *args: (Metadata(title="테스트"), "초안"))
    assert work(task)[0].title == "테스트"
    assert len(launches) == 1


def test_quick_publish_respects_saved_defaults_and_confirmation(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from app.desktop_youtube import ChannelDialog
    from app.youtube_publish import Post
    channel = {"id": "UC-test", "title": "테스트 채널"}
    prefs = {"enabled": False, "channel_id": channel["id"], "privacy": "private",
             "made_for_kids": False, "description_template": "{description} / 채널 소개", "hashtags": ["#야구"]}
    dialog = ChannelDialog(channel, prefs, [], window)
    assert not dialog.auto.isChecked()
    assert dialog.values() == prefs
    dialog.deleteLater()
    monkeypatch.setattr(window.publisher.vault, "read", lambda name: {"channel": channel} if name == "account" else {})
    _, job = put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    window.save_posting(prefs)
    launches = []
    monkeypatch.setattr(window, "launch", lambda work, on_result=None: launches.append((work, on_result)))
    monkeypatch.setattr(window.publisher, "upload_record", lambda *args: {})
    monkeypatch.setattr(window.publisher, "previous_post", lambda *args: None)
    monkeypatch.setattr(window.publisher.account, "access", lambda *args: "mock-token")
    monkeypatch.setattr(window, "publishing_metadata", lambda *args: (Metadata(title="테스트", description="설명"), "초안"))
    task = SimpleNamespace(progress=SimpleNamespace(emit=lambda *args: None))
    window.publish_button.click()
    work, confirm = launches[0]
    result = work(task)
    assert result[0].description == "설명 / 채널 소개" and result[0].hashtags == ["야구"]
    calls = []
    def choose(post, channel):
        calls.append(post)
        return "cancel"
    monkeypatch.setattr(window, "quick_publish_choice", choose)
    confirm(result)
    assert len(launches) == 1 and len(calls) == 1
    assert calls[0].privacy == "private" and not calls[0].made_for_kids
    monkeypatch.setattr(window, "quick_publish_choice", lambda *args: "upload")
    confirm(result)
    assert len(launches) == 2
    # Only the explicit confirmation schedules a publisher worker.
    published = []
    monkeypatch.setattr(window.publisher, "publish", lambda *args: published.append(args[1]))
    launches[-1][0](task)
    assert published[0] == calls[0]

    # Public quick upload needs a second explicit confirmation; denial cancels it.
    post = Post(metadata=Metadata(title="공개 테스트"), privacy="public", made_for_kids=False)
    selected = {}
    def execute(dialog):
        selected["button"] = next(button for button in dialog.buttons() if button.text() == "바로 업로드")
        assert "공개 범위: 공개" in dialog.informativeText()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", execute)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda dialog: selected["button"])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    assert desktop.StudioWindow.quick_publish_choice(window, post, channel) == "cancel"
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    assert desktop.StudioWindow.quick_publish_choice(window, post, channel) == "upload"


def test_manual_srt_batch_links_and_status(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    a = tmp_path / "야구.mp4"
    b = tmp_path / "축구.mp4"
    auto = a.with_suffix(".srt")
    for path in (a, b, auto):
        path.touch()
    other = tmp_path / "별도 자막.SRT"
    other.touch()
    window.enqueue([auto, a, b])
    assert list(window.queue) == [a, b]
    assert window.srt_links[a] == auto
    assert "수동 SRT" in window.queue[a].text()
    assert "SRT 없음" in window.queue[b].text()
    window.queue_view.setCurrentItem(window.queue[b])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(other), "SRT"))
    window.srt_button.click()
    assert window.srt_links[b] == other and str(other) in window.srt_status.toolTip()
    window.srt_unlink_button.click()
    assert window.srt_links[b] == "whisper"
    assert "Whisper 사용" in window.queue[b].text()
    window.srt_reset_button.click()
    assert b not in window.srt_links
    window.queue_view.setCurrentItem(window.queue[a])
    window.srt_reset_button.click()
    assert a not in window.srt_links and "자동 SRT" in window.queue[a].text()
    window.srt_unlink_button.click()
    assert window.srt_links[a] == "whisper"
    window.queue_view.setCurrentItem(window.queue[b])
    window.srt_button.click()
    calls = []
    def fake_pipeline(_settings, progress):
        def run(path, *, srt_override=None):
            calls.append((path, srt_override))
            return {"status": "no_highlights"}
        return SimpleNamespace(run=run)
    monkeypatch.setattr(desktop, "build_pipeline", fake_pipeline)
    window.start_button.click()
    until(lambda: window.task is None)
    assert calls == [(a, "whisper"), (b, other)]
    assert auto.exists() and other.exists()
    window.queue_view.setCurrentItem(window.queue[b])
    window.srt_reset_button.click()
    assert b in window.pending()
    # Ambiguous filenames should not override a previous explicit choice.
    third = tmp_path / "다른 폴더"
    third.mkdir()
    same = third / "축구.srt"
    same.touch()
    another = tmp_path / "또 다른 폴더"
    another.mkdir()
    same2 = another / "축구.srt"
    same2.touch()
    window.enqueue([same, same2])
    assert b not in window.srt_links
    assert "자동 연결하지 못한 SRT" in window.status.text()


def test_clip_upload_state_and_studio_shortcut(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    channel = {"id": "UC-test", "title": "테스트 채널"}
    account = {"channel": channel}
    _, job = put_job(settings, tmp_path, film, korean_transcript)
    first, second = sorted(job.glob("short_*.mp4"))
    # The source fixture has identical copies; use different bytes to test exact-version matching.
    second.write_bytes(second.read_bytes() + b"distinct")
    records = {f"UC-test:{digest_file(first)}": {"status": "published", "video_id": "abC_123-aBC",
                "actual_privacy": "private", "session": "not-exposed"},
               f"UC-test:{digest_file(second)}": {"status": "retry"}}
    monkeypatch.setattr(window.publisher.vault, "read", lambda name: account if name == "account" else records)
    window.refresh_results()
    assert "게시 이력 미확인" in window.clips.item(0).text()
    window.upload_status_button.click()
    until(lambda: window.task is None)
    assert "비공개 업로드 완료" in window.clips.item(0).text()
    assert "업로드 실패" in window.clips.item(1).text()
    assert "session" not in window.clip_records[str(first)]
    window.clips.setCurrentRow(0)
    urls = []
    monkeypatch.setattr(desktop.QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True)
    window.studio_button.click()
    assert urls[-1] == "https://studio.youtube.com/video/abC_123-aBC/edit"
    window.editor.title.setText(window.editor.title.text() + " 수정")
    assert "렌더링 필요" in window.clips.item(0).text()
    account["channel"] = {"id": "UC-other", "title": "다른 채널"}
    window.update_buttons()
    assert "업로드 실패" not in window.clips.item(1).text()
    window.studio_button.click()
    assert urls[-1] == "https://studio.youtube.com/"
    account["channel"] = channel
    first.write_bytes(first.read_bytes() + b"changed")
    window.update_buttons()
    assert not window.record_for_clip(window.active, window.active_directory)
    assert window.record_label({"status": "published", "scheduled": "future"}) == "업로드 완료 · 예약 확인 필요"
    assert window.record_label({"status": "published", "actual_schedule": "future"}) == "예약 게시 기록"
    assert window.record_label({"status": "published"}) == "업로드 완료 · 공개 범위 확인 필요"


def test_srt_links_restored_after_restart(window, tmp_path, monkeypatch):
    from app.srt_preferences import KEY
    a = tmp_path / "영상.mp4"
    b = tmp_path / "다른 영상.mp4"
    srt = tmp_path / "교정본.srt"
    for path in (a, b, srt):
        path.write_bytes(b"fixture")
    window.enqueue([a, b])
    assert window.set_srt_link(a, srt)
    assert window.set_srt_link(b, "whisper")
    store = QSettings(window.store.fileName(), QSettings.Format.IniFormat)
    restored = desktop.StudioWindow(window.settings, store)
    try:
        restored.enqueue([a, b])
        assert restored.srt_links == {a: srt, b: "whisper"}
        assert "수동 SRT" in restored.queue[a].text()
        assert "Whisper 사용" in restored.queue[b].text()
        srt.unlink()
        restored.mark_item(a, "대기")
        assert "SRT 연결 오류" in restored.queue[a].text()
        a.write_bytes(b"replacement video file")
        restored.mark_item(a, "대기")
        assert "SRT 연결 재확인 필요" in restored.queue[a].text()
        monkeypatch.setattr(restored, "pending", lambda: [a])
        monkeypatch.setattr(restored, "launch", lambda *_: pytest.fail("Stale link must block processing"))
        restored.start_queue()
        assert "다시 확인" in restored.status.text()
        assert restored.set_srt_link(a, None)
        assert restored.set_srt_link(b, None)
        store.sync()
        assert json.loads(store.value(KEY)) == {}
    finally:
        restored.close()
        restored.deleteLater()


def test_in_app_update_check_and_confirmed_download(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from app.updater import Release
    window.installed_version = "0.7.1"
    monkeypatch.setattr(desktop, "latest_release", lambda current: None)
    window.update_button.click()
    until(lambda: window.task is None)
    assert "최신 버전" in window.status.text()
    release = Release("0.7.2", 10)
    monkeypatch.setattr(desktop, "latest_release", lambda current: release)
    choices = {"text": "취소"}
    calls = []
    def exec_dialog(dialog):
        return 0
    monkeypatch.setattr(QMessageBox, "exec", exec_dialog)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda dialog: next(b for b in dialog.buttons() if b.text() == choices["text"]))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    def download(item, folder, progress):
        calls.append((item, folder))
        progress(100, "update_download")
        return folder / item.filename
    monkeypatch.setattr(desktop, "download_installer", download)
    window.update_button.click()
    until(lambda: window.task is None)
    assert calls == []
    choices["text"] = "설치 파일 다운로드"
    window.update_button.click()
    until(lambda: window.task is None and bool(calls))
    assert calls == [(release, tmp_path)]
    assert "SHA-256 검증 완료" in window.status.text()


def test_individual_caption_visibility_preserves_srt_and_other_clips(window, settings, tmp_path, film, korean_transcript):
    from app.editing import read_edit
    source, job = put_job(settings, tmp_path, film, korean_transcript)
    settings.render.burn_captions = True
    original = digest_file(job / "short_01.mp4")
    original_second = digest_file(job / "short_02.mp4")
    window.refresh_results()
    editor = window.editor
    assert editor.caption_display.currentData() == "inherit"
    editor.caption_display.setCurrentIndex(editor.caption_display.findData("off"))
    editor.title_mode.setCurrentIndex(editor.title_mode.findData("full"))
    assert editor.edit().burn_captions is False
    window.clips.setCurrentRow(1)
    assert editor.caption_display.currentData() == "inherit"
    window.clips.setCurrentRow(0)
    assert editor.caption_display.currentData() == "off"
    editor.render_button.click()
    until(lambda: window.task is None, timeout=20000)
    output = window.active_directory
    assert output != job
    assert json_read(output / "edit.json")["burn_captions"] is False
    assert json_read(output / "report.json")["burn_captions"] is False
    assert "기존 자막입니다." in (output / "short_01.srt").read_text(encoding="utf-8-sig")
    ass = (output / "short_01.ass").read_text(encoding="utf-8-sig")
    assert not any(",Caption," in line for line in ass.splitlines() if line.startswith("Dialogue:"))
    assert any(",Title," in line for line in ass.splitlines() if line.startswith("Dialogue:"))
    assert read_edit(window.active, output).burn_captions is False
    assert settings.render.burn_captions is True
    assert digest_file(job / "short_01.mp4") == original
    assert digest_file(job / "short_02.mp4") == original_second
    window.clips.setCurrentRow(1)
    assert editor.caption_display.currentData() == "inherit"
    editor.caption_display.setCurrentIndex(editor.caption_display.findData("on"))
    assert editor.edit().burn_captions is True
    window.clips.setCurrentRow(0)
    assert editor.caption_display.currentData() == "off"


def test_candidate_review_dialog_selection_and_worker_handoff(window, tmp_path, monkeypatch):
    from app.validation import Highlight
    candidates = tuple(Highlight(start=i * 20, end=i * 20 + 20, title=f"후보 {i}",
                                 summary=f"대본 {i}", reason="테스트", score=80, method="rules")
                       for i in range(3))
    request = desktop.CandidateRequest(tmp_path / "source.mp4", candidates, (0,), 2)
    dialog = desktop.CandidateDialog(request, window)
    assert dialog.selected_indices() == [0]
    dialog.checks[1].setChecked(True)
    assert dialog.proceed.isEnabled()
    dialog.checks[2].setChecked(True)
    assert not dialog.proceed.isEnabled()
    dialog.checks[0].setChecked(False)
    assert dialog.selected_indices() == [1, 2]
    assert dialog.proceed.isEnabled()
    dialog.deleteLater()
    completed = []
    def choose(dialog):
        dialog.checks[0].setChecked(False)
        dialog.checks[2].setChecked(True)
        return 1
    monkeypatch.setattr(desktop.CandidateDialog, "exec", choose)
    window.launch(lambda task: task.choose_candidates(request.source, candidates, (0,), 2),
                  completed.append)
    until(lambda: window.task is None and bool(completed))
    assert completed == [[2]]
    monkeypatch.setattr(desktop.CandidateDialog, "exec", lambda _: 0)
    window.launch(lambda task: task.choose_candidates(request.source, candidates, (0,), 2),
                  completed.append)
    until(lambda: window.task is None and len(completed) == 2)
    assert completed[-1] is None


def test_caption_tools_and_manual_line_breaks(window, settings, tmp_path, film, korean_transcript):
    from PySide6.QtCore import QItemSelectionModel
    put_job(settings, tmp_path, film, korean_transcript)
    window.refresh_results()
    editor = window.editor
    editor.replace_caption_rows([{"start": 0.5, "end": 2.0, "text": "첫 번째 문장 두 번째 문장"}])
    original = editor.caption_rows()
    editor.cues.selectRow(0)
    editor.caption_split_button.click()
    parts = editor.edit().captions
    assert len(parts) == 2 and parts[0].start == 0.5 and parts[-1].end == 2.0
    assert parts[0].end == parts[1].start
    assert " ".join(part.text for part in parts) == original[0]["text"]
    editor.caption_undo_button.click()
    assert editor.caption_rows() == original
    editor.cues.selectRow(0)
    editor.caption_split_button.click()
    model = editor.cues.selectionModel()
    for row in (0, 1):
        model.select(editor.cues.model().index(row, 0),
                     QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    assert editor.caption_merge_button.isEnabled()
    editor.caption_merge_button.click()
    assert editor.edit().captions == [Caption.model_validate(original[0])]
    editor.caption_undo_button.click()
    assert len(editor.edit().captions) == 2
    edited, count = replace_caption_text(editor.edit().captions, "문장", "발언")
    assert count == 2 and [(x.start, x.end) for x in edited] == [(x.start, x.end) for x in editor.edit().captions]
    editor.replace_caption_rows([{"start": 0.5, "end": 2.0, "text": "첫 줄\n둘째 줄"}])
    cues = edited_cues(editor.edit(), 20)
    assert len(cues) == 1 and cues[0].lines == ("첫 줄", "둘째 줄")
    assert cues[0].start == 0.5 and cues[0].end == 2.0
    editor.cues.item(0, 2).setText("수동 변경")
    assert not editor.caption_undo_button.isEnabled()
    window.clips.setCurrentRow(1)
    assert not editor.caption_undo_button.isEnabled()
    assert editor.edit().captions[0].text == "기존 자막입니다."


def test_remove_and_restore_queue_and_results(window, settings, tmp_path, film, korean_transcript, monkeypatch):
    from PySide6.QtWidgets import QMessageBox, QInputDialog
    from app.editing import jobs_in
    source, job = put_job(settings, tmp_path, film, korean_transcript)
    window.enqueue([source])
    assert window.remove_queue_button.isEnabled()
    window.remove_queue_button.click()
    assert window.queue_view.count() == 0 and window.queue == {}
    assert source.is_file()
    window.refresh_results()
    assert window.clips.count() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    window.remove_clip_action.trigger()
    assert window.clips.count() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    removed = window.active.stem
    window.remove_clip_action.trigger()
    assert window.clips.count() == 1 and window.active.stem != removed
    assert (job / (removed + ".mp4")).is_file()
    window.refresh_results()
    assert window.clips.count() == 1
    assert len(jobs_in(settings.paths.output, include_hidden=True)[0][1]) == 2
    window.remove_job_action.trigger()
    assert window.clips.count() == 0 and window.active is None
    assert not window.remove_clip_action.isEnabled()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    window.restore_results_action.trigger()
    assert window.clips.count() == 2 and source.is_file()
    window.refresh_results()
    assert window.clips.count() == 2


def test_history_management_dialog(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from app.desktop_youtube import HistoryDialog, PublishDialog
    from app.youtube_publish import Publisher, Post
    from app.youtube_auth import Vault
    vault = Vault(tmp_path / "isolated-youtube")
    channel = {"id": "test", "title": "테스트 채널"}
    vault.write("account", {"channel": channel})
    post = Post(metadata=Metadata(title="기존 신청"), made_for_kids=False)
    key = "test:" + "1" * 64
    published = "test:" + "2" * 64
    blocked = "test:" + "3" * 64
    base = {"title": post.metadata.title, "channel": channel["title"], "privacy": "private",
            "scheduled": None, "video_id": None, "session": None, "status": "retry", "payload": post.payload(),
            "post": post.model_dump(mode="json"), "final_sent": False, "updated": "2026-12-18T00:00:00Z"}
    vault.write("uploads", {key: base, published: base | {"title": "게시된 영상", "status": "published",
                                                         "video_id": "abcdE123_-X", "final_sent": True},
                            blocked: base | {"title": "확인 필요", "status": "uncertain", "final_sent": True}})
    publisher = Publisher(vault)
    dialog = HistoryDialog(publisher, channel, window)
    def select_key(value):
        dialog.entries.setCurrentRow(next(i for i, row in enumerate(dialog.rows) if row["key"] == value))
    def amend(popup):
        assert popup.save_only
        popup.title.setText("수정한 제목")
        popup.accept()
        return 1
    try:
        select_key(key)
        assert dialog.edit_button.isEnabled() and dialog.remove_button.isEnabled()
        monkeypatch.setattr(PublishDialog, "exec", amend)
        dialog.edit_button.click()
        assert vault.read("uploads")[key]["title"] == "수정한 제목"
        select_key(published)
        assert not dialog.edit_button.isEnabled() and not dialog.remove_button.isEnabled()
        urls = []
        monkeypatch.setattr("app.desktop_youtube.QDesktopServices.openUrl", lambda url: urls.append(url.toString()) or True)
        dialog.studio_button.click()
        assert urls == ["https://studio.youtube.com/video/abcdE123_-X/edit"]
        dialog.hide_button.click()
        assert not any(row["key"] == published for row in dialog.rows)
        dialog.show_hidden.setChecked(True)
        select_key(published)
        assert dialog.hide_button.text() == "이력 복원"
        dialog.hide_button.click()
        select_key(blocked)
        assert not dialog.edit_button.isEnabled() and not dialog.remove_button.isEnabled() and not dialog.hide_button.isEnabled()
        select_key(key)
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
        dialog.remove_button.click()
        assert key not in vault.read("uploads") and published in vault.read("uploads")
    finally:
        dialog.deleteLater()
