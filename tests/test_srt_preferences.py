import json
from pathlib import Path

from app.srt_preferences import dump_links, load_links, needs_relink, source_version


def test_round_trip_and_source_replacement(tmp_path):
    source = tmp_path / "영상.mp4"
    source.write_bytes(b"video")
    subtitle = tmp_path / "교정본.srt"
    subtitle.write_bytes(b"subtitles")
    other = tmp_path / "다른.mp4"
    other.write_bytes(b"second")
    links = {source: subtitle, other: "whisper"}
    versions = {path: source_version(path) for path in links}
    restored, restored_versions = load_links(dump_links(links, versions))
    assert restored == links
    assert restored_versions == versions
    assert not needs_relink(source, restored_versions)
    subtitle.unlink()
    # A missing linked subtitle stays linked so that the pipeline reports an error.
    assert restored[source] == subtitle
    source.write_bytes(b"a different video")
    assert needs_relink(source, restored_versions)
    assert not needs_relink(other, restored_versions)


def test_malformed_settings_are_ignored(tmp_path):
    source = str(tmp_path / "clip.mp4")
    assert load_links("not json") == ({}, {})
    assert load_links("[]") == ({}, {})
    assert load_links(json.dumps({source: {"override": "relative.srt", "source_version": [1, 2]}})) == ({}, {})
    assert load_links(json.dumps({source: {"override": "whisper", "source_version": [1, True]}})) == ({}, {})
