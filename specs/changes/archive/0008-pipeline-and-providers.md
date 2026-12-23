# 0008 Pipeline that keeps up, 16 kHz capture and transcript guards

Status: implemented
Capabilities: audio-capture, answer-generation

## Why

Backlog from the repository review on 2026-10-21, refreshed on 2026-12-21 against `main` plus PR #7. Model IDs from the settings file (PRV-006) moved to 0010 and are done.

- **Answering blocks the capture loop.**
  - `run()` calls `process_chunk` inside the capture loop (`audio_detector_gui.py:607`, `:614`).
  - `process_chunk` transcribes, corrects and streams the whole answer before it returns (`:552-573`, answer at `:572`).
  - Audio keeps arriving in `audio_queue`, so nothing is lost. But each later chunk waits until the answer is complete. The transcript falls behind the speaker by the length of each answer, and a follow-up question is detected late.
- **Ending a session does not stop the answer.**
  - `stop()` (`:627`) only clears `is_running`, which the capture loop reads between chunks.
  - A running answer keeps streaming into the closed window, which `session_ended` keeps alive (`:1685`). It is saved to the history file when it finishes (`:480`), and the provider keeps generating tokens nobody reads.
- **Capture runs at the device's default rate.**
  - `get_device_config` records at `default_samplerate` (`:1481-1484`), usually 44.1 or 48 kHz.
  - Whisper works at 16 kHz and resamples anyway.
  - At 44.1 kHz WebRTC VAD cannot run (CAP-001), and every upload is 2.75 times larger than at 16 kHz.
- **Auto-correct can translate.**
  - The correction prompt requires the same word count (`providers/groq_provider.py:163-172`).
  - The worker checks only that the length stays between 0.5 and 1.5 times the original (`audio_detector_gui.py:414`).
  - A translation of similar length passes, and the question is shown and answered in the wrong language.
- **Whisper hallucinations feed themselves.**
  - On noise, Whisper often returns phrases such as "Thank you for watching!".
  - The worker shows such a phrase and may answer it.
  - It then sends the phrase as the prompt for the next chunk (`:389-398`) and as earlier speech with the next question (`:573`, ANS-008). That makes the same phrase more likely again.
- **The correction prompt exists twice**, in `providers/groq_provider.py:163-172` and `providers/openai_provider.py:108-117`. Moving it to `providers/base.py` is a refactor without a requirement change. One OpenAI-compatible adapter for all providers was considered and rejected on 2026-12-13: the models need different parameters (PRV-007).

## Requirement deltas

### ADDED

#### CAP-010 Transcription keeps up while answering
WHILE an answer is being generated, THE worker SHALL keep cutting, transcribing and emitting new chunks. THE worker SHALL answer questions one at a time, in the order it detected them.
Known gap: in Overlay Mode an error shown while an answer streams appears inside that answer, because both are drawn in the same text area. Proposal 0007 changes how answers are drawn.
Verify: test

#### CAP-011 16 kHz capture
WHEN capture starts, THE app SHALL record at 16 kHz if the device accepts that rate, and otherwise at the device's default rate.
Verify: test

#### CAP-012 Corrections keep the word count
IF the corrected text has a different number of words than the transcript, THEN THE worker SHALL keep the transcript and log at warning level that it rejected the correction. THE worker SHALL count each text on its own: in a text that contains Chinese, Japanese (kanji or kana) or Thai letters, each of those letters counts as one word and nothing else counts, neither punctuation, Thai combining vowel and tone marks, nor words in other scripts; any other text is counted by its space-separated words.
Known gap: a translation with the same number of words passes. In Chinese, Japanese and Thai, a rewrite with the same number of letters passes, and in text that mixes them with other scripts, a change to the other words passes, because only the Chinese, Japanese or Thai letters count.
Verify: test

#### CAP-013 Whisper hallucinations are dropped
IF a transcript consists only of a known Whisper hallucination phrase, such as "Thank you for watching!" or "Subtitles by the Amara.org community", ignoring case, punctuation and spaces, THEN THE worker SHALL drop it: it SHALL NOT show it, answer it, send it as the prompt with the next chunk, or send it as earlier speech (ANS-008).
Verify: test

#### ANS-009 Ending a session stops the answer
WHEN a session ends, THE worker SHALL emit no more tokens of the running answer after the one in progress, SHALL NOT save that answer to the history file, and SHALL NOT start answering questions that are still waiting.
Known gap: the provider request itself ends only when its next token arrives or it fails.
Verify: test

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change
- [x] Test that the earlier speech sent with a question (ANS-008) is the speech before that question, also when the question waited for another answer (`test_ans_008_...`)
- [x] Code change
- [x] Collect the hallucination list. Include the Russian and Ukrainian subtitle credits Whisper is known to produce, because those are speech languages the app offers. Russian ones come from openai/whisper discussion #1873 and a list made from 13 hours of noise; no Ukrainian list is documented, so none was added.
- [x] Refactor without a requirement change: move the correction prompt into `providers/base.py` and use it from the Groq and OpenAI providers
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Decisions

Decided on 2026-12-21:

1. When several questions wait during a long answer, the worker answers all of them, in the order it detected them.

## Changed in the code review, before the merge

- CAP-012 counts Chinese, Japanese and Thai text by its letters. These languages are written without spaces, so a whole sentence counted as one word, and a full rewrite of the transcript, or an answer to the question, passed the check and replaced the transcript. The earlier length check would have rejected many of these. The rule works from the text alone, because the speech language can be Auto.

Two effects of CAP-010 that the proposal did not describe:

- In Test Mode, an answer that starts or finishes after the audio stream failed leaves the status at `Error / Stopped`. Answers now run beside the capture loop, so a late one would otherwise set it back to `Processing...` or `Listening...`.
- The worker remembers every error logged since the last success, not only the latest one. The capture and answer threads can fail in turns, and an error would otherwise be logged again each time the other one came between (CAP-004).

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. Start Test Mode with a device whose default rate is 44.1 kHz. The log shows 16 kHz and WebRTC VAD.
  2. Ask a question that gets a long answer, and keep talking while it streams. New transcripts keep appearing during the answer.
  3. Ask a question that gets a long answer and close the session while it streams. Open History: that question is not there.
