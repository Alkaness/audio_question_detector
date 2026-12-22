import errno
import select
from types import SimpleNamespace

import pytest
from PIL import Image
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QFont, QMouseEvent, QTextListFormat
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QScrollArea

import audio_detector_gui as app
from fakes import (
    AudioAnswer, FakeProvider, ScreenAnalysis, answer_labels, answer_view, assert_entry, is_monospace, locate,
    make_worker, run_isolated,
)
from languages import get_language_names


@pytest.fixture
def start_sessions(make_test_window, make_overlay, monkeypatch):
    """Let settings windows start real session windows, without providers, audio devices, capture or hotkeys."""
    monkeypatch.setattr(app, "get_provider", lambda key, **kwargs: FakeProvider())
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", lambda self: ("mic", None, 16000))


def test_ui_001_double_press_within_threshold(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(app.time, "time", lambda: now[0])
    hits = []
    manager = app.HotkeyManager()
    manager.on_double_f1 = lambda: hits.append("f1")
    for t in (100.0, 100.3,   # double press: fires
              200.0, 200.5,   # too slow: nothing
              300.0):         # single press: nothing
        now[0] = t
        manager._trigger_key("f1")
    assert hits == ["f1"]


def test_ui_001_function_key_actions(make_overlay):
    overlay = make_overlay()
    expected = ["hide", "show", "kill", "copy", "toggle_interactive", "capture",
                "opacity_up", "opacity_down", "font_up", "font_down", "scroll_up", "scroll_down"]
    overlay.hotkey_manager.on_double_f9()
    QApplication.processEvents()  # the action runs in the GUI thread
    assert overlay.overlay_font_size == 18

    seen = []
    overlay.hotkey_action.disconnect()  # record the actions instead of running them
    overlay.hotkey_action.connect(lambda action: seen.append(action))
    for number in range(1, 13):
        getattr(overlay.hotkey_manager, f"on_double_f{number}")()
    assert seen == expected


def test_ui_002_confirm_dialog_paints():
    # Runs in its own process: before the fix, painting the dialog aborts the interpreter.
    result = run_isolated("""
        from PyQt5.QtWidgets import QApplication
        from modern_widgets import ModernConfirmDialog
        qt = QApplication([])
        ModernConfirmDialog("Clear History", "Are you sure?", "dark").grab()
        print("painted")
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "painted" in result.stdout


@pytest.mark.parametrize("answer, remaining", [(QDialog.Accepted, 0), (QDialog.Rejected, 1)])
def test_ui_002_clear_history_only_after_confirmation(monkeypatch, answer, remaining):
    app.HISTORY_FILE.write_text('{"question": "Q", "answer": "A"}\n', encoding="utf-8")
    window = app.HistoryWindow()
    monkeypatch.setattr(app.ModernConfirmDialog, "exec_", lambda self: answer)
    window.clear_history()
    assert window.count_label.text() == f"{remaining} entries"
    assert len(app.HistoryWindow().all_entries) == remaining


def test_ui_003_speech_and_answer_language_settings(make_config_window, start_sessions):
    window = make_config_window()
    speech = window.speech_lang_combo
    assert speech.currentData() == "Auto"
    assert [speech.itemData(i) for i in range(speech.count())] == ["Auto", *get_language_names()]
    assert not speech.isEditable() and window.lang_combo.isEditable()

    speech.setCurrentIndex(speech.findData("German"))
    window.lang_combo.setCurrentText("ukrainian")
    window.mode_combo.setCurrentIndex(0)
    window.launch_mode()
    assert window.session.language == "ukrainian" and window.session.speech_language == "German"
    saved = app.load_config()
    assert saved["language"] == "ukrainian" and saved["speech_language"] == "German"

    again = make_config_window()
    assert again.speech_lang_combo.currentData() == "German"
    assert again.lang_combo.currentText() == "ukrainian"


def test_prv_006_session_uses_the_models_from_the_settings_file(make_config_window, start_sessions, monkeypatch):
    models = {"groq": {"answer": "my-model"}}
    app.save_config({"models": models})
    requested = []
    monkeypatch.setattr(app, "get_provider",
                        lambda key, **kwargs: requested.append((key, kwargs.get("models"))) or FakeProvider())
    make_config_window().launch_mode()
    assert requested == [("groq", {"answer": "my-model"})] * 2  # for the transcription and for the answers
    assert app.load_config()["models"] == models  # starting a session saves the settings


@pytest.mark.parametrize("models", ["my-model", {"groq": "my-model"}])
def test_prv_006_wrong_shape_shows_an_error(make_config_window, monkeypatch, models):
    app.save_config({"models": models})
    monkeypatch.setitem(app.API_KEYS, "groq", "k")
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", lambda self: None)
    shown = []
    monkeypatch.setattr(app, "ModernDialog",
                        lambda title, *args: SimpleNamespace(exec_=lambda: shown.append(title)))
    make_config_window().launch_mode()
    assert shown == ["Provider Error"]


def test_ui_004_one_session_at_a_time(make_config_window, start_sessions):
    settings = make_config_window()
    settings._tray_launch(0)  # tray: Start Test Mode
    test_mode = settings.session
    test_mode.worker = worker = make_worker()
    worker.is_running = True

    settings._tray_launch(1)  # tray: Start Overlay Mode while Test Mode runs
    overlay = settings.session
    assert isinstance(overlay, app.OverlayWindow) and overlay.isVisible()
    assert not test_mode.isVisible() and not worker.is_running

    overlay.hotkey_manager._running = True
    stop = next(action for action in settings.tray_icon.contextMenu().actions() if action.text() == "Stop Session")
    stop.trigger()
    assert not overlay.isVisible() and not overlay.hotkey_manager._running
    assert settings.isVisible() and not settings.isMinimized()


@pytest.mark.parametrize("tray, option, hidden", [
    (False, True, False),  # no system tray, so the option cannot be used
    (True, False, False),  # a tray exists, but the user turned the icon off
    (True, True, True),    # the tray icon can bring the window back
])
def test_ui_005_settings_window_stays_reachable(make_config_window, start_sessions, monkeypatch, tray, option, hidden):
    monkeypatch.setattr(app.QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: tray))
    quits = []
    monkeypatch.setattr(app.ConfigWindow, "_quit_app", lambda self: quits.append(self))
    app.save_config({"minimize_to_tray": option})
    settings = make_config_window()
    assert settings.tray_toggle.isEnabled() is tray
    assert settings.tray_toggle.isChecked() is (tray and option)

    settings.show()
    settings._tray_launch(0)
    assert settings.isVisible() is not hidden
    assert settings.isMinimized() is not hidden
    settings.stop_session()
    assert settings.isVisible() and not settings.isMinimized()

    settings.close()
    assert quits == ([] if hidden else [settings])


@pytest.mark.parametrize("evdev, started", [(False, None), (True, False)], ids=["no hotkey library", "no readable keyboard"])
def test_ui_006_overlay_says_when_hotkeys_are_off(make_overlay, monkeypatch, evdev, started):
    monkeypatch.setattr(app, "EVDEV_AVAILABLE", evdev)
    monkeypatch.setattr(app, "PYNPUT_AVAILABLE", False)
    monkeypatch.setattr(app.HotkeyManager, "start", lambda self: started)
    notice = make_overlay().text_display.toPlainText()
    assert "hotkeys are off" in notice and "usermod -aG input" in notice and "Stop Session" in notice


def test_ui_006_no_notice_when_hotkeys_work(make_overlay):
    assert "hotkeys are off" not in make_overlay().text_display.toPlainText()


def test_ui_006_no_readable_keyboard_means_no_hotkeys(monkeypatch):
    monkeypatch.setattr(app, "IS_LINUX", True)
    monkeypatch.setattr(app, "EVDEV_AVAILABLE", True)
    monkeypatch.setattr(app.HotkeyManager, "_find_keyboards", lambda self: [])
    manager = app.HotkeyManager()
    assert manager.start() is False and manager._thread is None


def test_ui_007_unplugged_keyboard_is_dropped(monkeypatch):
    codes = {f"KEY_F{n}": 58 + n for n in range(1, 13)}
    monkeypatch.setattr(app, "ecodes", SimpleNamespace(EV_KEY=1, **codes), raising=False)

    class Keyboard:
        def __init__(self, events):
            self.events = events  # None: unplugged

        def read(self):
            if self.events is None:
                raise OSError(errno.ENODEV, "No such device")
            yield from self.events
            self.events = []

    unplugged = Keyboard(None)
    working = Keyboard([SimpleNamespace(type=1, value=1, code=codes["KEY_F1"])])
    manager = app.HotkeyManager()
    pressed, polls = [], []
    monkeypatch.setattr(manager, "_trigger_key", pressed.append)

    def fake_select(readable, writable, failed, timeout):
        polls.append(list(readable))
        manager._running = len(polls) < 3
        return list(readable), [], []

    monkeypatch.setattr(select, "select", fake_select)
    manager._running = True
    manager._listen_loop_evdev([unplugged, working])
    assert polls[1] == [working]
    assert pressed == ["f1"]


def test_ui_008_interview_type_is_remembered(make_config_window, start_sessions):
    window = make_config_window()
    window.interview_mode_combo.setCurrentText("Non-Coding")
    window.launch_mode()
    assert window.session.interview_mode == "non_coding"
    assert app.load_config()["interview_mode"] == "non_coding"
    assert make_config_window().interview_mode_combo.currentText() == "Non-Coding"


@pytest.mark.parametrize("current, tag, offered", [
    ("2.0.0", "v2.0.1", ["2.0.1"]),
    ("2.9.0", "v2.10.0", ["2.10.0"]),
    ("2.0.0", "v2.0.0", []),
    ("2.0.0", "v1.3.0", []),
    ("2.0.0", "nightly", []),
])
def test_ui_009_update_offered_only_for_a_higher_version(monkeypatch, current, tag, offered):
    response = SimpleNamespace(status_code=200, json=lambda: {"tag_name": tag})
    monkeypatch.setattr(app, "APP_VERSION", current)
    monkeypatch.setattr(app, "requests", SimpleNamespace(get=lambda url, timeout: response))
    # Run the background check in this thread
    monkeypatch.setattr(app, "threading", SimpleNamespace(Thread=lambda target, daemon: SimpleNamespace(start=target)))
    emitted = []
    app.ConfigWindow.check_for_updates(SimpleNamespace(update_available=SimpleNamespace(emit=emitted.append)))
    assert emitted == offered


def test_ui_010_transcript_line_shows_plain_text(make_overlay):
    overlay = make_overlay()
    overlay.on_transcription("What's <b>new</b> & why?", True)
    assert overlay.transcript_label.text() == "❓ What's <b>new</b> & why?"
    assert overlay.transcript_label.textFormat() == Qt.PlainText


def test_ui_011_area_selection_saves_screen_coordinates(make_config_window, monkeypatch):
    monkeypatch.setattr(app, "ModernDialog", lambda *args: SimpleNamespace(exec_=lambda: None))
    settings = make_config_window()
    selector = app.AreaSelectionWindow(settings)
    selector.show()
    selector.move(30, 40)  # as on a primary screen that does not start at (0, 0)
    QTest.mousePress(selector, Qt.LeftButton, pos=QPoint(10, 10))
    QTest.mouseRelease(selector, Qt.LeftButton, pos=QPoint(10, 10))  # a click: too small
    assert selector.isVisible() and settings.config["overlay_geometry"] is None
    QTest.mousePress(selector, Qt.LeftButton, pos=QPoint(10, 10))
    selector.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(209, 159), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    QTest.mouseRelease(selector, Qt.LeftButton, pos=QPoint(209, 159))
    assert not selector.isVisible()
    assert app.load_config()["overlay_geometry"] == [40, 50, 200, 150]


@pytest.mark.parametrize("saved, expected", [
    ([10, 20, 400, 300], QRect(10, 20, 400, 300)),
    ([10, 20, 0, 0], None),
    ([5000, 5000, 400, 300], None),
    ("garbage", None),
], ids=["usable", "empty", "off-screen", "malformed"])
def test_ui_011_overlay_uses_the_saved_area_only_if_usable(make_overlay, saved, expected):
    overlay = make_overlay(config={"overlay_geometry": saved})
    assert overlay.geometry() == (expected or app.QApplication.primaryScreen().geometry())


def test_ui_012_settings_window_fits_the_screen(make_config_window):
    window = make_config_window()
    window.show()
    assert app.QApplication.primaryScreen().availableGeometry().contains(window.frameGeometry())
    scroll = window.findChild(QScrollArea)
    assert scroll.widget() is window.settings_card
    assert window.settings_card.width() == scroll.viewport().width()  # no sideways scrolling


def test_ui_012_settings_window_shows_all_settings_on_a_tall_screen(make_config_window, monkeypatch):
    tall_screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1920, 1400))
    monkeypatch.setattr(app.QApplication, "primaryScreen", staticmethod(lambda: tall_screen))
    window = make_config_window()
    window.show()
    app.QApplication.processEvents()  # the layout requests that Qt handles before the first paint
    assert not window.findChild(QScrollArea).verticalScrollBar().isVisible()


def start_session_with(settings, device):
    """Choose `device` in the settings window, then start and end a session, which saves the choice."""
    settings.source_combo.setCurrentIndex(settings.source_combo.findData(device))
    assert settings.source_combo.currentData() == device
    settings.launch_mode()
    settings.session.close()


def test_ui_017_saved_linux_source_is_selected_after_reordering(make_config_window, start_sessions, connect_sources):
    # The same description everywhere, so only the PulseAudio name tells the sources apart.
    first, second, third = [(f"alsa_input.usb-{n}.mono", "USB Audio Device") for n in (1, 2, 3)]
    connect_sources("LINUX", first, second, third)
    start_session_with(make_config_window(), second[0])
    connect_sources("LINUX", third, first, second)
    combo = make_config_window().source_combo
    assert combo.currentData() == second[0]
    assert combo.toolTip() == combo.currentText()  # the closed list can cut the name
    assert app.load_config()["source_name"] == second[0]


@pytest.mark.parametrize("platform, api", [("WINDOWS", "Windows WASAPI"), ("MACOS", "Core Audio")])
def test_ui_017_saved_device_is_selected_under_its_new_index(make_config_window, start_sessions, connect_sources,
                                                             platform, api):
    line, mic, array = [(name, api, 1) for name in ("Line In", "Microphone", "Microphone Array")]
    connect_sources(platform, line, mic, array)
    start_session_with(make_config_window(), 1)
    connect_sources(platform, array, line, mic)
    combo = make_config_window().source_combo
    assert (combo.currentText(), combo.currentData()) == ("Microphone", 2)


def test_ui_017_host_api_tells_devices_with_the_same_name_apart(make_config_window, start_sessions, connect_sources):
    core, jack, line = ("Microphone", "Core Audio", 1), ("Microphone", "JACK", 1), ("Line In", "Core Audio", 1)
    connect_sources("MACOS", core, jack)
    start_session_with(make_config_window(), 1)
    connect_sources("MACOS", line, core, jack)
    assert make_config_window().source_combo.currentData() == 2


def test_ui_017_start_without_any_source_keeps_the_saved_one(make_config_window, start_sessions, connect_sources,
                                                             monkeypatch):
    app.save_config({"source_name": "alsa_input.usb-1.mono"})
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", lambda self: None)
    connect_sources("LINUX")
    make_config_window().launch_mode()
    assert app.load_config()["source_name"] == "alsa_input.usb-1.mono"


def test_ui_017_first_source_when_the_saved_linux_source_is_gone(make_config_window, start_sessions, connect_sources):
    monitor = ("alsa_output.pci.monitor", "Monitor of Built-in Audio")
    builtin, usb = ("alsa_input.pci.stereo", "Built-in Audio"), ("alsa_input.usb-1.mono", "USB Audio Device")
    connect_sources("LINUX", monitor, builtin, usb)
    start_session_with(make_config_window(), usb[0])
    connect_sources("LINUX", monitor, builtin)
    assert make_config_window().source_combo.currentData() == monitor[0]


@pytest.mark.parametrize("platform, api", [("WINDOWS", "Windows WASAPI"), ("MACOS", "Core Audio")])
def test_ui_017_first_source_when_the_saved_device_is_gone(make_config_window, start_sessions, connect_sources,
                                                           platform, api):
    line, mic, array = [(name, api, 1) for name in ("Line In", "Microphone", "Microphone Array")]
    connect_sources(platform, line, mic, array)
    start_session_with(make_config_window(), 1)
    connect_sources(platform, line, array)
    assert make_config_window().source_combo.currentText() == "Line In"


def test_ui_017_display_name_saved_by_an_older_version_selects_the_first_source(make_config_window, connect_sources):
    app.save_config({"source_name": "Microphone"})
    connect_sources("WINDOWS", ("Line In", "Windows WASAPI", 1), ("Microphone", "Windows WASAPI", 1))
    assert make_config_window().source_combo.currentText() == "Line In"


def answer_lines(overlay):
    return overlay.text_display.toPlainText().splitlines()


def test_ui_020_answer_streaming_while_hidden_continues_under_its_question(make_overlay):
    # Slots are called directly: through a queued signal, today's AttributeError aborts the process.
    overlay = make_overlay()
    overlay.show()
    overlay._go_silent()
    overlay.on_answer_start("What is a heap?")
    overlay.on_answer_token("A tree ")
    overlay._restore()
    overlay.on_answer_token("with order.")
    overlay.on_answer_done("What is a heap?", "A tree with order.")
    assert overlay.isVisible()
    assert answer_lines(overlay)[-2:] == ["Q: What is a heap?", "A: A tree with order."]


def test_ui_020_answer_finished_while_hidden_shows_after_restore(make_overlay):
    overlay = make_overlay()
    overlay.show()
    overlay._go_silent()
    overlay.on_answer_start("What is a heap?")
    overlay.on_answer_token("A tree ")
    overlay.on_answer_token("with order.")
    overlay.on_answer_done("What is a heap?", "A tree with order.")
    overlay._restore()
    assert overlay.isVisible()
    assert answer_lines(overlay)[-2:] == ["Q: What is a heap?", "A: A tree with order."]


def test_ui_020_second_answer_after_restore_is_not_appended_to_the_first(make_overlay):
    overlay = make_overlay()
    overlay.show()
    overlay.on_answer_start("First?")
    overlay.on_answer_token("Answer one.")
    overlay.on_answer_done("First?", "Answer one.")
    overlay._go_silent()
    overlay.on_answer_start("Second?")
    overlay.on_answer_token("Answer ")
    overlay._restore()
    overlay.on_answer_token("two.")
    overlay.on_answer_done("Second?", "Answer two.")
    assert answer_lines(overlay)[-4:] == ["Q: First?", "A: Answer one.", "Q: Second?", "A: Answer two."]


def test_ui_020_error_while_hidden_shows_after_restore(make_overlay):
    overlay = make_overlay()
    overlay.show()
    overlay._go_silent()
    overlay.log_message("Groq request failed: 401", "error")
    overlay._restore()
    assert overlay.isVisible()
    assert "Groq request failed: 401" in overlay.text_display.toPlainText()


def test_ui_021_click_through_keeps_a_hidden_overlay_hidden(make_overlay):
    overlay = make_overlay()
    overlay.show()
    was_interactive = overlay.is_interactive
    overlay._go_silent()
    overlay._toggle_interactivity()
    assert not overlay.isVisible()
    assert overlay.is_interactive != was_interactive
    overlay._restore()
    assert overlay.isVisible()
    click_through = bool(overlay.windowFlags() & Qt.WindowTransparentForInput)
    assert click_through == (not overlay.is_interactive)


def test_late_answer_keeps_the_stream_error_status(make_test_window):
    # Answers can finish after the audio stream failed (CAP-010); the status keeps saying so.
    window = make_test_window()
    window.worker = make_worker()  # not running, as after a stream failure
    window.on_worker_stopped("error")
    window.on_answer_start("What is Kafka?")
    window.on_answer_done("What is Kafka?", "A log.")
    assert window.status_label.text() == "Error / Stopped"


# --- 0007: Markdown, font size, bounded overlay, messages during an answer ------------------------

MARKDOWN = """# Heap overview

Use a **binary heap** with *lazy deletion* and `heapq.heappush` on a List<int> or <b>raw tag</b> here.

- push item
- pop item

1. build first
2. drain second

```python
def top(heap):
    if heap:

        return List<int>(heap)
```

Closing words."""
CODE_LINES = ["def top(heap):", "    if heap:", "", "        return List<int>(heap)"]

PLAIN = (False, False, 0)


@pytest.fixture(params=["overlay", "test_mode"])
def make_window(request, make_overlay, make_test_window):
    return make_overlay if request.param == "overlay" else make_test_window


both_streams = pytest.mark.parametrize("stream", [AudioAnswer, ScreenAnalysis], ids=["audio", "analysis"])


def chunks(text, size=7):
    """Tokens that split the Markdown markers, as a model's tokens can."""
    return [text[i:i + size] for i in range(0, len(text), size)]


def show_answer(window, stream, text, **kwargs):
    with stream(window, chunks(text), **kwargs):
        pass


def structure(cursor):
    """(list item, monospace, heading level) of the located text."""
    return cursor.currentList() is not None, is_monospace(cursor), cursor.blockFormat().headingLevel()


def shown_size(view, text):
    """The pixel size the layout really uses to draw `text`."""
    cursor = locate(view, text)
    view.document().size()  # finish the layout
    block = cursor.block()
    runs = block.layout().glyphRuns(cursor.selectionStart() - block.position(), len(text))
    font = runs[0].rawFont()
    size = font.pixelSize()
    if size < 0 and font.isValid() and not font.familyName():
        # Without any font (Windows offscreen), Qt draws boxes as high as the font size and reports no pixel size
        size = font.ascent()
    assert size > 0, f"Qt reports no drawn size for {text!r}: {size}"
    return size


@both_streams
def test_ui_014_finished_answer_is_rendered_from_markdown(make_window, stream):
    window = make_window()
    window.show()
    show_answer(window, stream, MARKDOWN)
    view = answer_view(window)
    text = view.toPlainText()
    lines = text.splitlines()

    assert "`" not in text and "*" not in text
    assert "Heap overview" in lines or answer_labels(window)[1] + "Heap overview" in lines
    for line in ("push item", "pop item", "build first", "drain second", "Closing words."):
        assert line in lines
    assert shown_size(view, "Heap overview") > shown_size(view, "Closing words.")

    assert locate(view, "push item").currentList().format().style() == QTextListFormat.ListDisc
    assert locate(view, "pop item").currentList().format().style() == QTextListFormat.ListDisc
    assert locate(view, "build first").currentList().format().style() == QTextListFormat.ListDecimal
    assert locate(view, "drain second").currentList().format().style() == QTextListFormat.ListDecimal
    assert locate(view, "Closing words.").currentList() is None

    assert locate(view, "binary heap").charFormat().fontWeight() >= QFont.Bold
    assert locate(view, "lazy deletion").charFormat().fontItalic()
    assert is_monospace(locate(view, "heapq.heappush"))
    for normal in ("Use a ", "Closing words."):
        body = locate(view, normal).charFormat()
        assert body.fontWeight() < QFont.Bold and not body.fontItalic() and not is_monospace(locate(view, normal))

    assert "\n".join(["", *CODE_LINES, ""]) in text
    for line in filter(None, CODE_LINES):
        assert is_monospace(locate(view, line))

    # HTML shows as text
    assert "on a List<int> or <b>raw tag</b> here." in text
    assert locate(view, "raw tag").charFormat().fontWeight() < QFont.Bold


@both_streams
def test_ui_014_html_block_shows_as_text(make_window, stream):
    window = make_window()
    window.show()
    show_answer(window, stream, "**Page:**\n\n<div>first cell</div>\n\n<table><tr><td>second</td></tr></table>")
    text = answer_view(window).toPlainText()
    assert "Page:" in text and "**" not in text
    assert "<div>first cell</div>" in text and "<table><tr><td>second</td></tr></table>" in text


def test_ui_014_renders_the_streamed_text_not_the_final_argument(make_window):
    window = make_window()
    window.show()
    window.on_answer_start("What is a heap?")
    for token in ("A **stream", "ed** tree."):
        window.on_answer_token(token)
    window.on_answer_done("What is a heap?", "Something else.")
    assert_entry(window, "What is a heap?", "A streamed tree.")
    assert locate(answer_view(window), "streamed").charFormat().fontWeight() >= QFont.Bold
    assert "Something else." not in answer_view(window).toPlainText()


def shown_lines(window, markdown):
    """The lines of `markdown` as shown, each list item with its number or `*`."""
    window.show()
    show_answer(window, AudioAnswer, f"Opening.\n\n{markdown}")
    lines = []
    block = locate(answer_view(window), "Opening.").block().next()
    while block.isValid():
        items = block.textList()
        marker = "" if items is None else "* " if items.format().style() == QTextListFormat.ListDisc else f"{items.itemText(block)} "
        lines += (marker + block.text()).split("\u2028")
        block = block.next()
    return [line for line in lines if line]


@pytest.mark.parametrize("markdown, expected", [
    ("Time: O(n)\nSpace: **O(1):**\nEdge case: none", ["Time: O(n)", "Space: O(1):", "Edge case: none"]),
    ("- one\n  more\n- two  \n  more", ["* one", "more", "* two", "more"]),
    ("Title\n---\nText\n\n---\n\n| a | b |\n|---|---|\n| 1 | 2 |", ["Title", "Text", "a", "b", "1", "2"]),
    ("```\na = 1\n\nb = 2\n```", ["a = 1", "b = 2"]),
    ("## Closed ##\nSee [docs][1]\n\n[1]: http://localhost/", ["Closed", "See docs"]),
], ids=["paragraph", "list", "heading, rule and table", "code", "closed heading and link target"])
def test_ui_014_single_line_breaks_are_kept(make_window, markdown, expected):
    assert shown_lines(make_window(), markdown) == expected


@pytest.mark.parametrize("markdown, expected", [
    ("1. one\n2. two\n\n```\n1. code\n```\n\n3. **three**\n4. four", ["1. one", "2. two", "1. code", "3. three", "4. four"]),
    ("1. one\n\nText.\n\n2. two\n\n    - nested\n\n3. three", ["1. one", "Text.", "2. two", "* nested", "3. three"]),
    ("1. one\n\n   ```\n   code\n   ```\n\n2. two", ["1. one", "code", "2. two"]),
], ids=["code between", "text between", "code inside an item"])
def test_ui_014_numbers_continue_after_an_interruption(make_window, markdown, expected):
    assert shown_lines(make_window(), markdown) == expected


def test_ui_014_heading_with_code_keeps_its_size(make_window):
    window = make_window()
    window.show()
    show_answer(window, AudioAnswer, "Text.\n\n## Use `heapq` here")
    view = answer_view(window)
    assert shown_size(view, "Use") == shown_size(view, "here") > shown_size(view, "Text.")
    assert shown_size(view, "heapq") > shown_size(view, "Text.")
    assert is_monospace(locate(view, "heapq")) and not is_monospace(locate(view, "here"))


@pytest.mark.parametrize("partial", ["```python\ndef top():", "1. Step:\n\n   ```python\n   def top():", "Use ``` here.\n\n~~~\ndef top():"],
                         ids=["code block", "inside an item", "tildes"])
def test_ui_014_error_after_an_open_code_block_is_not_code(make_window, partial):
    window = make_window()
    window.show()
    with ScreenAnalysis(window, [partial], error=RuntimeError("connection lost")):
        pass
    view = answer_view(window)
    assert is_monospace(locate(view, "def top():")) and not is_monospace(locate(view, "connection lost"))
    assert "~~~" not in view.toPlainText() and "```python" not in view.toPlainText()


def test_ui_014_analysis_that_fails_midway_keeps_its_partial_text(make_window):
    window = make_window()
    window.show()
    with ScreenAnalysis(window, ["Use a **bin", "ary heap** here."], error=RuntimeError("connection lost")):
        pass
    view = answer_view(window)
    text = view.toPlainText()
    assert "Use a binary heap here." in text
    assert locate(view, "binary heap").charFormat().fontWeight() >= QFont.Bold
    assert text.count("connection lost") == 1


@both_streams
def test_ui_014_copy_keeps_the_markdown_source(make_overlay, stream):
    overlay = make_overlay()
    overlay.show()
    show_answer(overlay, stream, MARKDOWN)
    assert "**" not in overlay.text_display.toPlainText()
    overlay._copy_to_clipboard()
    assert QApplication.clipboard().text() == MARKDOWN


@pytest.mark.parametrize("ending, last_line", [
    ("Steps:\n\n- one\n- last item", "last item"),
    ("Code:\n\n```python\nlast_line()\n```", "last_line()"),
    ("Text.\n\n## Last heading", "Last heading"),
], ids=["list", "code block", "heading"])
@both_streams
def test_ui_014_next_question_does_not_continue_the_formatting(make_window, stream, ending, last_line):
    window = make_window()
    window.show()
    view = answer_view(window)
    q_label, _ = answer_labels(window)
    show_answer(window, AudioAnswer, "Opening words.", question="Opening?")
    show_answer(window, stream, ending)
    assert structure(locate(view, last_line)) != PLAIN  # rendered

    show_answer(window, AudioAnswer, "Plain words.", question="Following?")
    assert_entry(window, "Following?", "Plain words.")
    for text in (f"{q_label}Following?", "Plain words."):
        assert structure(locate(view, text)) == PLAIN
    assert shown_size(view, "Following?") == shown_size(view, "Opening?")
    assert shown_size(view, "Plain words.") == shown_size(view, "Opening words.")


@pytest.mark.parametrize("ending, last_line", [
    ("Steps:\n\n- one\n- last item", "last item"),
    ("Code:\n\n```python\nlast_line()\n```", "last_line()"),
], ids=["list", "code block"])
def test_ui_014_message_after_an_answer_does_not_continue_the_formatting(make_overlay, ending, last_line):
    overlay = make_overlay()
    overlay.show()
    view = overlay.text_display
    show_answer(overlay, AudioAnswer, ending)
    overlay.log_message("Groq request failed: 401", "error")
    overlay._change_opacity(-0.1)
    assert structure(locate(view, last_line)) != PLAIN  # rendered
    assert last_line in answer_lines(overlay)
    for message in ("Groq request failed: 401", "Opacity"):
        assert structure(locate(view, message)) == PLAIN


SIZED = ("Heap overview", "Use a ", "binary heap", "lazy deletion", "heapq.heappush", "push item", "drain second",
         "def top(heap):", "return List", "Closing words.")


@both_streams
def test_ui_015_finished_answer_follows_the_font_size(make_overlay, stream):
    overlay = make_overlay(config={"font_size": 16})
    overlay.show()
    view = overlay.text_display
    show_answer(overlay, stream, MARKDOWN)
    show_answer(overlay, AudioAnswer, "Newest words.", question="Newest?")
    before = {text: shown_size(view, text) for text in SIZED}
    assert before["Closing words."] == 16

    for delta, expected in ((2, 26), (-2, 16)):  # F9, then F10
        for _ in range(5):
            overlay._change_font_size(delta)
        assert shown_size(view, "Closing words.") == shown_size(view, "Newest words.") == expected
        for text in SIZED:  # code and headings in proportion
            assert shown_size(view, text) == pytest.approx(before[text] * expected / 16, abs=1), text
    assert shown_size(view, "Heap overview") > 16
    assert is_monospace(locate(view, "def top(heap):")) and is_monospace(locate(view, "heapq.heappush"))


@both_streams
def test_ui_015_streaming_answer_follows_the_font_size(make_overlay, stream):
    overlay = make_overlay(config={"font_size": 16})
    overlay.show()
    view = overlay.text_display
    with stream(overlay, ["Before words ", "after words\n\n```\n", "code_line()\n```"]) as answer:
        answer.step()
        for _ in range(5):
            overlay._change_font_size(2)
        assert shown_size(view, "Before words") == 26
        answer.step()
        assert shown_size(view, "after words") == 26
    assert shown_size(view, "Before words") == shown_size(view, "after words") == 26
    assert is_monospace(locate(view, "code_line()"))


def test_ui_015_later_answers_use_the_new_size_and_follow_the_next_change(make_overlay):
    overlay = make_overlay(config={"font_size": 16})
    overlay.show()
    view = overlay.text_display
    overlay._change_font_size(2)
    show_answer(overlay, AudioAnswer, "Later words with `later_code()`.")
    assert shown_size(view, "Later words") == 18
    code = shown_size(view, "later_code()")
    for _ in range(4):
        overlay._change_font_size(2)
    assert shown_size(view, "Later words") == 26
    assert shown_size(view, "later_code()") == pytest.approx(code * 26 / 18, abs=1)


def questions_shown(overlay):
    return [line[len("Q: "):] for line in answer_lines(overlay) if line.startswith("Q: ")]


def long_answer(number):
    return "\n\n".join(f"answer {number} paragraph {part} end" for part in range(12))


def test_ui_016_keeps_the_latest_50_long_answers_whole(make_overlay):
    overlay = make_overlay()
    overlay.show()
    for number in range(1, 54):
        with AudioAnswer(overlay, [long_answer(number)], question=f"Question {number}?"):
            pass
    assert questions_shown(overlay) == [f"Question {number}?" for number in range(4, 54)]
    assert answer_lines(overlay)[0] == "Q: Question 4?"
    text = overlay.text_display.toPlainText()
    for number in range(1, 54):
        for part in range(12):
            assert (f"answer {number} paragraph {part} end" in text) == (number >= 4)


def test_ui_016_counts_audio_answers_and_analyses_alike(make_overlay):
    overlay = make_overlay()
    overlay.show()
    analysis = "[Screenshot Analysis]"
    show_answer(overlay, ScreenAnalysis, "Old analysis.")
    for number in range(1, 50):
        show_answer(overlay, AudioAnswer, f"Answer {number}.", question=f"Question {number}?")
    audio = [f"Question {number}?" for number in range(1, 50)]
    assert questions_shown(overlay) == [analysis, *audio]

    show_answer(overlay, ScreenAnalysis, "New analysis.")  # removes the oldest analysis
    assert questions_shown(overlay) == [*audio, analysis]
    assert "Old analysis." not in overlay.text_display.toPlainText()

    show_answer(overlay, ScreenAnalysis, "Newest analysis.")  # removes the oldest audio answer
    assert questions_shown(overlay) == [*audio[1:], analysis, analysis]
    assert answer_lines(overlay)[:2] == ["Q: Question 2?", "A: Answer 2."]


def test_ui_016_removes_the_messages_before_the_next_question(make_overlay):
    overlay = make_overlay()
    overlay.show()
    show_answer(overlay, AudioAnswer, "Answer 1.", question="Question 1?")
    overlay.log_message("first failure", "error")
    overlay._change_opacity(-0.1)
    show_answer(overlay, AudioAnswer, "Answer 2.", question="Question 2?")
    overlay.log_message("second failure", "error")
    for number in range(3, 51):
        show_answer(overlay, AudioAnswer, f"Answer {number}.", question=f"Question {number}?")
    text = overlay.text_display.toPlainText()
    assert "Q: Question 1?" in text and "first failure" in text and "Opacity" in text

    show_answer(overlay, AudioAnswer, "Answer 51.", question="Question 51?")
    lines = answer_lines(overlay)
    assert lines[:2] == ["Q: Question 2?", "A: Answer 2."]
    assert "second failure" in lines[2] and lines[3] == "Q: Question 3?"
    text = overlay.text_display.toPlainText()
    assert "first failure" not in text and "Opacity" not in text


def test_ui_016_removed_audio_answer_stops_showing_its_tokens(make_overlay):
    overlay = make_overlay()
    overlay.show()
    with AudioAnswer(overlay, ["Early ", "late ", "words."], question="Removed?") as removed:
        removed.step()
        for number in range(1, 51):
            show_answer(overlay, ScreenAnalysis, f"Analysis {number}.")
        shown = overlay.text_display.toPlainText()
        assert "Removed?" not in shown and "Early" not in shown
        assert "Analysis 1." in shown and "Analysis 50." in shown
        removed.step()
        assert overlay.text_display.toPlainText() == shown
    assert overlay.text_display.toPlainText() == shown


def test_ui_016_removed_analysis_stops_showing_its_tokens():
    # Runs in its own process: the tokens arrive through queued signals, where an exception aborts the interpreter.
    result = run_isolated("""
        import sys
        sys.path.insert(0, "tests")
        from PyQt5.QtWidgets import QApplication
        import audio_detector_gui as app
        from fakes import AudioAnswer, FakeConfigWindow, ScreenAnalysis

        qt = QApplication([])
        app.SETPROCTITLE_AVAILABLE = False
        app.EVDEV_AVAILABLE = True
        app.HotkeyManager.start = lambda self: True
        app.OverlayWindow.setup_stealth = lambda self: None
        app.OverlayWindow.start_detection = lambda self: None

        overlay = app.OverlayWindow(None, 16000, FakeConfigWindow())
        overlay.show()
        with ScreenAnalysis(overlay, ["Early ", "late ", "words."]) as removed:
            removed.step()
            for number in range(1, 51):
                with AudioAnswer(overlay, [f"Answer {number}."], question=f"Question {number}?"):
                    pass
            shown = overlay.text_display.toPlainText()
            gone = "Early" not in shown and "[Screenshot Analysis]" not in shown
            kept = "Answer 1." in shown and "Answer 50." in shown
            print("REMOVED WHOLE" if gone and kept else "NOT REMOVED WHOLE")
            removed.step()
            print("SAME WHILE STREAMING" if overlay.text_display.toPlainText() == shown else "CHANGED WHILE STREAMING")
        print("SAME AT THE END" if overlay.text_display.toPlainText() == shown else "CHANGED AT THE END", flush=True)
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.splitlines()[-3:] == ["REMOVED WHOLE", "SAME WHILE STREAMING", "SAME AT THE END"]


def show_error(overlay):
    overlay.log_message("Groq request failed: 401", "error")


def capture_without_vision(overlay):
    overlay.answer_provider = FakeProvider(vision=False)
    overlay._capture_screen()


def capture_black_screen(overlay):
    overlay._launch_selector_overlay(FakeProvider())
    overlay.selector.callback(Image.new("RGB", (40, 30), "black"))


@pytest.mark.parametrize("show_message, message", [
    (show_error, "Groq request failed: 401"),
    (lambda overlay: overlay._change_font_size(2), "Font size"),
    (lambda overlay: overlay._change_opacity(-0.1), "Opacity"),
    (lambda overlay: overlay._copy_to_clipboard(), "No answer to copy yet"),
    (lambda overlay: overlay._toggle_interactivity(), "Interactive Mode"),
    (capture_without_vision, "Vision provider not available"),
    (capture_black_screen, "screenshot is black"),
], ids=["error", "font size", "opacity", "nothing to copy", "click-through", "no vision", "black capture"])
@both_streams
def test_ui_022_message_stays_outside_a_streaming_answer(make_overlay, monkeypatch, stream, show_message, message):
    monkeypatch.setattr(app, "ScreenSelector", lambda callback: SimpleNamespace(callback=callback, show=lambda: None))
    overlay = make_overlay()
    overlay.show()
    with stream(overlay, ["First half, ", "second half, ", "the end."]) as answer:
        answer.step()
        show_message(overlay)
        assert message in overlay.text_display.toPlainText()
        answer.step()
        assert_entry(overlay, answer.question, "First half, second half, ")
    assert_entry(overlay, answer.question, "First half, second half, the end.")
    assert overlay.text_display.toPlainText().count(message) == 1


@both_streams
def test_ui_022_copy_notice_stays_outside_the_next_answer(make_overlay, stream):
    overlay = make_overlay()
    overlay.show()
    show_answer(overlay, AudioAnswer, "Earlier words.", question="Earlier?")
    with stream(overlay, ["First half, ", "second half."]) as answer:
        answer.step()
        overlay._copy_to_clipboard()
    assert_entry(overlay, "Earlier?", "Earlier words.")
    assert_entry(overlay, answer.question, "First half, second half.")
    assert overlay.text_display.toPlainText().count("Answer copied to clipboard") == 1


@both_streams
def test_ui_022_message_does_not_break_a_code_block(make_overlay, stream):
    overlay = make_overlay()
    overlay.show()
    view = overlay.text_display
    with stream(overlay, ["Code:\n\n```python\nfirst = 1\n", "second = 2\n", "third = 3\n```"]) as answer:
        answer.step()
        show_error(overlay)
        answer.step()
        overlay._change_opacity(-0.1)
    text = view.toPlainText()
    assert "\nfirst = 1\nsecond = 2\nthird = 3" in text
    assert "`" not in text
    for line in ("first = 1", "second = 2", "third = 3"):
        assert is_monospace(locate(view, line))
    for message in ("Groq request failed: 401", "Opacity"):
        assert text.count(message) == 1
        assert structure(locate(view, message)) == PLAIN


def test_ui_022_message_stays_outside_two_parallel_answers(make_overlay):
    overlay = make_overlay()
    overlay.show()
    with AudioAnswer(overlay, ["A tree ", "with order."]) as audio, ScreenAnalysis(overlay, ["Use two ", "pointers."]) as analysis:
        audio.step()
        analysis.step()
        show_error(overlay)
    assert_entry(overlay, audio.question, "A tree with order.")
    assert_entry(overlay, analysis.question, "Use two pointers.")
    assert overlay.text_display.toPlainText().count("Groq request failed: 401") == 1
