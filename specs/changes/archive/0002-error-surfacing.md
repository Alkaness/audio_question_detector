# 0002 Show provider errors instead of hiding them

Status: implemented
Capabilities: providers, audio-capture, answer-generation

## Why

- **Provider errors are invisible.** Every provider method catches all exceptions and `print()`s them (`providers/groq_provider.py:82,103,147,179`, `openai_provider.py:42,60,101,129`, `ollama_provider.py:62,107`). Packaged builds have no console, so nobody sees the message.
- **A bad API key looks like silence.** `transcribe` returns `""` on any error, so the worker treats every chunk as having no words. The window stays on "Listening..." and shows nothing.
- **Error text is stored as an answer.** `answer_stream` and `analyze_image` yield `"Error: …"` as answer tokens. The worker saves that text to the history file and to the conversation memory, and sends it back to the model as an earlier assistant turn.
- **A failed answer never finishes.** When `answer_question` fails (`audio_detector_gui.py:404`), it logs the error but never emits `answer_done`, so Test Mode stays on "Processing..." and the overlay's answer block stays open.
- **The error state of a session is overwritten.** When the audio stream fails, `run()` emits `stopped("error")` (`audio_detector_gui.py:539`) and then its `finally` block emits `stopped("stopped")`, so the window shows "Stopped" instead of the error state.
- Once providers raise, a bad API key would log the same error for every chunk. The worker logs a repeated error only once.

## Requirement deltas

### ADDED

#### PRV-004 Provider failures raise
IF a request to a provider fails, THEN THE provider SHALL raise an exception that describes the failure, and SHALL NOT return an empty transcript, return the uncorrected text, or yield the error text as answer tokens.
Verify: test

#### PRV-005 Ollama not running
IF the Ollama server cannot be reached, THEN THE Ollama provider SHALL raise an error that tells the user to start it with `ollama serve`.
Verify: test

#### CAP-004 Transcription errors are logged once
IF transcribing a chunk fails, THEN THE worker SHALL log the error at error level, and SHALL NOT log the same error again until a transcription or an answer succeeds.
Verify: test

#### CAP-005 One stop status
WHEN the capture loop ends, THE worker SHALL emit `stopped` exactly once: with `error` if the audio stream failed, and with `stopped` otherwise.
Verify: test

#### ANS-005 Failed answers
IF the answer provider fails, THEN THE worker SHALL log the error as in CAP-004, SHALL emit `answer_done` with the text streamed so far, and SHALL NOT save the question to the history file or to the conversation memory.
Verify: test

### MODIFIED

#### ANS-004 Conversation memory
THE worker SHALL send the last 10 successfully answered question and answer pairs as earlier conversation turns with each new question.
Verify: test

## Tasks

- [x] Tests for PRV-004, PRV-005, CAP-004, CAP-005 and ANS-005, failing before the change
- [x] Remove the catch-all `try`/`except` blocks from the Groq, OpenAI and Ollama providers; Ollama raises `RuntimeError` with the `ollama serve` hint on a connection error
- [x] Worker: one `_log_error` that skips a repeat of the last error, reset after a successful transcription or answer
- [x] Worker: `answer_question` always ends with `answer_done`, and saves to history and memory only on success
- [x] Worker: `run()` emits `stopped` once
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `python -m pytest -q`
- Manual: set `GROQ_API_KEY=bad` in `.env`, start Test Mode and speak. One "Transcription error: … 401 …" line appears in the log, and nothing is written to the history.
- Manual: choose Ollama as the answer provider without `ollama serve` running and ask a question. The log says to run `ollama serve`, and the status goes back to "Listening...".
