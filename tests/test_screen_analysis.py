import pytest
from PIL import Image
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtTest import QTest

import audio_detector_gui as app
import screen_capture
from fakes import FakeProvider, run_isolated

WHITE = Image.new("RGB", (40, 30), "white")


class FakeSelector:
    """Stands in for ScreenSelector. The test calls `callback` as if the user had selected a region."""

    def __init__(self, callback):
        self.callback = callback
        self.shown = False

    def show(self):
        self.shown = True


@pytest.fixture
def selectors(monkeypatch):
    created = []

    def make(callback):
        created.append(FakeSelector(callback))
        return created[-1]

    monkeypatch.setattr(app, "ScreenSelector", make)
    return created


def finish_analysis(window):
    for _ in range(500):
        if not window.analysis_thread.isRunning():
            break
        QTest.qWait(10)
    QTest.qWait(20)  # deliver the queued token and done signals
    assert not window.analysis_thread.isRunning()


def test_scr_001_cancel_or_tiny_selection_reports_no_image():
    results = []
    selector = app.ScreenSelector(results.append)
    selector.show()
    selector.capture_region(QRect(10, 10, 5, 5))
    QTest.keyClick(selector, Qt.Key_Escape)
    QTest.mouseClick(selector, Qt.RightButton)
    selector.close()
    assert results == [None, None, None]


def test_scr_001_cancelled_capture_starts_no_analysis(make_overlay):
    overlay = make_overlay()
    overlay._launch_selector_overlay(False, FakeProvider())
    overlay.selector.close()
    overlay.selector.callback(None)
    assert getattr(overlay, "analysis_thread", None) is None


@pytest.mark.parametrize("mode, marker", [
    ("coding", "You are an expert coding interview assistant."),
    ("non_coding", "You are a helpful AI assistant analyzing a screenshot from a job interview."),
])
def test_scr_002_prompt_follows_mode_language_and_topic(mode, marker):
    provider = FakeProvider(tokens=["ok"])
    screen_capture.analyze_screenshot(provider, WHITE, language="German", mode=mode, topic="Graphs")
    prompt = provider.image_calls[0]
    assert prompt.startswith(marker)
    assert "ALWAYS respond in German." in prompt
    assert prompt.endswith("Context topic: Graphs")


def test_scr_003_test_mode_capture_shows_selector_and_streams(make_test_window, selectors):
    window = make_test_window(answer_provider=FakeProvider(tokens=["Use a ", "heap."]))
    window.show()
    window.capture_and_analyze()
    QTest.qWait(400)
    assert len(selectors) == 1 and selectors[0].shown
    selectors[0].callback(WHITE)
    assert window.isVisible()
    finish_analysis(window)
    assert "Use a heap." in window.qa_text.toPlainText()
    assert window.status_label.text() == "Listening..."


def test_scr_003_overlay_capture_shows_selector_and_streams(make_overlay, selectors):
    overlay = make_overlay(answer_provider=FakeProvider(tokens=["Use a ", "heap."]))
    overlay._capture_screen()
    assert len(selectors) == 1 and selectors[0].shown
    selectors[0].callback(WHITE)
    finish_analysis(overlay)
    assert "Use a heap." in overlay.text_display.toPlainText()


def test_scr_004_second_capture_while_analysing_is_refused():
    # Runs in its own process: before the fix, the second capture aborts the interpreter.
    result = run_isolated("""
        import threading
        from PIL import Image
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication
        import audio_detector_gui as app

        qt = QApplication([])
        release = threading.Event()

        class SlowProvider:
            def supports_vision(self):
                return True

            def analyze_image(self, image_base64, system_prompt, **kwargs):
                release.wait(10)
                yield "done"

        class Selector:
            def __init__(self, callback):
                self.callback = callback

            def show(self):
                pass

        class ConfigWindow:
            def session_ended(self, window):
                pass

        app.SETPROCTITLE_AVAILABLE = False
        app.ScreenSelector = Selector
        app.HotkeyManager.start = lambda self: True
        app.OverlayWindow.setup_stealth = lambda self: None
        app.OverlayWindow.start_detection = lambda self: None

        overlay = app.OverlayWindow(None, 16000, ConfigWindow(), answer_provider=SlowProvider())
        img = Image.new("RGB", (40, 30), "white")
        for _ in range(2):
            overlay._capture_screen()
            overlay.selector.callback(img)
        print("REFUSED" if "already running" in overlay.text_display.toPlainText() else "NOT REFUSED", flush=True)
        release.set()
        for _ in range(500):
            if not overlay.analysis_thread.isRunning():
                break
            QTest.qWait(10)
        print("FINISHED" if not overlay.analysis_thread.isRunning() else "STILL RUNNING", flush=True)
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "REFUSED\nFINISHED" in result.stdout


@pytest.mark.parametrize("provider, img, error", [
    (None, WHITE, "No vision provider configured"),
    (FakeProvider(vision=False), WHITE, "does not support image analysis"),
    (FakeProvider(), None, "Failed to encode screenshot"),
    (FakeProvider(tokens=["partial"], error=RuntimeError("boom")), WHITE, "boom"),
    (FakeProvider(tokens=[]), WHITE, "The model returned an empty answer"),
])
def test_scr_005_failed_analysis_streams_error_and_finishes(provider, img, error):
    events = []
    result = screen_capture.analyze_screenshot(
        provider, img,
        callback_start=lambda prompt: events.append(("start", prompt)),
        callback_token=lambda token: events.append(("token", token)),
        callback_done=lambda prompt, answer: events.append(("done", prompt, answer)),
    )
    assert events[0] == ("start", "[Screenshot Analysis]")
    assert any(kind == "token" and error in rest[0] for kind, *rest in events)
    assert events[-1][0] == "done" and error in events[-1][2]
    assert result == events[-1][2]
