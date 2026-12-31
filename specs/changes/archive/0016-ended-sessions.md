# 0016 A session that has ended stays ended

Status: implemented
Capabilities: ui-sessions, screen-analysis

## Why

A session can end while something it scheduled is still to come. That later step runs anyway.

**A session that ends during a screen capture comes back as a dead window.** The capture hides the window and opens the region selector 300 ms later (`audio_detector_gui.py:2146-2147`, `:2480-2482`). If the user picks Stop Session or starts another session in that time, the selector still opens (`:2167-2168`, `:2507-2508`), and its callback shows the closed window again (`:2151`, `:2489`).

- In Overlay Mode, the window that comes back is click-through and has no hotkeys, and Stop Session does nothing because `ConfigWindow.session` is `None` (`:1867`, `:1874`).
- A region selected after the end is still sent to the vision provider (`:2164`, `:2505`).
- Closing the dead Test Mode window while a new session runs calls `session_ended` again (`:2203`). It sets `ConfigWindow.session` to `None` (`:1874`), which drops the last reference to the new session's window and destroys it, and it restores the default audio source (`:1875`) under that session.
- The same holds for a Wayland portal screenshot that is still pending: its answer calls the same callback (`:1057-1086`).
- A hotkey action that was queued before the listener stopped is still dispatched (`:2247`, `:2370`), and `show` or `toggle_interactive` can show the closed overlay (`:2402-2403`, `:2424`).

**A session closed before its start timer fires records afterwards.** Recording starts from a timer, 100 ms after Test Mode opens (`:1946`) and 200 ms after the overlay opens (`:2273`). `closeEvent` finds no worker to stop (`:2201`, `:2561`), then the timer runs `start_detection`. The microphone records until the app quits, and there is no session for Stop Session to end.

A related race: `AudioDetectorWorker.run` sets `is_running = True` (`:684`) even if `stop()` already ran (`:738-740`). It did not happen in 500 natural runs, but it does when `run()` is delayed.

## Requirement deltas

### ADDED

#### UI-023 An ended session stays ended
WHEN a session ends, THE app SHALL close its open region selector. From then on, THE app SHALL NOT show the ended session's window or a selector for it, SHALL NOT start recording for it and SHALL NOT send a screenshot taken for it to a provider, and closing its window again SHALL NOT change a newer session or the default audio source. This also holds for a capture, a portal screenshot request, a hotkey action or a recording start that was pending when the session ended.
Known limits: a screen analysis that was already running when the session ended is not stopped. A region selected within 100 ms before the end may still be captured; the picture is not sent.
Verify: test

### MODIFIED

#### SCR-007 Window comes back after a capture
WHEN a screen capture ends, because the user selected a region, cancelled, or started another capture during the selection, THE window that started it SHALL show again. IF the user hid the overlay with the hide hotkey before or during the capture, THEN THE overlay SHALL stay hidden. IF the window's session has ended, THEN THE window SHALL stay closed (UI-023).
Verify: test

## Decisions

For the reviewer:

- **A pending portal request is not cancelled.** Its answer is still handled, so the screenshot file is deleted (SCR-011) and a failure to delete it reaches the log file (PER-007). The ended window does nothing else with it. Until the portal answers, a new session ignores capture requests (SCR-010), as it does today.
- **A running screen analysis is out of scope.** Its request is already with the provider, and its output goes to the closed window, which stays closed.

## Tasks

- [x] Tests, failing before the change:
  - `test_ui_023_...`, in both modes where they apply: session ended before the selector opens; ended with the selector open; capture callback after the end (no `show()`, no analysis); portal answer after the end (file still deleted); queued `show` and `toggle_interactive` actions; session closed before its start timer; `stop()` before `run()` (no input stream opened); old window closed again while a new session runs.
  - `test_scr_007_...`: an ended session's window stays closed after a capture.
- [x] Code change in `audio_detector_gui.py`, with one `ended` flag on the session window:
  - `ConfigWindow.session_ended`, which both `closeEvent`s call, sets the flag, closes the selector, and returns early if the window is not `self.session`.
  - `start_detection`, `_launch_selector_test`, `_launch_selector_overlay`, both `on_captured` callbacks (after they log `message`) and `_dispatch_action` check the flag.
  - `AudioDetectorWorker.run` uses the worker's existing `ended` flag: return before opening the stream, and end the capture loop on it.
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check --select E9,F .
```

Both requirements are `Verify: test`. Optional checks in a desktop session with a tray icon:

1. In each mode, start a capture and pick Stop Session in the tray while the selector is open, if the desktop lets you reach the tray. The selector closes and only the settings window shows.
2. In each mode, start a capture and at once start another session from the tray. Only the new session shows.
3. In a Wayland session, repeat step 2 right after selecting a region. No new screenshot file stays in `~/Pictures`.
