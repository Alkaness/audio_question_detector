# AI providers

Adapters for Groq, OpenAI and Ollama behind `providers.base.AIProvider`.
Code: `providers/`.

## Requirements

### PRV-001 Groq key rotation
WHERE several comma-separated Groq keys are configured, WHEN a call fails with a rate limit, a dropped connection or a server error, THE Groq provider SHALL try the next key at once. With the last untried key it SHALL wait and retry as it does with a single key. IF every key was rate-limited, THEN it SHALL fail with `All Groq API keys are currently rate-limited.`
Verify: test

### PRV-002 Language hint only when set
WHEN transcription is requested without a language code, THE Groq and OpenAI providers SHALL send no language hint, so that the model detects the language. WHEN a code is given, THE provider SHALL send it in the form that the model accepts: as `languages` to OpenAI's `gpt-transcribe`, and as `language` to every other model.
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

### PRV-006 Model IDs from the settings file
WHERE the settings file names a model under `models`, by provider (`groq`, `openai` or `ollama`) and by use (`transcription`, `answer`, `vision` or `correction`), THE provider SHALL use that model for that use. Otherwise it SHALL use its built-in default.
Example: `"models": {"groq": {"answer": "openai/gpt-oss-20b"}}` changes only the model that writes Groq's answers.
Verify: test

### PRV-007 Short reasoning
WHEN a model reasons before it answers, THE provider SHALL ask for the least reasoning that the model allows, and SHALL yield only the text of the answer. IF the provider does not know the options of the model, THEN it SHALL send no reasoning options.
Verify: test
