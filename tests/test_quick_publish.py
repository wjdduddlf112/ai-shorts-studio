import pytest

from app.youtube_publish import Metadata, Post, apply_posting_template, saved_post


def test_manual_defaults_are_channel_bound_and_do_not_require_auto_upload():
    metadata = Metadata(title="제목", description="원래 설명", hashtags=["Shorts", "야구"])
    preferences = {"enabled": False, "channel_id": "UC-test", "privacy": "private",
                   "made_for_kids": False, "description_template": "{title}\n{description}\n채널 소개",
                   "hashtags": ["#야구", "#분석"]}
    draft = apply_posting_template(metadata, preferences)
    assert draft.description == "제목\n원래 설명\n채널 소개"
    assert draft.hashtags == ["야구", "분석", "Shorts"]
    post = saved_post(draft, preferences, "UC-test")
    assert post.privacy == "private" and not post.made_for_kids and post.publish_at is None
    assert saved_post(draft, preferences, "other") is None
    assert saved_post(draft, preferences | {"made_for_kids": None}, "UC-test") is None
    assert saved_post(draft, preferences | {"made_for_kids": 0}, "UC-test") is None
    assert saved_post(draft, preferences | {"privacy": "invalid"}, "UC-test") is None
    assert saved_post(draft, {}, "UC-test") is None


def test_template_is_literal_and_validates_youtube_limits():
    draft = Metadata(title="제목", description="설명", hashtags=["Shorts"])
    assert apply_posting_template(draft, {"description_template": "{title.__class__} {description}"}).description == "{title.__class__} 설명"
    assert apply_posting_template(draft, {}) == draft
    with pytest.raises(ValueError):
        apply_posting_template(draft, {"hashtags": ["잘못된-태그"]})
    with pytest.raises(ValueError):
        apply_posting_template(draft, {"description_template": "한" * 2000})
