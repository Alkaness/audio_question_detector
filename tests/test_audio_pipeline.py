import contextlib
import subprocess
import threading

import numpy as np
import pytest

import audio_detector_gui as app
from fakes import FakeProvider, make_worker, run_isolated

RATE = 16000


def tone(seconds, level=0.5):
    return np.full(int(RATE * seconds), level, dtype=np.float32)


class FakeVad:
    speech = True

    def __init__(self, mode):
        pass

    def is_speech(self, frame, sample_rate):
        return self.speech


def test_cap_001_webrtc_vad_when_installed(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", True)
    monkeypatch.setattr(app, "webrtcvad", type("vad_module", (), {"Vad": FakeVad}), raising=False)
    worker = make_worker()
    assert ("Using WebRTC VAD (ML-based speech detection)", "success") in worker.signals.of("log")
    assert worker.has_speech(tone(1, level=0.0))  # the VAD decides, not the RMS level
    worker._vad.speech = False
    assert not worker.has_speech(tone(1))


def test_cap_001_rms_fallback(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker()
    assert worker._vad is None
    assert ("Using volume-based speech detection: webrtcvad is not installed", "info") in worker.signals.of("log")
    assert worker.has_speech(tone(1, level=0.02))
    assert not worker.has_speech(tone(1, level=0.005))


@pytest.mark.parametrize("rate", [44100, 22050])
def test_cap_001_rms_when_vad_does_not_support_the_rate(monkeypatch, rate):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", True)
    monkeypatch.setattr(app, "webrtcvad", type("vad_module", (), {"Vad": FakeVad}), raising=False)
    worker = make_worker(sample_rate=rate)
    assert worker._vad is None
    assert (f"Using volume-based speech detection: WebRTC VAD does not support {rate} Hz",
            "info") in worker.signals.of("log")


def test_cap_002_cuts_at_first_pause_after_two_seconds():
    worker = make_worker()
    buffer = np.concatenate([tone(2.5), tone(1, level=0.0)])
    # The first silent 0.6 s window starts where the speech ends (2.5 s); the cut is at its end.
    assert worker.detect_silence_split(buffer) == int(RATE * 2.5) + int(RATE * 0.6)
    assert worker.detect_silence_split(tone(3)) is None
    assert worker.detect_silence_split(np.concatenate([tone(0.5), tone(1.2, level=0.0)])) is None


def test_cap_002_forced_cut_at_fifteen_seconds(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    worker = make_worker()
    chunks = []

    def record(chunk):
        chunks.append(chunk)
        worker.stop()

    worker.process_chunk = record
    for _ in range(150):  # 150 blocks of 0.1 s of continuous speech
        worker.audio_queue.put(np.full((1600, 1), 0.5, dtype=np.float32))
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(10)
    worker.stop()
    thread.join(5)
    assert [len(c) for c in chunks] == [15 * RATE]
    assert ("Forced split (max duration)", "warning") in worker.signals.of("log")


def test_cap_003_silent_chunk_is_not_transcribed():
    provider = FakeProvider(transcript="What is Docker?")
    worker = make_worker(transcription_provider=provider)
    worker.process_chunk(tone(2, level=0.0))
    assert provider.transcribe_calls == []
    assert worker.signals.of("transcription") == []


def test_cap_004_transcription_error_is_logged_once_until_success():
    provider = FakeProvider(error=RuntimeError("Error code: 401 - Invalid API Key"))
    worker = make_worker(transcription_provider=provider)
    for _ in range(3):
        assert worker.transcribe_audio(tone(1)) == ""
    provider.error, provider.transcript = None, "hello"
    assert worker.transcribe_audio(tone(1)) == "hello"
    provider.error = RuntimeError("Error code: 401 - Invalid API Key")
    worker.transcribe_audio(tone(1))
    errors = [args for args in worker.signals.of("log") if args[1] == "error"]
    assert errors == [("Transcription error: Error code: 401 - Invalid API Key", "error")] * 2


def test_cap_005_stopped_once_when_stream_fails(monkeypatch):
    def broken_stream(**kwargs):
        raise RuntimeError("Invalid sample rate")

    monkeypatch.setattr(app.sd, "InputStream", broken_stream)
    worker = make_worker()
    worker.run()
    assert worker.signals.of("stopped") == [("error",)]


def test_cap_005_stopped_once_when_stopped(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    worker = make_worker()
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    while not worker.is_running and thread.is_alive():
        thread.join(0.01)
    worker.stop()
    thread.join(5)
    assert not thread.is_alive()
    assert worker.signals.of("stopped") == [("stopped",)]


@pytest.mark.parametrize("speech_language, code", [("Auto", None), ("Ukrainian", "uk"), ("german", "de")])
def test_cap_006_whisper_language_follows_speech_language(speech_language, code):
    provider = FakeProvider(transcript="hello")
    worker = make_worker(transcription_provider=provider, language="English", speech_language=speech_language)
    worker.transcribe_audio(tone(1))
    assert provider.transcribe_calls[0][0] == code


class Pactl:
    """Stands in for subprocess.run: records pactl commands and tracks the default source."""

    def __init__(self, default):
        self.default = default
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if args[1] == "set-default-source":
            self.default = args[2]
        stdout = f"Server Version: 15.0.0\nDefault Source: {self.default}\n" if args[1] == "info" else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")


@pytest.fixture
def pactl(monkeypatch):
    fake = Pactl("alsa_input.headset")
    monkeypatch.setattr(app, "IS_LINUX", True)
    monkeypatch.setattr(app.subprocess, "run", fake)
    monkeypatch.setattr(app.sd, "query_devices", lambda *args: {"default_samplerate": 16000})
    return fake


def test_cap_007_default_source_restored_when_session_ends(pactl, make_config_window, make_test_window, monkeypatch):
    monkeypatch.setattr(app, "get_provider", lambda key, api_key=None: FakeProvider())
    settings = make_config_window()
    settings.mode_combo.setCurrentIndex(0)
    settings.launch_mode()
    assert pactl.default == "mic"
    settings.session.close()
    assert pactl.default == "alsa_input.headset"


def test_cap_007_default_source_restored_on_quit():
    # Runs main() in its own process; the settings window quits the app as soon as it is shown.
    result = run_isolated("""
        from PyQt5.QtCore import QTimer
        import audio_detector_gui as app

        app.get_audio_sources = lambda: []
        app.ConfigWindow.check_for_updates = lambda self: None
        app.ConfigWindow.show = lambda self: QTimer.singleShot(0, app.QApplication.quit)
        app.restore_default_source = lambda: print("RESTORED", flush=True)
        app.main()
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "RESTORED" in result.stdout
