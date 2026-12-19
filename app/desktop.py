"""Windows-oriented desktop client for the existing shorts pipeline."""

import argparse
import json
import logging
import re
import sys
import time
from pathlib import Path
from threading import Event
from subprocess import TimeoutExpired

from PySide6.QtCore import QCoreApplication, QEvent, QSettings, QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QScrollArea, QFileDialog, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow,
    QInputDialog, QMenu, QMessageBox, QProgressBar, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from app.cancel import Cancellation, Cancelled, check
from app.config import ROOT, Settings, load_settings
from app.desktop_brand import BrandDialog, BrandPresets
from app.desktop_title import TitlePreview
from app.desktop_thumbnail import ThumbnailDialog
from app.desktop_widgets import LAYOUTS, STYLE, Editor, Preview, SettingsDialog, apply_preferences, button, divider, label
from app.desktop_youtube import PRIVACY, ChannelDialog, DownloadDialog, HistoryDialog, PublishDialog
from app.editing import Clip, hidden_stems, jobs_in, read_edit, render_edit, set_hidden, source_captions
from app.external_srt import sidecar_for
from app.srt_preferences import KEY as SRT_LINKS_KEY, dump_links, load_links, needs_relink, source_version
from app.hardware import inspect, ollama_profile
from app.local_llm import Ollama
from app.title_candidates import title_candidates
from app.pipeline import Pipeline, videos_in
from app import review_preferences
from app.media import probe
from app.youtube_auth import NetworkError, YouTubeError
from app.validation import VIDEO_SUFFIXES, Transcript, file_snapshot, json_read, json_write
from app.watcher import Watcher
from app.updater import installed_version, latest_release, download_installer
from app.youtube_download import download
from app.youtube_publish import Metadata, Post, Publisher, metadata_for, saved_post, apply_posting_template

LOGGER = logging.getLogger(__name__)
STAGES = {"inspect": "영상 확인", "transcribe": "AI 음성 분석", "external_srt": "외부 SRT 읽는 중", "review": "자막 검토", "highlight": "하이라이트 선정", "candidate_review": "쇼츠 후보 검토",
          "titles": "AI 제목 생성", "layout": "화면 구성", "render": "영상 렌더링", "done": "완료", "download": "YouTube 다운로드",
          "download_merge": "영상·음성 합치는 중", "upload": "YouTube 업로드", "metadata": "게시 정보 작성", "update_download": "업데이트 설치 파일 다운로드"}
RESULTS = {"completed": "완료", "no_highlights": "추천 구간 없음", "failed": "오류", "cancelled": "사용자 중단"}


class CandidateRequest:
    def __init__(self, source, pool, defaults, limit):
        self.source, self.pool, self.defaults, self.limit = source, pool, defaults, limit
        self.selection = None
        self.done = Event()


class CandidateDialog(QDialog):
    def __init__(self, request, parent=None):
        super().__init__(parent)
        self.request = request
        self.setWindowTitle("쇼츠 후보 검토")
        self.resize(720, 620)
        layout = QVBoxLayout(self)
        heading = label(request.source.name, "title")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(label(f"제작할 구간을 최대 {request.limit}개 선택하세요. 자동 추천은 미리 선택됩니다.", "muted"))
        layout.addWidget(label("구간 검토 모드에서는 자동 업로드하지 않습니다.", "muted"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        rows = QVBoxLayout(body)
        self.checks = []
        for i, clip in enumerate(request.pool):
            mark = " · 자동 추천" if i in request.defaults else ""
            kind = "AI 평가" if clip.method == "ollama" else "규칙 평가"
            checkbox = QCheckBox(f"{clip.start:.1f}–{clip.end:.1f}초 · {clip.score:.1f}점 · {kind}{mark}")
            checkbox.setChecked(i in request.defaults)
            self.checks.append(checkbox)
            rows.addWidget(checkbox)
            preview = label(clip.summary or clip.title)
            preview.setWordWrap(True)
            rows.addWidget(preview)
            reason = label(clip.reason, "muted")
            reason.setWordWrap(True)
            rows.addWidget(reason)
            rows.addWidget(divider())
        rows.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        self.count = label("", "muted")
        layout.addWidget(self.count)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.proceed = controls.button(QDialogButtonBox.StandardButton.Ok)
        self.proceed.setText("선택한 쇼츠 제작")
        controls.button(QDialogButtonBox.StandardButton.Cancel).setText("이번 영상 취소")
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        for checkbox in self.checks:
            checkbox.toggled.connect(self.update_selection)
        self.update_selection()

    def selected_indices(self):
        return [i for i, checkbox in enumerate(self.checks) if checkbox.isChecked()]

    def update_selection(self):
        count = len(self.selected_indices())
        self.count.setText(f"선택 {count} / {self.request.limit}개")
        self.proceed.setEnabled(1 <= count <= self.request.limit)

    def accept(self):
        if 1 <= len(self.selected_indices()) <= self.request.limit:
            super().accept()


class Task(QThread):
    progress = Signal(int, str)
    source = Signal(object)
    reported = Signal(object, object)
    failed = Signal(str)
    notice = Signal(str, bool)
    candidate_requested = Signal(object)

    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.ok = False
        self.cancellation = Cancellation()

    def choose_candidates(self, source, pool, defaults, limit):
        request = CandidateRequest(source, pool, defaults, limit)
        self.candidate_requested.emit(request)
        while not request.done.wait(0.1):
            check()
        check()
        return request.selection

    def run(self):
        try:
            with self.cancellation.scope():
                check()
                self.result = self.operation(self)
            self.ok = True
        except Cancelled:
            pass
        except Exception as exc:
            if not self.cancellation.requested:
                LOGGER.exception("Desktop task failed")
                self.failed.emit(str(exc))


def build_pipeline(settings: Settings, progress) -> Pipeline:
    hardware = inspect(ROOT, settings.highlights.ollama_url)
    if not all((hardware.ffmpeg, hardware.ffprobe, hardware.libass, hardware.libx264)):
        raise ValueError("FFmpeg·FFprobe를 찾을 수 없거나 렌더링을 지원하지 않습니다. 설치 스크립트를 확인하세요.")
    return Pipeline(settings, hardware, progress)


def panel(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 15, 15, 15)
    layout.setSpacing(10)
    layout.addWidget(label(title, "title"))
    return frame, layout


class StudioWindow(QMainWindow):
    def __init__(self, settings: Settings, store: QSettings):
        super().__init__()
        self.settings = settings
        self.store = store
        self.publisher = Publisher()
        self.base_brand = settings.brand
        try:
            self.brand_presets = BrandPresets.model_validate_json(store.value("brand-presets", "{}"))
        except (TypeError, ValueError):
            self.brand_presets = BrandPresets()
        self.settings.brand = self.brand_presets.entries.get(self.brand_presets.active, self.base_brand)
        try:
            self.posting = json.loads(store.value("youtube-posting", "{}"))
            if not isinstance(self.posting, dict):
                self.posting = {}
        except (TypeError, ValueError):
            self.posting = {}
        self.queue: dict[Path, QListWidgetItem] = {}
        self.srt_links, self.srt_source_versions = load_links(store.value(SRT_LINKS_KEY, "{}"))
        self.clip_records = {}
        self.clip_records_channel = None
        self.uploading_path = None
        self.library: dict[str, list[Clip]] = {}
        self.drafts: dict[tuple[Path, str], dict] = {}
        self.task: Task | None = None
        self.watcher: Watcher | None = None
        self.active: Clip | None = None
        self.active_directory: Path | None = None
        self.baseline: dict | None = None
        self.current_source: Path | None = None
        self.latest_result: str | None = None
        self.exit_after_stop = False
        self.confirming_stop = False
        self.setAcceptDrops(True)
        self.setWindowTitle("AI Shorts Studio")
        self.resize(1420, 880)
        self.setMinimumSize(1060, 700)

        self.files_button = button("파일 추가")
        self.folder_button = button("폴더 추가")
        self.url_button = button("YouTube URL 추가")
        self.channel_button = button("YouTube 채널")
        self.publish_button = button("YouTube 업로드")
        self.publish_button.setAccessibleName("YouTube 업로드")
        self.publish_button.setMinimumSize(200, 46)
        self.publish_button.setStyleSheet("""
            QPushButton { background: #c62828; color: #ffffff; border: 1px solid #ef5350;
                          border-radius: 8px; font-size: 15px; font-weight: 700; padding: 8px 16px;
                          min-width: 166px; min-height: 30px; }
            QPushButton:hover { background: #e53935; }
            QPushButton:focus { border: 2px solid #ffffff; }
            QPushButton:pressed { background: #a51f1f; }
            QPushButton:disabled { background: #3d3035; color: #b5a5ac; border-color: #58454c; }
        """)
        self.publish_status = label("업로드할 쇼츠를 먼저 선택해 주세요.", "muted")
        self.publish_status.setAccessibleName("YouTube 업로드 준비 상태")
        self.publish_status.setWordWrap(True)
        self.upload_status_button = button("게시 상태 확인")
        self.history_button = button("게시 이력 관리")
        self.studio_button = button("YouTube Studio")
        self.start_button = button("AI 분석 시작", primary=True)
        self.start_button.setEnabled(False)
        self.review_candidates = QCheckBox("렌더링 전 쇼츠 후보 검토")
        self.review_candidates.setToolTip("선택한 영상의 추천 후보를 확인하고 제작할 구간을 고릅니다. 이 모드에서는 자동 업로드하지 않습니다.")
        self.watch_button = button("자동 처리")
        self.watch_button.setCheckable(True)
        self.watch_button.setToolTip("input 폴더에 복사가 끝난 영상을 자동으로 처리합니다.")
        self.settings_button = button("설정")
        self.update_button = button("업데이트 확인")
        try:
            self.installed_version = installed_version(ROOT)
        except (OSError, ValueError):
            self.installed_version = None
        self.update_button.setToolTip("현재 버전: " + (self.installed_version or "확인 불가"))
        self.brand_button = button("채널 브랜드")
        self.open_button = button("결과 폴더 열기")
        self.queue_view = QListWidget()
        self.queue_view.setAccessibleName("작업 대기열")
        self.queue_view.setMinimumHeight(64)
        self.remove_queue_button = button("선택 제거")
        self.remove_queue_button.setToolTip("대기열에서만 제거합니다. 원본 파일과 SRT는 유지합니다.")
        self.srt_button = button("SRT 연결·변경")
        self.srt_reset_button = button("자동 매칭")
        self.srt_unlink_button = button("Whisper 사용")
        self.srt_status = label("영상 선택 후 자막 연결 가능", "muted")
        self.srt_status.setWordWrap(True)
        self.srt_status.setAccessibleName("선택 영상 자막 연결 경로")
        self.srt_unlink_button.setToolTip("이 영상만 외부 자막 연결을 해제하고 Whisper를 사용합니다.")
        self.srt_reset_button.setToolTip("개별 지정 대신 제작 설정의 자동 매칭 정책을 사용합니다.")
        self.results = QComboBox()
        self.results.setAccessibleName("완료된 작업")
        self.clips = QListWidget()
        self.clips.setAccessibleName("생성된 쇼츠")
        self.clips.setMinimumHeight(64)
        self.result_management_button = button("제거·복원")
        self.result_management_button.setAccessibleName("생성된 쇼츠 제거 및 복원")
        self.result_management_menu = QMenu(self)
        self.remove_clip_action = self.result_management_menu.addAction("쇼츠 제거")
        self.remove_job_action = self.result_management_menu.addAction("작업 전체 제거")
        self.result_management_menu.addSeparator()
        self.restore_results_action = self.result_management_menu.addAction("제거한 결과 복원")
        self.result_management_button.setMenu(self.result_management_menu)
        for view in (self.queue_view, self.clips):
            view.setWordWrap(True)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preview = Preview()
        self.title_preview = TitlePreview()
        self.thumbnail_button = button("썸네일 편집")
        self.thumbnail_button.clicked.connect(self.edit_thumbnail)
        self.title_candidates_button = button("제목 후보 선택")
        self.regenerate_titles_button = button("AI 제목 다시 생성")
        self.title_preview_button = button("타이틀 미리보기")
        self.title_preview_button.setCheckable(True)
        self.previews = QStackedWidget()
        self.previews.addWidget(self.preview)
        self.previews.addWidget(self.title_preview)
        self.selection_method = label("", "muted")
        self.selection_method.setWordWrap(True)
        self.editor = Editor()
        self.update_title_brand()
        self.editor.setEnabled(False)
        self.status = label("영상 또는 폴더를 추가해 시작하세요.", "muted")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("현재 영상 처리 진행률")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(230)
        self.stop_button = button("작업 중단")
        self.stop_button.setEnabled(False)
        self.timer = QTimer(self)

        self.build()
        self.files_button.clicked.connect(self.choose_files)
        self.srt_button.clicked.connect(self.choose_srt)
        self.srt_reset_button.clicked.connect(lambda: self.set_srt_link(self.selected_queue_source(), None))
        self.srt_unlink_button.clicked.connect(lambda: self.set_srt_link(self.selected_queue_source(), "whisper"))
        self.queue_view.currentItemChanged.connect(lambda *_: self.update_srt_controls())
        self.remove_queue_button.clicked.connect(self.remove_queue_source)
        self.remove_clip_action.triggered.connect(lambda: self.remove_results(False))
        self.remove_job_action.triggered.connect(lambda: self.remove_results(True))
        self.restore_results_action.triggered.connect(self.restore_results)
        self.folder_button.clicked.connect(self.choose_folder)
        self.url_button.clicked.connect(self.choose_youtube)
        self.channel_button.clicked.connect(self.youtube_channel)
        self.history_button.clicked.connect(self.upload_history)
        self.publish_button.clicked.connect(self.prepare_publish)
        self.upload_status_button.clicked.connect(lambda: self.refresh_upload_states())
        self.studio_button.clicked.connect(self.open_youtube_studio)
        self.start_button.clicked.connect(self.start_queue)
        self.watch_button.toggled.connect(self.toggle_watch)
        self.settings_button.clicked.connect(self.open_settings)
        self.update_button.clicked.connect(self.check_for_updates)
        self.brand_button.clicked.connect(self.open_brand)
        self.open_button.clicked.connect(self.open_folder)
        self.results.currentIndexChanged.connect(self.load_clips)
        self.clips.currentRowChanged.connect(self.load_clip)
        self.editor.changed.connect(self.save_draft)
        self.editor.changed.connect(self.refresh_title_preview)
        self.title_preview_button.toggled.connect(self.toggle_title_preview)
        self.title_candidates_button.clicked.connect(self.choose_titles)
        self.regenerate_titles_button.clicked.connect(self.regenerate_titles)
        self.editor.render_requested.connect(self.rerender)
        self.editor.load_captions_requested.connect(self.load_captions)
        self.timer.timeout.connect(self.poll_watch)
        self.stop_button.clicked.connect(self.request_stop)
        self.quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        self.quit_shortcut.activated.connect(self.close)
        self.refresh_results()

    def build(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame()
        header.setObjectName("header")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(20, 13, 20, 13)
        bar.addWidget(label("AI Shorts Studio", "appName"))
        bar.addStretch(1)
        for widget in (self.watch_button, self.open_button, self.channel_button, self.brand_button, self.settings_button, self.update_button):
            bar.addWidget(widget)
        outer.addWidget(header)

        body = QWidget()
        area = QVBoxLayout(body)
        area.setContentsMargins(16, 16, 16, 14)
        area.setSpacing(12)
        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.setHandleWidth(11)
        left, left_layout = panel("작업 대기열")
        left.setMinimumWidth(244)
        left_layout.setContentsMargins(12, 10, 12, 10)
        left_layout.setSpacing(6)
        queue_title = left_layout.takeAt(0).widget()
        queue_header = QHBoxLayout()
        queue_header.addWidget(queue_title, 1)
        queue_header.addWidget(self.remove_queue_button)
        left_layout.addLayout(queue_header)
        drop = label("영상·SRT·폴더를 여기에 놓으세요")
        drop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop.setObjectName("dropZone")
        left_layout.addWidget(drop)
        add = QHBoxLayout()
        add.addWidget(self.files_button)
        add.addWidget(self.folder_button)
        left_layout.addLayout(add)
        left_layout.addWidget(self.url_button)
        left_layout.addWidget(self.queue_view, 2)
        srt_row = QHBoxLayout()
        for control in (self.srt_button, self.srt_reset_button, self.srt_unlink_button):
            srt_row.addWidget(control)
        left_layout.addLayout(srt_row)
        left_layout.addWidget(self.srt_status)
        left_layout.addWidget(self.review_candidates)
        left_layout.addWidget(self.start_button)
        left_layout.addWidget(divider())
        result_header = QHBoxLayout()
        result_header.addWidget(label("생성된 쇼츠", "title"), 1)
        result_header.addWidget(self.result_management_button)
        left_layout.addLayout(result_header)
        left_layout.addWidget(self.results)
        left_layout.addWidget(self.clips, 3)
        center, center_layout = panel("미리보기")
        center_layout.addWidget(self.selection_method)
        title_actions = QHBoxLayout()
        title_actions.addWidget(self.title_candidates_button)
        title_actions.addWidget(self.regenerate_titles_button)
        center_layout.addLayout(title_actions)
        center_layout.addWidget(self.title_preview_button)
        center_layout.addWidget(self.thumbnail_button)
        center_layout.addWidget(self.previews, 1)
        right, right_layout = panel("쇼츠 편집")
        right.setMinimumWidth(335)
        right_layout.addWidget(self.editor, 1)
        for item in (left, center, right):
            panes.addWidget(item)
        panes.setSizes([302, 548, 504])
        panes.setStretchFactor(0, 1)
        panes.setStretchFactor(1, 2)
        panes.setStretchFactor(2, 2)
        area.addWidget(panes, 1)

        posting_bar = QFrame()
        posting_bar.setObjectName("footer")
        posting_row = QHBoxLayout(posting_bar)
        posting_row.setContentsMargins(13, 7, 13, 7)
        posting_row.addWidget(label("YouTube 게시", "title"))
        posting_row.addWidget(self.publish_status, 1)
        posting_row.addWidget(self.upload_status_button)
        posting_row.addWidget(self.history_button)
        posting_row.addWidget(self.studio_button)
        posting_row.addWidget(self.publish_button)
        area.addWidget(posting_bar)

        footer = QFrame()
        footer.setObjectName("footer")
        foot = QHBoxLayout(footer)
        foot.setContentsMargins(13, 9, 13, 9)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.progress)
        foot.addWidget(self.stop_button)
        area.addWidget(footer)
        outer.addWidget(body, 1)
        self.setCentralWidget(root)

    def set_status(self, text: str, error: bool = False):
        self.status.setText(text)
        self.status.setProperty("role", "error" if error else "muted")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def choose_files(self):
        suffixes = " ".join("*" + extension for extension in sorted(VIDEO_SUFFIXES))
        selected, _ = QFileDialog.getOpenFileNames(self, "영상 및 SRT 선택", "", f"영상 및 자막 ({suffixes} *.srt *.SRT)")
        self.enqueue([Path(path) for path in selected])

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "영상이 들어 있는 폴더 선택")
        if path:
            self.enqueue([Path(path)])

    def choose_youtube(self):
        dialog = DownloadDialog(self)
        try:
            if not dialog.exec():
                return
            url, confirmed = dialog.url.text(), dialog.confirm.isChecked()
        finally:
            dialog.deleteLater()
        settings, posting = self.settings.model_copy(deep=True), self.posting.copy()
        self.progress.setValue(0)
        self.set_status("YouTube 다운로드 준비 중")

        def work(task):
            path = download(url, settings.paths.input, confirmed, task.progress.emit)
            self.process_source(task, build_pipeline(settings, task.progress.emit), path, settings, posting)

        self.launch(work)

    def save_posting(self, values: dict):
        self.posting = values
        self.store.setValue("youtube-posting", json.dumps(values))
        self.store.sync()
        self.update_publish_button()

    def youtube_channel(self):
        try:
            channel = self.publisher.vault.read("account").get("channel", {})
            history = self.publisher.history()
        except (OSError, ValueError) as exc:
            self.set_status(f"로컬 YouTube 정보를 읽을 수 없습니다. {exc}", True)
            return
        dialog = ChannelDialog(channel, self.posting, history, self)
        try:
            if not dialog.exec():
                return
            action, client_path, values = dialog.action, dialog.client_path, dialog.values()
        finally:
            dialog.deleteLater()
        if action == "history":
            self.upload_history()
        elif action == "connect":
            self.set_status("브라우저에서 Google에 로그인하고 YouTube 채널을 선택하세요.")

            def connected(result):
                self.save_posting({})
                self.set_status(f"YouTube 채널 연결 완료 · {result['title']}")

            self.launch(lambda _: self.publisher.account.connect(client_path), connected)
        elif action == "disconnect":
            def disconnected(revoked):
                self.save_posting({})
                detail = ("YouTube 채널 연결을 해제했습니다." if revoked else
                          "로컬 연결을 해제했습니다. Google 계정에서 앱 권한을 확인하세요.")
                self.set_status(detail, not revoked)

            self.launch(lambda _: self.publisher.account.disconnect(), disconnected)
        else:
            self.save_posting(values)
            self.set_status("YouTube 게시 설정을 저장했습니다.")

    def upload_history(self):
        if self.task or self.watch_button.isChecked():
            return
        try:
            channel = self.publisher.vault.read("account").get("channel", {})
            dialog = HistoryDialog(self.publisher, channel, self)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()
            # Clear cached receipts after management; reread them by file hash
            # before showing status or starting another upload.
            self.clip_records.clear()
            self.update_buttons()
            if self.active and channel:
                self.refresh_upload_states()
        except (OSError, ValueError, YouTubeError) as exc:
            self.set_status(f"게시 이력을 읽을 수 없습니다. {exc}", True)

    @staticmethod
    def publishing_metadata(path, title, summary, settings):
        subtitles = path.with_suffix(".srt")
        lines = subtitles.read_text(encoding="utf-8-sig").splitlines() if subtitles.is_file() else []
        captions = " ".join(line for line in lines if line.strip() and not line.isdecimal() and " --> " not in line)
        return metadata_for(title, summary, captions, settings)

    def publish_issues(self):
        """Return local, actionable issues without network or large file reads."""
        if self.task:
            return [("busy", "현재 다른 작업이 진행 중입니다.")], None
        clip, directory = self.active, self.active_directory
        problems = []
        if not clip or not directory:
            problems.append(("select", "업로드할 쇼츠를 먼저 선택해 주세요."))
        else:
            if (clip.job, clip.stem) in self.drafts:
                problems.append(("render", "편집을 반영하려면 쇼츠를 재렌더링한 뒤 게시하세요."))
            path = directory / (clip.stem + ".mp4")
            try:
                if not path.is_file() or path.stat().st_size <= 0:
                    problems.append(("render", "렌더링된 MP4 파일이 없거나 비어 있습니다."))
            except OSError:
                problems.append(("render", "렌더링된 MP4 파일을 읽을 수 없습니다."))
        channel = None
        try:
            channel = self.publisher.vault.read("account").get("channel")
            if not isinstance(channel, dict) or not channel.get("id"):
                channel = None
                problems.append(("channel", "YouTube 채널 메뉴에서 먼저 채널을 연결하세요."))
        except (OSError, ValueError, AttributeError):
            problems.append(("reconnect", "로컬 YouTube 연결 정보를 읽을 수 없습니다."))
        if any(code == "render" for code, _ in problems) and (not clip or not clip.source.is_file()):
            problems = [("folder", message + " 원본 영상 위치를 확인하세요.") if code == "render" else (code, message)
                        for code, message in problems]
        return problems, channel

    def publish_readiness(self):
        issues, channel = self.publish_issues()
        return [message for _, message in issues], channel

    def focus_upload_clip(self):
        self.clips.setFocus()
        if self.clips.count() and self.clips.currentRow() < 0:
            self.clips.setCurrentRow(0)

    def reconnect_youtube(self):
        if self.task:
            return
        path, _ = QFileDialog.getOpenFileName(self, "데스크톱 OAuth 클라이언트 JSON", "", "JSON (*.json)")
        if not path:
            return
        if QMessageBox.question(self, "YouTube 다시 연결", "Google 로그인으로 연결 정보를 갱신할까요? 기존 업로드 이력은 유지됩니다.") != QMessageBox.StandardButton.Yes:
            return
        def connected(channel):
            if self.posting.get("channel_id") != channel["id"]:
                self.save_posting({})
            self.update_buttons()
            self.set_status(f"YouTube 채널 연결 완료 · {channel['title']}")
        self.launch(lambda _: self.publisher.account.connect(Path(path)), connected)

    def show_publish_issues(self, issues):
        self.set_status(" · ".join(message for _, message in issues), True)
        if self.task:
            return
        actions = {
            "select": ("쇼츠 선택하기", self.focus_upload_clip),
            "channel": ("채널 연결하기", self.youtube_channel),
            "reconnect": ("다시 인증하기", self.reconnect_youtube),
            "render": ("재렌더링하기", self.rerender),
            "folder": ("결과 폴더 확인", self.open_folder),
            "history": ("기존 업로드 관리", self.upload_history),
            "retry": ("다시 확인하기", self.prepare_publish),
            "edit": ("편집 정보 확인", lambda: self.editor.title.setFocus()),
        }
        dialog = QMessageBox(self)
        dialog.setWindowTitle("YouTube 업로드 준비")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText("업로드 전에 다음 항목을 확인하세요.")
        dialog.setInformativeText("\n".join("• " + message for _, message in issues))
        choices = {}
        for code in dict.fromkeys(code for code, _ in issues):
            if code in actions:
                name, action = actions[code]
                choices[dialog.addButton(name, QMessageBox.ButtonRole.ActionRole)] = action
        close = dialog.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(close)
        dialog.setEscapeButton(close)
        try:
            dialog.exec()
            action = choices.get(dialog.clickedButton())
        finally:
            dialog.deleteLater()
        if action and not self.task:
            action()

    def update_publish_button(self):
        problems, _ = self.publish_readiness()
        ready = "게시 정보 확인 가능 · 인증과 게시 설정은 다음 단계에서 확인합니다."
        detail = "\n".join(problems) if problems else ready
        self.publish_button.setEnabled(self.task is None)
        self.publish_button.setToolTip(detail)
        self.publish_status.setToolTip(detail)
        summary = problems[0] + (f" (외 {len(problems) - 1}건)" if len(problems) > 1 else "") if problems else ready
        self.publish_status.setText(summary)
        self.publish_status.setProperty("role", "muted" if problems else "info")
        self.publish_status.style().unpolish(self.publish_status)
        self.publish_status.style().polish(self.publish_status)
        self.upload_status_button.setEnabled(self.task is None and bool(self.library))
        self.history_button.setEnabled(self.task is None and not self.watch_button.isChecked())
        self.update_clip_labels()

    def current_channel_id(self):
        try:
            return self.publisher.vault.read("account").get("channel", {}).get("id")
        except (OSError, ValueError, AttributeError):
            return None

    def record_for_clip(self, clip, directory, channel_id=None):
        path = directory / (clip.stem + ".mp4")
        if not self.clip_records_channel or self.clip_records_channel != (channel_id or self.current_channel_id()):
            return {}
        record = self.clip_records.get(str(path), {})
        try:
            return record if tuple(record.get("snapshot", ())) == file_snapshot(path) else {}
        except OSError:
            return {}

    @staticmethod
    def record_label(record):
        state = record.get("status")
        if state == "published":
            if record.get("actual_schedule"):
                return "예약 게시 기록"
            if record.get("scheduled"):
                return "업로드 완료 · 예약 확인 필요"
            return {"private": "비공개 업로드 완료", "unlisted": "일부 공개 완료",
                    "public": "공개 완료"}.get(record.get("actual_privacy"), "업로드 완료 · 공개 범위 확인 필요")
        return {"none": "미게시 · 로컬 이력 기준", "retry": "업로드 실패 · 재시도 가능",
                "cancelled": "업로드 중단", "uncertain": "게시 결과 확인 필요",
                "uploading": "미완료 업로드 · 재개 확인"}.get(state, "게시 이력 미확인")

    def update_clip_labels(self):
        clips = self.library.get(self.results.currentData(), [])
        channel = self.current_channel_id()
        for index, clip in enumerate(clips):
            item = self.clips.item(index)
            if item is None:
                continue
            directory = clip.latest()
            path = directory / (clip.stem + ".mp4")
            record = self.record_for_clip(clip, directory, channel) if channel else {}
            if path == self.uploading_path:
                status = "업로드 중"
            elif (clip.job, clip.stem) in self.drafts or not path.is_file():
                status = "렌더링 필요"
            else:
                status = self.record_label(record)
            base = item.data(Qt.ItemDataRole.UserRole)
            if base is not None:
                item.setText(base + "\n" + status)
                item.setToolTip(base + "\n" + status + "\n게시 상태는 마지막 로컬 기록입니다.")

    def refresh_upload_states(self, receipt_message=None):
        if self.task:
            return
        channel = self.current_channel_id()
        if not channel:
            self.show_publish_issues([("channel", "YouTube 채널을 먼저 연결하세요.")])
            return
        paths = [clip.latest() / (clip.stem + ".mp4") for clip in self.library.get(self.results.currentData(), [])]
        if not paths:
            return
        self.set_status("선택 작업의 게시 이력 확인 중")
        def finish(records):
            if self.current_channel_id() == channel:
                if self.clip_records_channel != channel:
                    self.clip_records.clear()
                self.clip_records_channel = channel
                for path in paths:
                    self.clip_records.pop(str(path), None)
                self.clip_records.update(records)
                self.update_clip_labels()
                self.set_status(receipt_message or "게시 이력 확인 완료 · 마지막 로컬 기록 기준")
        self.launch(lambda _: self.publisher.clip_records(paths, channel), finish)

    def open_youtube_studio(self):
        record = self.record_for_clip(self.active, self.active_directory) if self.active and self.active_directory else {}
        ident = record.get("video_id")
        url = ("https://studio.youtube.com/video/" + ident + "/edit"
               if isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", ident)
               else "https://studio.youtube.com/")
        if not QDesktopServices.openUrl(QUrl(url)):
            self.set_status("YouTube Studio를 열 수 없습니다.", True)

    def upload_finished(self, receipt):
        message = self.youtube_receipt(receipt)
        self.set_status(message)
        self.refresh_upload_states(message)

    def publish_with_thumbnail(self, path, post, channel_id, progress, thumbnail=None):
        receipt = self.publisher.publish(path, post, channel_id, progress)
        image = thumbnail or path.with_suffix(".thumbnail.png")
        if image.is_file() and not receipt["duplicate"]:
            try:
                progress(100, "썸네일 등록 확인")
                receipt.update(self.publisher.register_thumbnail(receipt["video_id"], image, channel_id))
            except (OSError, RuntimeError, ValueError) as exc:
                receipt.update(thumbnail_status="failed", thumbnail_error=str(exc))
        return receipt

    def prepare_publish(self):
        issues, channel = self.publish_issues()
        self.update_publish_button()
        if issues:
            self.show_publish_issues(issues)
            return
        clip, directory = self.active, self.active_directory
        try:
            edit = read_edit(clip, directory)
        except (OSError, ValueError) as exc:
            self.show_publish_issues([("render" if clip.source.is_file() else "folder", f"편집 정보를 읽을 수 없습니다. {exc}")])
            return
        path = directory / (clip.stem + ".mp4")
        settings = self.settings.model_copy(deep=True)
        preferences = self.posting.copy() if self.posting.get("channel_id") == channel["id"] else {}
        self.progress.setValue(0)
        self.set_status("YouTube 게시 정보 준비 중")

        def work(task):
            task.progress.emit(15, "metadata")
            problems = []
            try:
                probe(path)
            except (OSError, ValueError, RuntimeError, TimeoutExpired):
                problems.append(("render" if clip.source.is_file() else "folder", "MP4 영상 정보를 확인할 수 없습니다."))
            if not problems:
                try:
                    record = self.publisher.upload_record(path, channel["id"])
                    if record.get("status") == "published":
                        problems.append(("history", "이미 업로드된 영상입니다. 기존 게시 이력을 확인하세요."))
                    elif record.get("status") == "uncertain":
                        problems.append(("history", "이전 업로드 결과가 불확실합니다. YouTube Studio에서 확인하세요."))
                except (OSError, ValueError, RuntimeError):
                    problems.append(("history", "게시 이력을 읽을 수 없습니다. 중복 게시 방지를 위해 확인하세요."))
            if not problems:
                try:
                    saved = self.publisher.vault.read("account")
                    if saved.get("channel", {}).get("id") != channel["id"]:
                        problems.append(("channel", "현재 연결된 YouTube 채널이 변경되었습니다."))
                    else:
                        self.publisher.account.access(saved)
                except NetworkError:
                    problems.append(("retry", "Google 연결을 확인하고 다시 시도하세요."))
                except (YouTubeError, KeyError, OSError, ValueError, AttributeError):
                    problems.append(("reconnect", "Google 인증을 확인하지 못했습니다. 다시 인증하세요."))
            if problems:
                return {"issues": problems}
            previous = self.publisher.previous_post(path, channel["id"])
            if previous:
                return previous.metadata, "이전 업로드 설정을 불러왔습니다.", previous
            draft, note = self.publishing_metadata(path, clip.highlight.title, clip.highlight.summary, settings)
            if edit.publication_title:
                draft = Metadata.model_validate(draft.model_dump() | {"title": edit.publication_title})
            try:
                draft = apply_posting_template(draft, preferences)
            except ValueError as exc:
                note += f" · 기본 게시 템플릿 오류: {exc}"
            return draft, note, None

        def confirm(result):
            if isinstance(result, dict) and "issues" in result:
                self.show_publish_issues(result["issues"])
                return
            if self.active != clip or self.active_directory != directory:
                self.set_status("선택한 쇼츠가 변경되었습니다. 다시 업로드를 선택하세요.", True)
                return
            issues, current_channel = self.publish_issues()
            if issues or current_channel != channel:
                self.show_publish_issues(issues or [("channel", "연결된 채널이 변경되었습니다.")])
                return
            metadata, note, previous = result
            post = None
            try:
                quick = saved_post(metadata, preferences, channel["id"]) if previous is None else None
            except ValueError:
                quick = None
            if quick is not None and "기본 게시 템플릿 오류" not in note:
                choice = self.quick_publish_choice(quick, channel)
                if choice == "cancel":
                    self.set_status("YouTube 게시를 취소했습니다.")
                    return
                if choice == "upload":
                    post = quick
            if post is None:
                dialog = PublishDialog(metadata, f"{edit.title} · {note}", channel, self, previous,
                                       preferences=preferences)
                try:
                    if not dialog.exec():
                        self.set_status("YouTube 게시를 취소했습니다.")
                        return
                    post = dialog.result_post
                finally:
                    dialog.deleteLater()
            if post is None:
                return
            issues, current_channel = self.publish_issues()
            if self.active != clip or self.active_directory != directory or issues or current_channel != channel:
                self.set_status("게시 준비 상태가 변경되었습니다. 업로드를 다시 선택하세요.", True)
                return
            self.progress.setValue(0)
            self.uploading_path = path
            self.launch(lambda task: self.publish_with_thumbnail(path, post, channel["id"], task.progress.emit, clip.job / (clip.stem + ".thumbnail.png")),
                        self.upload_finished)

        self.launch(work, confirm)

    def quick_publish_choice(self, post: Post, channel: dict) -> str:
        dialog = QMessageBox(self)
        dialog.setWindowTitle("업로드 준비 완료")
        dialog.setText("저장한 게시 설정으로 업로드할까요?")
        audience = "아동용 콘텐츠" if post.made_for_kids else "아동용 콘텐츠 아님"
        dialog.setInformativeText(f"채널: {channel['title']}\n제목: {post.metadata.title}\n"
                                  f"공개 범위: {PRIVACY[post.privacy]}\n시청 대상: {audience}\n"
                                  "예약 게시: 없음")
        dialog.setDetailedText(post.payload()["snippet"]["description"])
        upload = dialog.addButton("바로 업로드", QMessageBox.ButtonRole.AcceptRole)
        edit = dialog.addButton("게시 정보 수정", QMessageBox.ButtonRole.ActionRole)
        cancel = dialog.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        try:
            dialog.exec()
            clicked = dialog.clickedButton()
            if clicked is upload:
                if post.privacy != "private" and QMessageBox.question(
                        self, "공개 범위 확인", f"{channel['title']} 채널에 {PRIVACY[post.privacy]} 상태로 게시할까요?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return "cancel"
                return "upload"
            return "edit" if clicked is edit else "cancel"
        finally:
            dialog.deleteLater()

    @staticmethod
    def youtube_receipt(receipt):
        status = ("이미 업로드된 영상" if receipt["duplicate"] else
                  "YouTube 예약 완료" if receipt["scheduled"] else "YouTube 업로드 완료")
        actual = receipt.get("actual_privacy")
        if actual in PRIVACY and actual != receipt["privacy"]:
            status += f" · 실제 공개 범위 {PRIVACY[actual]}"
        if receipt["scheduled"] and not receipt.get("actual_schedule"):
            status = "YouTube 업로드 완료 · 예약 상태를 YouTube Studio에서 확인하세요"
        thumbnail = {"registered": "썸네일 등록 완료", "pending": "썸네일 등록 대기 (영상 처리 중)", "failed": "썸네일 등록 실패", "unavailable": "썸네일 등록 불가"}.get(receipt.get("thumbnail_status"))
        if thumbnail:
            status += f" · {thumbnail}"
        return f"{status} · https://youtu.be/{receipt['video_id']}"

    def auto_post(self, task, report, settings, posting):
        if (task.cancellation.requested or posting.get("enabled") is not True
                or report["status"] != "completed" or report.get("skipped_duplicate")):
            return
        channel = posting.get("channel_id")
        if not channel or not isinstance(posting.get("made_for_kids"), bool):
            task.notice.emit("자동 게시 채널과 시청 대상 설정을 확인하세요.", True)
            return
        try:
            directory = Path(report["output"])
            for clip in report["clips"]:
                check()
                path = directory / next(name for name in clip["files"] if name.endswith(".mp4"))
                task.progress.emit(5, "metadata")
                previous = self.publisher.previous_post(path, channel)
                if previous:
                    if (previous.privacy != posting.get("privacy", "private") or previous.publish_at is not None
                            or previous.made_for_kids != posting["made_for_kids"]):
                        raise ValueError("이전 업로드의 공개 범위나 시청 대상이 현재 자동 게시 설정과 다릅니다.")
                    post = previous
                else:
                    metadata, _ = self.publishing_metadata(path, clip["title"], clip.get("summary", ""), settings)
                    if clip.get("publication_title"):
                        metadata = metadata.model_copy(update={"title": clip["publication_title"]})
                    metadata = apply_posting_template(metadata, posting)
                    post = Post(metadata=metadata, privacy=posting.get("privacy", "private"),
                                made_for_kids=posting["made_for_kids"])
                receipt = self.publish_with_thumbnail(path, post, channel, task.progress.emit)
                task.notice.emit(self.youtube_receipt(receipt), False)
        except (OSError, RuntimeError, ValueError) as exc:
            task.notice.emit(f"자동 게시를 중단했습니다. YouTube 게시 이력에서 확인하세요. {exc}", True)

    def remove_queue_source(self):
        path = self.selected_queue_source()
        if path is None or self.task or self.watch_button.isChecked():
            return
        item = self.queue.pop(path)
        self.queue_view.takeItem(self.queue_view.row(item))
        self.set_status(f"{path.name} · 대기열에서 제거 (원본 유지)")
        self.update_buttons()

    def remove_results(self, whole_job: bool):
        if self.task or self.watch_button.isChecked() or not self.active:
            return
        clips = (self.library.get(self.results.currentData(), []) if whole_job else [self.active])
        if not clips:
            return
        title = "작업 전체 제거" if whole_job else "쇼츠 제거"
        target = f"{clips[0].source.name}의 쇼츠 {len(clips)}개" if whole_job else clips[0].highlight.title
        draft_note = "\n선택한 결과의 저장되지 않은 편집은 버립니다." if any((clip.job, clip.stem) in self.drafts for clip in clips) else ""
        if QMessageBox.question(self, title, f"{target}을(를) 목록에서 제거할까요?\n"
                                "원본과 생성 파일, YouTube 게시 영상은 유지됩니다. 나중에 복원할 수 있습니다." + draft_note,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            set_hidden(self.settings.paths.output, clips, True)
        except (OSError, ValueError) as exc:
            self.set_status(f"결과 제거 실패: {exc}", True)
            return
        for clip in clips:
            self.drafts.pop((clip.job, clip.stem), None)
        self.refresh_results()
        self.set_status(f"쇼츠 {len(clips)}개 목록에서 제거했습니다. 파일은 유지됩니다.")

    def restore_results(self):
        if self.task or self.watch_button.isChecked():
            return
        try:
            hidden = [clip for job, clips in jobs_in(self.settings.paths.output, include_hidden=True)
                      for clip in clips if clip.stem in hidden_stems(job)]
        except (OSError, ValueError) as exc:
            self.set_status(f"제거 목록 읽기 실패: {exc}", True)
            return
        if not hidden:
            self.set_status("복원할 결과가 없습니다.")
            return
        jobs = {}
        for clip in hidden:
            jobs.setdefault(clip.job, []).append(clip)
        choices = [(f"작업 전체 · {clips[0].source.name} ({job.name}, {len(clips)}개)", clips)
                   for job, clips in jobs.items() if len(clips) > 1]
        choices.extend((f"{clip.source.name} · {clip.highlight.title} ({clip.job.name}/{clip.stem})", [clip])
                       for clip in hidden)
        labels = [name for name, _ in choices]
        choice, accepted = QInputDialog.getItem(self, "제거한 결과 복원", "복원할 작업 또는 쇼츠", labels, 0, False)
        if not accepted:
            return
        clips = choices[labels.index(choice)][1]
        try:
            set_hidden(self.settings.paths.output, clips, False)
        except (OSError, ValueError) as exc:
            self.set_status(f"결과 복원 실패: {exc}", True)
            return
        self.refresh_results(str(clips[0].job), clips[0].stem)
        self.set_status(f"쇼츠 {len(clips)}개 결과를 복원했습니다.")

    def selected_queue_source(self):
        item = self.queue_view.currentItem()
        return next((path for path, value in self.queue.items() if value is item), None)

    def srt_description(self, source):
        override = self.srt_links.get(source)
        if needs_relink(source, self.srt_source_versions):
            return "SRT 연결 재확인 필요", "원본 영상이 변경되었습니다. SRT 연결·변경, 자동 매칭 또는 Whisper 사용을 다시 선택하세요."
        mode = self.settings.whisper.srt_mode
        try:
            path = sidecar_for(source, mode, override)
        except (OSError, ValueError) as exc:
            return "SRT 연결 오류", str(exc)
        if path:
            kind = "수동 SRT" if override is not None else "자동 SRT"
            return f"{kind}: {path.name}", str(path)
        if override == "whisper" or mode == "whisper":
            return "Whisper 사용", "외부 자막을 사용하지 않습니다."
        if mode == "required":
            return "SRT 필요", "자막 파일을 직접 연결하세요."
        return "SRT 없음 · Whisper", "외부 자막이 없으면 음성 인식을 실행합니다."

    def update_srt_controls(self):
        path = self.selected_queue_source()
        enabled = path is not None and self.task is None and not self.watch_button.isChecked()
        for control in (self.srt_button, self.srt_reset_button, self.srt_unlink_button, self.remove_queue_button):
            control.setEnabled(enabled)
        if path is None:
            self.srt_status.setText("영상 선택 후 자막 연결 가능")
            self.srt_status.setToolTip("")
        else:
            title, detail = self.srt_description(path)
            self.srt_status.setText(title)
            self.srt_status.setToolTip(detail)

    def set_srt_link(self, source, override):
        if source not in self.queue or self.task or self.watch_button.isChecked():
            return False
        if override is not None and override != "whisper":
            try:
                override = sidecar_for(source, self.settings.whisper.srt_mode, override)
            except (OSError, ValueError) as exc:
                self.set_status(str(exc), True)
                return False
        links = dict(self.srt_links)
        versions = dict(self.srt_source_versions)
        if override is None:
            links.pop(source, None)
            versions.pop(source, None)
        else:
            try:
                versions[source] = source_version(source)
            except OSError:
                self.set_status("원본 영상 정보를 읽을 수 없습니다.", True)
                return False
            links[source] = override
        self.store.setValue(SRT_LINKS_KEY, dump_links(links, versions))
        self.store.sync()
        if self.store.status() != QSettings.Status.NoError:
            self.set_status("SRT 연결 설정을 저장하지 못했습니다. 저장 권한을 확인하세요.", True)
            return False
        self.srt_links, self.srt_source_versions = links, versions
        self.mark_item(source, "대기")
        self.update_buttons()
        return True

    def choose_srt(self):
        source = self.selected_queue_source()
        if source is None or self.task or self.watch_button.isChecked():
            return
        path, _ = QFileDialog.getOpenFileName(self, "선택 영상에 SRT 연결", str(source.parent), "SRT (*.srt *.SRT)")
        if path and self.set_srt_link(source, Path(path)):
            self.set_status(f"{source.name} · SRT 연결 완료")

    def enqueue(self, paths: list[Path]):
        count = 0
        subtitles = []
        for path in paths:
            try:
                candidates = videos_in(path) if path.is_dir() else [path]
                for candidate in candidates:
                    candidate = candidate.resolve(strict=True)
                    if candidate.is_file() and candidate.suffix.lower() == ".srt":
                        subtitles.append(candidate)
                        continue
                    if not candidate.is_file() or candidate.suffix.lower() not in VIDEO_SUFFIXES:
                        continue
                    if candidate in self.queue:
                        if self.queue[candidate].data(Qt.ItemDataRole.UserRole) == RESULTS["cancelled"]:
                            self.mark_item(candidate, "대기")
                            count += 1
                        continue
                    item = QListWidgetItem()
                    self.queue[candidate] = item
                    self.queue_view.addItem(item)
                    self.mark_item(candidate, "대기")
                    count += 1
            except OSError as exc:
                self.set_status(f"파일을 열 수 없습니다. {exc}", True)
        linked, unmatched = 0, []
        proposed = {}
        for subtitle in dict.fromkeys(subtitles):
            matches = [video for video in self.queue if video.stem.casefold() == subtitle.stem.casefold()]
            same_dir = [video for video in matches if video.parent == subtitle.parent]
            matches = same_dir or matches
            if len(matches) == 1:
                proposed.setdefault(matches[0], []).append(subtitle)
            else:
                unmatched.append(subtitle.name)
        for video, options in proposed.items():
            if len(options) == 1 and self.set_srt_link(video, options[0]):
                linked += 1
            else:
                unmatched.extend(path.name for path in options)
        if self.queue and self.queue_view.currentRow() < 0:
            self.queue_view.setCurrentRow(0)
        if unmatched:
            self.set_status("자동 연결하지 못한 SRT: " + ", ".join(unmatched) + " · 영상을 선택한 뒤 SRT 연결·변경을 사용하세요.", True)
        elif count or linked:
            self.set_status(f"{count}개 영상 추가 · {linked}개 SRT 연결")
        elif paths and not self.queue:
            self.set_status("지원되는 영상 파일을 찾지 못했습니다.", True)
        self.update_buttons()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        self.enqueue(paths)
        if paths:
            event.acceptProposedAction()

    def mark_item(self, path: Path, status: str):
        item = self.queue.get(path)
        if item is not None:
            title, detail = self.srt_description(path)
            item.setText(f"{path.name}\n{status} · {title}")
            item.setToolTip(f"{path}\n{detail}")
            item.setData(Qt.ItemDataRole.UserRole, status)

    def pending(self) -> list[Path]:
        return [path for path, item in self.queue.items() if item.data(Qt.ItemDataRole.UserRole) in ("대기", "오류")]

    def update_buttons(self):
        idle = self.task is None
        self.stop_button.setEnabled(not idle and not self.task.cancellation.requested and not self.confirming_stop)
        self.start_button.setEnabled(idle and not self.watch_button.isChecked() and bool(self.pending()))
        self.review_candidates.setEnabled(idle and not self.watch_button.isChecked())
        self.settings_button.setEnabled(idle and not self.watch_button.isChecked())
        self.update_button.setEnabled(idle and not self.watch_button.isChecked())
        self.brand_button.setEnabled(idle and not self.watch_button.isChecked())
        self.url_button.setEnabled(idle and not self.watch_button.isChecked())
        self.channel_button.setEnabled(idle and not self.watch_button.isChecked())
        can_manage = idle and not self.watch_button.isChecked()
        self.result_management_button.setEnabled(can_manage)
        self.remove_clip_action.setEnabled(can_manage and self.active is not None)
        self.remove_job_action.setEnabled(can_manage and self.active is not None)
        self.restore_results_action.setEnabled(can_manage)
        self.update_publish_button()
        self.update_srt_controls()
        self.editor.render_button.setEnabled(idle and self.active is not None and self.active.source.is_file())
        self.title_candidates_button.setEnabled(idle and self.active is not None)
        self.regenerate_titles_button.setEnabled(idle and self.active is not None)
        self.thumbnail_button.setEnabled(can_manage and self.active is not None and self.active.source.is_file())

    def launch(self, operation, on_result=None):
        if self.task:
            return
        task = Task(operation, self)
        self.task = task
        queued = Qt.ConnectionType.QueuedConnection
        task.progress.connect(self.update_progress, queued)
        task.source.connect(self.source_started, queued)
        task.reported.connect(self.report_received, queued)
        task.failed.connect(self.task_error, queued)
        task.candidate_requested.connect(self.show_candidate_review, queued)
        task.notice.connect(lambda text, error: self.set_status(text, error) if not task.cancellation.requested else None, queued)
        task.finished.connect(lambda: self.task_finished(task, on_result), queued)
        task.finished.connect(task.deleteLater)
        self.update_buttons()
        task.start()

    def task_error(self, message: str):
        if self.task and self.task.cancellation.requested:
            return
        if self.watch_button.isChecked():
            self.watch_button.setChecked(False)
        self.set_status(message, True)

    def show_candidate_review(self, request):
        task = self.task
        if task is None or task.cancellation.requested:
            request.done.set()
            return
        dialog = CandidateDialog(request, self)
        timer = QTimer(dialog)
        timer.timeout.connect(lambda: dialog.reject() if task.cancellation.requested else None)
        timer.start(100)
        try:
            if dialog.exec() and not task.cancellation.requested:
                request.selection = dialog.selected_indices()
        finally:
            timer.stop()
            request.done.set()
            dialog.deleteLater()

    def start_queue(self):
        paths = self.pending()
        if not paths or self.task:
            return
        settings = self.settings.model_copy(deep=True)
        posting = self.posting.copy()
        stale = [path for path in paths if needs_relink(path, self.srt_source_versions)]
        for path in stale:
            self.mark_item(path, "오류")
        paths = [path for path in paths if path not in stale]
        if not paths:
            self.set_status("원본 영상이 변경된 SRT 연결을 다시 확인하세요.", True)
            return
        links = {path: self.srt_links.get(path) for path in paths}
        manual_review = self.review_candidates.isChecked()
        if manual_review:
            posting["enabled"] = False
        self.set_status("분석 준비 중" + (f" · SRT 재확인 필요 {len(stale)}개 제외" if stale else ""))
        self.progress.setValue(0)

        def work(task):
            pipeline = build_pipeline(settings, task.progress.emit)
            if manual_review:
                pipeline.candidate_selector = task.choose_candidates
            for path in paths:
                check()
                self.process_source(task, pipeline, path, settings, posting, links[path])

        self.launch(work)

    def process_source(self, task, pipeline, path, settings, posting, srt_override=None):
        task.source.emit(path)
        try:
            report = pipeline.run(path) if srt_override is None else pipeline.run(path, srt_override=srt_override)
        except (OSError, ValueError, RuntimeError) as exc:
            report = {"status": "failed", "error": str(exc)}
        task.reported.emit(path, report)
        self.auto_post(task, report, settings, posting)

    def toggle_watch(self, enabled: bool):
        if enabled:
            self.set_status(f"자동 처리 대기 · {self.settings.paths.input}")
            self.timer.start(max(250, int(self.settings.watch.poll_seconds * 1000)))
            self.poll_watch()
        else:
            self.timer.stop()
            self.watcher = None
            self.set_status("처리 중인 영상까지 완료합니다." if self.task else "자동 처리를 중지했습니다.")
        self.update_buttons()

    def poll_watch(self):
        if self.task or self.confirming_stop or self.exit_after_stop or not self.watch_button.isChecked():
            return
        settings = self.settings.model_copy(deep=True)
        posting = self.posting.copy()
        previous = self.watcher

        def work(task):
            watcher = previous or Watcher(build_pipeline(settings, task.progress.emit))
            watcher.pipeline.progress = task.progress.emit
            watcher.input.mkdir(parents=True, exist_ok=True)
            try:
                reports = watcher.poll(videos_in(watcher.input), time.monotonic(), task.source.emit)
                for report in reports:
                    task.reported.emit(Path(report["source"]), report)
                    self.auto_post(task, report, settings, posting)
                return watcher
            finally:
                watcher.pipeline.progress = None

        def retain(watcher):
            if self.watch_button.isChecked():
                self.watcher = watcher

        self.launch(work, retain)

    def source_started(self, path: Path):
        self.current_source = path
        self.progress.setValue(0)
        self.mark_item(path, "처리 중")
        if not (self.task and self.task.cancellation.requested):
            self.set_status(f"{path.name} · 영상 확인")

    def update_progress(self, value: int, stage: str):
        if self.task and self.task.cancellation.requested:
            return
        self.progress.setValue(value if stage in ("upload", "metadata") else max(self.progress.value(), value))
        name = f"{self.current_source.name} · " if self.current_source else ""
        self.set_status(name + STAGES.get(stage, stage))

    def report_received(self, path: Path, report: dict):
        status = report["status"]
        title = RESULTS.get(status, status)
        self.mark_item(path, title)
        stopping = self.task and self.task.cancellation.requested
        if status == "completed":
            self.latest_result = report["output"]
            if stopping:
                return
            count = len(report["clips"])
            self.set_status(f"{path.name} · 쇼츠 {count}개 완료")
        elif status == "failed":
            if not stopping:
                self.set_status(f"{path.name} · {report.get('error', title)}", True)
        else:
            if stopping:
                return
            detail = self.review_label(report.get("highlights", {}))
            self.set_status(" · ".join(item for item in (path.name, title, detail) if item))

    def task_finished(self, task, on_result):
        self.task = None
        was_upload = self.uploading_path is not None
        self.uploading_path = None
        if task.cancellation.requested and self.current_source in self.queue:
            item = self.queue[self.current_source]
            if item.data(Qt.ItemDataRole.UserRole) == "처리 중":
                self.mark_item(self.current_source, RESULTS["cancelled"])
        self.current_source = None
        if self.latest_result:
            self.refresh_results(self.latest_result if not self.drafts else None)
            self.latest_result = None
        self.update_buttons()
        if self.exit_after_stop:
            self.exit_after_stop = False
            QTimer.singleShot(0, self.close)
        elif task.cancellation.requested:
            self.progress.setValue(0)
            self.set_status("사용자 중단")
            if was_upload:
                self.refresh_upload_states()
        elif on_result and task.ok:
            on_result(task.result)
        elif was_upload:
            self.refresh_upload_states()

    def confirm_stop(self, exiting: bool):
        self.confirming_stop = True
        self.update_buttons()
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        message = ("현재 진행 중인 작업이 중단됩니다. 프로그램을 종료하시겠습니까?" if exiting else
                   "현재 진행 중인 작업이 중단됩니다. 작업을 중단하시겠습니까?")
        dialog.setWindowTitle("프로그램 종료" if exiting else "작업 중단")
        dialog.setText(message)
        yes = dialog.addButton("종료" if exiting else "작업 중단", QMessageBox.ButtonRole.AcceptRole)
        no = dialog.addButton("취소" if exiting else "계속 진행", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(no)
        dialog.setEscapeButton(no)
        try:
            dialog.exec()
            return dialog.clickedButton() is yes
        finally:
            dialog.deleteLater()
            self.confirming_stop = False
            self.update_buttons()

    def request_stop(self):
        task = self.task
        if task and not self.confirming_stop and not task.cancellation.requested and self.confirm_stop(False):
            if self.task is task:
                self.stop_task(task)

    def stop_task(self, task):
        task.cancellation.request()
        self.set_status("작업 중단 중...")
        self.update_buttons()

    def refresh_results(self, preferred: str | None = None, stem: str | None = None):
        current = preferred or self.results.currentData()
        selection = stem or (self.active.stem if self.active and str(self.active.job) == current else None)
        self.library = {str(path): clips for path, clips in jobs_in(self.settings.paths.output)}
        self.results.blockSignals(True)
        self.results.clear()
        for key, clips in self.library.items():
            self.results.addItem(f"{clips[0].source.name} · {len(clips)}개", key)
        if not self.library:
            self.results.addItem("완료된 작업 없음", None)
        index = self.results.findData(current or "")
        self.results.setCurrentIndex(max(0, index))
        self.results.setEnabled(bool(self.library))
        self.results.blockSignals(False)
        self.load_clips(stem=selection)

    def load_clips(self, _index=None, *, stem: str | None = None):
        clips = self.library.get(self.results.currentData(), [])
        self.clips.blockSignals(True)
        self.clips.clear()
        active_row = 0
        for index, clip in enumerate(clips):
            title = clip.highlight.title
            duration = clip.highlight.end - clip.highlight.start
            try:
                version = clip.latest()
                if version != clip.job:
                    saved = json_read(version / "edit.json")
                    title = saved["title"]
                    duration = saved["end"] - saved["start"]
                    report = json_read(version / "report.json")
                    summary = report.get("verified_output", {}).get("branding") or report.get("timeline", {})
                else:
                    report = json_read(clip.job / f"{clip.stem}.source.json")
                    summary = report.get("branding") or report["timeline"]
                duration = summary.get("duration", duration)
            except (OSError, ValueError, KeyError, TypeError):
                pass
            item = QListWidgetItem(f"{title}\n{duration:.2f}초")
            item.setData(Qt.ItemDataRole.UserRole, item.text())
            item.setToolTip(title)
            self.clips.addItem(item)
            if clip.stem == stem:
                active_row = index
        self.clips.setCurrentRow(active_row if clips else -1)
        self.clips.blockSignals(False)
        self.load_clip(self.clips.currentRow())

    def load_clip(self, index: int):
        clips = self.library.get(self.results.currentData(), [])
        self.active = clips[index] if 0 <= index < len(clips) else None
        if not self.active:
            self.active_directory = None
            self.editor.setEnabled(False)
            self.selection_method.clear()
            self.title_preview_button.setChecked(False)
            self.title_preview_button.setEnabled(False)
            self.preview.show_video(None)
            self.update_buttons()
            return
        clip = self.active
        self.title_preview_button.setEnabled(True)
        directory = clip.latest()
        self.active_directory = directory
        self.preview.show_video(directory / (clip.stem + ".mp4"))
        try:
            review = json_read(clip.job / "report.json").get("highlights", {})
            method = "이 쇼츠: 로컬 LLM 선정" if clip.highlight.method == "ollama" else "이 쇼츠: 규칙 기반 선정"
            details = " · ".join(part for part in (method, self.review_label(review)) if part)
            report_file = (directory / "report.json" if directory != clip.job else clip.job / f"{clip.stem}.source.json")
            if report_file.is_file():
                edits = json_read(report_file).get("timeline", {})
                if edits:
                    details += f" · 적용 {edits['speed']:g}× · 추천 {edits['recommended']:g}×"
            self.selection_method.setText(details)
            self.selection_method.setToolTip(details)
        except (OSError, ValueError, TypeError, KeyError):
            self.selection_method.clear()
        try:
            edit = read_edit(clip, directory)
            self.editor.populate(edit.model_dump(), clip.source_duration)
            self.baseline = self.editor.snapshot()
            draft = self.drafts.get((clip.job, clip.stem))
            if draft:
                self.editor.populate(draft, clip.source_duration)
            self.editor.setEnabled(True)
            if not clip.source.is_file():
                self.editor.version.setText("원본 영상 없음 · 미리보기만 가능")
            elif draft:
                self.editor.version.setText("저장되지 않은 편집")
            else:
                self.editor.version.setText(self.version_label(clip, directory))
        except (OSError, ValueError) as exc:
            self.editor.setEnabled(False)
            self.set_status(f"편집 정보를 읽을 수 없습니다. {exc}", True)
        self.update_buttons()
        self.refresh_title_preview()

    def update_title_brand(self):
        self.editor.use_brand(self.settings.brand, self.brand_presets.active)

    def toggle_title_preview(self, enabled):
        self.previews.setCurrentWidget(self.title_preview if enabled else self.preview)
        if enabled and hasattr(self.preview, "player"):
            self.preview.player.pause()
        self.refresh_title_preview()

    def choose_titles(self):
        clip = self.active
        if not clip or self.task:
            return
        try:
            data = json_read(clip.job / f"{clip.stem}.titles.json")
        except (OSError, ValueError):
            self.set_status("저장된 후보가 없습니다. AI 제목 다시 생성을 선택하세요.", True)
            return
        if (abs(data["start"] - self.editor.start.value()) > .002
                or abs(data["end"] - self.editor.end.value()) > .002):
            self.set_status("편집 구간이 바뀌었습니다. AI 제목을 다시 생성하세요.", True)
            return
        candidates = data.get("candidates", [])
        if not candidates:
            self.set_status(data.get("fallback_reason") or "제목 후보가 없습니다. 직접 입력하세요.", True)
            return
        note = ("로컬 AI 후보" if data.get("method") == "ollama" else
                "규칙 기반 후보 · " + (data.get("fallback_reason") or "모델 미사용"))
        for field, key, name in ((self.editor.title, "screen", "상단 타이틀"),
                                 (self.editor.publication_title, "publication", "YouTube 게시 제목")):
            labels = [f"{item[key]}  |  근거: {item['evidence']}" for item in candidates]
            selected, accepted = QInputDialog.getItem(self, name, note, labels, 0, False)
            if accepted:
                field.setText(candidates[labels.index(selected)][key])
        self.set_status(note)

    def regenerate_titles(self):
        clip = self.active
        if not clip or self.task:
            return
        start, end = self.editor.start.value(), self.editor.end.value()
        if end - start < .2:
            self.set_status("제목을 생성할 구간을 확인하세요.", True)
            return
        settings = self.settings.model_copy(deep=True)
        selected = clip.highlight.model_copy(update={"start": start, "end": end})
        key = (clip.job, clip.stem)
        self.set_status("저장된 대본에서 제목 생성 중")

        def work(task):
            transcript = Transcript.model_validate(json_read(clip.job / "transcript.json"))
            hw = inspect(ROOT, settings.highlights.ollama_url)
            model = ollama_profile(settings, hw)
            llm = Ollama(settings.highlights.ollama_url, min(settings.highlights.timeout_seconds, 90))
            installed = llm.installed() or []
            result = title_candidates(transcript, selected, settings, model if model in installed else None, llm=llm)
            check()
            json_write(clip.job / f"{clip.stem}.titles.json", result)
            return result

        def finish(result):
            if (self.active and (self.active.job, self.active.stem) == key
                    and abs(self.editor.start.value() - start) <= .002 and abs(self.editor.end.value() - end) <= .002):
                self.choose_titles()
            else:
                self.set_status("제목 후보를 해당 쇼츠에 저장했습니다.")

        self.launch(work, finish)

    def refresh_title_preview(self):
        if self.active and self.title_preview_button.isChecked():
            self.title_preview.design(self.editor.title.text(), self.editor.preview_brand(), self.settings.render)

    @staticmethod
    def review_label(report):
        problems = report.get("fallback_reasons", [])
        model = report.get("model")
        if report.get("local_review_ran"):
            mode = f"로컬 LLM {model} 사용"
        elif problems:
            mode = "로컬 LLM 미사용"
        elif report.get("mode") == "rules":
            mode = "규칙 기반 모드"
        else:
            return ""
        return mode + (f" · 규칙 기반 전환 원인 {problems[0]}" if problems else "")

    @staticmethod
    def version_label(clip: Clip, directory: Path) -> str:
        if directory == clip.job:
            return "원본 결과"
        try:
            layout = json_read(directory / "report.json")["clip"]["layout"]
        except (OSError, ValueError, TypeError, KeyError):
            return "최신 편집본"
        return f"최신 편집본 · {LAYOUTS.get(layout, layout)}"

    def save_draft(self):
        if not self.active:
            return
        key = (self.active.job, self.active.stem)
        value = self.editor.snapshot()
        if value == self.baseline:
            self.drafts.pop(key, None)
            self.editor.version.setText(self.version_label(self.active, self.active_directory))
        else:
            self.drafts[key] = value
            self.editor.version.setText("저장되지 않은 편집")
        self.update_publish_button()

    def load_captions(self):
        if not self.active:
            return
        try:
            start, end = self.editor.start.value(), self.editor.end.value()
            if end - start < 0.2:
                raise ValueError("자막을 불러오려면 올바른 구간을 선택하세요.")
            captions = source_captions(self.active, start, end, self.settings)
            self.editor.replace_caption_rows([cue.model_dump() for cue in captions])
        except (ValueError, OSError) as exc:
            self.set_status(str(exc), True)

    def rerender(self):
        clip = self.active
        if self.task or not clip:
            return
        try:
            edit = self.editor.edit()
        except ValueError as exc:
            errors = getattr(exc, "errors", lambda: [])()
            problem = errors[0]["msg"] if errors else str(exc)
            self.set_status(f"제목, 구간과 자막 시각을 확인하세요. {problem}", True)
            return
        self.progress.setValue(0)
        self.current_source = clip.source
        key = (clip.job, clip.stem)
        snapshot = self.editor.snapshot()
        settings = self.settings.model_copy(deep=True)

        def finish(path):
            if self.drafts.get(key) == snapshot:
                self.drafts.pop(key)
            if self.active and (self.active.job, self.active.stem) == key:
                self.refresh_results(str(clip.job), clip.stem)
            self.set_status(f"{clip.stem} · 편집본 저장 완료")

        self.launch(lambda task: render_edit(clip, edit, settings, task.progress.emit), finish)

    def edit_thumbnail(self):
        if self.task or not self.active or not self.active.source.is_file():
            return
        dialog = ThumbnailDialog(self.active, self.active_directory, self.settings.brand, self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def open_folder(self):
        path = self.active_directory or self.settings.paths.output
        try:
            path.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.set_status(f"폴더를 열 수 없습니다. {path}", True)
        except OSError as exc:
            self.set_status(str(exc), True)

    def check_for_updates(self):
        if self.task or self.watch_button.isChecked():
            return
        if self.installed_version is None:
            self.set_status("설치 버전을 확인할 수 없습니다. 설치 폴더를 확인하세요.", True)
            return
        self.set_status(f"최신 버전 확인 중 · 현재 {self.installed_version}")
        def finish(release):
            if release is None:
                self.set_status(f"최신 버전을 사용 중입니다 · {self.installed_version}")
                return
            dialog = QMessageBox(self)
            dialog.setWindowTitle("신규 업데이트")
            dialog.setText(f"현재 {self.installed_version} → 최신 {release.version}")
            dialog.setInformativeText("설치 파일을 내려받고 SHA-256을 검증합니다. 설치는 앱을 종료한 후 직접 실행하세요. 설치 파일은 코드 서명되지 않았습니다.")
            download = dialog.addButton("설치 파일 다운로드", QMessageBox.ButtonRole.AcceptRole)
            notes = dialog.addButton("릴리스 보기", QMessageBox.ButtonRole.ActionRole)
            cancel = dialog.addButton("취소", QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(cancel)
            try:
                dialog.exec()
                chosen = dialog.clickedButton()
            finally:
                dialog.deleteLater()
            if chosen is notes:
                QDesktopServices.openUrl(QUrl(release.page))
            elif chosen is download:
                folder = QFileDialog.getExistingDirectory(self, "설치 파일 저장 폴더", str(Path.home() / "Downloads"))
                if folder and not self.task and not self.watch_button.isChecked():
                    self.set_status("설치 파일 다운로드 및 SHA-256 검증 중")
                    self.progress.setValue(0)
                    def downloaded(path):
                        self.set_status("업데이트 다운로드 및 SHA-256 검증 완료 · 앱 종료 후 설치하세요.")
                        answer = QMessageBox.question(self, "다운로드 완료", f"{path.name} 검증 완료. 저장 폴더를 열까요?",
                                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                                      QMessageBox.StandardButton.Yes)
                        if answer == QMessageBox.StandardButton.Yes:
                            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
                    self.launch(lambda task: download_installer(release, Path(folder), task.progress.emit), downloaded)
        self.launch(lambda _: latest_release(self.installed_version), finish)

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        try:
            if dialog.exec() and dialog.saved:
                if dialog.reset_preferences.isChecked():
                    try:
                        review_preferences.reset(self.settings.paths.cache)
                    except OSError as exc:
                        self.set_status(f"학습 기록 초기화 실패: {exc}", True)
                        return
                self.settings = dialog.saved
                preferences = dialog.values()
                if self.brand_presets.active in self.brand_presets.entries:
                    self.brand_presets.entries[self.brand_presets.active] = self.settings.brand
                    self.store.setValue("brand-presets", self.brand_presets.model_dump_json())
                    try:
                        prior = json.loads(self.store.value("preferences", "{}"))
                    except (TypeError, ValueError):
                        prior = {}
                    preferences["brand"] = prior.get("brand", {}) if isinstance(prior, dict) else {}
                else:
                    self.base_brand = self.settings.brand
                self.store.setValue("preferences", json.dumps(preferences, ensure_ascii=False))
                self.store.sync()
                self.update_title_brand()
                self.refresh_title_preview()
                for path, item in self.queue.items():
                    self.mark_item(path, item.data(Qt.ItemDataRole.UserRole))
                self.update_srt_controls()
                self.set_status("설정을 저장했습니다. 다음 분석과 렌더링에 적용됩니다.")
        finally:
            dialog.deleteLater()

    def open_brand(self):
        try:
            connected = self.publisher.vault.read("account").get("channel", {}).get("title", "")
        except (OSError, ValueError):
            connected = ""
        text = self.editor.title.text() if self.active else "작은 습관이 만드는 큰 변화"
        dialog = BrandDialog(self.base_brand, self.brand_presets, connected, self, render=self.settings.render, text=text)
        try:
            if not dialog.exec():
                return
            self.brand_presets = dialog.presets
            name = self.brand_presets.active
            self.settings.brand = self.brand_presets.entries[name]
            self.store.setValue("brand-presets", self.brand_presets.model_dump_json())
            self.store.sync()
            self.update_title_brand()
            self.refresh_title_preview()
            self.set_status(f"브랜드 적용 · {name or '기본 브랜드'}")
        finally:
            dialog.deleteLater()

    def closeEvent(self, event):
        if self.task:
            event.ignore()
            if self.confirming_stop or self.exit_after_stop:
                return
            if self.confirm_stop(True):
                if self.task:
                    self.exit_after_stop = True
                    self.stop_task(self.task)
                else:
                    QTimer.singleShot(0, self.close)
            return
        if self.drafts:
            answer = QMessageBox.question(self, "저장되지 않은 편집", "편집 내용을 저장하지 않고 종료할까요?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.timer.stop()
        self.title_preview.shutdown()
        self.preview.release()
        event.accept()


def configure_application(app: QApplication):
    families = set(QFontDatabase.families())
    family = next((name for name in ("Malgun Gothic", "Noto Sans CJK KR") if name in families), app.font().family())
    font = QFont(family)
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(STYLE)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI Shorts Studio Desktop")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "default.yaml")
    parser.add_argument("--brand", type=Path, default=ROOT / "config" / "brand.yaml")
    parser.add_argument("--smoke-screenshot", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("AI Shorts Studio")
    configure_application(app)
    try:
        settings = load_settings(args.config, args.brand)
        settings.paths.logs.mkdir(parents=True, exist_ok=True)
        log_path = settings.paths.logs / "desktop.log"
        if sys.stderr is None:
            sys.stderr = log_path.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = sys.stderr
        logging.basicConfig(filename=log_path, encoding="utf-8", level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s")
        if args.smoke_screenshot and not QFontMetrics(app.font()).inFont("한"):
            LOGGER.error("The desktop font cannot display Korean on %s", app.platformName())
            return 2
        store = QSettings("AI Shorts Studio", "Studio")
        try:
            settings = apply_preferences(settings, json.loads(store.value("preferences", "{}")))
        except (TypeError, AttributeError, ValueError):
            LOGGER.warning("Ignoring invalid desktop preferences")
        window = StudioWindow(settings, store)
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, "AI Shorts Studio", str(exc))
        return 1
    window.show()
    if args.smoke_screenshot:
        timer = QTimer(window)

        def capture_preview():
            if window.preview.canvas.image.isNull():
                return
            timer.stop()
            saved = window.grab().save(str(args.smoke_screenshot))
            window.close()
            app.exit(0 if saved else 2)

        timer.timeout.connect(capture_preview)
        timer.start(100)
        QTimer.singleShot(20000, lambda: app.exit(2))
    result = app.exec()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
