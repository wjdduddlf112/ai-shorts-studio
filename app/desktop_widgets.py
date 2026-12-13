"""PySide6 preview and clip editor widgets."""

from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPolygon
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox,
    QInputDialog, QMessageBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.config import AutoEdit, Brand, RENDER_QUALITY, Settings
from app.editing import Caption, Edit, merge_captions, replace_caption_text, split_caption, title_design
from app.title_layout import MODES

LAYOUTS = {"auto": "자동 선택", "face_focus": "얼굴 중심", "presentation": "슬라이드 + PIP",
           "original_fit": "원본 비율 유지"}

STYLE = """
QMainWindow, QDialog { background: #10141c; color: #e7ecf4; }
QWidget { color: #e7ecf4; }
QFrame#header { background: #151b25; border-bottom: 1px solid #282f3c; }
QFrame#panel { background: #171d27; border: 1px solid #293241; border-radius: 12px; }
QFrame#footer { background: #171d27; border: 1px solid #293241; border-radius: 10px; }
QFrame[role="divider"] { background: #2b3544; border: 0; max-height: 1px; }
QLabel[role="appName"] { font-size: 21px; font-weight: 700; }
QLabel[role="title"] { font-size: 16px; font-weight: 700; }
QLabel[role="muted"] { color: #a9b5c7; font-size: 12px; }
QLabel[role="info"] { color: #78e3cc; font-size: 12px; }
QLabel[role="error"] { color: #ffaaa4; font-size: 12px; }
QLabel#dropZone { border: 1px dashed #45576c; border-radius: 8px; background: #192330;
                  color: #c0ccdd; padding: 10px; font-size: 12px; }
QPushButton { background: #222c3a; color: #e9eff9; padding: 6px 10px; min-height: 21px;
              border: 1px solid #344155; border-radius: 7px; font-weight: 600; }
QPushButton:hover { background: #2e3d50; border-color: #526981; }
QPushButton:focus { border-color: #5adeca; }
QPushButton:checked { background: #134b45; border-color: #349988; color: #b3fff1; }
QPushButton:disabled { color: #8793a6; background: #202733; border-color: #354053; }
QPushButton[primary="true"] { background: #53d7bc; border: 1px solid #53d7bc; color: #09251e; }
QPushButton[primary="true"]:hover { background: #79ecd5; }
QPushButton[primary="true"]:disabled { background: #293d3e; border-color: #2f4a49; color: #96b5b2; }
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox { background: #101722; padding: 6px 8px;
       min-height: 20px; border: 1px solid #354258; border-radius: 6px; selection-background-color: #1b7064; }
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus { border: 1px solid #53d7bc; }
QComboBox::drop-down { width: 24px; }
QAbstractItemView { background: #121923; selection-background-color: #254541; color: #e7ecf4;
                    selection-color: #e7fff7; outline: 0; border: 1px solid #2b3647; border-radius: 6px; }
QListWidget::item { padding: 8px; border-bottom: 1px solid #26313f; }
QListWidget::item:hover { background: #273446; }
QListWidget::item:selected { background: #254541; border-left: 2px solid #53d7bc; }
QTableView { gridline-color: #283444; background-color: #111923; alternate-background-color: #192331; }
QHeaderView::section { background: #253142; color: #d2ddeb; border: 0; padding: 7px 6px; font-size: 12px; }
QScrollBar { background: #111923; margin: 0; }
QScrollBar:vertical { width: 9px; }
QScrollBar:horizontal { height: 9px; }
QScrollBar::handle { background: #445364; border-radius: 4px; min-height: 26px; min-width: 26px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QSlider::groove:horizontal { height: 4px; background: #344255; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #53d7bc; border-radius: 2px; }
QSlider::handle:horizontal { background: #75ead4; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }
QProgressBar { background: #233041; color: #e3fdf7; border: 0; border-radius: 4px;
               text-align: center; height: 12px; font-size: 10px; }
QProgressBar::chunk { background: #248d7c; border-radius: 4px; }
QToolTip { color: #f1f6ff; background: #263648; border: 1px solid #53677d; padding: 5px; }
"""


def label(value: str, role: str = "") -> QLabel:
    widget = QLabel(value)
    widget.setProperty("role", role)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def button(title: str, primary: bool = False) -> QPushButton:
    widget = QPushButton(title)
    widget.setProperty("primary", primary)
    return widget


def divider() -> QFrame:
    line = QFrame()
    line.setProperty("role", "divider")
    line.setFixedHeight(1)
    return line


def seconds_label(milliseconds: int) -> str:
    minutes, seconds = divmod(max(0, milliseconds) // 1000, 60)
    return f"{minutes:02}:{seconds:02}"


class VideoCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.setMinimumSize(215, 280)
        self.setAccessibleName("쇼츠 영상 미리보기")

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#0b1018"))
        available = self.rect().adjusted(12, 12, -12, -12)
        if self.image.isNull():
            center = available.center()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#273440"))
            painter.drawEllipse(center, 24, 24)
            painter.setBrush(QColor("#8ee7d2"))
            painter.drawPolygon(QPolygon([center + QPoint(-5, -9), center + QPoint(9, 0), center + QPoint(-5, 9)]))
            return
        size = self.image.size().scaled(available.size(), Qt.AspectRatioMode.KeepAspectRatio)
        area = QRect(QPoint(0, 0), size)
        area.moveCenter(available.center())
        painter.drawImage(area, self.image)

    def set_frame(self, frame):
        image = frame.toImage()
        if not image.isNull():
            # The widget must own its pixels after the decoder or video sink is detached.
            self.image = image.copy()
            self.update()


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.canvas = VideoCanvas()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("영상 재생 위치")
        self.slider.setRange(0, 0)
        self.caption = label("00:00 / 00:00", "muted")
        self.toggle = button("재생")
        self.toggle.setEnabled(False)
        self.sound = button("음소거")
        self.sound.setCheckable(True)
        self.sound.setEnabled(False)
        self.status = label("쇼츠를 선택하면 여기에 표시됩니다.", "muted")
        self.status.setWordWrap(True)
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.audio_available = not QMediaDevices.defaultAudioOutput().isNull()
        self.audio = QAudioOutput(self) if self.audio_available else None
        if self.audio_available:
            self.audio.setVolume(0.75)
            self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self._poster = False
        self._closed = False
        self._path = None
        self.sink.videoFrameChanged.connect(self._frame, Qt.ConnectionType.QueuedConnection)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(self._duration)
        self.player.playbackStateChanged.connect(self._playback)
        self.player.errorOccurred.connect(self._error)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.toggle.clicked.connect(self._toggle)
        self.sound.toggled.connect(self._mute)
        row = QHBoxLayout()
        row.addWidget(self.toggle)
        row.addWidget(self.slider, 1)
        row.addWidget(self.caption)
        row.addWidget(self.sound)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        layout.addWidget(self.canvas, 1)
        layout.addLayout(row)
        layout.addWidget(self.status)

    def show_video(self, path: Path | None):
        if path == self._path:
            return
        self._path = path
        self._poster = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.canvas.image = QImage()
        self.canvas.update()
        self.toggle.setEnabled(False)
        self.sound.setEnabled(False)
        self.slider.setRange(0, 0)
        self._position(0)
        if path is None:
            self.status.setText("쇼츠를 선택하면 여기에 표시됩니다.")
            return
        self.status.setText("미리보기 불러오는 중")
        self._poster = True
        self.player.setSource(QUrl.fromLocalFile(str(path)))

    def _status(self, status):
        if self._closed:
            return
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self.toggle.setEnabled(True)
            self.sound.setEnabled(self.audio_available)
            self.status.setText("렌더링된 영상" if self.audio_available else "오디오 출력 장치 없음")
            if self._poster and self.canvas.image.isNull():
                if self.audio_available:
                    self.audio.setMuted(True)
                self.player.play()

    def _frame(self, frame):
        if self._closed or not frame.isValid():
            return
        self.canvas.set_frame(frame)
        if self._poster and not self.canvas.image.isNull():
            self._poster = False
            self.player.pause()
            if self.audio_available:
                self.audio.setMuted(self.sound.isChecked())

    def _error(self, _code, description):
        self._poster = False
        self.status.setText(f"미리보기를 열 수 없습니다. {description}")
        self.toggle.setEnabled(False)

    def _toggle(self):
        self._poster = False
        if self.audio_available:
            self.audio.setMuted(self.sound.isChecked())
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                self.player.setPosition(0)
            self.player.play()

    def _mute(self, muted: bool):
        if self.audio_available:
            self.audio.setMuted(muted)
        self.sound.setText("소리 켜기" if muted else "음소거")

    def _position(self, position: int):
        if not self.slider.isSliderDown():
            self.slider.setValue(position)
        self.caption.setText(f"{seconds_label(position)} / {seconds_label(self.player.duration())}")

    def _duration(self, duration: int):
        self.slider.setRange(0, duration)
        self._position(self.player.position())

    def _playback(self, state):
        self.toggle.setText("일시정지" if state == QMediaPlayer.PlaybackState.PlayingState else "재생")

    def release(self):
        if self._closed:
            return
        self._closed = True
        self._poster = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.sink.videoFrameChanged.disconnect(self._frame)
        self.canvas.image = QImage()
        self.player.setVideoSink(None)
        if self.audio_available:
            self.player.setAudioOutput(None)


class EditOptions(QWidget):
    changed = Signal()

    def __init__(self, options: AutoEdit):
        super().__init__()
        self.intensity = QComboBox()
        for title, value in (("효과 끄기", "off"), ("균형", "balanced"), ("강하게", "strong")):
            self.intensity.addItem(title, value)
        self.speed = QComboBox()
        self.speed.addItem("자동 추천", None)
        for step in range(100, 151, 5):
            self.speed.addItem(f"{step / 100:.2f}×", step / 100)
        self.zoom = QCheckBox("도입부 확대")
        self.emphasis = QCheckBox("핵심 자막 강조")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        controls, toggles = QHBoxLayout(), QHBoxLayout()
        self.intensity.setAccessibleName("편집 강도")
        self.speed.setAccessibleName("재생 속도")
        controls.addWidget(label("편집 강도", "muted"))
        controls.addWidget(self.intensity, 1)
        controls.addWidget(label("속도", "muted"))
        controls.addWidget(self.speed, 1)
        toggles.addWidget(self.zoom)
        toggles.addWidget(self.emphasis)
        toggles.addStretch()
        layout.addLayout(controls)
        layout.addLayout(toggles)
        self.populate(options)
        for signal in (self.intensity.currentIndexChanged, self.speed.currentIndexChanged,
                       self.zoom.toggled, self.emphasis.toggled):
            signal.connect(self.changed)

    def populate(self, options: AutoEdit):
        self.intensity.setCurrentIndex(self.intensity.findData(options.intensity))
        index = self.speed.findData(options.speed)
        if index == -1 and options.speed is not None:
            self.speed.addItem(f"{options.speed:g}×", options.speed)
            index = self.speed.count() - 1
        self.speed.setCurrentIndex(max(0, index))
        self.zoom.setChecked(options.zoom)
        self.emphasis.setChecked(options.emphasis)

    def values(self):
        return {"intensity": self.intensity.currentData(), "speed": self.speed.currentData(),
                "zoom": self.zoom.isChecked(), "emphasis": self.emphasis.isChecked()}


class Editor(QWidget):
    render_requested = Signal()
    load_captions_requested = Signal()
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.loading = False
        self.title = QLineEdit()
        self.title.setAccessibleName("쇼츠 상단 타이틀")
        self.publication_title = QLineEdit()
        self.publication_title.setMaxLength(100)
        self.publication_title.setAccessibleName("YouTube 게시 제목")
        self.publication_title.setPlaceholderText("자동 초안 사용")
        self.start = self.time_field("시작 시각")
        self.end = self.time_field("종료 시각")
        self.mode = QComboBox()
        self.mode.setAccessibleName("화면 구성")
        for mode, title in LAYOUTS.items():
            self.mode.addItem(title, mode)
        self.brand_title = Brand()
        self.title_mode = QComboBox()
        self.title_mode.addItem("브랜드 설정 사용", None)
        for key, text in MODES.items():
            self.title_mode.addItem(text, key)
        self.title_duration = QDoubleSpinBox()
        self.title_duration.setDecimals(1)
        self.title_duration.setRange(1, 180)
        self.title_duration.setSuffix(" 초")
        self.title_duration.setValue(3)
        self.title_duration.setVisible(False)
        self.caption_display = QComboBox()
        self.caption_display.setAccessibleName("개별 쇼츠 발화 자막 표시")
        for key, text in (("inherit", "공통 설정 사용"), ("on", "발화 자막 삽입"), ("off", "발화 자막 숨김")):
            self.caption_display.addItem(text, key)
        self.caption_display.setToolTip("이 쇼츠의 발화 자막만 변경합니다. 상단 타이틀과 SRT 파일은 유지됩니다. 원본에 이미 입혀진 자막은 제거할 수 없습니다. 재렌더링이 필요합니다.")
        self.options = EditOptions(AutoEdit(intensity="off", speed=1))
        self.cues = QTableWidget(0, 3)
        self.cues.setAccessibleName("자막 편집 표")
        self.cues.setHorizontalHeaderLabels(["시작(초)", "종료(초)", "자막"])
        self.cues.setAlternatingRowColors(True)
        self.cues.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cues.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.caption_undo = None
        self.cues.verticalHeader().setVisible(False)
        self.cues.verticalHeader().setDefaultSectionSize(33)
        self.cues.setWordWrap(True)
        self.cues.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.cues.setColumnWidth(0, 70)
        self.cues.setColumnWidth(1, 70)
        self.cues.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.cues.setMinimumHeight(74)

        add, remove, refill = button("줄 추가"), button("삭제"), button("구간 자막 불러오기")
        add.clicked.connect(self.add_caption)
        remove.clicked.connect(self.remove_captions)
        refill.clicked.connect(self.load_captions_requested)
        self.caption_text_button = button("문구·줄바꿈")
        self.caption_split_button = button("분할")
        self.caption_merge_button = button("병합")
        self.caption_replace_button = button("찾기·바꾸기")
        self.caption_undo_button = button("편집 취소")
        self.caption_text_button.setToolTip("선택한 자막의 문구와 줄바꿈을 편집합니다. 두 줄이 안전 폭을 넘으면 자동 재배치됩니다.")
        self.caption_split_button.setToolTip("선택한 자막을 두 구간으로 분할합니다. 분할 시각은 문구 길이로 추정하므로 직접 확인·수정하세요.")
        self.caption_merge_button.setToolTip("연속으로 선택한 자막을 합칩니다. 사이의 무음도 합친 구간에 포함됩니다.")
        self.caption_replace_button.setToolTip("현재 쇼츠 자막에만 정확히 일치하는 문구를 일괄 치환합니다.")
        self.caption_undo_button.setToolTip("가장 최근 자막 도구 작업 또는 구간 자막 불러오기를 되돌립니다. 이후 수동 수정 시 사용할 수 없습니다.")
        self.caption_text_button.clicked.connect(self.edit_caption_text)
        self.caption_split_button.clicked.connect(self.split_selected_caption)
        self.caption_merge_button.clicked.connect(self.merge_selected_captions)
        self.caption_replace_button.clicked.connect(self.find_replace_captions)
        self.caption_undo_button.clicked.connect(self.undo_caption_change)
        self.cues.itemSelectionChanged.connect(self.update_caption_tools)
        self.render_button = button("선택 쇼츠 재렌더링", primary=True)
        self.render_button.clicked.connect(self.render_requested)
        self.version = label("기존 출력 보존", "muted")
        self.version.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        headings = QHBoxLayout()
        for text, field in (("상단 타이틀", self.title), ("YouTube 게시 제목", self.publication_title)):
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(label(text, "muted"))
            column.addWidget(field)
            headings.addLayout(column, 1)
        layout.addLayout(headings)
        timing = QHBoxLayout()
        for title, control in (("시작 시각", self.start), ("종료 시각", self.end)):
            column = QVBoxLayout()
            column.setSpacing(4)
            column.addWidget(label(title, "muted"))
            column.addWidget(control)
            timing.addLayout(column, 1)
        layout.addLayout(timing)
        layout.addWidget(label("화면 구성", "muted"))
        layout.addWidget(self.mode)
        display = QHBoxLayout()
        display.addWidget(self.title_mode, 1)
        display.addWidget(self.title_duration)
        layout.addLayout(display)
        layout.addWidget(self.options)
        layout.addWidget(divider())
        caption_header = QHBoxLayout()
        caption_header.addWidget(label("자막", "title"))
        caption_header.addWidget(self.caption_display, 1)
        layout.addLayout(caption_header)
        layout.addWidget(label("원본 영상의 시각을 기준으로 편집합니다.", "muted"))
        layout.addWidget(self.cues, 1)
        actions = QHBoxLayout()
        actions.addWidget(add)
        actions.addWidget(remove)
        actions.addStretch()
        actions.addWidget(refill)
        layout.addLayout(actions)
        tools = QHBoxLayout()
        for control in (self.caption_text_button, self.caption_split_button, self.caption_merge_button):
            tools.addWidget(control)
        layout.addLayout(tools)
        tools2 = QHBoxLayout()
        tools2.addWidget(self.caption_replace_button)
        tools2.addWidget(self.caption_undo_button)
        layout.addLayout(tools2)
        layout.addWidget(self.version)
        layout.addWidget(self.render_button)

        for signal in (self.title.textChanged, self.start.valueChanged, self.end.valueChanged,
                       self.mode.currentIndexChanged, self.title_mode.currentIndexChanged, self.title_duration.valueChanged,
                       self.publication_title.textChanged, self.caption_display.currentIndexChanged, self.cues.itemChanged,
                       self.options.changed):
            signal.connect(self._changed)
        self.title_mode.currentIndexChanged.connect(self.update_title_duration)
        self.update_caption_tools()

    @staticmethod
    def time_field(name):
        spin = QDoubleSpinBox()
        spin.setAccessibleName(name)
        spin.setDecimals(3)
        spin.setSingleStep(0.5)
        spin.setRange(0, 86400)
        spin.setSuffix(" 초")
        spin.setKeyboardTracking(False)
        return spin

    def _changed(self):
        if not self.loading:
            self.update_caption_tools()
            self.changed.emit()

    def populate(self, data: dict, duration: float):
        self.loading = True
        try:
            self.title.setText(data["title"])
            self.publication_title.setText(data.get("publication_title", ""))
            for control in (self.start, self.end):
                control.setMaximum(max(duration, data["end"]))
            self.start.setValue(data["start"])
            self.end.setValue(data["end"])
            self.mode.setCurrentIndex(self.mode.findData(data["layout"]))
            display = data.get("title_mode")
            if display is None and data.get("show_title") is not None:
                display = "timed" if data["show_title"] else "off"
            self.title_mode.setCurrentIndex(max(0, self.title_mode.findData(display)))
            self.title_duration.setValue(data.get("title_duration") or self.brand_title.title_duration)
            self.update_title_duration()
            burn = data.get("burn_captions")
            self.caption_display.setCurrentIndex(self.caption_display.findData("inherit" if burn is None else "on" if burn else "off"))
            self.options.populate(AutoEdit.model_validate(data.get("options", {"intensity": "off", "speed": 1})))
            self.load_rows(data["captions"])
        finally:
            self.loading = False

    def load_rows(self, rows: list):
        self.caption_undo = None
        blocked = self.cues.blockSignals(True)
        try:
            self.cues.setRowCount(0)
            for row in rows:
                self.append_row([str(row[key]) for key in ("start", "end", "text")])
        finally:
            self.cues.blockSignals(blocked)
        self.update_caption_tools()

    def caption_rows(self) -> list[dict]:
        return [{key: self.cues.item(row, column).text() if self.cues.item(row, column) else ""
                 for column, key in enumerate(("start", "end", "text"))}
                for row in range(self.cues.rowCount())]

    def selected_caption_rows(self) -> list[int]:
        return sorted({index.row() for index in self.cues.selectedIndexes()})

    def update_caption_tools(self):
        rows = self.selected_caption_rows()
        self.caption_text_button.setEnabled(len(rows) == 1)
        self.caption_split_button.setEnabled(len(rows) == 1)
        self.caption_merge_button.setEnabled(len(rows) > 1 and rows == list(range(rows[0], rows[-1] + 1)))
        self.caption_replace_button.setEnabled(self.cues.rowCount() > 0)
        if self.caption_undo is not None and self.caption_rows() != self.caption_undo[1]:
            self.caption_undo = None
        self.caption_undo_button.setEnabled(self.caption_undo is not None)

    def replace_caption_rows(self, rows: list[dict], select: int | None = None):
        before = self.caption_rows()
        self.load_rows(rows)
        after = self.caption_rows()
        self.caption_undo = (before, after) if before != after else None
        if select is not None and 0 <= select < self.cues.rowCount():
            self.cues.selectRow(select)
        self._changed()

    def undo_caption_change(self):
        if self.caption_undo is None or self.caption_rows() != self.caption_undo[1]:
            return
        self.load_rows(self.caption_undo[0])
        self._changed()

    def caption_problem(self, exc):
        QMessageBox.warning(self, "자막 편집", str(exc))

    def edit_caption_text(self):
        selected = self.selected_caption_rows()
        if len(selected) != 1:
            return
        index = selected[0]
        rows = self.caption_rows()
        value, accepted = QInputDialog.getMultiLineText(self, "자막 문구·줄바꿈",
            "문구를 수정하세요. 줄바꿈은 두 줄 이내에서 안전 폭에 맞을 때 유지됩니다.", rows[index]["text"])
        if not accepted:
            return
        try:
            rows[index] = Caption.model_validate(dict(rows[index], text=value)).model_dump()
            self.replace_caption_rows(rows, index)
        except ValueError as exc:
            self.caption_problem(exc)

    def split_selected_caption(self):
        selected = self.selected_caption_rows()
        if len(selected) != 1:
            return
        index = selected[0]
        rows = self.caption_rows()
        try:
            parts = split_caption(Caption.model_validate(rows[index]))
            rows[index:index + 1] = [part.model_dump() for part in parts]
            self.replace_caption_rows(rows, index)
        except ValueError as exc:
            self.caption_problem(exc)

    def merge_selected_captions(self):
        selected = self.selected_caption_rows()
        if len(selected) < 2 or selected != list(range(selected[0], selected[-1] + 1)):
            return
        rows = self.caption_rows()
        try:
            first, last = selected[0], selected[-1]
            merged = merge_captions([Caption.model_validate(row) for row in rows[first:last + 1]])
            rows[first:last + 1] = [merged.model_dump()]
            self.replace_caption_rows(rows, first)
        except ValueError as exc:
            self.caption_problem(exc)

    def find_replace_captions(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("현재 쇼츠 자막 찾기·바꾸기")
        form = QFormLayout(dialog)
        old, new = QLineEdit(), QLineEdit()
        form.addRow("찾을 문구", old)
        form.addRow("바꿀 문구", new)
        preview = label("찾을 문구를 입력하세요.", "muted")
        preview.setWordWrap(True)
        form.addRow(preview)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        controls.button(QDialogButtonBox.StandardButton.Ok).setText("모두 바꾸기")
        controls.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        form.addRow(controls)
        rows = self.caption_rows()

        def refresh():
            count = sum(row["text"].count(old.text()) for row in rows) if old.text() else 0
            preview.setText(f"현재 쇼츠에서 {count}개 일치 (대소문자 구분). 원본 파일은 수정하지 않습니다.")
            controls.button(QDialogButtonBox.StandardButton.Ok).setEnabled(count > 0 and old.text() != new.text())

        old.textChanged.connect(refresh)
        new.textChanged.connect(refresh)
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        refresh()
        try:
            if dialog.exec():
                edited, count = replace_caption_text([Caption.model_validate(row) for row in rows], old.text(), new.text())
                if count:
                    self.replace_caption_rows([dict(row, text=caption.text) for row, caption in zip(rows, edited)])
        except ValueError as exc:
            self.caption_problem(exc)
        finally:
            dialog.deleteLater()

    def snapshot(self) -> dict:
        display = self.title_mode.currentData()
        return {
            "title": self.title.text(), "start": self.start.value(), "end": self.end.value(),
            "layout": self.mode.currentData(), "title_mode": display,
            "title_duration": self.title_duration.value() if display == "timed" else None,
            "publication_title": self.publication_title.text().strip(),
            "burn_captions": {"inherit": None, "on": True, "off": False}[self.caption_display.currentData()],
            "options": self.options.values(),
            "captions": self.caption_rows(),
        }

    def update_title_duration(self):
        self.title_duration.setVisible(self.title_mode.currentData() == "timed")

    def use_brand(self, brand: Brand, name: str):
        self.brand_title = brand
        self.title_mode.setItemText(0, f"{name or '기본 브랜드'} · {MODES[brand.title_display]}")
        self.title_mode.setToolTip("개별 설정은 이 쇼츠의 표시 방식만 바꿉니다. 글꼴과 배치는 채널 브랜드에 따릅니다.")

    def preview_brand(self) -> Brand:
        return title_design(self.brand_title, self.title_mode.currentData(), self.title_duration.value())

    def edit(self) -> Edit:
        return Edit.model_validate(self.snapshot())

    def append_row(self, values: list[str]) -> int:
        index = self.cues.rowCount()
        self.cues.insertRow(index)
        for column, value in enumerate(values):
            self.cues.setItem(index, column, QTableWidgetItem(value))
        return index

    def add_caption(self):
        start = self.end.value()
        if self.cues.rowCount():
            last = self.cues.item(self.cues.rowCount() - 1, 1)
            try:
                start = float(last.text())
            except (ValueError, AttributeError):
                pass
        if start >= self.end.value():
            start = self.start.value() if not self.cues.rowCount() else start
        index = self.append_row([f"{start:.3f}", f"{start + 1:.3f}", ""])
        self.cues.setCurrentCell(index, 2)
        self.cues.editItem(self.cues.item(index, 2))

    def remove_captions(self):
        rows = sorted({selection.row() for selection in self.cues.selectedIndexes()}, reverse=True)
        for row in rows:
            self.cues.removeRow(row)
        if rows:
            self._changed()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("제작 설정")
        self.setMinimumWidth(440)
        self.srt_mode = QComboBox()
        for key, title in (("prefer", "외부 SRT 우선 · 없으면 Whisper"), ("required", "외부 SRT 필수"), ("whisper", "Whisper 자동 음성 인식")):
            self.srt_mode.addItem(title, key)
        self.srt_mode.setCurrentIndex(self.srt_mode.findData(settings.whisper.srt_mode))
        self.srt_mode.setToolTip("영상과 같은 폴더에 같은 파일명의 SRT를 넣으세요. 정상 SRT는 원문과 구간 시간을 유지하며 Whisper를 생략합니다. 손상된 SRT는 오류로 표시합니다.")
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.addItems(["auto", "large-v3-turbo", "small", "base", "medium"])
        self.model.setCurrentText(settings.whisper.model)
        self.device = QComboBox()
        for key, title in (("auto", "자동 (GPU 우선)"), ("cuda", "CUDA 우선"), ("cpu", "CPU")):
            self.device.addItem(title, key)
        self.device.setCurrentIndex(self.device.findData(settings.whisper.device))
        self.ollama = QLineEdit(settings.highlights.ollama_model)
        self.clip_count = QComboBox()
        self.clip_count.addItem("자동 · 품질 통과 구간 모두", 0)
        for count in sorted({3, 5, 10, 20, settings.highlights.max_clips}):
            self.clip_count.addItem(f"최대 {count}개", count)
        self.clip_count.setCurrentIndex(self.clip_count.findData(settings.highlights.clip_limit or 0))
        self.clip_count.setToolTip("자동은 영상 길이와 관계없이 품질 기준을 통과한 구간을 모두 제작합니다. 후보가 부족하면 개수를 채우지 않습니다. 긴 영상은 제작 시간이 늘어날 수 있습니다.")
        self.learn_preferences = QCheckBox("수동 선택 길이 선호도 학습 (로컬)")
        self.learn_preferences.setChecked(settings.highlights.learn_preferences)
        self.learn_preferences.setToolTip("직접 변경하여 제작한 후보 길이의 집계만 저장합니다. 대본·영상 경로는 저장하지 않습니다.")
        self.reset_preferences = QCheckBox("저장 시 학습 기록 초기화")
        self.font = QLineEdit(settings.brand.font_name)
        self.size = QSpinBox()
        self.size.setRange(20, 120)
        self.size.setValue(settings.brand.font_size)
        self.margin = QSpinBox()
        self.margin.setRange(120, 650)
        self.margin.setValue(settings.brand.margin_bottom)
        self.text_color = QLineEdit(settings.brand.text_color)
        self.accent_color = QLineEdit(settings.brand.accent_color)
        self.review = QCheckBox("등록한 전문용어만 로컬 Ollama로 교정")
        self.review.setChecked(settings.brand.review_with_ollama)
        self.quality = QComboBox()
        for key, title in (("fast", "빠름 (CRF 20 / veryfast)"),
                           ("high", "고화질 (CRF 18 / medium)"),
                           ("maximum", "최고화질 (CRF 16 / slow)")):
            self.quality.addItem(title, key)
        self.original_quality = (settings.render.crf, settings.render.preset)
        quality = next((key for key, pair in RENDER_QUALITY.items() if pair == self.original_quality), "custom")
        if quality == "custom":
            self.quality.addItem(f"기존 사용자 설정 (CRF {self.original_quality[0]} / {self.original_quality[1]})", "custom")
        self.quality.setCurrentIndex(self.quality.findData(quality))
        self.quality.setToolTip("고화질일수록 렌더링이 느리고 파일이 커질 수 있습니다. 기존 영상은 재렌더링해야 적용됩니다.")
        self.resolution = QComboBox()
        for width, height in ((1080, 1920), (1440, 2560)):
            self.resolution.addItem(f"{width} × {height}", f"{width}x{height}")
        current_resolution = f"{settings.render.width}x{settings.render.height}"
        if self.resolution.findData(current_resolution) < 0:
            self.resolution.addItem(f"기존 사용자 설정 ({settings.render.width} × {settings.render.height})", current_resolution)
        self.resolution.setCurrentIndex(self.resolution.findData(current_resolution))
        self.resolution.setToolTip("1440p는 렌더링 시간과 파일 크기가 늘어날 수 있습니다. YouTube 재압축 후 화질 개선은 보장되지 않습니다. 기존 영상은 재렌더링해야 합니다.")
        self.burn_captions = QCheckBox("쇼츠 발화 자막 영상에 삽입")
        self.burn_captions.setChecked(settings.render.burn_captions)
        self.burn_captions.setToolTip("끄면 새로 삽입하는 발화 자막만 숨깁니다. 상단 제목과 SRT 파일은 유지합니다. 원본 영상에 이미 입혀진 자막은 제거할 수 없습니다.")
        self.caption_note = label("원본에 자막이 이미 있다면 중복 방지를 위해 위 옵션을 끄세요. 기존 영상은 재렌더링해야 적용됩니다.", "muted")
        self.caption_note.setWordWrap(True)
        self.normalize = QCheckBox("렌더링 시 음량 정규화")
        self.normalize.setChecked(settings.render.normalize_audio)
        self.options = EditOptions(settings.edit)
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        for title, widget in (("자막 입력", self.srt_mode), ("Whisper 모델", self.model), ("연산 장치", self.device),
                              ("Ollama 모델", self.ollama), ("쇼츠 제작 개수", self.clip_count), ("자막 글꼴", self.font),
                              ("자막 크기", self.size), ("자막 하단 여백", self.margin)):
            form.addRow(title, widget)
        form.addRow("기본 색", self.color_row(self.text_color))
        form.addRow("강조 색", self.color_row(self.accent_color))
        form.addRow(self.review)
        form.addRow(self.learn_preferences)
        form.addRow(self.reset_preferences)
        form.addRow("출력 해상도", self.resolution)
        form.addRow("출력 화질", self.quality)
        form.addRow(self.burn_captions)
        form.addRow(self.caption_note)
        form.addRow(self.normalize)
        form.addRow(self.options)
        self.error = label("", "error")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        controls.button(QDialogButtonBox.StandardButton.Save).setText("저장")
        controls.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        form.addRow(controls)
        self.base = settings
        self.saved = None

    def color_row(self, editor: QLineEdit):
        choose = button("선택")

        def pick():
            selected = QColorDialog.getColor(QColor(editor.text()), editor)
            if selected.isValid():
                editor.setText(selected.name())

        choose.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(editor)
        row.addWidget(choose)
        return row

    def values(self) -> dict:
        crf, preset = RENDER_QUALITY.get(self.quality.currentData(), self.original_quality)
        width, height = map(int, self.resolution.currentData().split("x"))
        return {"whisper": {"model": self.model.currentText().strip(), "device": self.device.currentData(),
                            "srt_mode": self.srt_mode.currentData()},
                "highlights": {"ollama_model": self.ollama.text().strip(), "learn_preferences": self.learn_preferences.isChecked(),
                               "clip_count_mode": "fixed" if self.clip_count.currentData() else "auto",
                               "max_clips": self.clip_count.currentData() or self.base.highlights.max_clips},
                "brand": {"font_name": self.font.text().strip(), "font_size": self.size.value(),
                          "margin_bottom": self.margin.value(), "text_color": self.text_color.text().strip(),
                          "accent_color": self.accent_color.text().strip(),
                          "review_with_ollama": self.review.isChecked()},
                "render": {"width": width, "height": height, "normalize_audio": self.normalize.isChecked(),
                           "burn_captions": self.burn_captions.isChecked(), "crf": crf, "preset": preset}, "edit": self.options.values()}

    def accept(self):
        values = self.values()
        if not values["whisper"]["model"] or not values["highlights"]["ollama_model"]:
            self.error.setText("모델 이름을 입력하세요.")
            return
        try:
            self.saved = apply_preferences(self.base, values)
        except ValueError:
            self.error.setText("글꼴 이름과 색상 값을 확인하세요. 색상은 #RRGGBB 형식입니다.")
            return
        super().accept()


def apply_preferences(settings: Settings, preferences: dict) -> Settings:
    data = settings.model_dump()
    for section in ("whisper", "highlights", "brand", "render", "edit"):
        data[section].update(preferences.get(section, {}))
    return Settings.model_validate(data)
