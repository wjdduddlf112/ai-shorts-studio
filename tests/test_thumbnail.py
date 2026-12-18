from app.thumbnail import create_thumbnail
from app.config import Brand
from app.media import command, probe
from app.subtitle import font_name


def test_independent_thumbnail(tmp_path):
    source = tmp_path / "원본.mp4"
    command(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
             "color=blue:s=320x180:r=25:d=2", "-c:v", "libx264", str(source)])
    original = source.read_bytes()
    brand = Brand()
    output = tmp_path / "표지.png"
    result = create_thumbnail(source, .5, "결정적 이유", output, brand, font_name(brand))
    assert result["file"] == output.name
    assert (probe(output).width, probe(output).height) == (1080, 1920)
    assert source.read_bytes() == original
