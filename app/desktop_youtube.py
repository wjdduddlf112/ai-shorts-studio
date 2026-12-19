"""Explicit consent and review screens for YouTube operations."""

import re
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QDateTime, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QVBoxLayout,
)

from app.desktop_widgets import button, label
from app.youtube_download import video_id
from app.youtube_auth import YouTubeError
from app.youtube_publish import Metadata, Post, apply_posting_template, saved_post

PRIVACY = {"private": "비공개", "unlisted": "일부 공개", "public": "공개"}


def privacy_menu():
    menu = QComboBox()
    for value, title in PRIVACY.items():
        menu.addItem(title, value)
    return menu


def audience_menu():
    menu = QComboBox()
    menu.addItem("대상 선택", None)
    menu.addItem("아동용 콘텐츠 아님", False)
    menu.addItem("아동용 콘텐츠", True)
    return menu


class DownloadDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("YouTube 영상으로 쇼츠 만들기")
        self.setMinimumWidth(430)
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://www.youtube.com/watch?v=…")
        self.url.setAccessibleName("YouTube 동영상 주소")
        self.confirm = QCheckBox("제 영상이거나 다운로드·편집 권한이 있습니다.")
        self.error = label("", "error")
        self.error.setWordWrap(True)
        start = button("다운로드 및 분석", primary=True)
        start.setEnabled(False)
        self.confirm.toggled.connect(start.setEnabled)
        start.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(label("동영상 주소", "title"))
        for widget in (self.url, self.confirm, self.error, start):
            layout.addWidget(widget)

    def accept(self):
        try:
            video_id(self.url.text())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        if self.confirm.isChecked():
            super().accept()


class ChannelDialog(QDialog):
    def __init__(self, channel: dict, preferences: dict, history: list[dict], parent):
        super().__init__(parent)
        self.setWindowTitle("YouTube 채널 및 게시 이력")
        self.resize(550, 600)
        self.channel = channel
        self.client_path = None
        self.action = "save"
        self.auto = QCheckBox("새로 생성한 쇼츠를 자동으로 업로드")
        self.auto.setEnabled(bool(channel))
        self.auto.setChecked(bool(channel and preferences.get("channel_id") == channel["id"] and preferences.get("enabled")))
        preferences = preferences if channel and preferences.get("channel_id") == channel.get("id") else {}
        self.privacy = privacy_menu()
        self.privacy.setCurrentIndex(max(0, self.privacy.findData(preferences.get("privacy", "private"))))
        self.audience = audience_menu()
        self.audience.setCurrentIndex(max(0, self.audience.findData(preferences.get("made_for_kids"))))
        self.template = QPlainTextEdit()
        self.template.setPlaceholderText("비워 두면 AI 생성 설명 사용. {title}, {description} 사용 가능")
        self.template.setPlainText(preferences.get("description_template", "") if isinstance(preferences.get("description_template", ""), str) else "")
        self.template.setMaximumHeight(85)
        self.default_tags = QLineEdit(" ".join(preferences.get("hashtags", [])) if isinstance(preferences.get("hashtags", []), list) and all(isinstance(tag, str) for tag in preferences.get("hashtags", [])) else "")
        self.default_tags.setPlaceholderText("#Shorts #야구")
        self.error = label("", "error")
        self.error.setWordWrap(True)
        connection = button("채널 연결 해제" if channel else "OAuth JSON 파일로 채널 연결")
        connection.clicked.connect(self.connection)
        save = button("저장", primary=True)
        save.clicked.connect(self.accept)
        form = QFormLayout()
        form.addRow("채널", label(channel.get("title", "연결된 채널 없음"), "title"))
        form.addRow(connection)
        form.addRow(self.auto)
        form.addRow("기본 공개 범위", self.privacy)
        form.addRow("기본 시청 대상", self.audience)
        form.addRow("기본 설명 템플릿", self.template)
        form.addRow("기본 해시태그", self.default_tags)
        entries = QListWidget()
        entries.setAccessibleName("YouTube 게시 이력")
        states = {"uploading": "업로드 중", "retry": "재시도 가능", "cancelled": "사용자 중단 · 재개 가능",
                  "uncertain": "YouTube에서 확인 필요", "published": "업로드 완료"}
        for item in history:
            state = states.get(item["status"], item["status"])
            detail = [item["channel"], PRIVACY.get(item["privacy"], item["privacy"]), state, item["updated"]]
            if item["scheduled"]:
                detail.append(f"예약 {item['scheduled']}")
            if item["video_id"]:
                detail.append(f"https://youtu.be/{item['video_id']}")
            entries.addItem(f"{item['title']}\n" + " · ".join(detail))
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(label("게시 이력", "title"))
        layout.addWidget(entries, 1)
        manage = button("게시 이력 관리")
        manage.clicked.connect(self.manage_history)
        layout.addWidget(manage)
        layout.addWidget(self.error)
        layout.addWidget(save)

    def manage_history(self):
        self.action = "history"
        super().accept()

    def connection(self):
        if not self.channel:
            path, _ = QFileDialog.getOpenFileName(self, "데스크톱 OAuth 클라이언트 JSON", "", "JSON (*.json)")
            if not path:
                return
            self.action, self.client_path = "connect", Path(path)
        else:
            if QMessageBox.question(self, "채널 연결 해제", "이 앱의 Google 권한을 취소하고 채널 연결을 해제할까요?") != QMessageBox.StandardButton.Yes:
                return
            self.action = "disconnect"
        super().accept()

    def accept(self):
        try:
            apply_posting_template(Metadata(title="제목", description="설명"), self.values())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        if self.auto.isChecked():
            if self.audience.currentData() is None:
                self.error.setText("자동 게시의 시청 대상을 선택하세요.")
                return
            mode = PRIVACY[self.privacy.currentData()]
            message = f"새로 생성되는 쇼츠가 별도 검토 없이 {self.channel['title']} 채널에 {mode} 상태로 업로드됩니다. 적용할까요?"
            if QMessageBox.question(self, "자동 게시 활성화", message) != QMessageBox.StandardButton.Yes:
                return
        super().accept()

    def values(self):
        return {"enabled": self.auto.isChecked(), "channel_id": self.channel.get("id"),
                "privacy": self.privacy.currentData(), "made_for_kids": self.audience.currentData(),
                "description_template": self.template.toPlainText(), "hashtags": self.default_tags.text().split()}


class PublishDialog(QDialog):
    def __init__(self, metadata: Metadata, draft_note: str, channel: dict, parent, previous: Post | None = None, preferences: dict | None = None, *, save_only: bool = False):
        super().__init__(parent)
        self.save_only = save_only
        self.setWindowTitle("업로드 신청 수정" if save_only else "YouTube 게시 확인")
        self.resize(530, 475)
        self.result_post = None
        self.title = QLineEdit(metadata.title)
        self.title.setMaxLength(100)
        self.description = QPlainTextEdit(metadata.description)
        self.tags = QLineEdit(" ".join("#" + tag for tag in metadata.hashtags))
        self.privacy = privacy_menu()
        self.audience = audience_menu()
        self.schedule = QCheckBox("예약 게시")
        self.time = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.time.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.time.setCalendarPopup(True)
        self.time.setEnabled(False)
        self.schedule.toggled.connect(self.schedule_changed)
        try:
            default = saved_post(metadata, preferences or {}, channel.get("id")) if preferences and not previous else None
        except ValueError:
            default = None
        if default and not previous:
            self.privacy.setCurrentIndex(self.privacy.findData(default.privacy))
            self.audience.setCurrentIndex(self.audience.findData(default.made_for_kids))
        if previous:
            self.privacy.setCurrentIndex(self.privacy.findData(previous.privacy))
            self.audience.setCurrentIndex(self.audience.findData(previous.made_for_kids))
            if previous.publish_at:
                self.schedule.setChecked(True)
                self.time.setDateTime(QDateTime.fromSecsSinceEpoch(int(previous.publish_at.timestamp())))
        self.error = label("", "error")
        self.error.setWordWrap(True)
        submit = button("수정 내용 저장" if save_only else "설정 확인 후 업로드", primary=True)
        submit.clicked.connect(self.accept)
        self.fix_button = button("입력 항목 확인")
        self.fix_button.hide()
        self.fix_button.clicked.connect(self.focus_invalid)
        self.invalid_field = self.title
        form = QFormLayout()
        form.addRow("게시 채널", label(channel["title"], "title"))
        for key, widget in (("제목", self.title), ("설명", self.description), ("해시태그", self.tags),
                            ("공개 범위", self.privacy), ("시청 대상", self.audience)):
            form.addRow(key, widget)
        timing = QHBoxLayout()
        timing.addWidget(self.schedule)
        timing.addWidget(self.time)
        form.addRow("시각 · 이 PC 기준", timing)
        layout = QVBoxLayout(self)
        layout.addWidget(label(draft_note, "muted"))
        layout.addLayout(form)
        layout.addWidget(self.error)
        layout.addWidget(self.fix_button)
        layout.addWidget(submit)

    def schedule_changed(self, enabled):
        self.time.setEnabled(enabled)
        self.privacy.setEnabled(not enabled)
        if enabled:
            self.privacy.setCurrentIndex(self.privacy.findData("private"))

    def focus_invalid(self):
        self.invalid_field.setFocus()
        if isinstance(self.invalid_field, QLineEdit):
            self.invalid_field.selectAll()

    def accept(self):
        self.fix_button.hide()
        self.invalid_field = self.audience
        try:
            audience = self.audience.currentData()
            if audience is None:
                raise ValueError("시청 대상을 선택하세요.")
            at = datetime.fromtimestamp(self.time.dateTime().toSecsSinceEpoch(), timezone.utc) if self.schedule.isChecked() else None
            self.invalid_field = self.title
            data = Metadata(title=self.title.text(), description=self.description.toPlainText(),
                            hashtags=self.tags.text().split())
            self.invalid_field = self.time if self.schedule.isChecked() else self.description
            post = Post(metadata=data, privacy=self.privacy.currentData(), publish_at=at, made_for_kids=audience)
            post.payload()
        except ValueError as exc:
            errors = getattr(exc, "errors", lambda: [])()
            field = errors[0]["loc"][0] if errors and errors[0]["loc"] else ""
            self.invalid_field = {"title": self.title, "description": self.description, "hashtags": self.tags,
                                  "privacy": self.privacy, "publish_at": self.time}.get(field, self.invalid_field)
            message = errors[0]["msg"] if errors else str(exc)
            self.error.setText(message)
            self.fix_button.setText({self.title: "제목 입력하기", self.audience: "시청 대상 선택하기",
                                     self.description: "설명 수정하기", self.tags: "해시태그 수정하기",
                                     self.privacy: "공개 범위 선택하기", self.time: "예약 시각 수정하기"}.get(self.invalid_field, "입력 항목 확인"))
            self.fix_button.show()
            return
        if not self.save_only and (post.publish_at or post.privacy != "private"):
            when = self.time.dateTime().toString("yyyy-MM-dd HH:mm") + " (이 PC 기준)" if post.publish_at else "즉시"
            privacy = "예약 시 공개 (현재 비공개)" if post.publish_at else PRIVACY[post.privacy]
            if QMessageBox.question(self, "최종 공개 범위 확인", f"공개 범위: {privacy}\n게시 시각: {when}\n이 설정으로 게시할까요?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        self.result_post = post
        super().accept()

class HistoryDialog(QDialog):
    """Manage local pending requests and open the exact uploaded video's editor."""

    def __init__(self, publisher, channel: dict, parent):
        super().__init__(parent)
        self.publisher = publisher
        self.channel = channel
        self.rows = []
        self.setWindowTitle("YouTube 업로드 관리")
        self.resize(700, 490)
        self.entries = QListWidget()
        self.entries.setAccessibleName("업로드 신청 및 게시 이력")
        self.entries.setWordWrap(True)
        self.show_hidden = QCheckBox("숨긴 게시 이력 포함")
        self.refresh_button = button("목록 새로고침")
        self.edit_button = button("업로드 신청 수정")
        self.remove_button = button("미완료 신청 삭제")
        self.studio_button = button("YouTube에서 수정")
        self.hide_button = button("이력 숨기기")
        self.thumbnail_button = button("썸네일 재등록")
        self.detail = label("", "muted")
        self.detail.setWordWrap(True)
        self.error = label("", "error")
        self.error.setWordWrap(True)
        close = button("닫기")
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        note = label("미완료 신청은 앱에서 수정·삭제할 수 있습니다. 이미 업로드한 영상의 제목·예약·공개 범위·삭제는 YouTube Studio에서 관리합니다. 아래는 마지막 로컬 기록입니다.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        top = QHBoxLayout()
        top.addWidget(self.show_hidden)
        top.addStretch()
        top.addWidget(self.refresh_button)
        layout.addLayout(top)
        layout.addWidget(self.entries, 1)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        for control in (self.edit_button, self.remove_button, self.studio_button, self.hide_button):
            actions.addWidget(control)
        layout.addLayout(actions)
        layout.addWidget(self.thumbnail_button)
        layout.addWidget(self.error)
        layout.addWidget(close)
        self.entries.currentRowChanged.connect(self.update_actions)
        self.show_hidden.toggled.connect(self.reload)
        self.refresh_button.clicked.connect(self.reload)
        self.edit_button.clicked.connect(self.edit_pending)
        self.remove_button.clicked.connect(self.remove_pending)
        self.studio_button.clicked.connect(self.open_studio)
        self.hide_button.clicked.connect(self.toggle_hidden)
        self.thumbnail_button.clicked.connect(self.retry_thumbnail)
        self.reload()

    def selected(self):
        row = self.entries.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def reload(self, *_):
        selected = self.selected()
        try:
            rows = self.publisher.history(include_hidden=self.show_hidden.isChecked())
        except (OSError, ValueError, YouTubeError) as exc:
            self.error.setText(str(exc))
            rows = []
        self.entries.blockSignals(True)
        self.entries.clear()
        self.rows = rows
        states = {"uploading": "미완료", "retry": "재시도 대기", "cancelled": "중단됨",
                  "uncertain": "결과 확인 필요", "published": "업로드 완료"}
        selected_row = 0
        for index, row in enumerate(rows):
            state = states.get(row["status"], row["status"])
            if row["hidden"]:
                state += " · 숨김"
            privacy = row.get("actual_privacy") or row["privacy"]
            detail = [row["channel"], PRIVACY.get(privacy, privacy), state]
            thumbnail = {"registered": "썸네일 등록 완료", "pending": "썸네일 대기", "failed": "썸네일 실패", "unavailable": "썸네일 등록 불가"}.get(row.get("thumbnail_status"))
            if thumbnail:
                detail.append(thumbnail)
            if row["actual_schedule"] or row["scheduled"]:
                detail.append("예약 " + (row["actual_schedule"] or row["scheduled"]))
            self.entries.addItem(row["title"] + "\n" + " · ".join(str(part) for part in detail))
            if selected and selected["key"] == row["key"]:
                selected_row = index
        self.entries.setCurrentRow(selected_row if rows else -1)
        self.entries.blockSignals(False)
        self.update_actions()

    def update_actions(self, *_):
        row = self.selected()
        editable = bool(row and row["editable"] and self.channel.get("id") == row["channel_id"])
        published = bool(row and row["status"] == "published")
        self.edit_button.setEnabled(editable)
        self.remove_button.setEnabled(editable)
        self.studio_button.setEnabled(bool(row and (published or not row["editable"])))
        self.hide_button.setEnabled(published)
        self.thumbnail_button.setEnabled(bool(published and row.get("video_id") and self.channel.get("id") == row["channel_id"]))
        self.hide_button.setText("이력 복원" if row and row["hidden"] else "이력 숨기기")
        if not row:
            detail = "게시 이력이 없습니다."
        elif published:
            detail = "YouTube Studio에서 실제 게시 정보를 확인·수정하세요. 이력 숨김은 영상이나 중복 방지 기록을 삭제하지 않습니다."
        elif editable:
            detail = "수정 내용은 다음 수동 업로드 재시도 시 적용됩니다. 신청 삭제는 기존 미완료 세션을 버립니다."
        elif row["editable"]:
            detail = "신청을 수정하려면 이 영상의 채널을 연결하세요."
        else:
            detail = "마지막 업로드 결과가 불확실할 수 있습니다. 중복 게시 방지를 위해 YouTube에서 먼저 확인하세요."
        self.detail.setText(detail)

    def edit_pending(self):
        row = self.selected()
        if not row or not self.edit_button.isEnabled():
            return
        try:
            post = self.publisher.pending_post(row["key"], row["revision"])
            dialog = PublishDialog(post.metadata, "미완료 신청 수정 · 저장해도 업로드하지 않습니다.",
                                   self.channel, self, post, save_only=True)
            try:
                if dialog.exec() and dialog.result_post is not None:
                    self.publisher.update_pending(row["key"], row["revision"], dialog.result_post)
                    self.error.setText("")
                    self.reload()
            finally:
                dialog.deleteLater()
        except (OSError, ValueError, YouTubeError) as exc:
            self.error.setText(str(exc))

    def remove_pending(self):
        row = self.selected()
        if not row or not self.remove_button.isEnabled():
            return
        if QMessageBox.question(self, "미완료 신청 삭제",
                                f"{row['title']}의 미완료 업로드 신청을 삭제할까요?\n"
                                "영상 파일은 그대로 유지되며 다음 업로드는 처음부터 시작됩니다.",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.publisher.remove_pending(row["key"], row["revision"])
            self.error.setText("")
            self.reload()
        except (OSError, ValueError, YouTubeError) as exc:
            self.error.setText(str(exc))

    def open_studio(self):
        row = self.selected()
        if not row:
            return
        ident = row.get("video_id")
        url = ("https://studio.youtube.com/video/" + ident + "/edit"
               if isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", ident)
               else "https://studio.youtube.com/")
        if not QDesktopServices.openUrl(QUrl(url)):
            self.error.setText("YouTube Studio를 열 수 없습니다.")

    def retry_thumbnail(self):
        row = self.selected()
        if not row or not self.thumbnail_button.isEnabled():
            return
        image, _ = QFileDialog.getOpenFileName(self, "등록할 썸네일 선택",
                                               row.get("thumbnail_path") or "", "Images (*.png *.jpg *.jpeg)")
        if not image:
            return
        if QMessageBox.question(self, "썸네일 재등록", f"{row['title']}의 썸네일을 변경할까요?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.thumbnail_button.setEnabled(False)
        try:
            result = self.publisher.retry_thumbnail(row["video_id"], Path(image), row["channel_id"])
            self.reload()
            self.error.setText(result.get("thumbnail_error") or
                               {"registered": "썸네일 등록 완료", "pending": "영상 처리 중입니다. 나중에 다시 시도하세요.",
                                "unavailable": "썸네일 등록 불가"}.get(result["thumbnail_status"], "등록 실패"))
        except (OSError, ValueError, RuntimeError) as exc:
            self.error.setText(str(exc))
        finally:
            self.update_actions()

    def toggle_hidden(self):
        row = self.selected()
        if not row or not self.hide_button.isEnabled():
            return
        try:
            self.publisher.hide_history(row["key"], row["revision"], not bool(row["hidden"]))
            self.error.setText("")
            self.reload()
        except (OSError, ValueError, YouTubeError) as exc:
            self.error.setText(str(exc))
