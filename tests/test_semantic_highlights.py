from dataclasses import replace

import pytest

from app import highlight
from app.highlight import Option, Unit, model_review, shortlist
from app.local_llm import OllamaError


def test_semantic_review_can_choose_outside_rule_shortlist(settings):
    units = [Unit(i * 2.5, (i + 1) * 2.5, f"{i}번째 설명은 실제로 중요한 내용을 전달합니다.")
             for i in range(30)]
    options = [Option(i, i + 7, units[i].start, units[i + 7].end, 99 - i) for i in range(23)]
    chosen = options[-1]
    assert chosen not in shortlist(options)

    class Model:
        def select(self, model, prompt, schema, **kwargs):
            assert "allowed_ends" in prompt
            assert kwargs["context_tokens"] == 8192
            return {"picks": [{"id": chosen.id, "scores": [9] * 7,
                              "title_unit": chosen.first, "summary_units": [chosen.last]}]}

    clips = model_review(Model(), "local", units, 0, len(units), options, settings.highlights)
    assert [(clip.start, clip.end) for clip in clips] == [(chosen.start, chosen.end)]
    with pytest.raises(OllamaError):
        # The same interval is invalid in the constrained shortlist-only retry.
        class Retry:
            def select(self, *args, **kwargs):
                return {"picks": [{"id": chosen.id, "scores": [9] * 7,
                                  "title_unit": chosen.first, "summary_units": [chosen.last]}]}
        model_review(Retry(), "local", units, 0, len(units), options, settings.highlights, semantic=False)


def test_one_failed_window_does_not_disable_later_ai(settings, hardware, korean_transcript, monkeypatch):
    settings.highlights.mode = "auto"
    hardware = replace(hardware, ollama_models=["qwen2.5:1.5b"])
    units = [Unit(i * 22, (i + 1) * 22, f"{i}번째 주제는 실제 사례를 통해 중요한 차이를 설명합니다.")
             for i in range(4)]
    monkeypatch.setattr(highlight, "speech_units", lambda _: units)
    monkeypatch.setattr(highlight, "windows", lambda *args: iter((i, i + 1) for i in range(4)))
    monkeypatch.setattr(highlight, "options_for", lambda u, a, b, c: [Option(a, a, u[a].start, u[a].end, 80)])
    calls = []
    def review(*args, semantic=True):
        start = args[3]
        calls.append((start, semantic))
        if start == 0:
            raise OllamaError("Ollama returned no valid candidate IDs or supporting transcript indexes")
        option = args[5][0]
        return [highlight.result_for(units, option, highlight.Selection(
            id=option.id, scores=[9] * 7, title_unit=start, summary_units=[start]))]
    monkeypatch.setattr(highlight, "model_review", review)
    clips, report = highlight.discover(korean_transcript, settings, hardware)
    assert calls == [(0, True), (0, False), (1, True), (2, True), (3, True)]
    assert report["semantic_windows"] == 3 and report["shortlist_retries"] == 1
    assert report["rule_windows"] == 1
    assert any(clip.method == "ollama" for clip in clips)


def test_srt_boundary_grouping_without_invented_word_times(settings, korean_transcript):
    from app.validation import Segment
    from app.highlight import speech_units, options_for, boundary
    rows = [
        (0, 7, "야구에서 주자가 있는 상황은"),
        (7.2, 13, "수비 전략에 영향을 미치는데"),
        (13.2, 23, "점수 차이에 따라 전략을 다르게 가져가야 해"),
        (23.4, 37, "그래야 승리 확률을 높일 수 있어"),
        (37.3, 44, "다른 상황에 대해"),
    ]
    segments = [Segment(start=a, end=b, text=t, avg_logprob=0, no_speech_prob=0, words=[])
                for a, b, t in rows]
    transcript = korean_transcript.model_copy(update={"segments": segments, "source_duration": 44,
                                                       "timing_source": "srt_segments"})
    before = transcript.model_dump()
    units = speech_units(transcript)
    assert [(u.start, u.end) for u in units] == [(0, 23), (23.4, 37), (37.3, 44)]
    assert [boundary(units, i) for i in range(3)] == [True, True, False]
    opts = options_for(units, 0, len(units), settings.highlights)
    assert opts and all(opt.end in (23, 37) for opt in opts)
    assert all(opt.start in (0, 23.4) for opt in opts)
    assert transcript.model_dump() == before


def test_content_focus_is_passed_to_ai(settings, korean_transcript):
    from app.highlight import CONTENT_FOCUS, speech_units, options_for, model_review
    from app.config import Highlights
    units = speech_units(korean_transcript)
    opts = options_for(units, 0, len(units), settings.highlights)
    class Model:
        def select(self, model, prompt, schema, **kwargs):
            assert f"Content focus: {CONTENT_FOCUS['baseball']}" in prompt
            return {"picks": []}
    conf = Highlights(content_focus="baseball")
    assert model_review(Model(), "local", units, 0, len(units), opts, conf) == []
    assert Highlights().content_focus == "auto"
    with pytest.raises(ValueError):
        Highlights(content_focus="invalid")


def test_srt_conservative_connectives_and_questions():
    from app.highlight import srt_sentence_end
    assert srt_sentence_end("이 전략이 효과가 있어")
    assert srt_sentence_end("왜 이런 결과가 나왔습니까?")
    assert srt_sentence_end("점수가 중요한 이유거든요.")
    assert not srt_sentence_end("그 방법에 대해")
    assert not srt_sentence_end("수비가 바뀌는데.")
    assert not srt_sentence_end("주자가 달리면…")
