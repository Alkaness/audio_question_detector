# 0010 Working models

Status: implemented
Capabilities: providers, answer-generation, screen-analysis, persistence

## Why

- **Answers, corrections and screen analysis cannot work with Groq today.**
  - The app asks for `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` and `meta-llama/llama-4-scout-17b-16e-instruct` (`providers/groq_provider.py:13,104,159`).
  - Groq [shut them down](https://console.groq.com/docs/deprecations) in July and August 2026. On 2026-12-13, none of the three was in the model list that the API returned for the key in `.env`. `whisper-large-v3`, which the app uses for transcription, was.
- **The OpenAI models are next.** OpenAI [retires](https://developers.openai.com/api/docs/deprecations) `gpt-4o` and `gpt-4o-mini` on 2027-01-14 and `whisper-1` on 2027-02-26 (`providers/openai_provider.py:17-18,61`).
- **Model IDs are hard-coded**, also for Ollama (`providers/ollama_provider.py:14,71`). When a provider retires a model, the app fails until a new release ships.
- **The new models reason before they answer.** That reasoning is part of the output. Today's limits of 300 tokens for an answer and 150 for a correction (`providers/groq_provider.py:88,161`) can be used up before any text appears.
- **An empty answer counts as a success.** Checked with a fake provider that returns nothing:
  - The window shows an empty answer and no error. The worker saves the empty pair to the history and sends it to the model with the next questions (`audio_detector_gui.py:412-421`).
  - A screen analysis also ends empty, without an error (`screen_capture.py:213-225`).
- **One typo in the settings file erases the settings.** The app starts with the defaults (`audio_detector_gui.py:143-145`), and the next save replaces the file. The file with the resume and the job description behaves the same way (`context_manager.py:46-48`). Editing model IDs by hand makes such typos more likely.
- **Switching to the next Groq key is slow.** The Groq library waits and tries the limited key twice more before the app switches (`providers/groq_provider.py:34-63`). In a simulation where the server asked for a wait of 2 seconds, the switch took 4 seconds.
- **Existing installs keep their old libraries.** `launch.sh:6-10` and `launch.bat` install the requirements only when they create the virtual environment. A package that is added or updated later never reaches an existing install. An older `groq` or `openai` library does not know the new request options.

## New defaults

| Use | Groq | OpenAI |
|---|---|---|
| Transcription | `whisper-large-v3` (unchanged) | `gpt-transcribe` |
| Answers | `openai/gpt-oss-120b` | `gpt-6-luna` |
| Correction | `openai/gpt-oss-20b` | `gpt-6-luna` |
| Screen analysis | `qwen/qwen3.8-27b` | `gpt-6-luna` |

All four Groq models were in the model list. `qwen/qwen3.8-27b` is a preview model, so it may be retired sooner than the others. With PRV-006, replacing it takes one line in the settings file. Ollama keeps `llama3.2` and `llava`.

## Requirement deltas

### ADDED

#### PRV-006 Model IDs from the settings file
WHERE the settings file names a model under `models`, by provider (`groq`, `openai` or `ollama`) and by use (`transcription`, `answer`, `vision` or `correction`), THE provider SHALL use that model for that use. Otherwise it SHALL use its built-in default.
Example: `"models": {"groq": {"answer": "openai/gpt-oss-20b"}}` changes only the model that writes Groq's answers.
Verify: test

#### PRV-007 Short reasoning
WHEN a model reasons before it answers, THE provider SHALL ask for the least reasoning that the model allows, and SHALL yield only the text of the answer. IF the provider does not know the options of the model, THEN it SHALL send no reasoning options.
Verify: test

#### ANS-007 Empty answers
IF the answer provider finishes without any text, THEN THE worker SHALL treat the answer as failed, as in ANS-005, and SHALL log that the model returned an empty answer.
Verify: test

#### PER-009 Unreadable files are kept
IF the settings or the context file exists but is unreadable, for example because of a typo, THEN THE app SHALL keep it under its name plus `.bak` before it continues with the defaults. Later saves SHALL NOT change that copy. It SHALL be private as in PER-005, and it replaces an older copy.
Verify: test

### MODIFIED

#### PRV-001 Groq key rotation
WHERE several comma-separated Groq keys are configured, WHEN a call fails with a rate limit, a dropped connection or a server error, THE Groq provider SHALL try the next key at once. With the last untried key it SHALL wait and retry as it does with a single key. IF every key was rate-limited, THEN it SHALL fail with `All Groq API keys are currently rate-limited.`
Verify: test

#### PRV-002 Language hint only when set
WHEN transcription is requested without a language code, THE Groq and OpenAI providers SHALL send no language hint, so that the model detects the language. WHEN a code is given, THE provider SHALL send it in the form that the model accepts: as `languages` to OpenAI's `gpt-transcribe`, and as `language` to every other model.
Verify: test

#### SCR-005 Failed analyses still finish
WHEN a screen analysis cannot run or fails (the provider has no vision support, the image cannot be encoded, the provider raises, or the model returns no text), THE app SHALL stream the error text as the analysis answer and SHALL finish the analysis, so that the window leaves its processing state.
Verify: test

## Why the last key still waits (PRV-001)

Groq counts limits per organization, not per key. With several keys of one organization, every key is limited at the same moment. Three variants, simulated with several keys and a server that asks for a wait of 2 seconds:

| Case | Today | No waiting at all | Only the last key waits |
|---|---|---|---|
| One account per key, the first is limited | answers after 4 s | answers at once | answers at once |
| All keys in one organization, limit resets after 2 s | answers after 2 s | **fails at once** | answers after 2 s |
| The connection drops once | answers after 0.5 s | **fails at once** | answers at once |

## Tasks

- [x] First, one short test request to each of the three new Groq models with the key from `.env`: a question, a correction and a generated test image. This checks the options below and shows how many tokens the reasoning uses. Groq does not say whether reasoning counts against the token limit.
  - Result on 2026-12-13: the models accepted every option, and no reasoning appeared in the text.
  - Groq reports reasoning as part of the output tokens. The answer used 5 of its 136 tokens for reasoning, the correction of a 14-word sentence 163 of 185. The screen analysis reported no reasoning.
- [x] Tests for every delta, named after the requirement ID, failing before the change. `test_prv_002_language_param_only_when_set` changes, because `gpt-transcribe` gets `languages`.
- [x] Models: new defaults, and `models` from the settings passed through `get_provider`, which already forwards keyword arguments. Read it inside the existing `try` blocks (`audio_detector_gui.py:1381-1390`), so that a wrong shape shows the "Provider Error" dialog and does not end the app.
- [x] Request options:
  - `max_completion_tokens` replaces the deprecated `max_tokens`: 1000 for an answer and for a correction, 2000 for a screen analysis as today. The proposal first said 500 for a correction. The test showed that this is too tight: 15 seconds of speech, the longest chunk, hold about 40 words. Groq's [limits page](https://console.groq.com/docs/rate-limits) lists 8,000 tokens per minute for each of the three new models, so the limits stay moderate.
  - Reasoning: `reasoning_effort="low"` and `include_reasoning=False` for gpt-oss, and `reasoning_effort="none"` for Qwen and `gpt-6-luna`.
  - OpenAI: leave out `temperature`, `top_p` and `response_format="text"`, and read the transcript from the `text` field. The documentation does not say whether the new models accept these options.
- [x] Key rotation: call every key except the last with `with_options(max_retries=0)`, which is part of the library's public interface.
- [x] Empty answers: raise inside the existing `try` blocks of `answer_question` and `analyze_screenshot`, so that the error paths of ANS-005 and SCR-005 handle them.
- [x] Unreadable files: one helper next to `write_json_atomic` in `context_manager.py`, used by `load_config` and `load_context`. The console message names the copy.
- [x] `requirements.txt`: at least `groq` 1.7.0 and `openai` 3.35.1, the versions whose options were checked.
- [x] Launch scripts: install `requirements.txt` at every start (moved here from 0009). With nothing to install, pip took 0.4 seconds in a dry run and needed no network.
- [x] Settings window: call the providers "Groq" and "OpenAI", without model names that the settings can change.
- [x] README: replace the old model names. Explain the `models` setting, including that the app must be closed while the file is edited, because a running app overwrites it. Say that several keys of one organization share one limit.
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. Start Test Mode with Groq and ask "What is a closure?". The answer streams and contains no reasoning.
  2. In an Xorg session, use Coding mode and capture a region with code. The analysis streams.
  3. Add `"models": {"groq": {"answer": "no-such-model"}}` to `~/.audio_detector_config.json`, start the app and ask a question. The window shows Groq's error, and the history has no new entry.
  4. Add a stray comma to the same file and start the app. It starts with the default settings, and `~/.audio_detector_config.json.bak` holds the old content.
  5. Install `groq==0.9.0`, the oldest version allowed today, into `.venv` and run `./launch.sh`. The library is updated and the app starts.
- Not verified against the real service: the OpenAI changes. They follow the documentation and are tested with a fake client, because no OpenAI key is available.
