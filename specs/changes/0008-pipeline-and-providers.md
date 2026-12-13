# 0008 Pipeline that keeps up, 16 kHz capture, model settings and transcript guards

Status: proposed
Capabilities: audio-capture, providers

## Why

Backlog from the repository review on 2026-10-21. The items are independent. The review can accept, defer or split them.

- **Answering blocks the capture loop.**
  - `run()` calls `process_chunk` inside the capture loop (`audio_detector_gui.py:512-563`).
  - `process_chunk` transcribes, corrects and streams the whole answer before it returns (`:490-510`).
  - Audio keeps arriving in `audio_queue`, so nothing is lost. But each later chunk waits until the answer is complete. The transcript falls behind the speaker by the length of each answer, and a follow-up question is detected late.
  - Stopping a session also waits for the running answer.
- **Capture runs at the device's default rate.**
  - `get_source_config` records at `default_samplerate` (`:1333-1337`), usually 44.1 or 48 kHz.
  - Whisper works at 16 kHz and resamples anyway.
  - At 44.1 kHz WebRTC VAD cannot run (CAP-001), and every upload is 2.75 times larger than at 16 kHz.
- **Model IDs are hard-coded.**
  - Groq: `whisper-large-v3`, `llama-3.3-70b-versatile`, `meta-llama/llama-4-scout-17b-16e-instruct` and `llama-3.1-8b-instant` (`providers/groq_provider.py:12-13,104,159`).
  - OpenAI: `gpt-4o` for vision, and `DEFAULT_ANSWER_MODEL` (`providers/openai_provider.py:61,111`).
  - Ollama: `llama3.2` and `llava` (`providers/ollama_provider.py:14,71`).
  - When a provider retires a model, as Groq does regularly, the app fails until a new release ships.
- **Auto-correct can translate.**
  - The correction prompt requires the same word count (`providers/groq_provider.py:148-156`).
  - The worker checks only that the length stays between 0.5 and 1.5 times the original (`audio_detector_gui.py:353-362`).
  - A translation of similar length passes, and the question is shown and answered in the wrong language.
- **Whisper hallucinations feed themselves.**
  - On noise, Whisper often returns phrases such as "Thank you for watching!".
  - The worker shows such a phrase and may answer it.
  - It then sends the phrase as the prompt for the next chunk (`:331-333`), which makes the same phrase more likely again.
- **Duplicated provider code.**
  - The correction prompt is copied in `providers/groq_provider.py:148-156` and `providers/openai_provider.py:100-108`.
  - Groq and Ollama also offer OpenAI-compatible endpoints. One OpenAI-style adapter with a base URL could replace most of the three classes.
  - This is a refactor without a requirement change, so it is listed under Tasks.

## Requirement deltas

### ADDED

#### CAP-010 Transcription keeps up while answering
WHILE an answer is being generated, THE worker SHALL keep cutting, transcribing and emitting new chunks. THE worker SHALL answer questions one at a time, in the order it detected them.
Verify: test

#### CAP-011 16 kHz capture
WHEN capture starts, THE app SHALL record at 16 kHz if the device accepts that rate, and otherwise at the device's default rate.
Verify: test

#### CAP-012 Corrections keep the word count
IF the corrected text has a different number of words than the transcript, THEN THE worker SHALL keep the transcript and log that it rejected the correction.
Known gap: a translation with the same number of words passes.
Verify: test

#### CAP-013 Whisper hallucinations are dropped
IF a transcript consists only of a known Whisper hallucination phrase, such as "Thank you for watching!" or "Subtitles by the Amara.org community", THEN THE worker SHALL drop it: it SHALL NOT show it, answer it, or send it as context with the next chunk.
Verify: test

#### PRV-006 Model IDs from the config file
WHERE the config file names a model for a provider's transcription, answers, vision or correction, THE provider SHALL use that model; otherwise it SHALL use its built-in default.
Verify: test

## Tasks

- [ ] Tests for every delta, named after the requirement ID, failing before the change
- [ ] Code change
- [ ] Refactor without a requirement change: move the correction prompt into `providers/base.py`, then decide whether one OpenAI-compatible adapter replaces the Groq and Ollama classes. Any replacement must keep PRV-001 to PRV-005.
- [ ] Deltas merged into `specs/capabilities/`
- [ ] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. Start Test Mode with a device whose default rate is 44.1 kHz. The log shows 16 kHz and WebRTC VAD.
  2. Ask a question that gets a long answer, and keep talking while it streams. New transcripts keep appearing during the answer.
