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
    monkeypatch.setattr(highlight, "compare_globally", lambda _o, _m, pool, _u, _outline, conf: pool[:conf.max_clips])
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


def test_ai_adapts_to_video_without_fixed_genre(settings, korean_transcript):
    from app.highlight import speech_units, options_for, model_review
    units = speech_units(korean_transcript)
    opts = options_for(units, 0, len(units), settings.highlights)
    class Model:
        def select(self, model, prompt, schema, **kwargs):
            assert "infer the video's topic, format, intended audience and purpose" in prompt
            assert "not required categories" in prompt
            assert "Do not force an educational lesson" in prompt
            assert "Content focus:" not in prompt
            return {"picks": []}
    assert model_review(Model(), "local", units, 0, len(units), opts, settings.highlights) == []


def test_srt_conservative_connectives_and_questions():
    from app.highlight import srt_sentence_end
    assert srt_sentence_end("이 전략이 효과가 있어")
    assert srt_sentence_end("왜 이런 결과가 나왔습니까?")
    assert srt_sentence_end("점수가 중요한 이유거든요.")
    assert not srt_sentence_end("그 방법에 대해")
    assert not srt_sentence_end("수비가 바뀌는데.")
    assert not srt_sentence_end("주자가 달리면…")


def _global_fixture():
    texts = [
        "영상 편집에서 중요한 부분은 시청자가 맥락을 이해하는 것입니다.",
        "오늘 우연히 만난 친구에게 오랜 꿈을 이루었다는 소식을 들었습니다.",
        "고양이가 상자에 들어가자 모두가 웃음을 터뜨렸습니다.",
        "실험에서 온도를 낮추면 반응 속도가 크게 달라집니다.",
    ]
    units = [Unit(i * 22, (i + 1) * 22, t) for i, t in enumerate(texts)]
    clips = []
    for i, unit in enumerate(units):
        option = Option(i, i, unit.start, unit.end, 90 - i)
        pick = highlight.Selection(id=option.id, scores=[9] * 7,
                                   title_unit=i, summary_units=[i])
        clips.append(highlight.result_for(units, option, pick))
    return units, clips


def test_global_review_respects_editorial_order_and_original_evidence(settings):
    import json
    units, clips = _global_fixture()
    class Model:
        def select(self, model, prompt, schema, **kwargs):
            data = json.loads(prompt.splitlines()[-1])
            assert len(data["candidates"]) == 4
            assert data["candidates"][2]["excerpt"] == units[2].text
            assert "different parts of ONE video" in prompt
            assert kwargs["context_tokens"] == 8192
            return {"picks": ["c3", "c1"]}
    chosen = highlight.compare_globally(Model(), "local", clips, units, [], settings.highlights)
    assert chosen == [clips[2], clips[0]]
    assert chosen[0].model_dump() == clips[2].model_dump()


@pytest.mark.parametrize("response", [
    {"picks": ["c99"]},
    {"picks": ["c1", "c1"]},
    {"picks": ["c1", "c2", "c3"]},
])
def test_global_review_rejects_invalid_duplicate_or_excess_ids(settings, response):
    units, clips = _global_fixture()
    settings.highlights.clip_count_mode = "fixed"
    settings.highlights.max_clips = 2
    class Model:
        def select(self, *args, **kwargs):
            return response
    with pytest.raises(OllamaError):
        highlight.compare_globally(Model(), "local", clips, units, [], settings.highlights)


def test_global_review_can_choose_no_clip(settings):
    units, clips = _global_fixture()
    class Model:
        def select(self, *args, **kwargs):
            return {"picks": []}
    assert highlight.compare_globally(Model(), "local", clips, units, [], settings.highlights) == []


def test_global_pool_deduplicates_and_excludes_weak_clips(settings):
    units, clips = _global_fixture()
    poor = clips[3].model_copy(update={"score": 20})
    pool = highlight.rank([clips[0], clips[0], clips[1], clips[2], poor],
                          settings.highlights, units, max_results=12)
    assert pool == clips[:3]


def test_global_review_failure_keeps_initial_selection(settings, hardware, korean_transcript, monkeypatch):
    units, clips = _global_fixture()
    settings.highlights.mode = "auto"
    settings.highlights.clip_count_mode = "fixed"
    settings.highlights.max_clips = 2
    hw = replace(hardware, ollama_models=["qwen2.5:1.5b"])
    monkeypatch.setattr(highlight, "speech_units", lambda _: units)
    monkeypatch.setattr(highlight, "windows", lambda *args: iter((i, i + 1) for i in range(4)))
    monkeypatch.setattr(highlight, "options_for", lambda u, a, b, c: [Option(a, a, u[a].start, u[a].end, 90)])
    monkeypatch.setattr(highlight, "model_review", lambda *args, **kwargs: [clips[args[3]]])
    def fail(*args, **kwargs):
        assert len(args[2]) == 4
        raise OllamaError("invalid global response")
    monkeypatch.setattr(highlight, "compare_globally", fail)
    selected, report = highlight.discover(korean_transcript, settings, hw)
    assert selected == clips[:2]
    assert report["global_review"] == "fallback"
    assert report["global_pool_count"] == 4
    assert report["initial_clip_count"] == 2
    assert report["fallback_reasons"][-1] == "Global review: invalid global response"


def test_global_excerpt_is_bounded_and_grounded():
    text = "가나다라마바사아자차 " * 100
    units = [Unit(0, 25, text)]
    clip = highlight.result_for([Unit(0, 25, "이야기가 끝났습니다.")], Option(0, 0, 0, 25, 85), None)
    excerpt = highlight.global_excerpt(units, clip)
    assert excerpt["abbreviated"] is True
    normalized = " ".join(text.split())
    assert all(excerpt[key] in normalized for key in ("opening", "middle", "ending"))
    assert sum(len(excerpt[key]) for key in ("opening", "middle", "ending")) == 360


def test_manual_candidate_selection_rejects_invalid_indices():
    from app.pipeline import select_reviewed_candidates
    _, clips = _global_fixture()
    assert select_reviewed_candidates(clips, [2, 0], 2) == [clips[2], clips[0]]
    for invalid in ([], [True], [-1], [4], [0, 0], [0, 1, 2], (0,)):
        with pytest.raises(ValueError):
            select_reviewed_candidates(clips, invalid, 2)


def test_manual_candidate_review_cancel_preserves_automatic_job(settings, hardware, tmp_path, monkeypatch):
    from app import pipeline as module
    source = tmp_path / "video.mp4"
    source.write_bytes(b"video")
    srt = source.with_suffix(".srt")
    srt.write_text("1\n00:00:00,000 --> 00:00:22,000\n영상의 중요한 내용을 설명합니다.\n", encoding="utf-8")
    class MediaStub:
        duration = 22
        def data(self):
            return {"duration": self.duration}
    monkeypatch.setattr(module, "probe", lambda _: MediaStub())
    _, clips = _global_fixture()
    candidate = clips[0]
    monkeypatch.setattr(module, "discover", lambda *args, **kwargs: ([], {"candidate_pool": [candidate.model_dump(mode="json")]}))
    pipe = module.Pipeline(settings, hardware)
    original = pipe.run(source)
    assert original["status"] == "no_highlights"
    seen = []
    def cancel(path, pool, defaults, limit):
        seen.append((path, len(pool), defaults, limit))
        return None
    pipe.candidate_selector = cancel
    result = pipe.run(source)
    assert result["status"] == "cancelled"
    assert seen == [(source.resolve(), 1, (), 1)]
    assert not result["output"]
    pipe.candidate_selector = None
    assert pipe.run(source)["skipped_duplicate"]
    assert pipe.run(source)["output"] == original["output"]


@pytest.mark.parametrize("vram,ram,installed,expected", [
    (0, 8, ["qwen2.5:1.5b", "qwen2.5:3b", "qwen2.5:7b"], "qwen2.5:1.5b"),
    (4096, 8, ["qwen2.5:1.5b", "qwen2.5:3b", "qwen2.5:7b"], "qwen2.5:3b"),
    (0, 16, ["qwen2.5:1.5b", "qwen2.5:3b"], "qwen2.5:3b"),
    (8192, 16, ["qwen2.5:1.5b", "qwen2.5:3b", "qwen2.5:7b"], "qwen2.5:7b"),
    (8192, 16, ["qwen2.5:3b"], "qwen2.5:3b"),
    (4096, 8, ["qwen2.5:1.5b"], "qwen2.5:1.5b"),
    (4096, 8, [], "qwen2.5:1.5b"),
    (8192, 16, [], "qwen2.5:7b"),
])
def test_auto_model_memory_preferences(settings, hardware, vram, ram, installed, expected):
    from app.hardware import ollama_profile
    settings.highlights.ollama_model = "auto"
    hw = replace(hardware, vram_mib=vram, ram_gib=ram, ollama_models=installed)
    assert ollama_profile(settings, hw) == expected
    settings.highlights.ollama_model = "custom:local"
    assert ollama_profile(settings, hw) == "custom:local"


def test_local_preference_learning_is_opt_in_bounded_and_resettable(settings, tmp_path):
    from app import review_preferences as pref
    _, clips = _global_fixture()
    short = clips[0].model_copy(update={"start": 0, "end": 22})
    long = clips[1].model_copy(update={"start": 50, "end": 100})
    pool = [short, long]
    assert settings.highlights.learn_preferences is False
    assert pref.hint(pref.load(tmp_path)) is None
    assert not pref.record(tmp_path, pool, [0], [0])
    assert not (tmp_path / pref.KEY).exists()
    for _ in range(3):
        assert pref.record(tmp_path, pool, [1], [0])
    profile = pref.load(tmp_path)
    assert profile == {"reviews": 3, "chosen": [0, 0, 3, 0], "offered": [3, 0, 3, 0]}
    assert pref.hint(profile) == "45–60"
    assert set(profile) == {"reviews", "chosen", "offered"}
    pref.reset(tmp_path)
    assert pref.hint(pref.load(tmp_path)) is None
    assert not (tmp_path / pref.KEY).exists()
    (tmp_path / pref.KEY).write_text('{"reviews":true}', encoding="utf-8")
    assert pref.load(tmp_path) == pref.empty()


def test_global_duration_hint_is_only_soft_preference(settings):
    units, clips = _global_fixture()
    class Model:
        def select(self, model, prompt, schema, **kwargs):
            assert "45–60 seconds" in prompt
            assert "ONLY as a tie-break" in prompt
            assert "Never sacrifice completeness" in prompt
            return {"picks": ["c1"]}
    assert highlight.compare_globally(Model(), "local", clips, units, [], settings.highlights,
                                      duration_hint="45–60") == [clips[0]]


def test_interest_first_weights_and_quality_gates(settings):
    units = [
        Unit(0, 25, "평범한 정의와 설명을 전달합니다."),
        Unit(25, 50, "놀라운 연결과 기억에 남는 사례를 설명합니다."),
        Unit(50, 75, "흥미롭지만 앞의 맥락 없이 이해할 수 없습니다."),
        Unit(75, 100, "흥미롭고 기억에 남는 표현을 전달합니다."),
    ]
    def candidate(i, scores):
        u = units[i]
        return highlight.result_for(units, Option(i, i, u.start, u.end, 90),
                                    highlight.Selection(id=f"{i}-{i}", scores=scores,
                                                        title_unit=i, summary_units=[i]))
    assert dict(zip(highlight.CRITERIA, highlight.WEIGHTS)) == {
        "hook": 35, "standalone": 0, "completeness": 5, "memorable": 20,
        "interest": 40, "context": 0, "conciseness": 0}
    dull = candidate(0, [6, 10, 10, 5, 6, 10, 10])
    strong = candidate(1, [9, 7, 8, 9, 10, 7, 7])
    misleading = candidate(2, [10, 5, 10, 10, 10, 5, 10])
    assert strong.score == 93.5
    assert highlight.rank([dull, strong, misleading], settings.highlights, units) == [strong]
    moderate = candidate(3, [7, 10, 10, 6, 7, 10, 10])
    assert highlight.rank([moderate, strong], settings.highlights, units) == [strong, moderate]


def test_ai_result_is_not_padded_with_rule_clips(settings, hardware, korean_transcript, monkeypatch):
    settings.highlights.mode = "auto"
    hw = replace(hardware, ollama_models=["qwen2.5:1.5b"])
    units, clips = _global_fixture()
    monkeypatch.setattr(highlight, "speech_units", lambda _: units)
    monkeypatch.setattr(highlight, "windows", lambda *args: iter([(0, 1), (1, 2)]))
    monkeypatch.setattr(highlight, "options_for", lambda u, a, b, c: [Option(a, a, u[a].start, u[a].end, 99)])
    def review(*args, **kwargs):
        if args[3] == 0:
            return [clips[0]]
        raise OllamaError("local server interrupted")
    monkeypatch.setattr(highlight, "model_review", review)
    selected, report = highlight.discover(korean_transcript, settings, hw)
    assert selected == [clips[0]]
    assert report["rule_windows"] == 1
    assert len(report["candidate_pool"]) == 1
    assert report["selection_policy"] == "interest_first_v1"



def test_auto_count_keeps_all_qualified_candidates_across_batches(settings, hardware, korean_transcript, monkeypatch):
    assert settings.highlights.clip_count_mode == "auto" and settings.highlights.clip_limit is None
    settings.highlights.mode = "auto"
    hw = replace(hardware, ollama_models=["qwen2.5:1.5b"])
    # Distinct 25-second moments distributed through a long source.
    units = [Unit(i * 25, (i + 1) * 25, f"주제{i} 사례{i} 결론{i} 표현{i}입니다.") for i in range(27)]
    clips = [
        highlight.result_for(units, Option(i, i, unit.start, unit.end, 90),
                             highlight.Selection(id=f"{i}-{i}", scores=[9] * 7,
                                                 title_unit=i, summary_units=[i]))
        for i, unit in enumerate(units)
    ]
    monkeypatch.setattr(highlight, "speech_units", lambda _: units)
    monkeypatch.setattr(highlight, "windows", lambda *args: iter((i, i + 1) for i in range(len(units))))
    monkeypatch.setattr(highlight, "options_for", lambda u, a, b, c: [Option(a, a, u[a].start, u[a].end, 90)])
    monkeypatch.setattr(highlight, "model_review", lambda *args, **kwargs: [clips[args[3]]])
    batches = []
    def compare(*args, **kwargs):
        batches.append(len(args[2]))
        return args[2]
    monkeypatch.setattr(highlight, "compare_globally", compare)
    selected, report = highlight.discover(korean_transcript, settings, hw)
    assert batches == [12, 12, 3]
    assert len(selected) == len(report["candidate_pool"]) == 27
    assert report["configured_clip_limit"] is None and report["selected_clip_count"] == 27
    assert highlight.rank(clips, settings.highlights, units) == clips
    settings.highlights.clip_count_mode = "fixed"
    settings.highlights.max_clips = 10
    assert len(highlight.rank(clips, settings.highlights, units)) == 10


def test_auto_global_review_accepts_more_than_five(settings):
    units = [Unit(i * 25, (i + 1) * 25, f"새로운 이야기 {i}입니다.") for i in range(8)]
    clips = [highlight.result_for(units, Option(i, i, u.start, u.end, 90),
                                  highlight.Selection(id=f"{i}-{i}", scores=[9] * 7,
                                                      title_unit=i, summary_units=[i]))
             for i, u in enumerate(units)]
    class Model:
        def select(self, model, prompt, schema, **kwargs):
            assert "Retain EVERY distinct qualified candidate" in prompt
            return {"picks": [f"c{i + 1}" for i in range(8)]}
    assert highlight.compare_globally(Model(), "local", clips, units, [], settings.highlights) == clips
