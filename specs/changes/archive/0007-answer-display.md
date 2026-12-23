# 0007 Answer display: Markdown, font size, bounded overlay, parallel answers

Status: implemented
Capabilities: ui-sessions, screen-analysis, audio-capture

## Why

From the repository review on 2026-10-21. This file was the UX backlog. The hotkey, audio source and window size items moved to proposals 0013 and 0014.

- **Answers show Markdown syntax.**
  - Models answer in Markdown: code blocks, lists and `**bold**`. The coding screen prompt even asks for bold headings (`screen_capture.py:138-143`).
  - Both windows insert the streamed tokens as plain text (`audio_detector_gui.py:1980-1986`, `:2434-2439`) and never format them, so the user reads backticks and asterisks. Screen analyses, which often contain code, are the hardest to read.
  - When an answer finishes, both windows only insert closing HTML tags (`:1995`, `:2445`). The tags they are meant to close were parsed in an earlier call, so they close nothing.
- **The font size hotkeys do not change the answers already shown.**
  - `_change_font_size` sets the widget font (`:2332-2335`), but the `font-size` in the widget's stylesheet overrides it (`:2174`).
  - Each question and answer also carries its own inline `font-size`, fixed when the answer starts (`:2424-2430`).
- **The overlay buffer is not bounded.**
  - After 50 answers, `_trim_old_entries` removes 8 visual lines for each new answer (`:2395-2402`).
  - An answer longer than 8 lines adds more than is removed, so the buffer grows without limit.
  - The topmost answer is cut in the middle.
- **A screen analysis that runs during an audio answer is mixed into it.**
  - Both streams are connected to the same slots of the window (`:329-331` for the analysis, `:2047-2049` and `:2451-2453` for the audio answers). The slots cannot tell which stream a token belongs to.
  - Every token goes to the end of the same widget. The second stream's heading lands inside the first answer, and after it the tokens interleave.
- **Overlay messages land inside an answer that is still streaming.**
  - Errors (`:2417`), warnings about a capture (`:2361`, `:2383`) and notices such as "Font size" and "Answer copied" (`:2282`, `:2315`, `:2321`, `:2337`, `:2348`) are appended at the end of the overlay's text. The next token is inserted right after them.
  - CAP-010 records this as a known gap for errors. Test Mode is not affected, because it shows messages in a separate log (`:1942`).

## Requirement deltas

### ADDED

#### UI-014 Answers rendered from Markdown
WHEN an answer or a screen analysis finishes, THE Test Mode window and the overlay SHALL show it rendered from Markdown: headings, lists, bold, italics, inline code, and code blocks in a monospace font with their line breaks. HTML in the answer SHALL show as text.
Verify: test

#### UI-015 Font size applies to all answers
WHEN the user changes the overlay font size, THE overlay SHALL show all answers at the new size, including the earlier ones.
Verify: test

#### UI-016 Bounded overlay buffer
THE overlay SHALL keep only the latest 50 answers, counting audio answers and screen analyses alike. It SHALL remove each older answer whole, together with its question and the messages shown before the next question.
Verify: test

#### UI-022 Messages stay outside a streaming answer
WHILE an answer or a screen analysis streams in the overlay, WHEN the overlay shows an error or a notice, THE overlay SHALL show it outside that answer, and the answer SHALL continue under its own question without the message in its text.
Verify: test

#### SCR-006 Parallel answers stay apart
WHILE an answer streams in a window, IF a screen analysis starts streaming in the same window, or the other way round, THEN THE window SHALL show each stream complete under its own heading and SHALL NOT interleave their tokens.
Verify: test

### MODIFIED

#### CAP-010 Transcription keeps up while answering
WHILE an answer is being generated, THE worker SHALL keep cutting, transcribing and emitting new chunks. THE worker SHALL answer questions one at a time, in the order it detected them.
Verify: test

## Decisions

- **Markdown renders when the answer finishes, not on every token.** While an answer streams, its text shows as plain text, as today. Rendering again on every token would cost time with each token.

## Tasks

- [x] Check first, with the installed PyQt5, that Qt's Markdown import can meet UI-014: HTML shown as text (`QTextDocument.MarkdownNoHTML`), code blocks in a monospace font with their line breaks, and text sizes that follow UI-015. Record the result here.
  - Result with Qt 5.15.14: it can. `MarkdownNoHTML` shows HTML as text, code blocks keep their line breaks and indentation, and heading sizes follow the window's font size.
  - The app has to replace the font of code. Qt gives it a fixed point size, which ignores UI-015, and marks code blocks with no monospace flag.
  - The app also has to start each question and message with a clean paragraph. `QTextEdit.append` continues the list or code block above it.
  - Qt leaves one empty line below a code block. It stays, except at the end of an answer.
  - Qt joins lines that a single newline separates, and numbers every list from 1, also one that continues after a code block. The app prepares the text so that line breaks and numbers stay.
  - Inline code inside bold or italic text shows without the bold or italics. Qt drops them.
- [x] Tests for every ADDED delta, named after the requirement ID, failing before the change. CAP-010 only loses its known gap: its behavior and its tests stay as they are, and UI-022 tests what the gap described.
- [x] Code change: UI-014 and SCR-006 in both windows, UI-015, UI-016 and UI-022 in the overlay. Points to keep:
  - Render the text that was streamed, not the `answer` argument of `on_answer_done`. When a screen analysis fails midway, that argument holds only the error message (`screen_capture.py:221-228`), and the partial text would disappear.
  - F4 still copies the answer's Markdown source (`last_answer`, `audio_detector_gui.py:2442`).
  - A hidden overlay still collects answers (UI-020). Its tests in `tests/test_ui.py:299-338` compare exact text lines such as `A: A tree with order.`
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, with a real provider:
  1. In Test Mode (Coding), ask a coding question by voice. While the answer streams, capture a screen that shows code. Both answers appear complete, each under its own heading, and their code blocks use a monospace font.
  2. Repeat step 1 in Overlay Mode, with F6 for the capture.
  3. In Overlay Mode, with at least two finished answers, double-press F9 and then F10. All answers change size, including their code blocks.
  4. In Overlay Mode, double-press F9 and F7 while an answer streams. The "Font size" and "Opacity" notices appear outside the answer, and the finished answer reads without a break.
