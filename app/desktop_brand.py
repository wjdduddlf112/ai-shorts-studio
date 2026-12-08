"""Channel presets and controls for the branded render stage."""

from pathlib import Path

from pydantic import Field
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from app.branding import AUDIO_TYPES, make_sound
from app.config import SOUNDS, Brand, ConfigModel
from app.desktop_widgets import button, label
from app.validation import VIDEO_SUFFIXES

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
    def __init__(self, base: Brand, presets: BrandPresets, channel: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("채널 브랜드")
        self.resize(650, 520)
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
        self.title_enabled = QCheckBox("본문 상단에 선정한 타이틀 표시")
        self.title_font = QLineEdit()
        self.title_font.setPlaceholderText("자막 글꼴 사용")
        self.title_color = QLineEdit()
        self.title_color.setPlaceholderText("자막 색 사용 · #RRGGBB")
        self.title_outline = QLineEdit()
        self.title_outline.setPlaceholderText("자막 외곽선 색 사용 · #RRGGBB")
        self.title_size = self.spin(20, 90, " px")
        self.title_top = self.spin(100, 450, " px")
        self.title_duration = self.spin(1, 15, " 초", decimals=1)
        self.title_bold = QCheckBox("굵은 글씨")
        self.intro = AssetPicker(VIDEO_SUFFIXES)
        self.outro = AssetPicker(VIDEO_SUFFIXES)
        self.music = AssetPicker(AUDIO_TYPES)
        self.music_db = self.spin(-60, 6, " dB", decimals=1)
        self.effects_db = self.spin(-60, 6, " dB", decimals=1)
        self.duck = self.spin(0, 100, " %")
        self.signature = QCheckBox("시작·종료 시그니처 사용")
        self.automatic = QCheckBox("발언과 장면 전환에 효과음 사용")
        self.sounds = {kind: AssetPicker(AUDIO_TYPES) for kind in SOUNDS}
        for picker in self.sounds.values():
            picker.path.setPlaceholderText("기본 효과음 사용")
        self.message = label("", "muted")
        self.message.setWordWrap(True)

        tabs = QTabWidget()
        tabs.addTab(self.form(("", self.title_enabled), ("글꼴", self.title_font), ("글자색", self.title_color),
                              ("외곽선 색", self.title_outline), ("크기", self.title_size), ("상단 여백", self.title_top),
                              ("표시 시간", self.title_duration), ("", self.title_bold)), "상단 타이틀")
        tabs.addTab(self.form(("인트로 영상", self.intro), ("아웃트로 영상", self.outro), ("배경음악", self.music),
                              ("배경음악 음량", self.music_db), ("효과음 음량", self.effects_db),
                              ("발언 중 배경음악 덕킹 강도", self.duck)), "영상과 믹스")
        export = button("기본 효과음 6종 WAV 저장")
        export.clicked.connect(self.export_sounds)
        tabs.addTab(self.form(("", self.signature), ("", self.automatic),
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
        self.title_enabled.setChecked(brand.show_title)
        self.title_bold.setChecked(brand.title_bold)
        self.title_font.setText(brand.title_font_name or "")
        self.title_color.setText(brand.title_color or "")
        self.title_outline.setText(brand.title_outline_color or "")
        self.title_size.setValue(brand.title_size)
        self.title_top.setValue(brand.title_margin_top)
        self.title_duration.setValue(brand.title_duration)
        self.intro.set_path(brand.intro)
        self.outro.set_path(brand.outro)
        self.music.set_path(brand.audio.music)
        self.music_db.setValue(brand.audio.music_db)
        self.effects_db.setValue(brand.audio.effects_db)
        self.duck.setValue(brand.audio.ducking)
        self.signature.setChecked(brand.audio.signature)
        self.automatic.setChecked(brand.audio.automatic)
        for kind, picker in self.sounds.items():
            picker.set_path(brand.audio.effects.get(kind))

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
            data.update(show_title=self.title_enabled.isChecked(), title_bold=self.title_bold.isChecked(),
                        title_font_name=self.title_font.text().strip() or None, title_color=self.title_color.text().strip() or None,
                        title_outline_color=self.title_outline.text().strip() or None, title_size=self.title_size.value(),
                        title_margin_top=self.title_top.value(), title_duration=self.title_duration.value(),
                        intro=self.intro.value(), outro=self.outro.value(),
                        audio={"signature": self.signature.isChecked(), "automatic": self.automatic.isChecked(),
                               "music": music, "effects": effects, "music_db": self.music_db.value(),
                               "effects_db": self.effects_db.value(), "ducking": self.duck.value()})
            selection = self.name.text().strip()
            self.presets.entries[selection] = Brand.model_validate(data)
            self.presets.active = selection
        except (ValueError, OSError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()
