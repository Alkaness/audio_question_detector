# AI providers

Adapters for Groq, OpenAI and Ollama behind `providers.base.AIProvider`.
Code: `providers/`.

## Requirements

### PRV-001 Groq key rotation
WHERE several comma-separated Groq keys are configured, WHEN a call fails with a rate-limit error, THE Groq provider SHALL retry it with the next key, and SHALL fail with `All Groq API keys are currently rate-limited.` once every key was tried.
Verify: test

### PRV-002 Language hint only when set
WHEN transcription is requested without a language code, THE Groq and OpenAI providers SHALL leave out the `language` parameter so that Whisper detects the language.
Verify: test

### PRV-003 Capabilities
THE providers SHALL report what they support: Groq and OpenAI support transcription, answers and vision; Ollama supports answers and vision, and its `transcribe` SHALL raise `NotImplementedError`.
Verify: test

### PRV-004 Provider failures raise
IF a request to a provider fails, THEN THE provider SHALL raise an exception that describes the failure, and SHALL NOT return an empty transcript, return the uncorrected text, or yield the error text as answer tokens.
Verify: test

### PRV-005 Ollama not running
IF the Ollama server cannot be reached, THEN THE Ollama provider SHALL raise an error that tells the user to start it with `ollama serve`.
Verify: test
