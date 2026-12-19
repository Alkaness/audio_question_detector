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
WHERE English is a detection language, THE detector SHALL also classify a transcription as a question when it starts with `tell me`, `tell us`, `explain`, `describe`, `walk me through`, `walk us through`, `talk me through`, `give me`, `give us`, `let's talk about`, `let's discuss`, `i'd like you to` or `i want you to`, compared without case and with `’` read as `'`.
Examples: `Tell me about yourself.`, `Walk me through your last project`, `Give me an example of a race condition.`, `Let's talk about Kafka.` and `Let’s talk about Kafka.` are questions; `Describing it is hard` is not.
Known false positives: requests that are not questions, such as `Give me a second.` and `I want you to know we use Go.`
Verify: test

### DET-007 Each sentence counts
THE detector SHALL split a transcription into sentences after `.`, `!`, `?` or `؟` followed by whitespace, and after `。`, `！` or `？`, and SHALL classify the transcription as a question when any one of its sentences, checked on its own, is a question under DET-001 to DET-006 and DET-008.
Examples: `Thanks for that. What is a closure? Take your time.`, `What is a closure? Take your time.` and `你会Python吗？我做过后端。` are questions. `I worked on payments. It was fun.` is not.
Known limit: more sentences give a statement more chances to look like a question. With DET-008 and the cues of DET-006, a sample of 12 interview prompts and 16 statements gave 12 of 12 prompts found (1 before this change) and 7 of 16 statements flagged (6 before).
Verify: test

### DET-008 English lead-ins
WHERE English is a detection language, THE detector SHALL skip lead-in words at the start of a sentence before it checks DET-002 and DET-006. The lead-ins are `so`, `okay`, `ok`, `well`, `and`, `now`, `alright`, `right`, `great`, `then`, `but`, `also`, `please` and `next`. They are compared without case and as whole words. Each may be followed by a comma, and several may come in a row.
Examples: `Okay, tell me about your last project.`, `So, how would you scale it.`, `Great. Next, can you explain REST.` and `Okay so, please explain REST` are questions. `So I worked at a bank.` and `Okay.` are not.
Other languages have no lead-ins. A prompt in another language that starts with a filler word is found only when one of its sentences ends with a question mark.
Known false positive: a statement whose first words after the lead-ins are a question word, such as `So what we did was cache it.`. Without the lead-in, `What we did was cache it.` is already a false positive of DET-002.
Verify: test
