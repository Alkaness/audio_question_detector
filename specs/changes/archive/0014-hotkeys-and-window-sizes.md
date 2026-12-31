# 0014 Configurable hotkeys and window sizes

Status: implemented
Capabilities: ui-sessions

## Why

These items move here from `0007-ux-backlog.md` with their IDs. 0007 drops them.

- **The overlay hotkeys also reach the focused app, and the user cannot change them.**
  - The hotkeys are double presses of F1 to F12. The keys are fixed in `OverlayWindow.setup_hotkeys` (`audio_detector_gui.py:2233-2244`).
  - Neither listener consumes the keys. evdev reads the keyboard without grabbing it (`:723-749`), and pynput is started without suppressing keys (`:772`). The focused app gets both presses too.
  - In a browser, F5 reloads the page, so a double F5 (toggle click-through) can drop a web call. F1 opens a help page, and a double F11 or F12 makes full screen or the developer tools flash on and off.
  - Both listeners pass on only function keys (`:729-734`, `:756`), so a different key needs a change there too.
- **Test Mode does not fit 768 px screens.** The window opens at (100, 100) with a size of 950×750 (`:1804`), so its bottom edge is at 850 px, below the screen. The settings window already sizes itself to the available area (`:1431-1435`, UI-012).
- **Nothing keeps the setting names readable.** The settings window opens 520 px wide (`:1434`) and shows the providers and the languages in two columns (`:1241-1318`). Long provider names were once cut off there. According to 0007, 0010 shortened them and every name now fits, but no test checks it. The longest provider name today is "Ollama (Local Models)" (`providers/__init__.py:20`).

## Decisions

- **F1 to F12 stay the default hotkeys and become configurable.** Users who never open the setting see no change. A user whose browser or call app reacts to a key can move that action to another key.
- **The settings offer more keys than F1 to F12.** The 12 actions already use all 12 function keys, so with only those UI-013 would refuse every change. The added keys rarely do harm in the focused app when pressed twice. Letters, digits, Space, Enter and Backspace are not offered, because normal typing presses them twice ("ll", "00"). Many laptops and Mac keyboards lack some of the added keys; the user picks one that the keyboard has.
- **Broken saved keys fall back to all 12 defaults.** The settings file can be edited by hand.
- **This proposal owns the README hotkey section** (`README.md:245-267`), including the note at `README.md:267` that links to `0007-ux-backlog.md`. Proposal 0007 no longer touches it.

## Requirement deltas

### ADDED

#### UI-013 Configurable hotkeys
THE settings window SHALL let the user choose the key that triggers each overlay action and SHALL save the choice. It SHALL offer F1 to F12, Insert, Home, End, Page Up, Page Down, Pause and Scroll Lock, and no letters, digits, Space, Enter or Backspace. IF the chosen key already triggers another action, THEN THE settings window SHALL refuse it and name that action. IF the saved keys are incomplete, contain an unknown key or use a key twice, THEN THE app SHALL use the default keys.
Verify: test

#### UI-018 Test Mode on small screens
WHEN Test Mode opens, its window SHALL fit within the available area of the primary screen.
Verify: test

#### UI-019 Full setting names
THE settings window SHALL show the full name of the selected transcription provider, answer provider, speech language and answer language at its default width.
Verify: test

### MODIFIED

#### UI-001 Double-press hotkeys
WHEN the key of an overlay action is pressed twice within 0.4 s, THE overlay SHALL run that action. The default keys are F1 hide, F2 show, F3 quit, F4 copy the last answer, F5 toggle click-through, F6 capture the screen, F7 and F8 opacity up and down, F9 and F10 font size up and down, and F11 and F12 scroll up and down. UI-013 lets the user change them. A single press, or two presses further apart, SHALL do nothing.
Verify: test

## Tasks

- [x] Tests in `tests/test_ui.py`, named after the requirement IDs. The tests for UI-001 (changed keys), UI-013 and UI-018 fail before the change.
  - UI-001: the default keys run the same actions as today, and a changed key runs its action while the old key does nothing. The existing `test_ui_001_*` tests use the `on_double_f1` to `on_double_f12` attributes and change with them.
  - UI-013: a choice is saved and shown again, a key in use is refused with the name of its action, the settings offer exactly the keys in UI-013, both listeners pass on every one of them, and saved keys that are incomplete, unknown or used twice give the defaults.
  - UI-018: the window frame is inside the available area of a 1366×768 screen.
  - UI-019: every provider and language name fits its field at 520 px. This test guards the current behavior, so it can pass before the change. If it fails, shorten the name or make room for it in this change.
- [x] One table of the overlay actions with their labels and default keys. `load_config` (`audio_detector_gui.py:173-202`) gets a `hotkeys` setting with those defaults.
- [x] `HotkeyManager` (`:673-778`) and `setup_hotkeys` (`:2228-2245`) use the saved keys instead of the fixed ones. The evdev and pynput listeners recognize every key that the settings offer.
- [x] A "Hotkeys" button in the settings window opens a dialog with one key list per action. A separate dialog keeps 12 more fields out of the settings window (UI-012). A choice is saved at once and applies from the next session on.
- [x] `TestModeWindow.init_ui` (`:1802-1804`) limits its size to the available area, with room for the title bar, and centers the window, as `ConfigWindow` does (`:1431-1435`).
- [x] The README hotkey section (`README.md:245-267`) calls F1 to F12 the defaults and says where to change them and which keys are offered. Its note (`:267`) keeps the warning that the focused app receives the hotkeys too, and points to the setting instead of `0007-ux-backlog.md`.
- [x] Deltas merged into `specs/capabilities/ui-sessions.md`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q`
- `.venv/bin/ruff check --select E9,F .`
- Manual:
  1. With the default keys, start Overlay Mode. A double F1 hides the overlay and a double F2 shows it.
  2. In the settings, move "toggle click-through" from F5 to a free key. Restart the app: the settings still show the new key.
  3. Start Overlay Mode with a browser in front. A double press of the new key toggles click-through and does not reload the page. A double F5 reloads the page and does not toggle click-through.
  4. Try to give "hide" the key of "show". The settings refuse it and name "show".
  5. Repeat steps 1 to 3 on Linux (evdev) and on Windows or macOS (pynput), because the two listeners name the keys differently.
  6. On a 1366×768 screen, the whole Test Mode window is visible, including its title bar and bottom edge.
  7. In the settings, select "Ollama (Local Models)" for the answers. The full name is readable, because desktop fonts can be wider than the font in the tests.
