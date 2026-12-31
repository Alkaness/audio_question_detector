import errno
import select
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QScrollArea

import audio_detector_gui as app
from fakes import FakeProvider, make_worker, run_isolated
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
