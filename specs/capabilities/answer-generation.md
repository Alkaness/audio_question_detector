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
IF the answer provider fails, THEN THE worker SHALL log the error as in CAP-004, SHALL emit `answer_done` with the text streamed so far, and SHALL NOT save the question to the history file or to the conversation memory.
Verify: test

### ANS-006 Interview type in the prompt
WHERE the interview type is Coding, THE answer prompt SHALL allow a code example; WHERE it is Non-Coding, THE prompt SHALL NOT mention code.
Verify: test

### ANS-007 Empty answers
IF the answer provider finishes without any text, THEN THE worker SHALL treat the answer as failed, as in ANS-005, and SHALL log that the model returned an empty answer.
Verify: test
