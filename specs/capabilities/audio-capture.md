# Audio capture and transcription

Captures audio from the selected source, cuts it into chunks at pauses, skips chunks without speech and sends the rest to the transcription provider.
Code: `AudioDetectorWorker` in `audio_detector_gui.py`; `set_default_source` and `restore_default_source` there switch the Linux default source.

## Requirements

### CAP-001 Speech detection backend
WHERE the `webrtcvad` module is installed and the sample rate is 8, 16, 32 or 48 kHz, THE worker SHALL decide whether a chunk contains speech with WebRTC VAD; otherwise it SHALL use an RMS threshold of 0.01. WHEN the worker starts, it SHALL log which of the two it uses and, for the RMS threshold, why.
Verify: test

### CAP-002 Chunking at pauses
WHILE capturing, THE worker SHALL cut the buffer at the end of the first 0.6 s window that starts at least 2 s into the buffer and whose RMS is below 0.008, and SHALL force a cut at 15 s when no such window exists.
Verify: test

### CAP-003 Silent chunks are skipped
WHEN a chunk contains no speech, THE worker SHALL NOT send it for transcription.
Verify: test

### CAP-004 Transcription errors are logged once
IF transcribing a chunk fails, THEN THE worker SHALL log the error at error level, and SHALL NOT log the same error again until a transcription or an answer succeeds.
Verify: test

### CAP-005 One stop status
WHEN the capture loop ends, THE worker SHALL emit `stopped` exactly once: with `error` if the audio stream failed, and with `stopped` otherwise.
Verify: test

### CAP-006 Speech language
WHERE the speech language is Auto-detect, THE worker SHALL send no language code to the transcription provider; otherwise it SHALL send the Whisper code of the selected speech language.
Verify: test

### CAP-007 Default source restored
WHERE the app runs on Linux, WHEN a session starts, THE app SHALL remember the current default source before it makes the selected source the default; WHEN the session ends or the app quits, it SHALL make the remembered source the default again.
Known gap: if the process is killed, for example with SIGKILL, the default source stays changed.
Verify: test
