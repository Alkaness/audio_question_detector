# 0004 Session lifecycle: default source, one session, tray and hotkeys

Status: implemented
Capabilities: audio-capture, ui-sessions

## Why

- **The app changes the system default microphone for good (Linux).** `get_device_config` runs `pactl set-default-source <selected source>` (`audio_detector_gui.py:1252`) and never changes it back. After a session with "System Audio (Monitor)", Zoom or Meet records the speaker output instead of the microphone, even after the app quits.
- **Starting a session while one runs starts a second one.** `launch_mode` (`:1269-1344`) never closes the running session. Tray → Start Overlay Mode during Test Mode gives two workers, two audio streams and two hotkey listeners, so every question is answered twice. No tray action stops a session.
- **Without a tray icon the app becomes unreachable.**
  - Closing the settings window hides it whenever "Minimize to tray on close" is on (`:1467-1482`), even on desktops without a system tray, such as vanilla GNOME.
  - Starting a session hides it too (`:1325`).
  - With the option off, the tray icon is hidden (`:1456-1465`). During an Overlay session nothing can then bring the settings window back.
- **On Linux without `input` group membership, the overlay has no hotkeys and no exit.** The listener prints the reason to stdout only (`:613-617`), which nobody sees in a windowed build. The overlay ignores mouse and keyboard input, so Escape never reaches it.
- **An unplugged keyboard pins a CPU core.** After unplugging, `select()` reports the device as readable on every call and `read()` fails. The `except Exception: continue` (`:638-639`) retries at once. Traced, not reproduced.

## Requirement deltas

### ADDED

#### CAP-007 Default source restored
WHERE the app runs on Linux, WHEN a session starts, THE app SHALL remember the current default source before it makes the selected source the default; WHEN the session ends or the app quits, it SHALL make the remembered source the default again.
Known gap: if the process is killed, for example with SIGKILL, the default source stays changed.
Verify: test

#### UI-004 One session at a time
WHEN a session starts while another session runs, THE settings window SHALL end the running session first. THE tray menu SHALL offer Stop Session, which ends the running session. WHEN a session ends, its window SHALL stop audio capture and hotkey listening, and THE settings window SHALL show again.
Verify: test

#### UI-005 Without a tray icon
WHERE no system tray is available, THE "Minimize to tray on close" option SHALL be unchecked and disabled. WHERE the tray icon is not shown (no system tray, or the option is off), closing the settings window SHALL quit the app, and starting a session SHALL minimize the settings window instead of hiding it.
Verify: test

#### UI-006 Hotkeys unavailable
IF the overlay cannot listen to global hotkeys (no hotkey library is installed, or on Linux no keyboard can be read), THEN THE overlay SHALL show a notice that says the hotkeys are off, how to turn them on under Linux (membership of the `input` group, which lets every program of that user read the keyboard), and how to stop the session.
Verify: test

#### UI-007 Unplugged keyboard
IF reading a keyboard fails because it was unplugged, THEN THE hotkey listener SHALL stop reading that keyboard and keep listening to the others.
Known gap: a keyboard plugged in during a session is used from the next session on.
Verify: test

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change
- [x] Code change
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, on Linux:
  1. Run `pactl get-default-source`. Start a session with "System Audio (Monitor)" and end it with Stop. Run `pactl get-default-source` again: the value is the same. Repeat, ending the session with a double F3.
  2. Start Test Mode, then choose tray → Start Overlay Mode: Test Mode closes. Choose tray → Stop Session: the overlay closes and the settings window shows.
  3. As a user outside the `input` group, start Overlay Mode: the overlay shows the hotkeys notice.
  4. With two keyboards, unplug one during an Overlay session: CPU use stays flat in `top`, and the hotkeys keep working on the other keyboard.
