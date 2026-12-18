"""Cover-only editor; never changes the video or its posting metadata."""
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLineEdit,
    QSpinBox, QDoubleSpinBox, QPushButton, QLabel, QMessageBox, QFontComboBox)

from app.thumbnail import create_thumbnail
from app.subtitle import font_name
from app.validation import json_read, json_write
from app.editing import read_edit


class ThumbnailDialog(QDialog):
    def __init__(self, clip, directory, brand, parent=None):
        super().__init__(parent)
        self.clip, self.brand = clip, brand
        self.setWindowTitle("썸네일 편집")
        self.output = clip.job / (clip.stem + ".thumbnail.png")
        self.metadata = clip.job / (clip.stem + ".thumbnail.json")
        self.temp = TemporaryDirectory(prefix="thumbnail-preview-")
        self.finished.connect(lambda _: self.temp.cleanup())
        edit = read_edit(clip, directory)
        data = {}
        if self.metadata.is_file():
            try:
                data = json_read(self.metadata)
            except (OSError, ValueError):
                pass
        self.title = QLineEdit(str(data.get("title", clip.highlight.title)))
        self.title.setMaxLength(100)
        self.accent = QLineEdit(str(data.get("accent", "#FFD83D")))
        self.size = QSpinBox()
        self.size.setRange(40, 180)
        self.size.setValue(int(data.get("size", 116)))
        self.font = QFontComboBox()
        from PySide6.QtGui import QFont
        self.font.setCurrentFont(QFont(data.get("font") or brand.title_font_name or font_name(brand) or "Malgun Gothic"))
        self.timestamp = QDoubleSpinBox()
        self.timestamp.setDecimals(2)
        self.timestamp.setRange(clip.highlight.start, max(clip.highlight.start, clip.highlight.end - .1))
        self.timestamp.setValue(float(data.get("timestamp", clip.highlight.start + (clip.highlight.end - clip.highlight.start) * .35)))
        self.preview = QLabel("미리보기 생성")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(270, 480)
        form = QFormLayout()
        for label, widget in (("썸네일 문구", self.title), ("강조 색상 (#RRGGBB)", self.accent),
                              ("글씨 크기", self.size), ("글꼴", self.font), ("원본 시간 (초)", self.timestamp)):
            form.addRow(label, widget)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.preview)
        for text, callback in (("미리보기 갱신", self.refresh), ("썸네일 저장", self.save), ("닫기", self.reject)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            layout.addWidget(button)
        if self.output.is_file():
            self.show_image(self.output)

    def show_image(self, path):
        self.preview.setPixmap(QPixmap(str(path)).scaled(270, 480,
            Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def generate(self, path):
        return create_thumbnail(self.clip.source, self.timestamp.value(), self.title.text(),
            path, self.brand, font_name(self.brand), accent=self.accent.text(),
            size=self.size.value(), font=self.font.currentFont().family())

    def refresh(self):
        try:
            path = Path(self.temp.name) / "preview.png"
            self.generate(path)
            self.show_image(path)
        except Exception as exc:
            QMessageBox.warning(self, "썸네일 오류", str(exc))

    def save(self):
        try:
            data = self.generate(self.output)
            json_write(self.metadata, data)
            self.show_image(self.output)
            QMessageBox.information(self, "저장 완료", str(self.output))
        except Exception as exc:
            QMessageBox.warning(self, "썸네일 오류", str(exc))
