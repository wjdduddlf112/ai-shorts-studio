"""Channel presets and controls for the branded render stage."""

from pathlib import Path

from pydantic import Field
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from app.branding import AUDIO_TYPES, make_sound
from app.config import SOUNDS, Brand, ConfigModel, Render
from app.desktop_title import TitlePreview
from app.desktop_widgets import button, label
from app.validation import VIDEO_SUFFIXES
from app.title_layout import ALIGNMENT, MODES

SOUND_NAMES = {"start": "시그니처 시작", "end": "시그니처 종료", "key": "핵심 발언", "stat": "통계",
               "twist": "반전", "transition": "장면 전환"}


class BrandPresets(ConfigModel):
    active: str = ""
    entries: dict[str, Brand] = Field(default_factory=dict)


class AssetPicker(QWidget):
    def __init__(self, suffixes):
        super().__init__()
        self.extensions = suffixes
        self.path = QLineEdit()
        self.path.setPlaceholderText("선택 사항")
        browse = button("찾기")
        browse.clicked.connect(self.browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.path, 1)
        row.addWidget(browse)

    def browse(self):
        pattern = " ".join(f"*{suffix}" for suffix in sorted(self.extensions))
        selected, _ = QFileDialog.getOpenFileName(self, "브랜드 파일 선택", self.path.text(), f"미디어 ({pattern})")
        if selected:
            self.path.setText(selected)

    def set_path(self, path: Path | None):
        self.path.setText(str(path) if path else "")

    def value(self) -> Path | None:
        entered = self.path.text().strip()
        if not entered:
            return None
        path = Path(entered).expanduser().resolve()
        if not path.is_file() or path.suffix.lower() not in self.extensions:
            raise ValueError(f"파일 형식과 경로를 확인하세요. {path}")
        return path


class BrandDialog(QDialog):
    def __init__(self, base: Brand, presets: BrandPresets, channel: str, parent=None, *,
                 render: Render | None = None, text: str = "작은 습관이 만드는 큰 변화"):
        super().__init__(parent)
        self.setWindowTitle("채널 브랜드")
        self.resize(850, 655)
        self.base = base
        self.presets = presets.model_copy(deep=True)
        self.current = base
        self.selected = QComboBox()
        self.selected.addItem("기본 브랜드", "")
        for name in sorted(presets.entries):
            if name:
                self.selected.addItem(name, name)
        self.name = QLineEdit()
        self.name.setMaxLength(64)
        self.name.setPlaceholderText(channel or "기본 브랜드에 저장")
        self.render_settings = render or Render()
        self.title_mode = QComboBox()
        for value, title in MODES.items():
            self.title_mode.addItem(title, value)
        self.title_font = QLineEdit()
        self.title_font.setPlaceholderText("자막 글꼴 사용")
        self.title_color = QLineEdit()
        self.title_color.setPlaceholderText("자막 색 사용 · #RRGGBB")
        self.title_outline = QLineEdit()
        self.title_outline.setPlaceholderText("자막 외곽선 색 사용 · #RRGGBB")
        self.title_size = self.spin(20, 250, " px")
        self.title_top = self.spin(80, 850, " px")
        self.title_duration = self.spin(1, 180, " 초", decimals=1)
        self.title_align = QComboBox()
        for value, (_, title) in ALIGNMENT.items():
            self.title_align.addItem(title, value)
        self.title_left = self.spin(48, 320, " px")
        self.title_right = self.spin(48, 360, " px")
        self.title_spacing = self.spin(0, 120, " px")
        self.title_stroke = self.spin(-1, 24, " px", decimals=1)
        self.title_stroke.setSpecialValueText("자막 외곽선 두께 사용")
        self.title_fit = QCheckBox("세 줄·안전 영역에 맞춰 글자 크기 줄이기")
        self.title_bold = QCheckBox("굵은 글씨")
        self.preview_text = QLineEdit(text)
        self.preview = TitlePreview()
        self.intro = AssetPicker(VIDEO_SUFFIXES)
        self.outro = AssetPicker(VIDEO_SUFFIXES)
        self.music = AssetPicker(AUDIO_TYPES)
        self.music_db = self.spin(-60, 6, " dB", decimals=1)
        self.effects_db = self.spin(-60, 6, " dB", decimals=1)
        self.duck = self.spin(0, 100, " %")
        self.signature = QCheckBox("시작 우시 효과음 사용")
        self.ending = QCheckBox("종료 효과음 사용")
        self.automatic = QCheckBox("발언과 장면 전환에 효과음 사용")
        self.sounds = {kind: AssetPicker(AUDIO_TYPES) for kind in SOUNDS}
        for picker in self.sounds.values():
            picker.path.setPlaceholderText("기본 효과음 사용")
        self.message = label("", "muted")
        self.message.setWordWrap(True)

        tabs = QTabWidget()
        title_page = QWidget()
        title_columns = QHBoxLayout(title_page)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.form(("표시 방식", self.title_mode), ("표시 시간", self.title_duration),
                                   ("글꼴", self.title_font), ("글자색", self.title_color),
                                   ("외곽선 색", self.title_outline), ("외곽선 두께", self.title_stroke),
                                   ("크기", self.title_size), ("정렬", self.title_align), ("상단 여백", self.title_top),
                                   ("왼쪽 안전 여백", self.title_left), ("오른쪽 안전 여백", self.title_right),
                                   ("줄 간격", self.title_spacing), ("", self.title_bold), ("", self.title_fit)))
        title_columns.addWidget(scroll, 2)
        preview = QVBoxLayout()
        preview.addWidget(label("미리보기 문구", "muted"))
        preview.addWidget(self.preview_text)
        preview.addWidget(self.preview, 1)
        title_columns.addLayout(preview, 1)
        tabs.addTab(title_page, "상단 타이틀")
        tabs.addTab(self.form(("인트로 영상", self.intro), ("아웃트로 영상", self.outro), ("배경음악", self.music),
                              ("배경음악 음량", self.music_db), ("효과음 음량", self.effects_db),
                              ("발언 중 배경음악 덕킹 강도", self.duck)), "영상과 믹스")
        export = button("기본 효과음 6종 WAV 저장")
        export.clicked.connect(self.export_sounds)
        tabs.addTab(self.form(("", self.signature), ("", self.ending), ("", self.automatic),
                              *((SOUND_NAMES[kind], picker) for kind, picker in self.sounds.items()),
                              ("", export)), "효과음 등록")

        pick = QFormLayout()
        pick.addRow("불러올 프리셋", self.selected)
        pick.addRow("저장할 채널 이름", self.name)
        if channel:
            use_channel = button("연결된 YouTube 채널 이름 사용")
            use_channel.clicked.connect(lambda: self.name.setText(channel[:64]))
            pick.addRow(use_channel)
        save = button("프리셋 저장 및 적용", primary=True)
        save.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addLayout(pick)
        layout.addWidget(tabs, 1)
        layout.addWidget(self.message)
        layout.addWidget(save)
        self.selected.currentIndexChanged.connect(self.load)
        self.selected.setCurrentIndex(max(0, self.selected.findData(presets.active)))
        self.load()
        for signal in (self.title_mode.currentIndexChanged, self.title_align.currentIndexChanged,
                       self.title_font.textChanged, self.title_color.textChanged, self.title_outline.textChanged,
                       self.preview_text.textChanged, self.title_size.valueChanged, self.title_duration.valueChanged,
                       self.title_top.valueChanged, self.title_left.valueChanged, self.title_right.valueChanged,
                       self.title_spacing.valueChanged, self.title_stroke.valueChanged,
                       self.title_bold.toggled, self.title_fit.toggled):
            signal.connect(self.refresh_preview)
        self.refresh_preview()

    @staticmethod
    def spin(low, high, suffix, *, decimals=0):
        field = QDoubleSpinBox() if decimals else QSpinBox()
        if decimals:
            field.setDecimals(decimals)
            field.setSingleStep(0.5)
        field.setRange(low, high)
        field.setSuffix(suffix)
        return field

    @staticmethod
    def form(*rows):
        page = QWidget()
        form = QFormLayout(page)
        for name, widget in rows:
            if name:
                form.addRow(name, widget)
            else:
                form.addRow(widget)
        return page

    def load(self):
        name = self.selected.currentData()
        self.current = brand = self.presets.entries.get(name, self.base)
        self.name.setText(name)
        self.title_mode.setCurrentIndex(self.title_mode.findData(brand.title_display))
        self.title_bold.setChecked(brand.title_bold)
        self.title_font.setText(brand.title_font_name or "")
        self.title_color.setText(brand.title_color or "")
        self.title_outline.setText(brand.title_outline_color or "")
        self.title_size.setValue(brand.title_size)
        self.title_top.setValue(brand.title_margin_top)
        self.title_duration.setValue(brand.title_duration)
        self.title_align.setCurrentIndex(self.title_align.findData(brand.title_alignment))
        self.title_left.setValue(brand.title_margin_left)
        self.title_right.setValue(brand.title_margin_right)
        self.title_spacing.setValue(brand.title_line_spacing)
        self.title_stroke.setValue(-1 if brand.title_outline_width is None else brand.title_outline_width)
        self.title_fit.setChecked(brand.title_auto_fit)
        self.intro.set_path(brand.intro)
        self.outro.set_path(brand.outro)
        self.music.set_path(brand.audio.music)
        self.music_db.setValue(brand.audio.music_db)
        self.effects_db.setValue(brand.audio.effects_db)
        self.duck.setValue(brand.audio.ducking)
        self.signature.setChecked(brand.audio.signature)
        self.ending.setChecked(brand.audio.ending)
        self.automatic.setChecked(brand.audio.automatic)
        for kind, picker in self.sounds.items():
            picker.set_path(brand.audio.effects.get(kind))

    def title_values(self):
        mode = self.title_mode.currentData()
        return {"show_title": mode != "off", "title_mode": mode, "title_bold": self.title_bold.isChecked(),
                "title_font_name": self.title_font.text().strip() or None,
                "title_color": self.title_color.text().strip() or None,
                "title_outline_color": self.title_outline.text().strip() or None,
                "title_size": self.title_size.value(), "title_margin_top": self.title_top.value(),
                "title_duration": self.title_duration.value(), "title_alignment": self.title_align.currentData(),
                "title_margin_left": self.title_left.value(), "title_margin_right": self.title_right.value(),
                "title_line_spacing": self.title_spacing.value(),
                "title_outline_width": None if self.title_stroke.value() < 0 else self.title_stroke.value(),
                "title_auto_fit": self.title_fit.isChecked()}

    def refresh_preview(self):
        self.title_duration.setEnabled(self.title_mode.currentData() == "timed")
        try:
            design = Brand.model_validate(self.current.model_dump() | self.title_values())
            self.preview.design(self.preview_text.text(), design, self.render_settings)
        except ValueError:
            self.preview.shutdown()
            self.preview.warning("글꼴과 색상 값을 확인하세요.")

    def done(self, result):
        self.preview.shutdown()
        super().done(result)

    def export_sounds(self):
        selected = QFileDialog.getExistingDirectory(self, "효과음을 저장할 폴더 선택")
        if not selected:
            return
        try:
            directory = Path(selected) / "AI Shorts 기본 효과음"
            directory.mkdir(exist_ok=True)
            for kind in SOUNDS:
                path = directory / f"studio-{kind}.wav"
                if not path.exists():
                    make_sound(kind, path)
            self.message.setText(f"CC0 효과음 폴더 · {directory}")
        except OSError as exc:
            self.message.setText(str(exc))

    def accept(self):
        try:
            data = self.current.model_dump()
            effects = {kind: path for kind, picker in self.sounds.items() if (path := picker.value()) is not None}
            music = self.music.value()
            data.update(self.title_values())
            data.update(intro=self.intro.value(), outro=self.outro.value(),
                        audio={"signature": self.signature.isChecked(), "ending": self.ending.isChecked(), "automatic": self.automatic.isChecked(),
                               "music": music, "effects": effects, "music_db": self.music_db.value(),
                               "effects_db": self.effects_db.value(), "ducking": self.duck.value()})
            selection = self.name.text().strip()
            self.presets.entries[selection] = Brand.model_validate(data)
            self.presets.active = selection
        except (ValueError, OSError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()
