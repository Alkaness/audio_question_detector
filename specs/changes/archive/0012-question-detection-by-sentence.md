# 0012 Question detection by sentence, and the speech before a question

Status: implemented
Capabilities: question-detection, answer-generation

## Why

Interviewers rarely say a question as one clean sentence. The detector misses most of their prompts, and a question split by a pause is answered without its first half.

- **The detector treats a whole chunk as one sentence.**
  - `is_question` (`audio_detector_gui.py:366-371`) checks only whether the whole transcription ends with a question mark, or starts with a question word or prompt (`looks_like_question`, `languages.py:124-135`).
  - A chunk often holds a remark and then the question. `Thanks for that. What is a closure? Take your time.` ends with `.` and starts with `Thanks`, so it is missed.
- **Filler words at the start hide the question.**
  - `Okay, tell me about your last project.` starts with `Okay`, so the prompt `tell me` never matches.
  - The same happens with `So, how would you scale it.` and `Great. Next, can you explain REST.`
- **Common prompts are not cues.**
  - `ENGLISH_CUES` (`languages.py:84`) holds six phrases.
  - `Give me an example of a race condition.` and `Let's talk about Kafka.` are not detected.
- **Measured.** The review of 2026-12-13 used 12 spoken prompts and 16 plain statements.
  - Today's detector finds 1 of the 12 prompts. It flags 6 of the 16 statements as questions.
  - A prototype of DET-006 to DET-008 below found all 12 prompts. It flagged 7 of the 16 statements.
  - The detection code has not changed since then (`languages.py`, `is_question`).
- **A question split by a pause loses its first half.**
  - The worker ends a chunk after 0.6 s of silence (`audio_detector_gui.py:173`). An interviewer who pauses in the middle of a question produces two chunks.
  - `answer_question` (`:373-397`) sends the system prompt, the last 10 answered pairs and the current chunk. Nothing else that was said reaches the model.
  - Example: `Let's say a service gets ten thousand requests a second.`, a pause, then `How would you cache its responses?`. Only the second chunk is answered, and the model never hears the request rate.
  - `last_transcription` (`:282`, `:333-342`) keeps only the latest chunk, and uses it only as a Whisper prompt.

## Requirement deltas

### ADDED

#### DET-007 Each sentence counts
THE detector SHALL split a transcription into sentences after `.`, `!`, `?` or `؟` followed by whitespace, and after `。`, `！` or `？`, and SHALL classify the transcription as a question when any one of its sentences, checked on its own, is a question under DET-001 to DET-006 and DET-008.
Examples: `Thanks for that. What is a closure? Take your time.`, `What is a closure? Take your time.` and `你会Python吗？我做过后端。` are questions. `I worked on payments. It was fun.` is not.
Known limit: more sentences give a statement more chances to look like a question. With DET-008 and the cues of DET-006, a sample of 12 interview prompts and 16 statements gave 12 of 12 prompts found (1 before this change) and 7 of 16 statements flagged (6 before).
Verify: test

#### DET-008 English lead-ins
WHERE English is a detection language, THE detector SHALL skip lead-in words at the start of a sentence before it checks DET-002 and DET-006. The lead-ins are `so`, `okay`, `ok`, `well`, `and`, `now`, `alright`, `right`, `great`, `then`, `but`, `also`, `please` and `next`. They are compared without case and as whole words. Each may be followed by a comma, and several may come in a row.
Examples: `Okay, tell me about your last project.`, `So, how would you scale it.`, `Great. Next, can you explain REST.` and `Okay so, please explain REST` are questions. `So I worked at a bank.` and `Okay.` are not.
Other languages have no lead-ins. A prompt in another language that starts with a filler word is found only when one of its sentences ends with a question mark.
Known false positive: a statement whose first words after the lead-ins are a question word, such as `So what we did was cache it.`. Without the lead-in, `What we did was cache it.` is already a false positive of DET-002.
Verify: test

#### ANS-008 Speech before the question
WHEN a question is answered, THE worker SHALL send with it, marked as earlier speech, the transcriptions it emitted for up to 3 chunks before the question in the same session, oldest first, whether or not they were questions. THE worker SHALL NOT add them to the conversation memory (ANS-004) or the history file.
Example: the question `How would you cache its responses?` that follows the chunk `Let's say a service gets ten thousand requests a second.` is sent together with that chunk.
Verify: test

### MODIFIED

#### DET-006 Interview prompts
WHERE English is a detection language, THE detector SHALL also classify a transcription as a question when it starts with `tell me`, `tell us`, `explain`, `describe`, `walk me through`, `walk us through`, `talk me through`, `give me`, `give us`, `let's talk about`, `let's discuss`, `i'd like you to` or `i want you to`, compared without case and with `’` read as `'`.
Examples: `Tell me about yourself.`, `Walk me through your last project`, `Give me an example of a race condition.`, `Let's talk about Kafka.` and `Let’s talk about Kafka.` are questions; `Describing it is hard` is not.
Known false positives: requests that are not questions, such as `Give me a second.` and `I want you to know we use Go.`
Verify: test

## Open questions

- **How much earlier speech (ANS-008).**
  - The proposal sends the 3 chunks before the question. A chunk lasts 2 to 15 s (`audio_detector_gui.py:171-172`), so that is 6 to 45 s of speech.
  - A time limit, such as the last 30 s, would drop stale lines after a long silence. It needs a timestamp for each line.
  - Decided on 2026-12-19: a count, the 3 chunks before the question, as ANS-008 says.
- **The extra false alarm.** DET-007 and DET-008 add 1 false alarm in 16 statements. Each one costs an answer request and space in the window. Decided on 2026-12-19: accepted, as the known limit of DET-007 says.
- **Typographic apostrophes.** Whisper sometimes writes `’` instead of `'`. Then `let’s talk about` and `i’d like you to` do not match. Decided on 2026-12-19: DET-006 accepts both. The prototype did not test this.

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change
- [x] Rebuild the sample of 12 prompts and 16 statements as test data, since the prototype's copy is gone. Update the numbers in DET-007 if they differ.
- [x] Code change: split sentences and skip lead-ins in `is_question`, reusing `looks_like_question` and `question_cues` in `languages.py`; add the new prompts to `ENGLISH_CUES`; keep the last 3 transcriptions in the worker and send them in `answer_question`
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual, in Test Mode with a microphone:
  1. Say `Okay, tell me about your last project.` An answer streams.
  2. Say `Let's say a service gets ten thousand requests a second.`, pause for a second, then say `How would you cache its responses?`. The answer takes the request rate into account.
