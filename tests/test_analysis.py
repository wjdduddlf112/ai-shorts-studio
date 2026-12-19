from dataclasses import replace

import pytest

from app.config import Highlights, Region, Render
from app.highlight import Unit, discover, model_review, options_for, speech_units
from app.local_llm import Ollama, OllamaError
from app.subtitle import cells, cues_for, write_subtitles


@pytest.mark.parametrize("rule", [
    lambda: Render(width=1920, height=1080),
    lambda: Highlights(ollama_url="https://ollama.com"),
    lambda: Highlights(ollama_url="http://127.0.0.1:11434/redirect"),
    lambda: Highlights(preferred_min=70, preferred_max=60),
    lambda: Region(x=0.9, y=0, width=0.2, height=1),
])
def test_invalid_settings(rule):
    with pytest.raises(ValueError):
        rule()


def test_rules_are_grounded_and_do_not_force_count(settings, hardware, korean_transcript):
    clips, report = discover(korean_transcript, settings, hardware)
    assert len(clips) == 1
    clip = clips[0]
    assert clip.method == "rules"
    assert clip.start in {unit.start for unit in speech_units(korean_transcript)}
    assert clip.end in {unit.end for unit in speech_units(korean_transcript)}
    assert "방법" in clip.summary or "이유" in clip.summary or "실천" in clip.summary
    assert not report["local_review_ran"]
    empty = korean_transcript.model_copy(update={"segments": []})
    assert discover(empty, settings, hardware)[0] == []


def test_llm_cannot_choose_unknown_ranges(settings, korean_transcript, monkeypatch):
    units = speech_units(korean_transcript)
    options = options_for(units, 0, len(units), settings.highlights)
    model = Ollama("http://127.0.0.1:11434")
    monkeypatch.setattr(model, "select", lambda *_, **_kwargs: {"picks": [
        {"id": "123-128", "scores": [9] * 7, "title_unit": 123, "summary_units": [123]},
    ]})
    with pytest.raises(OllamaError):
        model_review(model, "qwen2.5:1.5b", units, 0, len(units), options, settings.highlights)


def test_pause_inside_a_sentence_does_not_become_a_cut(settings):
    units = [
        Unit(0, 5, "이 방법의 장점을 먼저 간단하게 설명드리겠습니다."),
        Unit(6, 17, "이 방법이 특히 유용한 상황을 예로 들면"),
        Unit(18.3, 34, "하루 일과를 기록할 때 진행 상황을 쉽게 확인할 수 있습니다."),
    ]
    candidates = options_for(units, 0, len(units), settings.highlights)
    assert candidates
    assert all(clip.start != 18.3 and clip.end != 17 for clip in candidates)


def test_ollama_ignores_remote_model_aliases(monkeypatch):
    model = Ollama("http://127.0.0.1:11434")
    monkeypatch.setattr(model, "_request", lambda *_a, **_k: {"models": [
        {"name": "qwen2.5:1.5b"}, {"name": "qwen3:cloud"},
        {"name": "alias", "remote_model": "remote"}, {"name": "hosted", "remote_host": "example.org"},
    ]})
    assert model.installed() == ["qwen2.5:1.5b"]


def test_llm_selection_and_fallback(settings, hardware, korean_transcript, monkeypatch):
    import json

    def select(_, model, prompt, schema, *, context_tokens=8192, token_budget, instruction=None):
        if instruction is not None:
            return {"summary": "작은 습관의 원리", "hook": "반복의 중요성"}
        assert model == "qwen2.5:1.5b"
        assert context_tokens == 8192 and token_budget == 1600
        data = json.loads(prompt.splitlines()[-1])
        option = data["rule_hints"][0]
        first, last = option["units"]
        assert last in data["allowed_ends"][str(first)]
        return {"picks": [{"id": option["id"], "scores": [8] * 7, "title_unit": first,
                           "summary_units": [first, last]}]}

    settings.highlights.mode = "auto"
    hw = replace(hardware, ollama_models=["qwen2.5:1.5b"])
    monkeypatch.setattr(Ollama, "select", select)
    clips, result = discover(korean_transcript, settings, hw)
    assert result["local_review_ran"] and result["model"] == "qwen2.5:1.5b"
    assert len(clips) == 1 and clips[0].method == "ollama"
    assert clips[0].score == 80
    monkeypatch.setattr(Ollama, "select", lambda *_, **_kwargs: {"picks": []})
    assert discover(korean_transcript, settings, hw)[0] == []

    def fail(*_, **_kwargs):
        raise OllamaError("local server interrupted")

    monkeypatch.setattr(Ollama, "select", fail)
    clips, result = discover(korean_transcript, settings, hw)
    assert clips[0].method == "rules"
    assert result["fallback_reasons"] == ["Context analysis: local server interrupted", f"0-{len(speech_units(korean_transcript)) - 1}: local server interrupted"]
    assert result["semantic_windows"] == 0 and result["shortlist_retries"] == 0
    assert result["rule_windows"] == 1


def test_korean_cues_rebase_and_wrap(tmp_path, settings, hardware, korean_transcript):
    clip = discover(korean_transcript, settings, hardware)[0][0]
    cues = cues_for(korean_transcript, clip, 24)
    assert max(cue.end for cue in cues) <= clip.end - clip.start
    assert all(0 <= cue.start < cue.end and len(cue.lines) <= 2 for cue in cues)
    assert all(cells(line) <= 24 for cue in cues for line in cue.lines)
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))
    stem = tmp_path / "자막"
    settings.brand.keywords = ["방법", "습관이"]
    settings.brand.show_title = True
    settings.brand.title_mode = "timed"
    count = write_subtitles(korean_transcript, clip, stem, settings.brand, settings.render, "Noto Sans CJK KR")
    srt = stem.with_suffix(".srt").read_text(encoding="utf-8-sig")
    ass = stem.with_suffix(".ass").read_text(encoding="utf-8-sig")
    assert count == len(cues) and "00:00:00,000 --> " in srt
    assert "Dialogue: 0,0:00:00.00,0:00:03.00,Title" in ass
    assert "{\\1c&H00FFAD54&}" in ass
