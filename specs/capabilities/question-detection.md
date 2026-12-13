# Question detection

Decides whether a transcribed chunk is a question that should get an answer.
Code: `AudioDetectorWorker.is_question` in `audio_detector_gui.py`; word lists, `question_cues` and `looks_like_question` in `languages.py`.

## Requirements

### DET-001 Question mark
WHEN a transcription, after trimming whitespace, ends with `?`, `？` or `؟`, THE detector SHALL classify it as a question.
Examples: `What is Docker?`, `So you used Kafka?`, `什么是闭包？` and `هل تعرف بايثون؟` are questions.
Verify: test

### DET-002 Leading question word
WHEN a transcription, compared without case and ignoring leading punctuation such as `¿` or quotes, starts with a question word or phrase of a detection language (DET-004), followed by the end of the text or by a character that is not a letter, mark or digit, THE detector SHALL classify it as a question.
Examples (English): `How does garbage collection work` is a question; `I like Python` and `Somehow it works` are not. Phrases count: `¿Por qué elegiste Go` (Spanish) is a question. Combining marks are part of a word: `कबूतर उड़ गया` (Hindi, starts with the letters of `कब`) is not a question.
Known false positive: statements that start with an auxiliary verb, such as `Have a nice day`.
Verify: test

### DET-003 Minimum length
IF a transcription is shorter than 4 characters after trimming, THEN THE detector SHALL NOT classify it as a question.
Examples: `How` and `Hm?` are not questions; `Why?` is.
Verify: test

### DET-004 Detection languages
WHERE the speech language is a specific language, THE detector SHALL use the question words of that language; WHERE it is Auto-detect, THE detector SHALL use the English question words and those of the answer language. Language names SHALL match without regard to case.
Examples: speech Auto-detect and answer `ukrainian`: `Що таке замикання` and `What is a closure` are questions, and `On my last project we used Kafka` is not. Speech Ukrainian: `What is a closure` is not a question.
Verify: test

### DET-005 Languages written without spaces
WHERE a detection language is written without spaces between words (Chinese, Japanese, Thai), THE detector SHALL classify a transcription as a question when it starts with one of that language's question words, with no word boundary needed after it, or when it ends with a question particle (`吗`, `呢`, `か`, `ですか`) before any closing punctuation.
Examples: `什么是闭包`, `你会Python吗。` and `Pythonを知っていますか` are questions; `我喜欢Python` and `かなり難しいです` are not.
Known gap: a question word in the middle of a sentence, common in Chinese and Thai, is only caught by a question mark.
Verify: test

### DET-006 Interview prompts
WHERE English is a detection language, THE detector SHALL also classify a transcription as a question when it starts with `tell me`, `tell us`, `explain`, `describe`, `walk me through` or `walk us through`.
Examples: `Tell me about yourself.` and `Walk me through your last project` are questions; `Describing it is hard` is not.
Verify: test
