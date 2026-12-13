# 0007 Hotkeys, answer display, audio sources and window sizes

Status: proposed
Capabilities: ui-sessions, screen-analysis, audio-capture

## Why

Backlog from the repository review on 2026-10-21. The items are independent. The review can accept, defer or split them.

- **The overlay hotkeys also reach the focused app.**
  - The hotkeys are double presses of F1 to F12 (`audio_detector_gui.py:2058-2069`, UI-001).
  - Neither listener consumes the keys. evdev reads the keyboard without grabbing it, and pynput does not suppress keys, so the focused app gets both presses too.
  - In a browser, F5 reloads the page, so a double F5 (toggle click-through) can drop a web call. F1 opens a help page, and a double F11 or F12 makes full screen or the developer tools flash on and off.
- **Answers show Markdown syntax.**
  - Models answer in Markdown: code blocks, lists and `**bold**`.
  - Both windows insert the streamed tokens as plain text (`:1804-1811`, `:2281-2288`), so the user reads backticks and asterisks. Screen analyses, which often contain code, are the hardest to read.
  - The overlay's `on_answer_done` inserts `'</div></div>'` as HTML (`:2290-2295`), which has no effect.
- **The font size hotkeys change only new answers.**
  - `_change_font_size` sets the widget font (`:2159-2173`), but the `font-size` in px in the stylesheet overrides it (`:1999`).
  - Each answer also carries its own inline `font-size` (`:2275`).
- **The overlay buffer is not bounded.**
  - After 50 answers, `_trim_old_entries` removes 8 visual lines for each new answer (`:2226-2233`).
  - An answer longer than 8 lines adds more than is removed, so the buffer grows without limit.
  - The topmost answer is cut in the middle.
- **A screen analysis that runs during an audio answer is mixed into it.**
  - Both streams use the same slots (`:258-260`) and insert at the end of the same widget.
  - Their tokens interleave.
- **Audio sources are ambiguous.**
  - On Windows, `sounddevice` lists every device once per host API (MME, DirectSound, WASAPI and WDM-KS). Each microphone appears up to four times (`:763-776`).
  - On Linux, every ALSA monitor is named "System Audio (Monitor)" and every ALSA input "Microphone" (`:713-723`).
  - The settings save the display name (`:1369`) and select it again with `Qt.MatchContains` (`:1237`). With two microphones, the first one is always selected.
- **Test Mode does not fit 768 px screens.** The window opens at (100, 100) with a size of 950×750 (`:1615`), so its bottom edge is below the screen.
- **Provider names were cut off** in the two-column grid at the default width of 520 px. 0010 shortened them, and now every provider and language name fits. UI-019 keeps it that way and needs only a test.

## Requirement deltas

### ADDED

#### UI-013 Configurable hotkeys
THE settings window SHALL let the user choose the key that triggers each overlay action and SHALL save the choice. IF the chosen key already triggers another action, THEN THE settings window SHALL refuse it and name that action.
Verify: test

#### UI-014 Answers rendered from Markdown
WHEN an answer or a screen analysis finishes, THE Test Mode window and the overlay SHALL show it rendered from Markdown: headings, lists, bold, italics, inline code, and code blocks in a monospace font with their line breaks. HTML in the answer SHALL show as text.
Verify: test

#### UI-015 Font size applies to all answers
WHEN the user changes the overlay font size, THE overlay SHALL show all answers at the new size, including the earlier ones.
Verify: test

#### UI-016 Bounded overlay buffer
THE overlay SHALL keep only the latest 50 answers, and SHALL remove each older answer whole.
Verify: test

#### UI-017 Saved source is selected exactly
WHEN the settings window opens, it SHALL select the saved audio source by an identifier that does not change when other devices are added or removed: the PulseAudio source name on Linux, and the device and host API names elsewhere. IF the saved source is no longer present, THEN it SHALL select the first source.
Verify: test

#### UI-018 Test Mode on small screens
WHEN Test Mode opens, its window SHALL fit within the available area of the primary screen.
Verify: test

#### UI-019 Full setting names
THE settings window SHALL show the full name of the selected transcription provider, answer provider, speech language and answer language at its default width.
Verify: test

#### SCR-006 Parallel answers stay apart
WHILE an answer streams in a window, IF a screen analysis starts streaming in the same window, or the other way round, THEN THE window SHALL show each stream complete under its own heading and SHALL NOT interleave their tokens.
Verify: test

#### CAP-008 Each Windows device once
WHERE the app runs on Windows, THE source list SHALL show each input device once. It SHALL use the device's WASAPI entry where one exists, and the first entry otherwise.
Verify: test

#### CAP-009 Distinct Linux source names
WHERE the app runs on Linux, THE source list SHALL name each source by its PulseAudio description, and SHALL add a number when two sources have the same description.
Verify: test

### MODIFIED

#### UI-001 Double-press hotkeys
WHEN the key of an overlay action is pressed twice within 0.4 s, THE overlay SHALL run that action. The default keys are F1 hide, F2 show, F3 quit, F4 copy the last answer, F5 toggle click-through, F6 capture the screen, F7 and F8 opacity up and down, F9 and F10 font size up and down, and F11 and F12 scroll up and down. UI-013 lets the user change them. A single press, or two presses further apart, SHALL do nothing.
Verify: test

## Open questions

- **Default hotkeys.** Should the defaults move away from F1 to F12?
  - Configurable keys (UI-013) let each user avoid a collision.
  - Better defaults would also protect users who never open the setting.
  - Ctrl+Alt plus a letter is not a safe default: on Windows it is AltGr plus that letter, which types characters on many European keyboard layouts.
  - Any new default set needs a check against the shortcuts of Chrome, Firefox, Zoom, Teams and Meet.
- **Markdown while streaming.** UI-014 renders an answer when it finishes. Rendering it again on every token looks better but costs time with each token. Decide whether that cost is acceptable.

## Tasks

- [ ] Tests for every delta, named after the requirement ID, failing before the change
- [ ] Code change
- [ ] Deltas merged into `specs/capabilities/`
- [ ] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. On Windows, the source list shows each microphone once.
  2. On Linux with two microphones, choose the second one, start and stop a session, and restart the app. The second microphone is selected.
  3. On a 1366×768 screen, the Test Mode window fits on the screen.
  4. Ask a coding question by voice. While the answer streams, capture a screen that shows code. Both answers appear complete and apart, and their code blocks use a monospace font.
