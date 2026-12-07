import hashlib
import json
from dataclasses import replace
from types import SimpleNamespace

from app.config import Layout, Render
from app.cuda import CudaStatus
from app.face_tracking import Face, Scan, stabilized_points
from app.hardware import whisper_profile
from app.highlight import Option, Selection, Unit, closed_sentence, options_for, rank, result_for, speech_units
from app.layout import choose, presentation_region
from app.local_llm import Ollama
from app.media import command
from app.renderer import audio_filter
from app.subtitle_review import review_subtitles
from app.transcription import Transcriber
from app.validation import Segment, Word, digest_file, json_write


def test_selects_turbo_when_hardware_is_suitable(settings, hardware):
    cpu = replace(hardware, logical_cpus=6, ram_gib=9)
    assert whisper_profile(settings, cpu) == ("large-v3-turbo", "cpu", "int8")
    gpu = replace(cpu, vram_mib=6144, cuda=CudaStatus(1, "int8_float16", "ready"))
    assert whisper_profile(settings, gpu) == ("large-v3-turbo", "cuda", "int8_float16")


def test_reuses_v1_transcript_with_equivalent_options(settings, hardware, tmp_path, korean_transcript):
    settings.whisper.model = "small"
    settings.whisper.vad_threshold = 0.5
    settings.whisper.vad_min_silence_ms = 550
    settings.whisper.condition_on_previous_text = True
    source = tmp_path / "sample.mkv"
    source.write_bytes(b"sample")
    sha = digest_file(source)
    data = {"version": 1, "model": "small", "audio_stream": 1,
            "whisper": {"model": "small", "language": "ko", "beam_size": 5, "vad_min_silence_ms": 550}}
    key = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]
    json_write(settings.paths.cache / "transcripts" / sha / f"{key}.json",
               korean_transcript.model_dump(mode="json"))
    assert Transcriber(settings, hardware).get(source, SimpleNamespace(audio_index=1), sha) == (
        korean_transcript, True,
    )


def test_glossary_only_review_preserves_negation_numbers_and_raw_transcript(
    settings, hardware, korean_transcript, monkeypatch,
):
    words = [Word(start=i, end=i + 0.8, text=word, probability=0.7) for i, word in enumerate(
        ("사용자", " 개정", " 컨트롤을", " 2번", " 끄지", " 않습니다."),
    )]
    segment = Segment(start=0, end=6, text="".join(word.text for word in words), words=words,
                      avg_logprob=-0.5, no_speech_prob=0)
    transcript = korean_transcript.model_copy(update={"segments": [segment]})
    settings.brand.review_with_ollama = True
    settings.whisper.glossary = {"사용자 계정": ["사용자 개정"]}
    hardware = replace(hardware, ollama_models=["qwen2.5:1.5b"])

    def approve(_client, _model, prompt, _schema, **_kwargs):
        proposal = json.loads(prompt)
        assert [(item["id"], item["before"], item["after"]) for item in proposal] == [
            (0, "사용자 개정", "사용자 계정"),
        ]
        return {"apply": [889, 0, 0]}

    monkeypatch.setattr(Ollama, "select", approve)
    reviewed, report = review_subtitles(transcript, settings, hardware)
    assert transcript.segments[0].text == "사용자 개정 컨트롤을 2번 끄지 않습니다."
    assert reviewed.segments[0].text == "사용자 계정 컨트롤을 2번 끄지 않습니다."
    assert reviewed.segments[0].words[1:] == transcript.segments[0].words[2:]
    assert (reviewed.segments[0].words[0].start, reviewed.segments[0].words[0].end) == (0, 1.8)
    assert len(report["changes"]) == 1

    monkeypatch.setattr(Ollama, "select", lambda *args, **kwargs: {"apply": [0], "rewrite": "꺼 주세요."})
    assert review_subtitles(transcript, settings, hardware)[0] == transcript


def test_korean_fragments_join_but_trailing_conjuncts_are_not_endpoints(settings, korean_transcript):
    segments = [Segment(start=a, end=b, text=text, words=[], avg_logprob=-0.4, no_speech_prob=0.01)
                for a, b, text in [(0, 8, "게스트 모드로 들어가시면."), (8.5, 19, "로그인이 필요 없습니다."),
                                   (20, 38, "계정에 연결하시면…")]]
    units = speech_units(korean_transcript.model_copy(update={"segments": segments}))
    assert [unit.end for unit in units] == [19, 38]
    assert closed_sentence(units[0].text) and not closed_sentence(units[1].text)
    assert {option.end for option in options_for(units, 0, len(units), settings.highlights)} == {19}


def test_repeated_script_is_filtered_and_weak_context_fails_review(settings):
    repeated = "이 절차를 실행하면 저장 폴더에서 작업 기록과 다운로드 위치를 찾을 수 있습니다."
    units = [Unit(0, 25, repeated), Unit(30, 55, repeated), Unit(57, 84, "앞서 못다 한 내용부터 보겠습니다.")]
    clips = [result_for(units, option, None) for option in options_for(units, 0, len(units), settings.highlights)]
    assert len(rank(clips, settings.highlights, units)) == 1
    poor = clips[0].model_copy(update={"method": "ollama", "score": 90,
                                      "scores": {"standalone": 2, "completeness": 9,
                                                 "information": 10, "context": 9}})
    assert rank([poor], settings.highlights, units) == []


def test_title_prefers_a_complete_line_without_a_contextual_lead():
    units = [Unit(0, 14, "크롬을 다운로드해 설치합니다."), Unit(14.2, 30, "그러면 이제 저장 폴더가 열립니다.")]
    pick = Selection(id="0-1", scores=[8] * 7, title_unit=1, summary_units=[0, 1])
    clip = result_for(units, Option(0, 1, 0, 30, 85), pick)
    assert clip.title == units[0].text


def test_pip_bounds_cover_track_and_switching_faces_fall_back(monkeypatch, tmp_path):
    faces = [Face(i / 2, 0.89 + 0.003 * (i % 2), 0.86, 0.05, 0.09) for i in range(12)]
    scan = Scan(faces, 12, 0)
    pip = presentation_region(scan)
    assert pip and all(pip.x <= face.x - face.width / 2 and pip.x + pip.width >= face.x + face.width / 2
                       for face in faces)
    assert len({x for _, x, _ in stabilized_points(faces)}) == 1
    broken = Scan([replace(face, x=0.35) if i >= 6 else face for i, face in enumerate(faces)], 12, 0)
    monkeypatch.setattr("app.layout.scan_faces", lambda *args: broken)
    info = SimpleNamespace(display_size=(1920, 1080))
    assert choose(tmp_path / "test.mp4", info, 0, 6, Layout(mode="face_focus")).mode == "original_fit"


def test_volume_normalization_handles_silence_and_targets_loudness(tmp_path):
    arguments = ["ffmpeg", "-nostdin", "-nostats", "-v", "info"]
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2"]
    silence = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=2"]
    conf = Render()
    assert audio_filter([*arguments, *silence], 0, 2, conf)[1] == {"status": "no_measurable_signal"}
    af, report = audio_filter([*arguments, *tone], 0, 2, conf)
    assert report["status"] == "normalized" and report["input_lufs"] < -17
    output = tmp_path / "normalized.wav"
    command([*arguments, *tone, "-af", af, "-ar", "48000", str(output)])
    _, result = audio_filter([*arguments, "-i", str(output)], 0, 2, conf)
    assert abs(result["input_lufs"] - conf.integrated_lufs) < 0.6
    assert result["input_true_peak_dbtp"] <= conf.true_peak_dbtp
