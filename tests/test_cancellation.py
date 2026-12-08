import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest

from app.cancel import Cancellation, Cancelled, check
from app.editing import jobs_in, read_edit, render_edit
from app.local_llm import Ollama
from app.media import command, encode_with_progress, stream_command
from app.pipeline import Pipeline
from app.validation import digest_file, json_read
from app.watcher import Watcher


def cancel_during(operation, running):
    signal = Cancellation()

    def work():
        with signal.scope():
            return operation()

    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(work)
        try:
            assert running.wait(12), "operation did not reach the expected cancellation point"
        finally:
            signal.request()
        return result.result(timeout=8)


def make_source(path, color="blue"):
    command(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=160x90:r=30:d=34",
             "-f", "lavfi", "-i", "sine=r=48000:d=34", "-c:v", "libx264", "-c:a", "aac",
             "-preset", "ultrafast", str(path)])
    return path


def fixture_pipeline(settings, hardware, transcript):
    settings.render.normalize_audio = False
    settings.layout.mode = "original_fit"
    settings.brand.audio.automatic = False
    settings.brand.audio.signature = False
    pipeline = Pipeline(settings, hardware, lambda *_: None)
    pipeline.asr.get = lambda *_: (transcript, False)
    return pipeline


def test_cancelled_analysis_is_logged_and_watch_does_not_restart_it(tmp_path, settings, hardware, korean_transcript):
    source = make_source(tmp_path / "원본.mp4")
    other = make_source(tmp_path / "다음.mp4", "red")
    pipeline = fixture_pipeline(settings, hardware, korean_transcript)
    original = digest_file(source)
    running = Event()
    ordinary = pipeline.asr.get

    def stalled(*_):
        from app.cancel import current

        running.set()
        assert current.get().event.wait(12)
        check()

    pipeline.asr.get = stalled
    watcher = Watcher(pipeline)
    assert watcher.poll([source], 0) == []
    report, = cancel_during(lambda: watcher.poll([source], 100), running)
    assert report["status"] == "cancelled" and report["clips"] == [] and report["output"] is None
    assert digest_file(source) == original
    assert not list(settings.paths.output.iterdir())
    assert {json_read(path)["status"] for path in (settings.paths.logs / "jobs").glob("*.json")} == {"cancelled"}
    recreated = Watcher(pipeline)
    assert recreated.poll([source], 0) == recreated.poll([source], 100) == []
    pipeline.asr.get = ordinary
    assert pipeline.run(other)["status"] == "completed"


def test_cancelled_render_and_rerender_reap_ffmpeg_and_preserve_output(tmp_path, settings, hardware,
                                                                    korean_transcript, monkeypatch):
    source = make_source(tmp_path / "한글 원본.mp4")
    pipeline = fixture_pipeline(settings, hardware, korean_transcript)
    initial = pipeline.run(source)
    assert initial["status"] == "completed"
    clip = jobs_in(settings.paths.output)[0][1][0]
    output = clip.job / f"{clip.stem}.mp4"
    original, completed = digest_file(source), digest_file(output)
    children = []
    running = Event()
    popen = subprocess.Popen

    def capture(args, *positional, **options):
        child = popen(args, *positional, **options)
        if "-progress" in args:
            children.append(child)
            running.set()
        return child

    def slow_encode(args, directory, duration, update):
        index = args.index("-i")
        return encode_with_progress([*args[:index], "-re", *args[index:]], directory, duration, update)

    monkeypatch.setattr("app.media.subprocess.Popen", capture)
    monkeypatch.setattr("app.renderer.encode_with_progress", slow_encode)
    result = cancel_during(lambda: pipeline.run(source, force=True), running)
    assert result["status"] == "cancelled" and result["output"] is None
    assert len(children) == 1 and children[0].poll() is not None
    assert list(settings.paths.output.iterdir()) == [clip.job]
    running.clear()
    adjustment = read_edit(clip, clip.job).model_copy(update={"title": "다른 제목"})
    with pytest.raises(Cancelled):
        cancel_during(lambda: render_edit(clip, adjustment, settings, lambda *_: None), running)
    assert len(children) == 2 and children[1].poll() is not None
    assert clip.latest() == clip.job and not list(clip.versions.glob(".render-*"))
    assert digest_file(source) == original and digest_file(output) == completed
    log, = (settings.paths.logs / "edits").glob("*.json")
    assert json_read(log)["status"] == "cancelled"


def test_native_worker_is_reaped_even_when_it_reports_no_progress(tmp_path, monkeypatch):
    running = Event()
    children = []
    popen = subprocess.Popen

    def capture(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        running.set()
        return child

    monkeypatch.setattr("app.media.subprocess.Popen", capture)
    with pytest.raises(Cancelled):
        cancel_during(lambda: stream_command([sys.executable, "-c", "import time; time.sleep(90)"],
                                             tmp_path, 1, lambda _: None), running)
    assert all(child.poll() is not None for child in children)


def test_ollama_cancellation_interrupts_waiting_socket():
    entered, finish = Event(), Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            finish.wait(10)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ollama = Ollama(f"http://127.0.0.1:{server.server_port}", timeout=30)
            with pytest.raises(Cancelled):
                cancel_during(lambda: ollama._request("/api/tags"), entered)
        finally:
            finish.set()
            server.shutdown()
            thread.join()
