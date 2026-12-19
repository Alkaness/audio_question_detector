# 0011 Hidden overlay, repeated captures, black screenshots and Wayland capture

Status: proposed
Capabilities: ui-sessions, screen-analysis

## Why

- **Showing the hidden overlay during the first answer aborts the app.**
  - While the overlay is hidden with F1, `on_answer_start` and `on_answer_token` return at once (`audio_detector_gui.py:2272`, `:2286`). `on_answer_done` does not (`:2294`).
  - If the user presses F2 while the first answer streams, the next token reaches `self._streaming_answer += token` (`:2287`). The attribute was never set, so the slot raises `AttributeError`. The app sets no `sys.excepthook`, so PyQt aborts the process.
  - After an earlier answer the same F2 does not crash. The rest of the new answer is appended to the previous answer, without its question.
  - An answer that finishes while the overlay is hidden is never shown. Only F4 can copy it, because `on_answer_done` still sets `last_answer`.
  - Screen analyses stream through the same slots (`:260-261`), so they behave the same way.
  - Errors are dropped while the overlay is hidden (`:2249`). After F2 the user does not learn that the provider failed.
- **A second capture during the region selection leaves the overlay hidden.**
  - `_capture_screen` hides the overlay and keeps `was_visible = self.isVisible()` (`:2202`). `on_captured` shows the overlay again only if `was_visible` (`:2211-2212`).
  - A second F6 while the selector is open finds the overlay already hidden, so its `was_visible` is False. Its selector replaces the first one in `self.selector` (`:2227`), and the first one's callback never runs.
  - After the user selects or cancels, the overlay stays hidden. F2 does nothing, because `is_silent` is still False (`:2135-2138`). Only F1 and then F2 bring it back.
  - The reverse also fails. If the user presses F1 during the selection, `on_captured` shows the overlay anyway, and F1 then does nothing.
- **F5 shows an overlay that F1 hid.** `_toggle_interactivity` must call `show()` (`:2116`), because `setWindowFlags` hides the window. It also does so while `is_silent` is True. The overlay appears, and F1 does nothing until F2 is pressed.
- **A black screenshot is still sent to the model.** Both windows warn (`:1851`, `:2221`) and then start the analysis anyway (`:1853`, `:2225`). The model gets an empty image, and the user waits for an answer about nothing.
- **Screen capture is black under Wayland.**
  - On this machine the session is Wayland. The three `test_captured_*.png` files in the project folder are completely black: every pixel is 0.
  - `mss` reads the X11 root window (`screen_capture.py:79-83`). Under Wayland it does not see native Wayland windows. The app only advises switching to Xorg (`audio_detector_gui.py:2598-2599`).
  - The desktop offers `org.freedesktop.portal.Screenshot`, version 2, on the session bus. `PyQt5.QtDBus` reaches that bus from the project's virtual environment, so no new dependency is needed.
  - From the source of GNOME Shell 46 (`gresource extract /usr/lib/gnome-shell/libshell-14.so /org/gnome/shell/ui/screenshot.js`):
    - `interactive=true` opens GNOME's own screenshot dialog and needs no standing permission. It also saves the image to `~/Pictures/Screenshots`, copies it to the clipboard and shows a notification.
    - That dialog fades out in 200 ms while the file is still being saved. If the fade ends first, the app is told "cancelled". With animations turned off this should always happen.
    - A second request while the dialog is open gets the same file, so the app would analyze one image twice.
    - `interactive=false` asks once for a standing permission. For an app started from a terminal, that permission covers every unsandboxed app without an app ID.
  - None of this has been tried from the app. The work starts with an experiment (see Tasks).
- **Test Mode names a hotkey it does not have.** In Coding mode it says "click 'Capture Screen' or double-press F6" (`:1887`). Test Mode listens to no hotkeys.

## Requirement deltas

### ADDED

#### UI-020 Hidden overlay keeps answers and errors
WHILE the overlay is hidden with the hide hotkey, THE overlay SHALL keep adding answers, screen analyses and error messages to its answer area. WHEN the user shows it again, it SHALL show everything that arrived while it was hidden, and an answer that is still streaming SHALL continue under its own question.
Verify: test

#### UI-021 Click-through keeps a hidden overlay hidden
WHILE the overlay is hidden with the hide hotkey, WHEN the user toggles click-through, THE overlay SHALL switch the mode and SHALL stay hidden.
Verify: test

#### SCR-007 Window comes back after a capture
WHEN a screen capture ends, because the user selected a region, cancelled, or started another capture during the selection, THE window that started it SHALL show again. IF the user hid the overlay with the hide hotkey before or during the capture, THEN THE overlay SHALL stay hidden.
Verify: test

#### SCR-008 Black screenshots are not analyzed
IF a captured region is completely black, THEN THE window SHALL warn that the screen could not be captured and SHALL NOT start an analysis.
Known gap: a region that really is pure black (#000000) everywhere is refused too.
Verify: test

#### SCR-009 Capture through the desktop portal
WHERE the app runs in a Linux Wayland session and the desktop offers `org.freedesktop.portal.Screenshot`, THE app SHALL take screenshots through the portal instead of `mss`. IF the portal refuses the request, THEN THE window SHALL say why and SHALL NOT start an analysis. A cancel in the portal SHALL count as a cancelled selection (SCR-001). IF the portal is missing, THEN THE app SHALL capture with `mss` as before.
Verify: test

#### SCR-010 One portal request at a time
WHILE a portal screenshot request is pending, THE window SHALL ignore further capture requests.
Verify: test

### MODIFIED

#### SCR-003 Capture shows the region selector
WHEN the user starts a screen capture in Test Mode or in the overlay, THE window SHALL get out of the way and show the region selector. WHEN the user selects a region, THE window SHALL stream the analysis of that region into its answer area. SCR-007 says when the window shows again.
Verify: test

## Open questions

- **Portal mode.** The experiment decides between the two.
  - `interactive=false` keeps the app's own region selector, and the app crops the portal's image. It needs one standing permission, which also covers every other unsandboxed app without an app ID. The crop must match the selector's rectangle with screen scaling and several monitors.
  - `interactive=true` needs no standing permission, and GNOME's dialog replaces the app's selector. Then SCR-003 needs another MODIFIED delta. Each capture also leaves a copy in `~/Pictures/Screenshots` and on the clipboard. It may always report "cancelled" when animations are off.
  - Decided on 2026-12-19: `interactive=false`, if the experiment shows that it works.
- **The portal's image file.** It holds a picture of the interview screen. Should the app delete it after reading? Only if the experiment shows the portal wrote it to a temporary place for this request. The app must never delete a file in the user's own folders.
- **Other desktops.** KDE and wlroots desktops have their own portal backends. Only GNOME can be checked on this machine.

## Tasks

- [ ] Experiment first, on this machine (GNOME 46, Wayland): call the portal from `PyQt5.QtDBus` with `interactive=false` and with `interactive=true`. Record where the file is written, whether a crop matches the selector's rectangle, and what happens with animations off. Write the result into this proposal and settle the open questions before the tests.
- [ ] Tests for every delta, named after the requirement ID, failing before the change. Tests fake the portal and never call D-Bus.
- [ ] Code change. From the prototype on 2026-12-13: remove the `is_silent` returns in the overlay's `on_answer_start` and `on_answer_token`, and its unused `_streaming_answer`; show errors also while hidden; in `on_captured`, show the overlay only `if not self.is_silent` and drop the `was_visible` parameter; in `_toggle_interactivity`, call `show()` only while not hidden.
- [ ] Text fix without a requirement: drop "or double-press F6" from the Test Mode hint (`:1887`).
- [ ] 0009 lists the overlay's `_streaming_answer` as dead code. This change removes it, so drop it from that list.
- [ ] Deltas merged into `specs/capabilities/`
- [ ] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, in Overlay Mode:
  1. Hide the overlay with F1 and ask a question by voice. Press F2 while the answer streams. The whole answer appears under its question, and the app keeps running. Repeat with F2 after the answer has finished.
  2. Press F6, press F6 again while the selector is open, then press Escape. The overlay comes back.
  3. Press F6, press F1 during the selection, then select a region. The overlay stays hidden. F2 shows it with the analysis.
  4. Hide the overlay with F1, then double-press F5. The overlay stays hidden. F2 shows it in the new mode.
  5. In the GNOME Wayland session on this machine, capture a region that shows code. The analysis is about that code, and no black-screen warning appears. Press F6 twice in a row: only one analysis runs.
