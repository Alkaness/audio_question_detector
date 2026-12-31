"""Test doubles shared by the test modules. Nothing here touches the network or audio devices."""
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

from PIL import Image
from PyQt5.QtGui import QFont, QTextDocument
from PyQt5.QtTest import QTest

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


class Pactl:
    """Stands in for subprocess.run: records pactl commands, tracks the default source and lists `sources`.

    `sources` holds (source name, description) pairs.
    """

    def __init__(self, default, sources=()):
        self.default = default
        self.sources = sources
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        stdout = ""
        if args[1] == "set-default-source":
            self.default = args[2]
        elif args[1] == "info":
            stdout = f"Server Version: 15.0.0\nDefault Source: {self.default}\n"
        elif args[1:] == ["list", "sources", "short"]:
            stdout = "".join(f"{number}\t{name}\tPipeWire\ts16le 2ch 48000Hz\tSUSPENDED\n"
                             for number, (name, _) in enumerate(self.sources, 50))
        elif args[1:] == ["list", "sources"]:
            english = (kwargs.get("env") or {}).get("LC_ALL") == "C"
            stdout = "\n".join(self._long_entry(number, name, description, english)
                               for number, (name, description) in enumerate(self.sources, 50))
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    @staticmethod
    def _long_entry(number, name, description, english):
        # pactl translates its labels to the user's language unless LC_ALL is C
        source, state, name_label, description_label, driver, properties = (
            ("Source", "State", "Name", "Description", "Driver", "Properties") if english else
            ("Quelle", "Status", "Name", "Beschreibung", "Treiber", "Eigenschaften"))
        return (f"{source} #{number}\n"
                f"\t{state}: SUSPENDED\n"
                f"\t{name_label}: {name}\n"
                f"\t{description_label}: {description}\n"
                f"\t{driver}: PipeWire\n"
                f"\t{properties}:\n"
                f'\t\tdevice.description = "Card {number}"\n'
                f'\t\tnode.name = "{name}"\n'
                f'\t\tmedia.class = "Audio/Source"\n')


class SoundDevices:
    """Stands in for sounddevice's device lists. `devices` holds (name, host API name, input channels) tuples."""

    def __init__(self, devices):
        api_names = list(dict.fromkeys(api for _, api, _ in devices))
        self.devices = [{"name": name, "hostapi": api_names.index(api), "max_input_channels": channels,
                         "default_samplerate": 48000.0} for name, api, channels in devices]
        self.hostapis = tuple(
            {"name": api, "devices": [i for i, device in enumerate(devices) if device[1] == api]} for api in api_names)

    def query_devices(self, device=None, kind=None):
        return self.devices if device is None else self.devices[device]

    def query_hostapis(self, index=None):
        return self.hostapis if index is None else self.hostapis[index]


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


class AudioAnswer:
    """An answer streamed into `window` as the audio worker does it, one token per step().

    Leaving the `with` block streams the remaining tokens and finishes the answer.
    """

    def __init__(self, window, tokens, question="What is a heap?"):
        self.window = window
        self.question = question
        self.answer = "".join(tokens)
        self._tokens = list(tokens)
        self._finished = False

    def __enter__(self):
        self.window.on_answer_start(self.question)
        return self

    def __exit__(self, *exc_info):
        self.finish()

    def step(self):
        self.window.on_answer_token(self._tokens.pop(0))

    def finish(self):
        if not self._finished:
            self._finished = True
            while self._tokens:
                self.step()
            self.window.on_answer_done(self.question, self.answer)


class SteppedProvider(FakeProvider):
    """Vision provider that waits for one `go` permit before each token and before it ends."""

    def __init__(self, tokens, error=None):
        super().__init__(tokens=tokens, error=error)
        self.go = threading.Semaphore(0)
        self.waits = 0  # at wait N, the first N - 1 tokens were emitted

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        for token in super().analyze_image(image_base64, system_prompt):
            self._wait()
            yield token
        self._wait()

    def _wait(self):
        self.waits += 1
        self.go.acquire(timeout=20)


class ScreenAnalysis:
    """A real screen analysis streamed into `window`, with the same interface as AudioAnswer."""

    question = "[Screenshot Analysis]"

    def __init__(self, window, tokens, error=None):
        self.window = window
        self.answer = "".join(tokens)
        self.provider = SteppedProvider(tokens, error)

    def __enter__(self):
        assert app._start_screen_analysis(self.window, self.provider, Image.new("RGB", (40, 30), "white"))
        self._deliver(lambda: self.provider.waits == 1)
        return self

    def __exit__(self, *exc_info):
        self.finish()

    def step(self):
        reached = self.provider.waits + 1
        self.provider.go.release()
        self._deliver(lambda: self.provider.waits == reached)

    def finish(self):
        self.provider.go.release(len(self.provider.tokens) + 1)
        self._deliver(lambda: not self.window.analysis_thread.isRunning())

    @staticmethod
    def _deliver(done):
        """Run the event loop until `done()`, then once more for the signals still in the queue."""
        deadline = time.monotonic() + 10
        while not done():
            assert time.monotonic() < deadline, "the screen analysis is stuck"
            QTest.qWait(1)
        QTest.qWait(1)


def answer_view(window):
    """The text widget that shows the answers."""
    return window.text_display if isinstance(window, app.OverlayWindow) else window.qa_text


def answer_labels(window):
    return ("Q: ", "A: ") if isinstance(window, app.OverlayWindow) else ("TEXT: ", "ANSWER: ")


def assert_entry(window, question, answer):
    """`answer` is shown complete, alone on its lines and right under its question."""
    q_label, a_label = answer_labels(window)
    text = f"\n{answer_view(window).toPlainText()}\n"
    assert f"\n{q_label}{question}\n{a_label}{answer}\n" in text, f"{answer!r} is not whole under {question!r}: {text!r}"


def locate(view, text, after=0):
    """A cursor that selects `text` in the document; its charFormat() is the format of that text."""
    cursor = view.document().find(text, after, QTextDocument.FindCaseSensitively)
    assert not cursor.isNull(), f"{text!r} is not shown in {view.toPlainText()!r}"
    return cursor


def is_monospace(cursor):
    """True if the located text asks for a monospace font. The family it gets differs between machines."""
    font = cursor.charFormat().font()
    return font.fixedPitch() or font.styleHint() in (QFont.Monospace, QFont.TypeWriter)


def run_isolated(code, timeout=60):
    """Run `code` in a fresh interpreter. Use it for bugs that abort the whole process."""
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)], cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "tests" / "stubs")},
        capture_output=True, text=True, timeout=timeout,
    )
