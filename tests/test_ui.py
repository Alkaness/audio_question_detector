import contextlib
import errno
import select
import threading
from types import SimpleNamespace

import pytest
from PIL import Image
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QTimer, QUrl
from PyQt5.QtGui import QFont, QMouseEvent, QTextListFormat, QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QScrollArea, QStyle, QStyleOptionComboBox

import audio_detector_gui as app
from fakes import (
    AudioAnswer, FakeProvider, Pactl, ScreenAnalysis, answer_labels, answer_view, assert_entry, is_monospace, locate,
    make_worker, run_isolated,
)
from languages import get_language_names


# UI-001: the default key of each overlay action
DEFAULT_HOTKEYS = {
    "hide": "F1", "show": "F2", "kill": "F3", "copy": "F4", "toggle_interactive": "F5", "capture": "F6",
    "opacity_up": "F7", "opacity_down": "F8", "font_up": "F9", "font_down": "F10",
    "scroll_up": "F11", "scroll_down": "F12",
}
# UI-013: every key the settings offer -> its name in evdev and in pynput
OFFERED_KEYS = {
    **{f"F{n}": (f"KEY_F{n}", f"f{n}") for n in range(1, 13)},
    "Insert": ("KEY_INSERT", "insert"),
    "Home": ("KEY_HOME", "home"),
    "End": ("KEY_END", "end"),
    "Page Up": ("KEY_PAGEUP", "page_up"),
    "Page Down": ("KEY_PAGEDOWN", "page_down"),
    "Pause": ("KEY_PAUSE", "pause"),
    "Scroll Lock": ("KEY_SCROLLLOCK", "scroll_lock"),
}
EVDEV_CODES = {evdev_name: code for code, (evdev_name, _) in enumerate(OFFERED_KEYS.values(), start=100)}


class FakeKeyboard:
    """An evdev keyboard that delivers `events` (code, value) once; None means unplugged."""

    def __init__(self, events):
        self.events = events

    def read(self):
        if self.events is None:
            raise OSError(errno.ENODEV, "No such device")
        yield from [SimpleNamespace(type=1, value=value, code=code) for code, value in self.events]
        self.events = []


def listen_evdev(monkeypatch, manager, keyboards):
    """Run the evdev loop for three polls. Returns the keyboards that each poll watched."""
    monkeypatch.setattr(app, "ecodes", SimpleNamespace(EV_KEY=1, **EVDEV_CODES), raising=False)
    polls = []

    def fake_select(readable, writable, failed, timeout):
        polls.append(list(readable))
        manager._running = len(polls) < 3
        return list(readable), [], []

    monkeypatch.setattr(select, "select", fake_select)
    manager._running = True
    manager._listen_loop_evdev(keyboards)
    return polls


class FakeListener:
    """Stands in for pynput's Listener. The test calls on_press and on_release as pynput would."""

    def __init__(self, on_press=None, on_release=None, **kwargs):
        self.on_press = on_press
        self.on_release = on_release

    def start(self):
        pass

    def stop(self):
        pass


def start_pynput(monkeypatch, manager):
    """Start `manager` as on Windows. Returns its FakeListener."""
    monkeypatch.setattr(app, "IS_LINUX", False)
    monkeypatch.setattr(app, "IS_WINDOWS", True)
    monkeypatch.setattr(app, "PYNPUT_AVAILABLE", True)
    monkeypatch.setattr(app, "pynput_keyboard", SimpleNamespace(Listener=FakeListener), raising=False)
    assert manager.start() is True
    return manager._listener


def double_press(overlay, key):
    overlay.hotkey_manager._trigger_key(key)
    overlay.hotkey_manager._trigger_key(key)
    QApplication.processEvents()  # the action runs in the GUI thread


def test_ui_001_double_press_within_threshold(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(app.time, "time", lambda: now[0])
    hits = []
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, hits.append)
    for t, key in ((100.0, "F1"), (100.3, "F1"),   # double press: fires
                   (200.0, "F1"), (200.5, "F1"),   # too slow: nothing
                   (300.0, "F1"),                  # single press: nothing
                   (400.0, "F1"), (400.1, "F2")):  # two different keys: nothing
        now[0] = t
        manager._trigger_key(key)
    assert hits == ["hide"]


def test_ui_001_function_key_actions(make_overlay):
    overlay = make_overlay()  # its config has no hotkeys, so the defaults apply
    double_press(overlay, "F9")
    assert overlay.overlay_font_size == 18

    seen = []
    overlay.hotkey_action.disconnect()  # record the actions instead of running them
    overlay.hotkey_action.connect(lambda action: seen.append(action))
    for key in DEFAULT_HOTKEYS.values():
        double_press(overlay, key)
    assert seen == list(DEFAULT_HOTKEYS)


def test_ui_001_changed_key_replaces_the_old_key(make_overlay):
    overlay = make_overlay(config={"hotkeys": {**DEFAULT_HOTKEYS, "toggle_interactive": "Pause"}})
    double_press(overlay, "F5")
    assert not overlay.is_interactive
    double_press(overlay, "Pause")
    assert overlay.is_interactive
    double_press(overlay, "F9")  # the other keys keep their actions
    assert overlay.overlay_font_size == 18


def test_ui_001_held_key_is_one_press_with_pynput(monkeypatch):
    # pynput repeats on_press while a key is held
    now = [100.0]
    monkeypatch.setattr(app.time, "time", lambda: now[0])
    hits = []
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, hits.append)
    listener = start_pynput(monkeypatch, manager)
    f3 = SimpleNamespace(name="f3")
    for _ in range(20):
        listener.on_press(f3)
        now[0] += 0.05
    listener.on_release(f3)
    assert hits == []

    now[0] = 200.0
    listener.on_press(f3)
    listener.on_release(f3)
    now[0] = 200.3
    listener.on_press(f3)
    assert hits == ["kill"]


def test_ui_001_missed_release_does_not_disable_the_key_with_pynput(monkeypatch):
    # The listener misses a release that happens in an elevated window, for example
    now = [100.0]
    monkeypatch.setattr(app.time, "monotonic", lambda: now[0])
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, None)
    presses = []
    monkeypatch.setattr(manager, "_trigger_key", presses.append)
    listener = start_pynput(monkeypatch, manager)
    f3 = SimpleNamespace(name="f3")
    listener.on_press(f3)
    for t in (100.5, 102.3):  # repeats: each comes less than 2 s after the one before
        now[0] = t
        listener.on_press(f3)
    assert presses == ["F3"]

    now[0] = 107.3  # 5 s later, without a release in between
    listener.on_press(f3)
    assert presses == ["F3", "F3"]


def test_ui_001_held_key_is_one_press_with_evdev(monkeypatch):
    hits = []
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, hits.append)
    f3 = EVDEV_CODES["KEY_F3"]
    listen_evdev(monkeypatch, manager, [FakeKeyboard([(f3, 1), (f3, 2), (f3, 2), (f3, 0)])])  # 2: auto-repeat
    assert hits == []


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
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, [].append)
    assert manager.start() is False and manager._thread is None


def test_ui_007_unplugged_keyboard_is_dropped(monkeypatch):
    unplugged = FakeKeyboard(None)
    working = FakeKeyboard([(EVDEV_CODES["KEY_F1"], 1)])
    manager = app.HotkeyManager(DEFAULT_HOTKEYS, [].append)
    pressed = []
    monkeypatch.setattr(manager, "_trigger_key", pressed.append)
    polls = listen_evdev(monkeypatch, manager, [unplugged, working])
    assert polls[1] == [working]
    assert pressed == ["F1"]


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


def test_ui_017_second_windows_device_with_the_same_name_is_selected_again(make_config_window, start_sessions,
                                                                           connect_sources):
    line, headset = ("Line In", "Windows WASAPI", 1), ("Headset", "Windows WASAPI", 1)
    connect_sources("WINDOWS", headset, headset)
    start_session_with(make_config_window(), 1)
    connect_sources("WINDOWS", line, headset, headset)
    assert make_config_window().source_combo.currentData() == 2


def test_ui_017_windows_identifier_without_a_number_selects_the_first_of_two(make_config_window, connect_sources):
    line, headset = ("Line In", "Windows WASAPI", 1), ("Headset", "Windows WASAPI", 1)
    app.save_config({"source_name": "Headset [Windows WASAPI]"})  # as saved by older versions
    connect_sources("WINDOWS", line, headset, headset)
    combo = make_config_window().source_combo
    assert [combo.itemData(i) for i in range(combo.count())] == [0, 1, 2]
    assert combo.currentData() == 1


def test_ui_017_first_source_when_the_saved_second_windows_device_is_gone(make_config_window, start_sessions,
                                                                          connect_sources):
    line, headset = ("Line In", "Windows WASAPI", 1), ("Headset", "Windows WASAPI", 1)
    connect_sources("WINDOWS", line, headset, headset)
    start_session_with(make_config_window(), 2)
    connect_sources("WINDOWS", line, headset)
    assert make_config_window().source_combo.currentText() == "Line In"


def test_ui_017_first_of_two_macos_devices_with_the_same_name_is_selected(make_config_window, start_sessions,
                                                                          connect_sources):
    line, headset = ("Line In", "Core Audio", 1), ("Headset", "Core Audio", 1)
    connect_sources("MACOS", line, headset, headset)
    start_session_with(make_config_window(), 2)
    assert make_config_window().source_combo.currentData() == 1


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


def choose(combo, text):
    """Pick an entry from the open list of a combo box, as a user does."""
    index = combo.findText(text)
    assert index >= 0, f"{text} is not offered"
    combo.showPopup()
    combo.view().setCurrentIndex(combo.model().index(index, combo.modelColumn()))
    QTest.keyClick(combo.view(), Qt.Key_Return)
    QApplication.processEvents()


HOST_APIS = {"LINUX": None, "WINDOWS": "Windows WASAPI", "MACOS": "Core Audio"}
GET_DEVICE_CONFIG = app.ConfigWindow.get_device_config  # the real one, which start_sessions replaces


@pytest.fixture(params=list(HOST_APIS))
def platform(request):
    return request.param


@pytest.fixture
def plug_in(connect_sources, platform):
    """Connect exactly the named devices on `platform`, in this order."""
    def connect(*names):
        api = HOST_APIS[platform]
        connect_sources(platform, *[(name, api, 1) if api else (f"alsa_input.{name}", name) for name in names])

    return connect


@pytest.mark.parametrize("added", [(), ("Webcam",)], ids=["same devices", "device added in front"])
def test_ui_025_refresh_keeps_the_chosen_source(make_config_window, start_sessions, plug_in, added):
    plug_in("Line In", "Microphone", "Headset")
    saved = make_config_window()
    choose(saved.source_combo, "Headset")  # not the chosen one, so selecting the saved source is not enough
    saved.launch_mode()
    saved.session.close()
    settings = make_config_window()
    choose(settings.source_combo, "Microphone")
    plug_in(*added, "Line In", "Microphone", "Headset")
    settings.refresh_sources()
    assert settings.source_combo.currentText() == "Microphone"


def test_ui_025_linux_source_is_kept_by_its_identifier(make_config_window, connect_sources):
    # The same description everywhere, so the new source takes over the chosen one's display name.
    first, second, added = [(f"alsa_input.usb-{n}.mono", "USB Audio Device") for n in (1, 2, 3)]
    connect_sources("LINUX", first, second)
    settings = make_config_window()
    settings.source_combo.setCurrentIndex(settings.source_combo.findData(second[0]))
    connect_sources("LINUX", added, first, second)
    settings.refresh_sources()
    assert settings.source_combo.currentData() == second[0]


def test_ui_025_saved_source_then_first_when_the_chosen_one_is_gone(make_config_window, start_sessions, plug_in):
    plug_in("Line In", "Microphone", "Headset")
    saved = make_config_window()
    choose(saved.source_combo, "Headset")
    saved.launch_mode()
    saved.session.close()
    settings = make_config_window()
    choose(settings.source_combo, "Microphone")
    plug_in("Line In", "Headset")
    settings.refresh_sources()
    assert settings.source_combo.currentText() == "Headset"

    plug_in("Line In", "Microphone", "Headset")
    settings.refresh_sources()
    choose(settings.source_combo, "Microphone")
    plug_in("Webcam", "Line In")  # the saved one is gone too
    settings.refresh_sources()
    assert settings.source_combo.currentText() == "Webcam"


def test_ui_025_saved_source_is_selected_after_no_devices_found(make_config_window, start_sessions, plug_in):
    plug_in("Line In", "Headset")
    saved = make_config_window()
    choose(saved.source_combo, "Headset")
    saved.launch_mode()
    saved.session.close()
    plug_in()
    settings = make_config_window()
    assert settings.source_combo.currentText() == "No devices found"
    plug_in("Line In", "Headset")
    settings.refresh_sources()
    assert settings.source_combo.currentText() == "Headset"

    plug_in()
    settings.refresh_sources()
    plug_in("Line In", "Microphone")  # no source before, and the saved one is not back
    settings.refresh_sources()
    assert settings.source_combo.currentText() == "Line In"


def test_ui_025_session_after_a_refresh_uses_and_saves_the_chosen_source(make_config_window, start_sessions, plug_in,
                                                                        platform, monkeypatch):
    opened = []  # the device each session is about to record
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", GET_DEVICE_CONFIG)
    monkeypatch.setattr(app.sd, "check_input_settings", lambda device=None, **kwargs: opened.append(device))
    plug_in("Line In", "Microphone")
    settings = make_config_window()
    choose(settings.source_combo, "Microphone")
    plug_in("Webcam", "Line In", "Microphone")
    settings.refresh_sources()
    settings.launch_mode()
    # Linux records the default source, the others the device at its new index
    recorded = app.subprocess.run.default if platform == "LINUX" else opened[-1]
    settings.session.close()
    assert recorded == ("alsa_input.Microphone" if platform == "LINUX" else 2)
    assert make_config_window().source_combo.currentText() == "Microphone"


def chosen_keys(dialog):
    return {action: combo.currentText() for action, combo in dialog.combos.items()}


def test_ui_013_dialog_offers_exactly_the_listed_keys_for_every_action():
    dialog = app.HotkeyDialog(app.load_config())
    assert chosen_keys(dialog) == DEFAULT_HOTKEYS
    for combo in dialog.combos.values():
        assert [combo.itemText(i) for i in range(combo.count())] == list(OFFERED_KEYS)
        assert not combo.isEditable()
    action_labels = [label for label, _ in app.HOTKEY_ACTIONS.values()]
    assert len(set(action_labels)) == len(DEFAULT_HOTKEYS)
    shown = [label.text() for label in dialog.findChildren(QLabel)]
    assert [label for label in action_labels if not any(label in text for text in shown)] == []


def test_ui_013_choice_is_saved_at_once_and_shown_again():
    config = app.load_config()
    dialog = app.HotkeyDialog(config)
    dialog.show()
    choose(dialog.combos["toggle_interactive"], "Pause")
    expected = {**DEFAULT_HOTKEYS, "toggle_interactive": "Pause"}
    assert config["hotkeys"] == expected
    assert app.load_config()["hotkeys"] == expected

    choose(dialog.combos["hide"], "F5")  # free now
    expected["hide"] = "F5"
    assert app.load_config()["hotkeys"] == expected
    dialog.close()
    assert chosen_keys(app.HotkeyDialog(app.load_config())) == expected


def test_ui_013_key_in_use_is_refused_with_the_name_of_its_action():
    config = app.load_config()
    dialog = app.HotkeyDialog(config)
    dialog.show()
    show_label = app.HOTKEY_ACTIONS["show"][0]
    choose(dialog.combos["hide"], "F1")  # its own key: nothing to refuse
    assert show_label not in dialog.message.text()

    choose(dialog.combos["hide"], "F2")
    assert show_label in dialog.message.text() and dialog.message.isVisible()
    assert chosen_keys(dialog) == DEFAULT_HOTKEYS
    assert config["hotkeys"] == DEFAULT_HOTKEYS
    assert app.load_config()["hotkeys"] == DEFAULT_HOTKEYS
    dialog.close()


def test_ui_013_choice_in_the_settings_window_applies_to_the_next_session(make_config_window, start_sessions, monkeypatch):
    dialogs = []

    def choose_pause(dialog):  # instead of the modal exec_()
        dialogs.append(dialog)
        dialog.show()
        choose(dialog.combos["toggle_interactive"], "Pause")
        dialog.close()

    settings = make_config_window()
    button = settings.hotkeys_btn
    monkeypatch.setattr(app.HotkeyDialog, "exec_", choose_pause)
    button.click()
    assert len(dialogs) == 1
    settings._tray_launch(1)  # tray: Start Overlay Mode
    overlay = settings.session
    double_press(overlay, "F5")
    assert not overlay.is_interactive
    double_press(overlay, "Pause")
    assert overlay.is_interactive
    # Starting a session saves the settings
    assert app.load_config()["hotkeys"] == {**DEFAULT_HOTKEYS, "toggle_interactive": "Pause"}


def hotkeys_using(key):
    """Usable hotkeys that contain `key`: the defaults, or the defaults with `key` for the capture."""
    return DEFAULT_HOTKEYS if key in DEFAULT_HOTKEYS.values() else {**DEFAULT_HOTKEYS, "capture": key}


def test_ui_013_evdev_listener_recognizes_every_offered_key(monkeypatch):
    ran, expected = {}, {}
    for key, (evdev_name, _) in OFFERED_KEYS.items():
        hotkeys = hotkeys_using(key)
        expected[key] = [action for action, used in hotkeys.items() if used == key]
        ran[key] = []
        code = EVDEV_CODES[evdev_name]
        listen_evdev(monkeypatch, app.HotkeyManager(hotkeys, ran[key].append),
                     [FakeKeyboard([(code, 1), (code, 0), (code, 1), (code, 0)])])
    assert ran == expected


def test_ui_013_pynput_listener_recognizes_every_offered_key(monkeypatch):
    ran, expected = {}, {}
    for key, (_, pynput_name) in OFFERED_KEYS.items():
        hotkeys = hotkeys_using(key)
        expected[key] = [action for action, used in hotkeys.items() if used == key]
        ran[key] = []
        listener = start_pynput(monkeypatch, app.HotkeyManager(hotkeys, ran[key].append))
        # Not offered: a letter (no name), Space, and None, which pynput sends for an unknown key
        for pressed in (SimpleNamespace(char="f"), SimpleNamespace(name="space"), None,
                        SimpleNamespace(name=pynput_name)):
            for _ in range(2):
                listener.on_press(pressed)
                listener.on_release(pressed)
    assert ran == expected


def test_ui_013_pynput_listener_recognizes_the_pc_keys_on_macos(monkeypatch):
    # macOS reports Scroll Lock and Pause of a PC keyboard as F14 and F15, and Insert only by its key code
    monkeypatch.setattr(app, "IS_MACOS", True)
    hotkeys = {**DEFAULT_HOTKEYS, "hide": "Scroll Lock", "show": "Pause", "copy": "Insert"}
    ran = []
    listener = start_pynput(monkeypatch, app.HotkeyManager(hotkeys, ran.append))
    for pressed in (SimpleNamespace(name="f14"), SimpleNamespace(name="f15"), SimpleNamespace(vk=0x72, char=None)):
        for _ in range(2):
            listener.on_press(pressed)
            listener.on_release(pressed)
    assert ran == ["hide", "show", "copy"]


def test_ui_013_closed_key_list_changes_only_through_the_open_list():
    config = app.load_config()
    dialog = app.HotkeyDialog(config)
    dialog.show()
    combo = dialog.combos["scroll_down"]
    center = QPointF(combo.rect().center())
    wheel = QWheelEvent(center, QPointF(combo.mapToGlobal(center.toPoint())), QPoint(), QPoint(0, -120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(combo, wheel)
    for key in (Qt.Key_End, Qt.Key_PageDown, Qt.Key_P):
        QTest.keyClick(combo, key)
    assert config["hotkeys"] == DEFAULT_HOTKEYS
    assert chosen_keys(dialog) == DEFAULT_HOTKEYS

    QTest.keyClick(combo, Qt.Key_Down)
    assert combo.view().isVisible()  # so that the keyboard can get past the used keys
    combo.hidePopup()
    dialog.close()


def test_ui_013_open_dialog_blocks_only_the_settings_window(make_config_window, monkeypatch):
    # The capture hotkey can open the region selector, which needs the mouse, while the dialog is open
    modality = []

    def look_and_close(dialog):
        modality.append(dialog.windowModality())
        dialog.reject()

    opened = app.HotkeyDialog.exec_

    def exec_and_look(dialog):
        QTimer.singleShot(0, lambda: look_and_close(dialog))
        return opened(dialog)

    monkeypatch.setattr(app.HotkeyDialog, "exec_", exec_and_look)
    make_config_window().hotkeys_btn.click()
    assert modality == [Qt.WindowModal]


def test_ui_013_default_keys_without_saved_keys():
    app.save_config({"topic": "Kafka"})  # as saved by an older version
    config = app.load_config()
    assert config.get("hotkeys") == DEFAULT_HOTKEYS
    config["hotkeys"]["hide"] = "Insert"  # not saved, so the next load still gives the defaults
    assert app.load_config()["hotkeys"] == DEFAULT_HOTKEYS


@pytest.mark.parametrize("saved", [
    {},
    {action: key for action, key in DEFAULT_HOTKEYS.items() if action != "copy"},
    {**DEFAULT_HOTKEYS, "hide": "Space"},
    {**DEFAULT_HOTKEYS, "hide": ["F1"]},
    {**DEFAULT_HOTKEYS, "hide": "F2"},
    ["F1"],
    None,
], ids=["empty", "incomplete", "unknown key", "key is a list", "key used twice", "not a dict", "null"])
def test_ui_013_broken_saved_keys_give_the_defaults(saved):
    app.save_config({"topic": "Kafka", "hotkeys": saved})
    config = app.load_config()
    assert config["hotkeys"] == DEFAULT_HOTKEYS
    assert config["topic"] == "Kafka"  # the other settings stay


@pytest.mark.parametrize("available", [
    QRect(0, 0, 1366, 768),
    QRect(0, 32, 1366, 736),
    QRect(1920, 0, 1366, 768),
], ids=["whole screen", "panel at the top", "right of another screen"])
def test_ui_018_test_mode_fits_a_small_screen(make_test_window, monkeypatch, available):
    screen = SimpleNamespace(availableGeometry=lambda: available)
    monkeypatch.setattr(app.QApplication, "primaryScreen", staticmethod(lambda: screen))
    window = make_test_window()
    window.show()
    QApplication.processEvents()
    assert available.contains(window.frameGeometry())
    # The offscreen platform draws no title bar, so check that a 30 px one fits above the window
    assert available.contains(window.geometry().adjusted(0, -30, 0, 0))


def name_width(combo):
    """The width that a combo box has for the text of its selected entry."""
    if combo.isEditable():
        return combo.lineEdit().contentsRect().width() - 4  # QLineEdit keeps 2 px free on each side
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    return combo.style().subControlRect(
        QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo).width()


@pytest.mark.parametrize("font_px, openai_name", [
    (14, "OpenAI"),  # as in the app
    (17, "OpenAI"),  # stands for a platform with wider fonts
    (17, "OpenAI (Cloud Models)"),  # two long names, which do not fit side by side
])
def test_ui_019_provider_and_language_names_fit_at_the_default_width(make_config_window, monkeypatch,
                                                                     font_px, openai_name):
    update_style = app.ModernComboBox.update_style

    def update_style_with_font(combo):
        update_style(combo)
        assert "font-size: 14px" in combo.styleSheet()
        combo.setStyleSheet(combo.styleSheet().replace("font-size: 14px", f"font-size: {font_px}px"))

    monkeypatch.setattr(app.ModernComboBox, "update_style", update_style_with_font)
    monkeypatch.setitem(app.PROVIDER_NAMES, "openai", openai_name)
    window = make_config_window()
    window.show()
    QApplication.processEvents()
    assert window.width() == 520
    cut_off = []
    for combo in (window.tp_combo, window.ap_combo, window.speech_lang_combo, window.lang_combo):
        assert combo.count() > 1
        field = QRect(combo.mapTo(window.settings_card, QPoint(0, 0)), combo.size())
        assert window.settings_card.rect().contains(field)
        metrics = (combo.lineEdit() if combo.isEditable() else combo).fontMetrics()
        for i in range(combo.count()):
            if metrics.horizontalAdvance(combo.itemText(i)) > name_width(combo):
                cut_off.append((combo.itemText(i), metrics.horizontalAdvance(combo.itemText(i)), name_width(combo)))
    assert cut_off == []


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


# --- 0016: a session that has ended stays ended -------------------------------------------------

# The real methods, which make_test_window and make_overlay replace
START_TEST_DETECTION = app.TestModeWindow.start_detection
START_OVERLAY_DETECTION = app.OverlayWindow.start_detection

both_modes = pytest.mark.parametrize("mode", [0, 1], ids=["test mode", "overlay"])
both_endings = pytest.mark.parametrize("ending", ["stop", "new session"])


def start_session(settings, mode):
    """Start a session from the tray menu: 0 is Test Mode, 1 is Overlay Mode."""
    settings._tray_launch(mode)
    return settings.session


def end_session(settings, mode, ending):
    """End the running session as the tray menu does: Stop Session, or the start of another one."""
    if ending == "stop":
        settings.stop_session()
    else:
        settings._tray_launch(mode)


def capture(window):
    if isinstance(window, app.OverlayWindow):
        window._capture_screen()
    else:
        window.capture_and_analyze()


@pytest.fixture
def fake_selectors(monkeypatch):
    created = []

    def make(callback):
        created.append(SimpleNamespace(callback=callback, show=lambda: None, close=lambda: None))
        return created[-1]

    monkeypatch.setattr(app, "ScreenSelector", make)
    return created


def visible_selectors():
    return {widget for widget in QApplication.topLevelWidgets()
            if isinstance(widget, app.ScreenSelector) and widget.isVisible()}


@both_modes
@both_endings
def test_ui_023_session_ended_before_the_selector_opens(start_sessions, make_config_window, fake_selectors, mode,
                                                        ending):
    settings = make_config_window()
    window = start_session(settings, mode)
    capture(window)
    end_session(settings, mode, ending)
    QTest.qWait(400)
    assert fake_selectors == []
    assert not window.isVisible()


@both_modes
@both_endings
def test_ui_023_session_end_closes_the_open_selector(start_sessions, make_config_window, mode, ending):
    settings = make_config_window()
    window = start_session(settings, mode)
    before = visible_selectors()
    capture(window)
    QTest.qWait(400)
    opened = visible_selectors() - before
    assert len(opened) == 1
    end_session(settings, mode, ending)
    still_open = opened & visible_selectors()
    for selector in still_open:
        selector.close()
    assert not still_open


@both_modes
@both_endings
def test_ui_023_region_selected_for_an_ended_session_is_not_sent(start_sessions, make_config_window, fake_selectors,
                                                                 mode, ending):
    provider = FakeProvider()
    settings = make_config_window()
    window = start_session(settings, mode)
    window.answer_provider = provider
    capture(window)
    QTest.qWait(400)
    end_session(settings, mode, ending)
    fake_selectors[-1].callback(Image.new("RGB", (40, 30), "white"))
    QTest.qWait(100)
    assert not window.isVisible()
    assert provider.image_calls == []


def refuse_delete(path, *args, **kwargs):
    raise OSError(13, "Permission denied")


@both_modes
@pytest.mark.parametrize("deletable", [True, False], ids=["file deleted", "file cannot be deleted"])
def test_ui_023_portal_answer_after_the_end_only_cleans_up(start_sessions, make_config_window, fake_selectors,
                                                           monkeypatch, tmp_path, mode, deletable):
    monkeypatch.setattr(app, "_portal_request", None)
    monkeypatch.setattr(app.PortalScreenshot, "send", lambda self: None)  # no request reaches D-Bus
    app.setup_logging()
    provider = FakeProvider()
    settings = make_config_window()
    window = start_session(settings, mode)
    window.answer_provider = provider
    capture(window)
    QTest.qWait(400)
    request = app.PortalScreenshot(QRect(10, 20, 30, 40), 200, fake_selectors[-1].callback)
    request.start()
    end_session(settings, mode, "stop")
    path = tmp_path / "Screenshot.png"
    Image.new("RGB", (200, 100), "white").save(path)
    if not deletable:
        monkeypatch.setattr(app.os, "remove", refuse_delete)
    request.finish(0, {"uri": QUrl.fromLocalFile(str(path)).toString()})
    QTest.qWait(100)
    assert path.exists() is not deletable
    if not deletable:
        assert str(path) in app.LOG_FILE.read_text(encoding="utf-8")  # PER-007
    assert not window.isVisible()
    assert provider.image_calls == []


@pytest.mark.parametrize("action", ["show", "toggle_interactive", "capture"])
@both_endings
def test_ui_023_queued_hotkey_action_does_nothing(start_sessions, make_config_window, fake_selectors, action, ending):
    settings = make_config_window()
    window = start_session(settings, 1)
    if action == "show":
        window._go_silent()  # otherwise there is nothing to show again
    window.hotkey_action.emit(action)  # queued, as from the listener thread
    end_session(settings, 1, ending)
    QTest.qWait(400)
    assert not window.isVisible()
    assert fake_selectors == []


@both_modes
@both_endings
def test_ui_023_no_recording_for_a_session_closed_before_its_start(start_sessions, make_config_window, monkeypatch,
                                                                   mode, ending):
    opened = []

    def open_stream(**kwargs):
        opened.append(kwargs)
        return contextlib.nullcontext()

    monkeypatch.setattr(app.sd, "InputStream", open_stream)
    monkeypatch.setattr(app.TestModeWindow, "start_detection", START_TEST_DETECTION)
    monkeypatch.setattr(app.OverlayWindow, "start_detection", START_OVERLAY_DETECTION)
    settings = make_config_window()
    window = start_session(settings, mode)
    end_session(settings, mode, ending)
    newer = settings.session
    try:
        QTest.qWait(500)  # both start timers have fired
        assert len(opened) == (0 if ending == "stop" else 1)  # only a newer session records
    finally:
        for session in (window, newer):
            if session and session.worker:
                session.worker.stop()
                session.worker_thread.join(3)


def test_ui_023_worker_stopped_before_it_runs_opens_no_stream(monkeypatch):
    opened = []

    def open_stream(**kwargs):
        opened.append(kwargs)
        return contextlib.nullcontext()

    monkeypatch.setattr(app.sd, "InputStream", open_stream)
    worker = make_worker()
    worker.stop()
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(1)
    looping = thread.is_alive()
    worker.stop()  # ends a capture loop that started anyway
    thread.join(3)
    assert opened == []
    assert not looping


@both_modes
def test_ui_023_closing_an_ended_window_again_leaves_the_new_session(start_sessions, make_config_window, monkeypatch,
                                                                     mode):
    pactl = Pactl("alsa_input.headset")
    monkeypatch.setattr(app.subprocess, "run", pactl)
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", mic_as_default_source)
    settings = make_config_window()
    old = start_session(settings, mode)
    new = start_session(settings, mode)
    assert new is not old and pactl.default == "mic"
    old.close()
    assert settings.session is new
    assert new.isVisible()
    assert pactl.default == "mic"
    settings.stop_session()
    assert pactl.default == "alsa_input.headset"


def mic_as_default_source(self):
    app.set_default_source("mic")
    return "mic", None, 16000

# --- 0017: the copy action keeps the last good answer --------------------------------------------

def failed_audio_answer(overlay, tokens):
    """A real worker whose provider fails after `tokens`; its signals go to the overlay's slots."""
    worker = make_worker(answer_provider=FakeProvider(tokens=tokens, error=RuntimeError("boom")))
    worker.answer_question("What is Kafka?")
    for name, *args in worker.signals.events:
        if name.startswith("answer_"):
            getattr(overlay, f"on_{name}")(*args)


def failed_analysis(overlay, tokens):
    provider = FakeProvider(tokens=tokens, error=RuntimeError("boom"))
    assert app._start_screen_analysis(overlay, provider, Image.new("RGB", (40, 30), "white"))
    ScreenAnalysis._deliver(lambda: not overlay.analysis_thread.isRunning())


FAILURES = pytest.mark.parametrize("fail, tokens", [
    (failed_audio_answer, []),
    (failed_audio_answer, ["Cut "]),
    (failed_analysis, []),
    (failed_analysis, ["Cut "]),
], ids=["audio before first token", "audio halfway", "analysis before first token", "analysis after first token"])


@pytest.mark.parametrize("last_good", [AudioAnswer, ScreenAnalysis], ids=["audio", "analysis"])
@FAILURES
def test_ui_024_failure_does_not_replace_the_last_good_answer(make_overlay, last_good, fail, tokens):
    overlay = make_overlay()
    overlay.show()
    show_answer(overlay, AudioAnswer, "First answer.")
    show_answer(overlay, last_good, "Latest good answer.")
    fail(overlay, tokens)
    assert "".join(tokens).strip() in overlay.text_display.toPlainText()  # the cut text stays on screen
    QApplication.clipboard().setText("untouched")
    overlay._copy_to_clipboard()
    assert QApplication.clipboard().text() == "Latest good answer."
    assert "Answer copied to clipboard" in overlay.text_display.toPlainText()


@FAILURES
def test_ui_024_only_failures_leave_the_clipboard_unchanged(make_overlay, fail, tokens):
    overlay = make_overlay()
    overlay.show()
    fail(overlay, tokens)
    QApplication.clipboard().setText("untouched")
    overlay._copy_to_clipboard()
    assert QApplication.clipboard().text() == "untouched"
    assert "No answer to copy yet" in overlay.text_display.toPlainText()
    assert "Answer copied to clipboard" not in overlay.text_display.toPlainText()
