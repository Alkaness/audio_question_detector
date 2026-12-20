# 0003 Separate speech and answer languages; question detection gaps

Status: implemented
Capabilities: question-detection, audio-capture, answer-generation, ui-sessions

## Why

- **One setting drives three things.** The "Language" setting (`audio_detector_gui.py:1008-1022`) is the Whisper transcription language (`:324`), the source of question words (`:280`) and the answer language (`:375`). If the interviewer speaks English and the user wants answers in Ukrainian, Whisper is told that the English speech is Ukrainian and transcribes it badly.
- **A typo or a different case silently means English.** The language field is editable, but lookups are exact: `get_whisper_code("ukrainian")` returns `"en"`, and `get_question_words("ukrainian")` returns no words (`languages.py:84-123`).
- **Detection gaps (verified):**
  - `什么是闭包？` is not detected. The full-width `？` is not checked, and Chinese has no spaces, so the "first word" is the whole sentence.
  - Question phrases such as `por qué`, `o que`, `po co` can never match, because only the first word is compared.
  - `Tell me about yourself.` is not detected.
  - `Why?` is not detected, because the minimum length is 5 characters.
- Auto-detect cannot use the question words of every language. That union contains Vietnamese `ai`, Catalan `on` and German `was`, so English statements such as "On my last project…" would count as questions. Auto-detect uses English plus the answer language instead.
- Matching question words as a prefix in Chinese and Japanese must not treat the Japanese particle `か` as an opener, or `かなり難しいです` ("it is quite hard") would count as a question. The particles in the word lists (`吗`, `呢`, `か`, `ですか`) end a question, so they are matched at the end.

## Requirement deltas

### ADDED

#### DET-004 Detection languages
WHERE the speech language is a specific language, THE detector SHALL use the question words of that language; WHERE it is Auto-detect, THE detector SHALL use the English question words and those of the answer language. Language names SHALL match without regard to case.
Examples: speech Auto-detect and answer `ukrainian`: `Що таке замикання` and `What is a closure` are questions, and `On my last project we used Kafka` is not. Speech Ukrainian: `What is a closure` is not a question.
Verify: test

#### DET-005 Languages written without spaces
WHERE a detection language is written without spaces between words (Chinese, Japanese, Thai), THE detector SHALL classify a transcription as a question when it starts with one of that language's question words, with no word boundary needed after it, or when it ends with a question particle (`吗`, `呢`, `か`, `ですか`) before any closing punctuation.
Examples: `什么是闭包`, `你会Python吗。` and `Pythonを知っていますか` are questions; `我喜欢Python` and `かなり難しいです` are not.
Known gap: a question word in the middle of a sentence, common in Chinese and Thai, is only caught by a question mark.
Verify: test

#### DET-006 Interview prompts
WHERE English is a detection language, THE detector SHALL also classify a transcription as a question when it starts with `tell me`, `tell us`, `explain`, `describe`, `walk me through` or `walk us through`.
Examples: `Tell me about yourself.` and `Walk me through your last project` are questions; `Describing it is hard` is not.
Verify: test

#### CAP-006 Speech language
WHERE the speech language is Auto-detect, THE worker SHALL send no language code to the transcription provider; otherwise it SHALL send the Whisper code of the selected speech language.
Verify: test

#### UI-003 Speech and answer language settings
THE settings window SHALL offer a Speech Language list with Auto-detect followed by every registry language, and an Answer Language field that lists the registry languages and also accepts a typed name. WHEN a session starts, THE settings window SHALL save both choices (`speech_language` and `language`) and pass them to the session, and SHALL show them again the next time it opens.
Verify: test

### MODIFIED

#### DET-001 Question mark
WHEN a transcription, after trimming whitespace, ends with `?`, `？` or `؟`, THE detector SHALL classify it as a question.
Examples: `What is Docker?`, `So you used Kafka?`, `什么是闭包？` and `هل تعرف بايثون؟` are questions.
Verify: test

#### DET-002 Leading question word
WHEN a transcription, compared without case and ignoring leading punctuation such as `¿` or quotes, starts with a question word or phrase of a detection language (DET-004), followed by the end of the text or by a character that is not a letter, mark or digit, THE detector SHALL classify it as a question.
Examples (English): `How does garbage collection work` is a question; `I like Python` and `Somehow it works` are not. Phrases count: `¿Por qué elegiste Go` (Spanish) is a question. Combining marks are part of a word: `कबूतर उड़ गया` (Hindi, starts with the letters of `कब`) is not a question.
Known false positive: statements that start with an auxiliary verb, such as `Have a nice day`.
Verify: test

#### DET-003 Minimum length
IF a transcription is shorter than 4 characters after trimming, THEN THE detector SHALL NOT classify it as a question.
Examples: `How` and `Hm?` are not questions; `Why?` is.
Verify: test

#### ANS-002 Answer language
THE worker SHALL tell the model to always answer in the answer language, even when the question is in another language.
Verify: test

## Tasks

- [x] Tests for DET-001 to DET-006, CAP-006 and UI-003, failing before the change
- [x] `languages.py`: case-insensitive `get_language_by_name`; `question_cues(language_names)` and `looks_like_question(text, cues)`
- [x] Worker: `speech_language` parameter (default `"Auto"`) for the Whisper code and the detection languages; question marks `?`, `？`, `؟`; minimum length 4
- [x] Settings: Speech Language list and Answer Language field in one row; config key `speech_language` (default `"Auto"`); Test Mode and the overlay pass it to the worker
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `python -m pytest -q`
- Manual: Speech Language Auto-detect, Answer Language Ukrainian. Ask an English question. The transcript is English and the answer is Ukrainian.
