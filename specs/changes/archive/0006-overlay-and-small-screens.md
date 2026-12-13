# 0006 Transcript text, speech detection, overlay area and small screens

Status: implemented
Capabilities: audio-capture, ui-sessions

## Why

- **The overlay transcript line shows HTML entities.** `on_transcription` (`audio_detector_gui.py:2211`) escapes the text with `esc()` and puts the result in a QLabel that shows plain text. "What's" appears as `What&#x27;s`.
- **WebRTC VAD is silently off on many devices.**
  - WebRTC VAD accepts only 8, 16, 32 and 48 kHz, but many devices default to 44.1 kHz.
  - The worker creates the VAD for any rate and logs "Using WebRTC VAD" (`:294-301`). Then `is_speech` raises on every chunk, and `_has_speech_webrtcvad` falls back to the RMS threshold without a word (`:447-467`). The log names a detector that never runs.
  - The import failure of `webrtcvad` 2.0.10 on Python 3.12 (it needs `pkg_resources`) is already fixed: `requirements.txt` installs `webrtcvad-wheels`.
- **The overlay area can be saved as 0×0 or off-screen.**
  - A click without a drag in the area selection saves `[x, y, 0, 0]` (`:921-933`). The next overlay is invisible.
  - The rectangle is saved in the selection window's own coordinates. These differ from screen coordinates when the primary screen does not start at (0, 0).
  - An area on a monitor that is later unplugged puts the overlay off-screen (`:1950-1956`).
- **The settings window does not fit screens shorter than 900 px.** `setMinimumSize(520, 900)` and centering on the full screen geometry (`:962-969`) put the title bar or the Start button off-screen on a 1366×768 laptop. `QScrollArea` is imported but never used.

## Requirement deltas

### ADDED

#### UI-010 Transcript line shows plain text
WHEN the overlay shows the latest transcription, THE overlay SHALL show the text as transcribed: characters such as `'`, `&` and `<` SHALL appear as themselves, and markup SHALL NOT be interpreted.
Verify: test

#### UI-011 Overlay area
WHEN the user selects the overlay area, THE app SHALL save it in screen coordinates. IF the selection is smaller than 100×100 px, THEN THE app SHALL ignore it and let the user select again. WHEN the overlay starts, IF the saved area is malformed, smaller than 100×100 px, or its center is on no screen, THEN THE overlay SHALL cover the primary screen.
Verify: test

#### UI-012 Small screens
WHEN the settings window opens, it SHALL fit within the available area of the primary screen and, if that area is tall enough, show all settings without scrolling. THE settings SHALL scroll when they do not fit.
Verify: test

### MODIFIED

#### CAP-001 Speech detection backend
WHERE the `webrtcvad` module is installed and the sample rate is 8, 16, 32 or 48 kHz, THE worker SHALL decide whether a chunk contains speech with WebRTC VAD; otherwise it SHALL use an RMS threshold of 0.01. WHEN the worker starts, it SHALL log which of the two it uses and, for the RMS threshold, why.
Verify: test

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change
- [x] Code change
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. On a 1366×768 screen, open the app. The title bar and the Start button are visible, and the settings scroll. On a 1920×1080 screen, all settings show without a scroll bar.
  2. In the overlay area selection, click without dragging: nothing is saved and the selection stays open. Then drag an area of about 300×200 px. If a second monitor is attached, pick an area there. The next overlay covers exactly that area.
  3. Start Test Mode with a device that records at 44.1 kHz. The log says that WebRTC VAD does not support 44100 Hz and that the volume threshold is used.
