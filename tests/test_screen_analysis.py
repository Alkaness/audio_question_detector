import os
import time

import pytest
from PIL import Image
from PyQt5.QtCore import QRect, Qt, QUrl
from PyQt5.QtTest import QTest

import audio_detector_gui as app
import screen_capture
from fakes import (
    AudioAnswer, FakeProvider, ScreenAnalysis, answer_labels, answer_view, assert_entry, is_monospace, locate, run_isolated,
)

WHITE = Image.new("RGB", (40, 30), "white")
BLACK = Image.new("RGB", (40, 30), "black")
RED = (255, 0, 0)


class FakeSelector:
    """Stands in for ScreenSelector. The test calls `callback` as if the user had selected a region."""

    def __init__(self, callback):
        self.callback = callback
        self.shown = False

    def show(self):
        self.shown = True

    def close(self):
        self.shown = False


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
    overlay._launch_selector_overlay(FakeProvider())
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


# --- 0011: window comes back, black captures, the desktop portal ---------------------------------

def portal_on():
    return True


def portal_off():
    return False


def send_ok(self):
    return None


def send_fails(self):
    return "org.freedesktop.portal.Desktop is not running"


def capture_white(x, y, w, h):
    return WHITE


def no_mss(x, y, w, h):
    raise AssertionError("captured with mss although the portal is available")


def refuse_remove(path, *args, **kwargs):
    raise OSError(13, "Permission denied")


@pytest.fixture
def portal(monkeypatch):
    """No portal request is pending, none leaks into the next test, and no request reaches D-Bus."""
    monkeypatch.setattr(app, "_portal_request", None, raising=False)
    # Before 0011 exists, the test body fails on the missing PortalScreenshot instead of this fixture erroring.
    if hasattr(app, "PortalScreenshot"):
        monkeypatch.setattr(app.PortalScreenshot, "send", send_ok)


@pytest.fixture(params=["overlay", "test_mode"])
def make_window(request, make_overlay, make_test_window):
    return make_overlay if request.param == "overlay" else make_test_window


def start_capture(window):
    """Start a capture the way the user does, from a visible window."""
    window.show()
    if isinstance(window, app.OverlayWindow):
        window._capture_screen()
    else:
        window.capture_and_analyze()
    QTest.qWait(400)


def shown_text(window):
    """What the window shows the user: the overlay's answer area, or Test Mode's log and answers."""
    if isinstance(window, app.OverlayWindow):
        return window.text_display.toPlainText()
    return window.log_text.toPlainText() + window.qa_text.toPlainText()


def assert_no_analysis(window, provider):
    QTest.qWait(50)
    assert provider.image_calls == []
    assert getattr(window, "analysis_thread", None) is None


class Recorder:
    """A selector callback that records (img, message)."""

    def __init__(self):
        self.calls = []

    def __call__(self, img, message=None):
        self.calls.append((img, message))


def portal_png(path, size, block):
    """A white screenshot with a red block at `block` (x, y, w, h), saved as a PNG; returns the portal's uri."""
    img = Image.new("RGB", size, "white")
    x, y, w, h = block
    img.paste(Image.new("RGB", (w, h), RED), (x, y))
    img.save(path)
    return QUrl.fromLocalFile(str(path)).toString()


def test_scr_003_selection_while_hidden_streams_into_the_answer_area(make_overlay, selectors):
    overlay = make_overlay(answer_provider=FakeProvider(tokens=["Use a ", "heap."]))
    overlay.show()
    overlay._go_silent()
    overlay._capture_screen()
    assert len(selectors) == 1 and selectors[0].shown
    selectors[0].callback(WHITE)
    finish_analysis(overlay)
    assert "Use a heap." in overlay.text_display.toPlainText()


@pytest.mark.parametrize("captures", [1, 2], ids=["one capture", "second capture during the selection"])
@pytest.mark.parametrize("img", [WHITE, None], ids=["select", "cancel"])
def test_scr_007_overlay_comes_back_after_the_capture(make_overlay, selectors, captures, img):
    overlay = make_overlay()
    start_capture(overlay)
    assert not overlay.isVisible()
    for _ in range(captures - 1):
        overlay._capture_screen()
        QTest.qWait(400)
    assert len(selectors) == captures
    selectors[-1].callback(img)
    assert overlay.isVisible()
    if img is not None:
        finish_analysis(overlay)


@pytest.mark.parametrize("img", [WHITE, None], ids=["select", "cancel"])
def test_scr_007_overlay_hidden_before_the_capture_stays_hidden(make_overlay, selectors, img):
    overlay = make_overlay()
    overlay.show()
    overlay._go_silent()
    overlay._capture_screen()
    selectors[-1].callback(img)
    if img is not None:
        finish_analysis(overlay)
    assert not overlay.isVisible()
    overlay._restore()
    assert overlay.isVisible()


@pytest.mark.parametrize("img", [WHITE, None], ids=["select", "cancel"])
def test_scr_007_overlay_hidden_during_the_selection_stays_hidden(make_overlay, selectors, img):
    overlay = make_overlay()
    start_capture(overlay)
    overlay._go_silent()
    selectors[-1].callback(img)
    if img is not None:
        finish_analysis(overlay)
    assert not overlay.isVisible()
    overlay._restore()
    assert overlay.isVisible()


def test_scr_007_test_mode_comes_back_after_cancel(make_test_window, selectors):
    window = make_test_window()
    start_capture(window)
    assert not window.isVisible()
    selectors[-1].callback(None)
    assert window.isVisible()


@pytest.mark.parametrize("img", [WHITE, None], ids=["select", "cancel"])
@pytest.mark.parametrize("mode", [0, 1], ids=["test mode", "overlay"])
def test_scr_007_window_of_an_ended_session_stays_closed(start_sessions, make_config_window, selectors, mode, img):
    settings = make_config_window()
    settings._tray_launch(mode)
    window = settings.session
    start_capture(window)
    settings.stop_session()
    selectors[-1].callback(img)
    visible = window.isVisible()
    if getattr(window, "analysis_thread", None) is not None:
        finish_analysis(window)
    assert not visible


def test_scr_008_black_capture_warns_and_starts_no_analysis(make_window, selectors):
    provider = FakeProvider()
    window = make_window(answer_provider=provider)
    start_capture(window)
    selectors[-1].callback(BLACK)
    assert "black" in shown_text(window).lower()
    assert_no_analysis(window, provider)


def test_scr_009_portal_available_is_false_outside_wayland(monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    assert app.portal_available() is False


def test_scr_009_without_the_portal_the_selector_captures_with_mss(portal, monkeypatch):
    monkeypatch.setattr(app, "portal_available", portal_off)
    monkeypatch.setattr(screen_capture, "capture_region", capture_white)
    record = Recorder()
    app.ScreenSelector(record).capture_region(QRect(10, 20, 30, 40))
    assert record.calls == [(WHITE, None)]
    assert app._portal_request is None


def test_scr_009_with_the_portal_the_selector_crops_the_portal_image(portal, monkeypatch, tmp_path):
    monkeypatch.setattr(app, "portal_available", portal_on)
    monkeypatch.setattr(screen_capture, "capture_region", no_mss)
    record = Recorder()
    selector = app.ScreenSelector(record)
    selector.capture_region(QRect(10, 20, 30, 40))
    assert app._portal_request is not None
    assert record.calls == []
    uri = portal_png(tmp_path / "Screenshot.png", (selector.width(), selector.height()), (10, 20, 30, 40))
    app._portal_request.finish(0, {"uri": uri})
    assert app._portal_request is None
    [(img, message)] = record.calls
    assert message is None
    assert img.size == (30, 40)
    assert img.convert("RGB").getcolors() == [(30 * 40, RED)]


@pytest.mark.parametrize("scale", [1, 2])
def test_scr_009_portal_image_is_cropped_to_the_selection(portal, tmp_path, scale):
    record = Recorder()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, record)
    uri = portal_png(tmp_path / "Screenshot.png", (200 * scale, 100 * scale),
                     (10 * scale, 20 * scale, 30 * scale, 40 * scale))
    request.start()
    request.finish(0, {"uri": uri})
    [(img, message)] = record.calls
    assert message is None
    assert img.size == (30 * scale, 40 * scale)
    assert img.convert("RGB").getcolors() == [(30 * 40 * scale * scale, RED)]


def test_scr_009_portal_cancel_counts_as_a_cancelled_selection(portal, make_overlay, selectors):
    provider = FakeProvider()
    overlay = make_overlay(answer_provider=provider)
    overlay._capture_screen()
    record = Recorder()

    def forward(img, message=None):
        record(img, message)
        selectors[-1].callback(img, message)

    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, forward)
    request.start()
    request.finish(1, {})
    assert app._portal_request is None
    assert record.calls == [(None, None)]
    assert_no_analysis(overlay, provider)


def test_scr_009_portal_refusal_is_shown_and_starts_no_analysis(portal, make_window, selectors):
    provider = FakeProvider()
    window = make_window(answer_provider=provider)
    start_capture(window)
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, selectors[-1].callback)
    request.start()
    request.finish(2, {})
    assert app._portal_request is None
    assert "refused" in shown_text(window).lower()
    assert_no_analysis(window, provider)


def test_scr_009_portal_send_error_is_shown_and_nothing_is_pending(portal, monkeypatch, make_overlay, selectors):
    monkeypatch.setattr(app.PortalScreenshot, "send", send_fails)
    provider = FakeProvider()
    overlay = make_overlay(answer_provider=provider)
    overlay._capture_screen()
    app.PortalScreenshot(QRect(10, 20, 30, 40), 200, selectors[-1].callback).start()
    assert app._portal_request is None
    assert "org.freedesktop.portal.Desktop is not running" in overlay.text_display.toPlainText()
    assert_no_analysis(overlay, provider)


def test_scr_009_unreadable_portal_file_is_reported(portal, tmp_path):
    record = Recorder()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, record)
    request.start()
    request.finish(0, {"uri": QUrl.fromLocalFile(str(tmp_path / "missing.png")).toString()})
    assert app._portal_request is None
    [(img, message)] = record.calls
    assert img is None and message


def test_scr_010_capture_is_ignored_while_a_portal_request_is_pending(portal, make_window, selectors):
    window = make_window()
    window.show()
    app.PortalScreenshot(QRect(10, 20, 30, 40), 200, Recorder()).start()
    assert app._portal_request is not None
    if isinstance(window, app.OverlayWindow):
        window._capture_screen()
    else:
        window.capture_and_analyze()
    QTest.qWait(400)
    assert selectors == []
    assert window.isVisible()


def test_scr_010_capture_works_again_after_the_portal_answers(portal, make_window, selectors):
    window = make_window()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, Recorder())
    request.start()
    request.finish(1, {})
    start_capture(window)
    assert len(selectors) == 1 and selectors[0].shown


def test_scr_011_portal_image_is_deleted_after_reading(portal, tmp_path):
    record = Recorder()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, record)
    path = tmp_path / "Screenshot.png"
    uri = portal_png(path, (200, 100), (10, 20, 30, 40))
    request.start()
    request.finish(0, {"uri": uri})
    [(img, message)] = record.calls
    assert message is None and img.size == (30, 40)
    assert not path.exists()


@pytest.mark.parametrize("age", [3600, 0.5])
def test_scr_011_file_older_than_the_request_is_kept(portal, tmp_path, age):
    path = tmp_path / "Screenshot.png"
    uri = portal_png(path, (200, 100), (10, 20, 30, 40))
    changed = time.time() - age
    os.utime(path, (changed, changed))
    record = Recorder()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, record)
    request.start()
    request.finish(0, {"uri": uri})
    [(img, message)] = record.calls
    assert message is None and img.size == (30, 40)
    assert path.exists()


def test_scr_011_file_that_cannot_be_deleted_is_named_in_the_overlay(portal, monkeypatch, make_overlay, selectors, tmp_path):
    overlay = make_overlay()
    overlay._capture_screen()
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, selectors[-1].callback)
    path = tmp_path / "Screenshot.png"
    uri = portal_png(path, (200, 100), (10, 20, 30, 40))
    monkeypatch.setattr(app.os, "remove", refuse_remove)
    request.start()
    request.finish(0, {"uri": uri})
    if getattr(overlay, "analysis_thread", None) is not None:
        finish_analysis(overlay)
    assert path.exists()
    assert str(path) in overlay.text_display.toPlainText()


# --- 0007: an audio answer and an analysis that stream at the same time ---------------------------

both_orders = pytest.mark.parametrize("first, second", [(AudioAnswer, ScreenAnalysis), (ScreenAnalysis, AudioAnswer)],
                                      ids=["audio first", "analysis first"])
either_ends_first = pytest.mark.parametrize("ends_first", [0, 1], ids=["first ends first", "second ends first"])


@both_orders
@either_ends_first
def test_scr_006_parallel_answers_stay_apart(make_window, first, second, ends_first):
    window = make_window()
    window.show()
    with first(window, ["One ", "two ", "three."]) as one, second(window, ["Red ", "green ", "blue."]) as two:
        for stream in (one, two, one, two):
            stream.step()
        assert_entry(window, one.question, "One two ")
        assert_entry(window, two.question, "Red green ")
        (one, two)[ends_first].finish()
        (two, one)[ends_first].step()  # the other one still streams
        assert_entry(window, one.question, "One two three.")
        assert_entry(window, two.question, "Red green blue.")
    assert_entry(window, one.question, "One two three.")
    assert_entry(window, two.question, "Red green blue.")
    text = answer_view(window).toPlainText()
    for shown_once in (one.question, two.question, "three.", "blue."):
        assert text.count(shown_once) == 1


@both_orders
@either_ends_first
def test_scr_006_parallel_answers_are_rendered_under_their_own_heading(make_window, first, second, ends_first):
    window = make_window()
    window.show()
    view = answer_view(window)
    with first(window, ["**Bold one**\n\n```\none_a()\n", "one_b()\n", "```\n\n- item one"]) as one, \
            second(window, ["**Bold two**\n\n```\ntwo_a()\n", "two_b()\n", "```\n\n- item two"]) as two:
        for stream in (one, two, one, two):
            stream.step()
        (one, two)[ends_first].finish()
    text = view.toPlainText()
    assert "`" not in text and "*" not in text
    q_label, _ = answer_labels(window)
    entries = {entry.split("\n", 1)[0]: f"{entry}\n" for entry in f"\n{text}".split(f"\n{q_label}")[1:]}
    assert set(entries) == {one.question, two.question}
    for stream, name in ((one, "one"), (two, "two")):
        entry = entries[stream.question]
        assert f"Bold {name}" in entry
        assert f"\n{name}_a()\n{name}_b()\n" in entry
        assert f"\nitem {name}\n" in entry
        assert is_monospace(locate(view, f"{name}_a()"))
        assert is_monospace(locate(view, f"{name}_b()"))
        assert locate(view, f"item {name}").currentList() is not None
