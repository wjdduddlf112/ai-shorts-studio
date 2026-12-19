import json
from unittest.mock import Mock

from app.title_candidates import title_candidates
from app.validation import Highlight


def selected():
    return Highlight(start=0, end=30, title="기존 제목", summary="", reason="", score=80, method="rules")


def test_rank_title_pairs_from_full_context(settings, korean_transcript):
    evidence = korean_transcript.segments[0].text
    candidates = [{"screen": screen, "publication": publication, "evidence": evidence,
                   "scores": [9, interest, 8, 9]} for screen, publication, interest in [
        ("작은 습관의 힘", "작은 습관을 반복하기 쉽게 만드는 방법", 7),
        ("습관은 왜 작아야 할까", "작은 습관이 중요한 이유와 반복의 원리", 10),
        ("반복을 만드는 습관", "반복하기 쉬운 습관을 설계하는 방법", 6),
        ("매일 실천하는 법", "부담을 낮추고 매일 실천하는 습관 만들기", 5),
        ("습관의 핵심은 반복", "꾸준히 반복할 수 있는 작은 습관의 핵심", 8),
    ]]
    client = Mock()
    client.select.side_effect = [{"subject": "습관", "hook": "작은 습관", "evidence": evidence}, {"candidates": candidates}, {"accepted": [0, 1, 2, 3, 4]}]
    result = title_candidates(korean_transcript, selected(), settings, "qwen", llm=client)
    assert result["method"] == "ollama" and len(result["candidates"]) == 5
    assert result["candidates"][0]["screen"] == "습관은 왜 작아야 할까"
    prompt = json.loads(client.select.call_args_list[0].args[1])
    assert prompt["clip_transcript"] == [s.text for s in korean_transcript.segments]


def test_unsupported_titles_fall_back_without_inventing_claims(settings, korean_transcript):
    client = Mock()
    client.select.return_value = {"candidates": [
        {"screen": f"성공률 {i}%", "publication": f"성공률 {i}% 보장", "evidence": "없는 근거",
         "scores": [10, 10, 10, 10]} for i in range(5)]}
    result = title_candidates(korean_transcript, selected(), settings, "qwen", llm=client)
    assert result["method"] == "rules" and result["fallback_reason"]
    assert all(4 <= len(item["screen"]) <= 18 for item in result["candidates"])
    assert all(item["screen"] not in [s.text for s in korean_transcript.segments] for item in result["candidates"])
    assert all(item["score"] is None for item in result["candidates"])


def test_rules_do_not_contact_ollama(settings, korean_transcript):
    client = Mock()
    result = title_candidates(korean_transcript, selected(), settings, "qwen", llm=client, use_ai=False)
    assert result["method"] == "rules"
    client.select.assert_not_called()


def test_keep_valid_short_title_when_other_candidates_are_invalid(settings, korean_transcript):
    evidence = korean_transcript.segments[0].text
    client = Mock()
    client.select.side_effect = [{"subject": "습관", "hook": "작은 습관", "evidence": evidence}, {"candidates": [
        {"screen": "작은 습관의 힘", "publication": "작은 습관이 중요한 이유", "evidence": evidence,
         "scores": [9, 9, 9, 9]}, {"accepted": [0]}],
        {"screen": evidence, "publication": "대본 복사", "evidence": evidence,
         "scores": [10, 10, 10, 10]},
        {"screen": "성공률 100% 보장", "publication": "보장된 성공", "evidence": evidence,
         "scores": [10, 10, 10, 10]},
    ]}
    result = title_candidates(korean_transcript, selected(), settings, "qwen", llm=client)
    assert result["method"] == "ollama" and result["fallback_reason"] is None
    assert [x["screen"] for x in result["candidates"]] == ["작은 습관의 힘"]


def test_fallback_is_short_and_never_copies_opening(settings, korean_transcript):
    from app.title_candidates import fallback
    for lines in [[s.text for s in korean_transcript.segments], ["안녕하세요."], []]:
        titles = fallback(lines)
        assert titles
        assert all(4 <= len(x["screen"]) <= 18 and x["screen"] not in lines for x in titles)


def test_click_appeal_prioritized_with_fidelity_gate(settings, korean_transcript):
    evidence = korean_transcript.segments[0].text
    client = Mock()
    client.select.side_effect = [{"subject": "습관", "hook": "작은 습관", "evidence": evidence}, {"candidates": [
        {"screen": "작은 습관의 원리", "publication": "작은 습관의 원리와 설명", "evidence": evidence,
         "scores": [10, 4, 10, 10]}, {"accepted": [0, 1]}],
        {"screen": "습관은 왜 작아야 할까?", "publication": "큰 결심보다 작은 습관인 이유", "evidence": evidence,
         "scores": [8, 10, 8, 8]},
        {"screen": "습관의 충격적 진실", "publication": "누구나 모르는 충격적 진실", "evidence": evidence,
         "scores": [5, 10, 10, 10]},
    ]}
    result = title_candidates(korean_transcript, selected(), settings, "qwen", llm=client)
    assert result["method"] == "ollama"
    assert [x["screen"] for x in result["candidates"]] == ["습관은 왜 작아야 할까?", "작은 습관의 원리"]
    assert result["candidates"][0]["score"] == 93.0
    assert "curiosity/click and watch appeal (65%)" in client.select.call_args_list[1].kwargs["instruction"]
