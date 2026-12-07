import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app import cuda, transcription
from app.cuda import CudaStatus
from app.hardware import whisper_profile
from app.validation import digest_file


def test_selects_a_supported_cuda_compute_type(monkeypatch, settings, hardware):
    runtime = SimpleNamespace(
        get_cuda_device_count=lambda: 2,
        get_supported_compute_types=lambda device, device_index: {"float32", "int8_float32"},
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", runtime)
    checks = []
    monkeypatch.setattr(cuda, "check_cublas", lambda: checks.append("cuBLAS"))

    probe = cuda.check_runtime()
    assert checks == ["cuBLAS"]
    assert probe.devices == 2 and probe.compute_type == "int8_float32"
    hw = replace(hardware, cuda_visible=True, cuda=probe, vram_mib=8192, ram_gib=9, logical_cpus=2)
    assert whisper_profile(settings, hw) == ("medium", "cuda", "int8_float32")

    settings.whisper.device = "cpu"
    assert whisper_profile(settings, hw) == ("small", "cpu", "int8")


def test_missing_cublas_falls_back_even_when_gpu_is_visible(monkeypatch, settings, hardware):
    runtime = SimpleNamespace(
        get_cuda_device_count=lambda: 1,
        get_supported_compute_types=lambda *args, **kwargs: {"int8_float16", "float32"},
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", runtime)

    def missing_cublas():
        raise OSError("cublas64_12.dll could not be loaded")

    monkeypatch.setattr(cuda, "check_cublas", missing_cublas)

    probe = cuda.check_runtime()
    assert probe.devices == 1 and probe.compute_type is None
    assert "cublas64_12.dll" in probe.detail
    settings.whisper.device = "cuda"
    hw = replace(hardware, cuda_visible=True, cuda=probe, ram_gib=6)
    transcriber = transcription.Transcriber(settings, hw)
    assert (transcriber.model, transcriber.device, transcriber.compute) == ("base", "cpu", "int8")
    assert transcriber.cuda_fallback_reason == probe.detail


def test_cuda_probe_timeout_does_not_stop_cpu_inspection(monkeypatch):
    def timeout(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 15)

    monkeypatch.setattr(cuda, "command", timeout)
    result = cuda.probe_cuda()
    assert result.devices == 0 and result.compute_type is None
    assert "timed out" in result.detail


@pytest.mark.parametrize("failure_stage", ["init", "iterate"])
def test_cuda_inference_retries_on_cpu_and_caches_result(
    failure_stage, monkeypatch, settings, hardware, tmp_path, korean_transcript,
):
    source = tmp_path / "sample.mp4"
    source.write_bytes(b"source identity")
    media = SimpleNamespace(audio_index=1, duration=34)
    hw = replace(hardware, cuda_visible=True, cuda=CudaStatus(1, "int8_float16", "ready"))
    transcriber = transcription.Transcriber(settings, hw)
    preparations = []
    attempts = []

    def prepare(model, directory):
        preparations.append(model)
        return str(tmp_path / "model")

    class Engine:
        def __init__(self, model_dir, *, device, compute_type, **kwargs):
            assert model_dir == str(tmp_path / "model")
            attempts.append((device, compute_type))
            self.device = device
            if failure_stage == "init" and device == "cuda":
                raise RuntimeError("CUDA out of memory")

        def transcribe(self, *_args, **_kwargs):
            def segments():
                if self.device == "cuda":
                    raise RuntimeError("CUDA out of memory")
                yield from ()

            return segments(), korean_transcript

    monkeypatch.setattr(transcription, "prepare_model", prepare)
    monkeypatch.setattr(transcription, "extract_audio", lambda *args: None)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Engine))

    result, reused = transcriber.get(source, media, digest_file(source))
    assert not reused
    assert result.device == "cpu"
    assert result.cuda_fallback_reason == "RuntimeError: CUDA out of memory"
    assert attempts == [("cuda", "int8_float16"), ("cpu", "int8")]
    assert preparations == [transcriber.model]
    assert transcriber.get(source, media, digest_file(source)) == (result, True)


def test_model_preparation_error_does_not_switch_to_cpu(monkeypatch, settings, hardware, tmp_path):
    source = tmp_path / "sample.mp4"
    source.write_bytes(b"source identity")
    media = SimpleNamespace(audio_index=1, duration=34)
    hw = replace(hardware, cuda_visible=True, cuda=CudaStatus(1, "int8_float16", "ready"))
    transcriber = transcription.Transcriber(settings, hw)

    def prepare(*args):
        raise OSError("model directory is not readable")

    monkeypatch.setattr(transcription, "prepare_model", prepare)
    monkeypatch.setattr(transcription, "extract_audio", lambda *args: None)
    with pytest.raises(OSError, match="model directory"):
        transcriber.get(source, media, digest_file(source))
    assert transcriber.device == "cuda"
    assert not list(settings.paths.cache.rglob("*.json"))
