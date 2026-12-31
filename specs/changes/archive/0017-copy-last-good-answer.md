# 0017 The copy hotkey keeps the last good answer

Status: implemented
Capabilities: answer-generation, screen-analysis, ui-sessions

## Why

In Overlay Mode, answer 1 finishes, the next answer fails, and the user presses the copy hotkey. Answer 1 is lost:

- An audio answer that fails before its first token leaves `last_answer` empty. The overlay says "No answer to copy yet" and answer 1 can no longer be copied.
- An audio answer that fails halfway is copied as partial text, and the overlay says it copied the answer.
- A failed screen analysis copies the error text "Error analyzing screenshot: ..." as if it were the answer.

`OverlayWindow.on_answer_done` always sets `last_answer` (`audio_detector_gui.py:2537-2539`), and the done signals do not say whether the answer failed: `answer_question` emits the partial text (`audio_detector_gui.py:565`), and `analyze_screenshot` passes the error text to `callback_done` (`screen_capture.py:229-232`).

## Design

A failed answer finishes with an empty text, and the overlay keeps its `last_answer` when the text is empty. A successful answer is never empty, because an empty one is already a failure (`audio_detector_gui.py:560-561`, `screen_capture.py:220-221`).

What the user sees does not change: both windows build the answer from the streamed tokens and ignore the text of the done signal (`finish_answer(source)`, `audio_detector_gui.py:2130` and `:2539`). The partial text and the error text stay on screen.

| Option | App code that changes | Existing tests that change |
|---|---|---|
| **Empty text on failure (chosen)** | `answer_question`, the `callback_done` call in `analyze_screenshot`, `OverlayWindow.on_answer_done` | `test_answers.py:98`, `test_screen_analysis.py:177-178` |
| `failed` flag on the done signals | `WorkerSignals.answer_done`, `ScreenAnalysisWorker.sig_done`, both `answer_done.emit` calls, `callback_done`, `AnalysisSlots.on_analysis_done`, both `on_answer_done` | `test_answers.py:54`, `:98`, `:116`, `test_audio_pipeline.py:565`, `test_screen_analysis.py:173-178` |
| Separate "failed" signal before the done signal | a new signal on `WorkerSignals` and `ScreenAnalysisWorker`, a new `analyze_screenshot` callback, new connections and slots in both windows, state in the overlay | `StubSignals.NAMES` in `tests/fakes.py` only |

The separate signal changes the fewest tests but the most code. The empty text is the smallest in total.

Callers of the changed code:

- `answer_done` is connected to `on_answer_done` in Test Mode (`audio_detector_gui.py:2183`), which does not read the text, and in the overlay (`:2546`).
- `callback_done` is `ScreenAnalysisWorker.sig_done.emit` (`audio_detector_gui.py:365`). It reaches `on_analysis_done` and then `on_answer_done` in both windows, and `analysis_thread.quit`, which takes no text.
- `analyze_screenshot` still returns the error text. The app ignores the return value.

Tests that change:

- `test_ans_005_...` (`tests/test_answers.py:98`): expects `""` instead of `"Part"`.
- `test_scr_005_failed_analysis_streams_error_and_finishes` (`tests/test_screen_analysis.py:177-178`): the done text is `""`, and the return value still holds the error.
- `tests/test_answers.py:116` already expects `""`.

## Requirement deltas

### ADDED

#### UI-024 Copy keeps the last good answer
WHEN the user runs the copy action, THE overlay SHALL copy the most recently finished audio answer or screen analysis that did not fail. A failed one SHALL NOT replace it. IF none has finished without a failure, THEN THE overlay SHALL leave the clipboard unchanged and SHALL show that there is no answer to copy yet.
Verify: test

### MODIFIED

#### ANS-005 Failed answers
IF the answer provider fails, THEN THE worker SHALL log the error as in CAP-004, SHALL emit `answer_done` with the question and an empty text, and SHALL NOT save the question to the history file or to the conversation memory. The text streamed before the failure SHALL stay on screen.
Verify: test

#### SCR-005 Failed analyses still finish
WHEN a screen analysis cannot run or fails (the provider has no vision support, the image cannot be encoded, the provider raises, or the model returns no text), THE app SHALL stream the error text as the analysis answer and SHALL finish the analysis with an empty text, so that the window leaves its processing state.
Verify: test

## Decisions

- When the only answer so far failed halfway, the copy hotkey says "No answer to copy yet" and leaves the clipboard unchanged, as UI-024 states. The hotkey never passes off a cut answer as a whole one. The partial text stays readable on screen.

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change. UI-024 covers: a good answer followed by an audio failure before the first token, by an audio failure halfway, and by a failed screen analysis before and after its first token; and a failure with no earlier answer
- [x] Code change
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check --select E9,F .
```

No requirement here is `Verify: manual`.
