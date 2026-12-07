from dataclasses import replace

import pytest

from app.config import ROOT, load_settings
from app.hardware import inspect
from app.validation import Segment, Transcript, Word


@pytest.fixture
def settings(tmp_path):
    cfg = load_settings(ROOT / "config/default.yaml", ROOT / "config/brand.yaml", tmp_path)
    cfg.highlights.mode = "rules"
    cfg.render.width, cfg.render.height = 360, 640
    cfg.render.preset = "ultrafast"
    return cfg


@pytest.fixture(scope="session")
def hardware():
    return replace(inspect(ROOT, "http://127.0.0.1:1"), ollama_models=[])


@pytest.fixture
def korean_transcript():
    lines = [
        "작은 습관이 중요한 이유는 반복하기 쉽기 때문입니다.",
        "하루에 한 페이지를 읽으면 부담이 상당히 줄어듭니다.",
        "반복을 쉽게 하려면 책을 눈에 잘 보이는 곳에 둡니다.",
        "이 방법은 읽는 시간을 일정하게 만들 수 있습니다.",
        "마지막으로 실천을 기록하면 변화를 확인할 수 있습니다.",
    ]
    segments = []
    for index, line in enumerate(lines):
        start = 0.5 + 6.0 * index
        parts = line.split()
        words = [Word(start=start + i * 4.7 / len(parts), end=start + (i + 1) * 4.7 / len(parts),
                      text=(" " if i else "") + part, probability=0.97) for i, part in enumerate(parts)]
        segments.append(Segment(start=start, end=start + 4.7, text=line, avg_logprob=-0.16,
                                no_speech_prob=0.01, words=words))
    return Transcript(language="ko", language_probability=0.99, model="synthetic-fixture", device="cpu",
                      compute_type="int8", source_duration=34, duration_after_vad=23.5, segments=segments)
