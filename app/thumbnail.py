"""Independent portrait cover generation from the uncaptioned source."""
from pathlib import Path
from tempfile import TemporaryDirectory
import re

from app.config import Brand, Render
from app.media import command, probe
from app.subtitle import ass_header, title_ass, stage_fonts
from app.title_layout import title_layout


def create_thumbnail(source: Path, timestamp: float, title: str, output: Path,
                     brand: Brand, family: str, *, accent: str = "#FFD83D", size: int = 116, font: str | None = None) -> dict:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        raise ValueError("Invalid thumbnail accent")
    info = probe(source)
    timestamp = max(0.0, min(float(timestamp), max(0.0, info.duration - .1)))
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    cover = brand.model_copy(update=dict(show_title=True, title_mode="full",
        title_size=max(40, min(180, size)), title_font_name=font or brand.title_font_name, title_margin_top=155, title_margin_left=80,
        title_margin_right=80, title_alignment="center", title_line_spacing=18,
        title_color="#FFFFFF", title_outline_color="#111827", title_bold=True,
        title_auto_fit=True, title_outline_width=5))
    render = Render(width=1080, height=1920)
    plan = title_layout(title, cover)
    style, events = title_ass(title, cover, render, family, 0, 2)
    if events:
        rows = events.splitlines()
        rows[-1] = rows[-1].replace(")}", r")\1c&H" + accent[5:7] + accent[3:5] + accent[1:3] + "&}", 1)
        events = "\n".join(rows) + "\n"
    with TemporaryDirectory(prefix="cover-", dir=output.parent) as directory:
        work = Path(directory)
        (work / "cover.ass").write_text(ass_header(render) + style +
            "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" +
            events, encoding="utf-8-sig")
        fonts = stage_fonts(cover, work)
        graph = ("scale=1080:760:force_original_aspect_ratio=decrease:flags=lanczos,"
                 "pad=1080:1920:(ow-iw)/2:680+(760-ih)/2:color=0x" +
                 brand.canvas_color[1:] + ",setsar=1,ass=cover.ass" + fonts)
        command(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(timestamp),
                 "-i", str(source.resolve()), "-an", "-vf", graph,
                 "-frames:v", "1", "-threads", "1", str(work / "cover.png")], cwd=work, timeout=60)
        image = work / "cover.png"
        if not image.is_file() or not image.stat().st_size:
            raise RuntimeError("Thumbnail frame unavailable")
        image.replace(output)
    return {"file": output.name, "timestamp": timestamp, "title": title,
            "accent": accent, "size": size, "font": font, "width": 1080, "height": 1920}
