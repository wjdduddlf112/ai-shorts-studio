"""Debounced, single-frame libass preview. No video encoding or model calls."""

from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.config import Brand, Render
from app.subtitle import ASS_EVENTS, ass_header, font_name, stage_fonts, title_ass


def preview_frame(text: str, brand: Brand, render: Render, target: Path) -> list[str]:
    family = brand.title_font_name or font_name(brand) or "sans-serif"
    style, events = title_ass(text, brand, render, family, 0, 2)
    (target / "title.ass").write_text(ass_header(render) + style + ASS_EVENTS + events, encoding="utf-8-sig")
    fonts = stage_fonts(brand, target)
    return ["-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x{brand.canvas_color[1:]}:s={render.width}x{render.height}",
            "-vf", f"ass=title.ass{fonts},scale=270:480", "-frames:v", "1", "-threads", "1", "-c:v", "png", "-f", "image2pipe", "-"]


class TitlePreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(100, 150)
        self.image.setAccessibleName("상단 타이틀 배치")
        self.status = QLabel("본문의 타이틀 배치 미리보기")
        self.status.setWordWrap(True)
        row = QVBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.image, 1)
        row.addWidget(self.status)
        self.pixmap = QPixmap()
        self.pending = None
        self.sequence = 0
        self.running = 0
        self.scratch = None
        self.process = QProcess(self)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.timer = QTimer(self, interval=160, singleShot=True)
        self.timer.timeout.connect(self.render)

    def design(self, text: str, brand: Brand, render: Render):
        self.sequence += 1
        self.pending = text, brand.model_copy(deep=True), render.model_copy()
        self.timer.start()

    def render(self):
        if not self.pending or self.process.state() != QProcess.ProcessState.NotRunning:
            return
        text, brand, render = self.pending
        self.pending = None
        self.running = self.sequence
        try:
            self.scratch = TemporaryDirectory(prefix="studio-title-")
            target = Path(self.scratch.name)
            args = preview_frame(text, brand, render, target)
            self.process.setWorkingDirectory(str(target))
            self.process.start("ffmpeg", args)
        except (OSError, ValueError) as exc:
            self.cleanup()
            self.warning(str(exc))

    def finished(self, code, _status):
        data = self.process.readAllStandardOutput()
        self.process.readAllStandardError()
        self.cleanup()
        if self.running == self.sequence:
            if code == 0 and self.pixmap.loadFromData(data, "PNG"):
                self.status.setText("본문의 타이틀 배치 미리보기")
                self.scale_image()
            else:
                self.warning("타이틀 미리보기를 생성할 수 없습니다. FFmpeg와 글꼴을 확인하세요.")
        if self.pending:
            self.timer.start()

    def failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.cleanup()
            self.warning("FFmpeg를 찾을 수 없습니다.")

    def warning(self, message):
        self.pixmap = QPixmap()
        self.image.clear()
        self.status.setText(message)

    def cleanup(self):
        if self.scratch:
            self.scratch.cleanup()
            self.scratch = None

    def shutdown(self):
        self.pending = None
        self.timer.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.cleanup()

    def scale_image(self):
        if not self.pixmap.isNull():
            self.image.setPixmap(self.pixmap.scaled(self.image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scale_image()
