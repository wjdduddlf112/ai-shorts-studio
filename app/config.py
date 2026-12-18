import hashlib
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parent.parent
LAYOUTS = ("auto", "face_focus", "presentation", "original_fit")
Sound = Literal["start", "end", "key", "stat", "twist", "transition"]
SOUNDS = ("start", "end", "key", "stat", "twist", "transition")
LEGACY_BRAND = "9da8e283f9a2bf29c90bc072517b25cb611bfacdcf15ed2ef02680eed86a7d07"
STOCK_BRAND_051 = "970218336c527561c4720d2e1393b3436e9db3de14e9abc960dad60faefb3298"
TitleMode = Literal["full", "timed", "off"]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Paths(ConfigModel):
    input: Path = Path("input")
    output: Path = Path("output")
    cache: Path = Path("cache")
    logs: Path = Path("logs")
    models: Path = Path("models")


class Whisper(ConfigModel):
    srt_mode: Literal["prefer", "required", "whisper"] = "prefer"
    model: str = "auto"
    language: str = "ko"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    cpu_threads: int = Field(0, ge=0, le=64)
    beam_size: int = Field(5, ge=1, le=10)
    vad_min_silence_ms: int = Field(480, ge=100, le=5000)
    vad_threshold: float = Field(0.45, ge=0.1, le=0.9)
    vad_speech_pad_ms: int = Field(400, ge=0, le=2000)
    condition_on_previous_text: bool = False
    glossary: dict[str, list[str]] = Field(default_factory=dict, max_length=48)

    @field_validator("glossary")
    @classmethod
    def validate_glossary(cls, terms: dict[str, list[str]]) -> dict[str, list[str]]:
        normalized = {}
        seen = {}
        for term, aliases in terms.items():
            if len(aliases) > 8 or any(len(value) > 64 or not value.strip() or "\n" in value or "\r" in value
                                      for value in (term, *aliases)):
                raise ValueError("Glossary terms must be single-line phrases of 1–64 characters with at most 8 aliases")
            key = " ".join(term.split())
            values = list(dict.fromkeys(" ".join(alias.split()) for alias in aliases))
            for value in (key, *values):
                owner = seen.setdefault(value.casefold(), key)
                if owner != key:
                    raise ValueError("Glossary terms and aliases must not map to multiple spellings")
            normalized[key] = [value for value in values if value != key]
        return normalized


class Highlights(ConfigModel):
    mode: Literal["auto", "rules"] = "auto"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "auto"
    learn_preferences: bool = False
    timeout_seconds: int = Field(180, ge=1, le=1800)
    clip_count_mode: Literal["auto", "fixed"] = "auto"
    max_clips: int = Field(5, ge=1, le=100)

    @property
    def clip_limit(self) -> int | None:
        return self.max_clips if self.clip_count_mode == "fixed" else None

    min_seconds: float = Field(15, ge=15, le=90)
    preferred_min: float = Field(30, ge=15, le=90)
    preferred_max: float = Field(60, ge=15, le=90)
    max_seconds: float = Field(90, ge=15, le=90)
    min_score: float = Field(55, ge=0, le=100)

    @field_validator("ollama_url")
    @classmethod
    def loopback_only(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1")
                or url.username or url.password or url.path not in ("", "/")
                or url.query or url.fragment):
            raise ValueError("Use a local Ollama URL such as http://127.0.0.1:11434")
        return value.rstrip("/")

    @model_validator(mode="after")
    def duration_order(self):
        if not self.min_seconds <= self.preferred_min <= self.preferred_max <= self.max_seconds:
            raise ValueError("Duration limits must be in ascending order")
        return self


class Region(ConfigModel):
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def within_frame(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("Normalized region must fit inside the frame")
        return self


class Layout(ConfigModel):
    mode: Literal["auto", "face_focus", "presentation", "original_fit"] = "auto"
    background: Literal["blur", "solid"] = "blur"
    pip_region: Region | None = None
    slides_region: Region | None = None
    slides_share: float = Field(0.52, ge=0.35, le=0.65)


RENDER_QUALITY = {"fast": (20, "veryfast"), "high": (18, "medium"), "maximum": (16, "slow")}


class Render(ConfigModel):
    width: int = Field(1080, ge=180, le=2160)
    height: int = Field(1920, ge=320, le=3840)
    fps: int = Field(30, ge=15, le=60)
    crf: int = Field(18, ge=14, le=35)
    preset: Literal["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"] = "medium"
    threads: int = Field(0, ge=0, le=64)
    normalize_audio: bool = True
    burn_captions: bool = True
    integrated_lufs: float = Field(-16, ge=-30, le=-10)
    true_peak_dbtp: float = Field(-1.5, ge=-6, le=-1)

    @model_validator(mode="after")
    def vertical(self):
        if self.width % 2 or self.height % 2 or self.width * 16 != self.height * 9:
            raise ValueError("Output dimensions must be even and have a 9:16 aspect ratio")
        return self


class Watch(ConfigModel):
    poll_seconds: float = Field(2, gt=0)
    stable_seconds: float = Field(15, gt=0)


class AutoEdit(ConfigModel):
    intensity: Literal["off", "balanced", "strong"] = "balanced"
    speed: float | None = Field(default=None, ge=1, le=1.5)
    zoom: bool = False
    emphasis: bool = True


class BrandAudio(ConfigModel):
    signature: bool = True
    ending: bool = False
    automatic: bool = False
    music: Path | None = None
    effects: dict[Sound, Path] = Field(default_factory=dict)
    music_db: float = Field(-20, ge=-60, le=6)
    effects_db: float = Field(-18, ge=-60, le=6)
    ducking: int = Field(65, ge=0, le=100)


class Brand(ConfigModel):
    font_name: str = "auto"
    font_dir: Path | None = None
    font_size: int = Field(62, ge=20, le=120)
    text_color: str = "#FFFFFF"
    accent_color: str = "#54ADFF"
    outline_color: str = "#111827"
    canvas_color: str = "#121826"
    outline_width: float = Field(4, ge=0, le=12)
    shadow: float = Field(1, ge=0, le=10)
    bold: bool = True
    margin_left: int = Field(92, ge=32, le=300)
    margin_right: int = Field(172, ge=32, le=350)
    margin_bottom: int = Field(380, ge=120, le=650)
    max_line_cells: int = Field(24, ge=10, le=48)
    review_with_ollama: bool = False
    keywords: list[str] = Field(default_factory=list)
    show_title: bool = True
    title_mode: TitleMode = "full"
    title_size: int = Field(100, ge=20, le=250)
    title_margin_top: int = Field(195, ge=80, le=850)
    title_duration: float = Field(3, ge=1, le=180)
    title_font_name: str | None = None
    title_color: str | None = None
    title_outline_color: str | None = None
    title_bold: bool = True
    title_alignment: Literal["left", "center", "right"] = "center"
    title_margin_left: int = Field(88, ge=48, le=320)
    title_margin_right: int = Field(174, ge=48, le=360)
    title_line_spacing: int = Field(10, ge=0, le=120)
    title_outline_width: float | None = Field(None, ge=0, le=24)
    title_auto_fit: bool = True
    logo: Path | None = None
    logo_width: int = Field(150, ge=20, le=330)
    logo_left: int = Field(92, ge=32, le=400)
    logo_top: int = Field(90, ge=50, le=480)
    intro: Path | None = None
    outro: Path | None = None
    audio: BrandAudio = Field(default_factory=BrandAudio)

    @model_validator(mode="before")
    @classmethod
    def migrate_title(cls, value):
        if isinstance(value, dict) and "title_mode" not in value and "title_duration" in value:
            return value | {"title_mode": "timed" if value.get("show_title", True) else "off"}
        return value

    @property
    def title_display(self) -> TitleMode:
        return self.title_mode if self.show_title else "off"

    @field_validator("text_color", "accent_color", "outline_color", "canvas_color", "title_color", "title_outline_color")
    @classmethod
    def hex_color(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"#[0-9a-fA-F]{6}", value) is None:
            raise ValueError("Use a #RRGGBB color")
        return value

    @field_validator("font_name", "title_font_name")
    @classmethod
    def ass_family(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or any(char in value for char in ",\r\n")):
            raise ValueError("Invalid ASS font family")
        return value

    def assets(self) -> list[Path]:
        return [path for path in (self.logo, self.intro, self.outro, self.audio.music, *self.audio.effects.values()) if path]


class Settings(ConfigModel):
    paths: Paths = Field(default_factory=Paths)
    whisper: Whisper = Field(default_factory=Whisper)
    highlights: Highlights = Field(default_factory=Highlights)
    layout: Layout = Field(default_factory=Layout)
    render: Render = Field(default_factory=Render)
    watch: Watch = Field(default_factory=Watch)
    brand: Brand = Field(default_factory=Brand)
    edit: AutoEdit = Field(default_factory=AutoEdit)


def read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8-sig") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a YAML mapping in {path}")
    return data


def load_settings(config_path: Path, brand_path: Path, root: Path = ROOT) -> Settings:
    data = read_yaml(config_path)
    data["brand"] = read_yaml(brand_path)
    if "title_mode" not in data["brand"]:
        supplied = brand_path.read_text(encoding="utf-8-sig").encode()
        if hashlib.sha256(supplied).hexdigest() in (LEGACY_BRAND, STOCK_BRAND_051):
            data["brand"].update(show_title=True, title_mode="full", title_size=100)
        elif {"show_title", "title_size"} & data["brand"].keys():
            data["brand"]["title_mode"] = "timed" if data["brand"].get("show_title", True) else "off"
    settings = Settings.model_validate(data)
    for field in Paths.model_fields:
        setattr(settings.paths, field, (root / getattr(settings.paths, field)).resolve())
    write_paths = [settings.paths.output, settings.paths.cache, settings.paths.logs]
    if any(parent == settings.paths.input or parent.is_relative_to(settings.paths.input)
           for parent in write_paths):
        raise ValueError("Output, cache and logs must be outside the watch folder")
    for field in ("font_dir", "logo", "intro", "outro"):
        path = getattr(settings.brand, field)
        if path:
            setattr(settings.brand, field, (root / path).resolve())
    if settings.brand.audio.music:
        settings.brand.audio.music = (root / settings.brand.audio.music).resolve()
    settings.brand.audio.effects = {kind: (root / path).resolve() for kind, path in settings.brand.audio.effects.items()}
    model_path = Path(settings.whisper.model)
    if model_path.is_absolute() or model_path.parts[:1] == ("models",) or settings.whisper.model.startswith("."):
        settings.whisper.model = str((root / model_path).resolve())
    return settings
