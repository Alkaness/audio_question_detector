"""Test setup: offscreen Qt, a throwaway home directory, no real API keys and no Wayland session.

Everything above the app import must run first: the app reads HOME at import
time and loads .env and ~/.audio_detector.env, which never override variables that already exist.
"""
import atexit
import logging
import os
import shutil
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_HOME = tempfile.mkdtemp(prefix="aqd-home-")
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
os.environ["HOME"] = _HOME
os.environ["USERPROFILE"] = _HOME
os.environ["GROQ_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["XDG_SESSION_TYPE"] = "x11"  # no test reaches the desktop's screenshot portal (SCR-009)

import pytest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

import audio_detector_gui as app  # noqa: E402
import context_manager  # noqa: E402
from fakes import FakeConfigWindow, FakeProvider, Pactl, SoundDevices  # noqa: E402

GET_AUDIO_SOURCES = app.get_audio_sources  # the real one, which make_config_window replaces


def do_nothing(self):
    """Replaces app methods the tests must not run.

    Module-level, not a lambda: PyQt keeps no reference to the function behind a
    bound-method slot. A lambda patched over `start_detection` is freed when
    monkeypatch restores the method, and the window's still-pending
    QTimer.singleShot(..., self.start_detection) then calls freed memory.
    """


@pytest.fixture(scope="session", autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_files(tmp_path, monkeypatch):
    """Point every file the app writes or reads keys from at this test's own directory.

    Afterwards, close every handler on the app's logger, so no test writes into the next one's log file.
    """
    monkeypatch.setattr(app, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(app, "HISTORY_FILE", tmp_path / "history.jsonl")
    monkeypatch.setattr(context_manager, "CONTEXT_FILE", tmp_path / "context.json")
    monkeypatch.setattr(app, "LOG_FILE", tmp_path / ".audio_detector.log")
    monkeypatch.setattr(app, "KEY_FILE", tmp_path / ".audio_detector.env")
    monkeypatch.setattr(app, "DOTENV_FILE", str(tmp_path / ".env"))  # does not exist
    yield tmp_path
    logger = logging.getLogger("audio_detector")
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    for log_filter in logger.filters[:]:
        logger.removeFilter(log_filter)


@pytest.fixture
def make_config_window(monkeypatch):
    """Build settings windows without listing audio devices or checking for updates."""
    monkeypatch.setattr(app, "get_audio_sources", lambda: [("Microphone", "mic", "mic")])
    monkeypatch.setattr(app.ConfigWindow, "check_for_updates", do_nothing)
    windows = []

    def make():
        window = app.ConfigWindow()
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.stop_session()
        window._force_quit = True
        window.close()


@pytest.fixture
def connect_sources(monkeypatch):
    """Run the app's own source listing against fake devices. Call it again to change what is connected.

    On "LINUX" a source is (PulseAudio name, description). On "WINDOWS" and "MACOS" it is
    (name, host API name, input channels), and its position is its sounddevice index.
    """
    def connect(platform, *sources):
        for name in ("LINUX", "WINDOWS", "MACOS"):
            monkeypatch.setattr(app, f"IS_{name}", name == platform)
        monkeypatch.setattr(app, "get_audio_sources", GET_AUDIO_SOURCES)
        if platform == "LINUX":
            monkeypatch.setattr(app.shutil, "which", lambda command: f"/usr/bin/{command}")
            monkeypatch.setattr(app.subprocess, "run", Pactl("alsa_input.default", sources))
        else:
            devices = SoundDevices(sources)
            monkeypatch.setattr(app.sd, "query_devices", devices.query_devices)
            monkeypatch.setattr(app.sd, "query_hostapis", devices.query_hostapis)

    return connect


@pytest.fixture
def make_test_window(monkeypatch):
    """Build Test Mode windows without starting audio capture."""
    monkeypatch.setattr(app.TestModeWindow, "start_detection", do_nothing)
    windows = []

    def make(**kwargs):
        kwargs.setdefault("answer_provider", FakeProvider())
        window = app.TestModeWindow(None, 16000, FakeConfigWindow(), **kwargs)
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.close()


@pytest.fixture
def start_sessions(make_test_window, make_overlay, monkeypatch):
    """Let settings windows start real session windows, without providers, audio devices, capture or hotkeys."""
    monkeypatch.setattr(app, "get_provider", lambda key, **kwargs: FakeProvider())
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", lambda self: ("mic", None, 16000))


@pytest.fixture
def make_overlay(monkeypatch):
    """Build OverlayWindows without audio capture, hotkey threads, stealth calls or process renaming."""
    monkeypatch.setattr(app, "SETPROCTITLE_AVAILABLE", False)
    monkeypatch.setattr(app, "EVDEV_AVAILABLE", True)
    monkeypatch.setattr(app.HotkeyManager, "start", lambda self: True)
    monkeypatch.setattr(app.OverlayWindow, "setup_stealth", do_nothing)
    monkeypatch.setattr(app.OverlayWindow, "start_detection", do_nothing)
    windows = []

    def make(config=None, **kwargs):
        kwargs.setdefault("answer_provider", FakeProvider())
        window = app.OverlayWindow(None, 16000, FakeConfigWindow(), config=config or {}, **kwargs)
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.close()
