"""Test doubles shared by the test modules. Nothing here touches the network or audio devices."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import audio_detector_gui as app

REPO_ROOT = Path(__file__).resolve().parent.parent


class FakeProvider:
    """Provider double: records requests, streams `tokens`, then raises `error` if one is given."""

    def __init__(self, tokens=("Fine.",), error=None, transcript="", vision=True):
        self.tokens = list(tokens)
        self.error = error
        self.transcript = transcript
        self.vision = vision
        self.transcribe_calls = []  # (language, prompt)
        self.answer_calls = []      # messages
        self.image_calls = []       # system prompts

    def transcribe(self, wav_buffer, language="en", prompt=""):
        self.transcribe_calls.append((language, prompt))
        if self.error:
            raise self.error
        return self.transcript

    def correct_text(self, text):
        return text

    def answer_stream(self, messages, model=None, **kwargs):
        self.answer_calls.append(messages)
        yield from self.tokens
        if self.error:
            raise self.error

    def supports_vision(self):
        return self.vision

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        self.image_calls.append(system_prompt)
        yield from self.tokens
        if self.error:
            raise self.error


class _Signal:
    def __init__(self, events, name):
        self._events = events
        self._name = name

    def emit(self, *args):
        self._events.append((self._name, *args))


class StubSignals:
    """Stands in for WorkerSignals and records every emit as (name, *args)."""

    NAMES = ("log", "answer_start", "answer_token", "answer_done", "transcription", "stopped")

    def __init__(self):
        self.events = []
        for name in self.NAMES:
            setattr(self, name, _Signal(self.events, name))

    def of(self, name):
        return [event[1:] for event in self.events if event[0] == name]


class FakeConfigWindow:
    """Stands in for ConfigWindow when a session window is built on its own."""

    def __init__(self):
        self.ended = 0

    def session_ended(self, window):
        self.ended += 1


def make_worker(**kwargs):
    """An AudioDetectorWorker wired to StubSignals and FakeProviders; any of them can be overridden."""
    kwargs.setdefault("signals", StubSignals())
    kwargs.setdefault("language", "English")
    kwargs.setdefault("transcription_provider", FakeProvider())
    kwargs.setdefault("answer_provider", FakeProvider())
    return app.AudioDetectorWorker(None, **kwargs)


def answer_waiting(worker):
    """Answer every question the worker has queued, in order, on this thread instead of the answer thread."""
    while not worker.questions.empty():
        worker.answer_question(*worker.questions.get_nowait())


def run_isolated(code, timeout=60):
    """Run `code` in a fresh interpreter. Use it for bugs that abort the whole process."""
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)], cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "tests" / "stubs")},
        capture_output=True, text=True, timeout=timeout,
    )
