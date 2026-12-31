# Answer generation

Builds the prompt for a detected question and streams the answer to the window.
Code: `AudioDetectorWorker.answer_question` in `audio_detector_gui.py`, `build_context_prompt` in `context_manager.py`.

## Requirements

### ANS-001 Streaming events
WHEN a question is answered, THE worker SHALL emit `answer_start` with the question, then one `answer_token` per streamed token, then `answer_done` with the question and the full answer with surrounding whitespace removed.
Verify: test

### ANS-002 Answer language
THE worker SHALL tell the model to always answer in the answer language, even when the question is in another language.
Verify: test

### ANS-003 Personalization context
THE worker SHALL put the conversation topic and, when present, the uploaded resume and the job description into the system prompt, with the resume and the job description each cut to 2000 characters.
Verify: test

### ANS-004 Conversation memory
THE worker SHALL send the last 10 successfully answered question and answer pairs as earlier conversation turns with each new question.
Verify: test

### ANS-005 Failed answers
IF the answer provider fails, THEN THE worker SHALL log the error as in CAP-004, SHALL emit `answer_done` with the question and an empty text, and SHALL NOT save the question to the history file or to the conversation memory. The text streamed before the failure SHALL stay on screen.
Verify: test

### ANS-006 Interview type in the prompt
WHERE the interview type is Coding, THE answer prompt SHALL allow a code example; WHERE it is Non-Coding, THE prompt SHALL NOT mention code.
Verify: test

### ANS-007 Empty answers
IF the answer provider finishes without any text, THEN THE worker SHALL treat the answer as failed, as in ANS-005, and SHALL log that the model returned an empty answer.
Verify: test

### ANS-008 Speech before the question
WHEN a question is answered, THE worker SHALL send with it, marked as earlier speech, the transcriptions it emitted for up to 3 chunks before the question in the same session, oldest first, whether or not they were questions. THE worker SHALL NOT add them to the conversation memory (ANS-004) or the history file.
Example: the question `How would you cache its responses?` that follows the chunk `Let's say a service gets ten thousand requests a second.` is sent together with that chunk.
Verify: test

### ANS-009 Ending a session stops the answer
WHEN a session ends, THE worker SHALL emit no more tokens of the running answer after the one in progress, SHALL NOT save that answer to the history file, and SHALL NOT start answering questions that are still waiting.
Known gap: the provider request itself ends only when its next token arrives or it fails.
Verify: test
