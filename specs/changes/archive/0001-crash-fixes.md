# 0001 Crash fixes: clear history, Test Mode capture, overlapping screen analyses

Status: implemented
Capabilities: screen-analysis, ui-sessions

## Why

- **"Clear All History" kills the app.** `ModernConfirmDialog.paintEvent` (`modern_widgets.py:319-332`) was copied from a status-dot widget. It reads `self.color`, `self.is_pulsing` and `self._pulse_alpha`, which the dialog does not have. PyQt turns an exception inside `paintEvent` into a fatal error, so the process aborts as soon as the dialog paints.
- **"Capture Screen" in Test Mode hides the window and nothing else happens.** `_launch_selector_test` (`audio_detector_gui.py:1684-1713`) defines the capture callback but never creates the `ScreenSelector`. The window stays hidden.
- **A second capture while an analysis is still streaming aborts the app.** Both windows assign a new `QThread` to `self.analysis_thread` (`audio_detector_gui.py:1699` and `:2073`). The old thread object is garbage-collected while it runs, and Qt aborts with "QThread: Destroyed while thread is still running".
- **Failed analyses hang silently.** When the analysis cannot start (no vision support, the image cannot be encoded), `screen_capture.analyze_screenshot` (`screen_capture.py:185-194`) returns without calling `callback_done`, so the analysis thread never quits and the user sees nothing. When the provider fails mid-stream, the error goes only to `callback_done`, which neither window displays.

## Requirement deltas

### ADDED

#### SCR-003 Capture shows the region selector
WHEN the user starts a screen capture in Test Mode or in the overlay, THE window SHALL get out of the way, show the region selector, and after a selection come back and stream the analysis of the selected region into its answer area.
Verify: test

#### SCR-004 One analysis at a time
IF a capture completes while an earlier analysis of the same window is still running, THEN THE window SHALL keep the running analysis, SHALL NOT start a second one, and SHALL tell the user to wait.
Verify: test

#### SCR-005 Failed analyses still finish
WHEN a screen analysis cannot run or fails (the provider has no vision support, the image cannot be encoded, or the provider raises), THE app SHALL stream the error text as the analysis answer and SHALL finish the analysis, so that the window leaves its processing state.
Verify: test

#### UI-002 Clear history
WHEN the user clicks "Clear All History", THE history window SHALL ask for confirmation in a dialog; WHEN the user confirms, it SHALL empty the history file and show 0 entries, and WHEN the user cancels, it SHALL keep the history.
Verify: test

## Tasks

- [x] Tests for SCR-003, SCR-004, SCR-005 and UI-002, failing before the change (the abort cases run in a subprocess)
- [x] Delete `ModernConfirmDialog.paintEvent`; `ModernDialog` shows that the dialog needs no custom painting
- [x] Add one helper that starts a screen analysis for a window and refuses while one is running; use it from both windows
- [x] Create and show the `ScreenSelector` in Test Mode, the same way the overlay does
- [x] Make every path of `analyze_screenshot` call `callback_start`, stream errors as tokens, and end with `callback_done`
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `python -m pytest -q`
- Manual: History, then "Clear All History", then Confirm. The dialog shows, the history empties, the app keeps running.
- Manual: Test Mode, then "Capture Screen". The selector appears, the analysis streams. A second capture during streaming shows the "wait" message.
