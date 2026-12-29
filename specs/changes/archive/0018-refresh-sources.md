# 0018 Refresh keeps the chosen source

Status: implemented
Capabilities: ui-sessions

## Why

Reproduced offscreen with fake devices at commit 7709db4, for Linux, Windows and macOS.

The refresh button (↻, `audio_detector_gui.py:1329`) calls `ConfigWindow.refresh_sources` (`:1632-1639`), which clears the list and refills it. The first source is then selected, whatever was selected before. Only `__init__` selects the saved source again (`:1555-1558`). If the user starts a session after a refresh, it records the first source, and `launch_mode` overwrites the saved `source_name` with it (`:1704`).

## Requirement deltas

### ADDED

#### UI-025 Refresh keeps the chosen source
WHEN the user refreshes the source list, THE settings window SHALL keep the chosen source selected, found by the identifier of UI-017. IF the chosen source is no longer present, or the list had no source before the refresh, THEN it SHALL select the saved source, and the first source if the saved one is not present either.
Known limits: a source that was gone at one refresh and is back at the next is not selected again by itself if another source was selected in between. The limits of UI-017 for devices with the same name apply.
Verify: test

## Decisions

- **"No devices found", then the saved source is back (UI-025):** the refresh selects the saved source. The list had no choice to keep, so it behaves as when the window opens. The same rule covers a chosen source that disappeared.

## Not in this change

On Windows and macOS, a device plugged in while the app runs may stay missing from the list until the app restarts, even after a refresh. This is not verified on hardware. The list comes from `sd.query_devices()`, the app never initializes PortAudio again after `sounddevice` is imported, and PortAudio is reported to read the device list only when it initializes. A fix will be proposed again after this check. Linux is not affected: it runs `pactl` again on each refresh.

### Part 2 check

Manual, on Windows and on macOS. Needs a USB microphone and the project's Python environment. Close the app.

1. With the microphone unplugged, start `python` and run `import sounddevice as sd`, then `print(sd.query_devices())`.
2. Plug the microphone in, wait until the system shows it, and run `print(sd.query_devices())` again in the same Python. **Bug:** the microphone is missing. If it is listed, this system does not have the bug.
3. Run `sd._terminate(); sd._initialize()` and then `print(sd.query_devices())`. **Remedy works:** the microphone is listed. If it is not, restarting PortAudio does not fix this system.

## Tasks

- [x] Tests for UI-025, named `test_ui_025_...`, failing before the change (on each of Linux, Windows and macOS with `connect_sources`):
  - the second source is chosen, the refresh keeps it, also when a device was added in front of it
  - the chosen source is gone: the saved one is selected, or the first if the saved one is gone too
  - "No devices found", then the saved source is back and is not first: it is selected
  - a session started after a refresh records the chosen source and saves its identifier
- [x] Code change in `refresh_sources`: take `currentData(SOURCE_ID_ROLE)` before `clear()`; after refilling, select it, or the saved `source_name` if it is missing. Remove the now duplicate selection in `__init__` (`:1556-1558`)
- [x] UI-025 merged into `specs/capabilities/ui-sessions.md`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and `.venv/bin/ruff check --select E9,F .`

Manual (optional, any system): with two microphones, choose the second one and press ↻. It stays selected.
