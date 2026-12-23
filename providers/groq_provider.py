"""
Groq AI Provider — Whisper transcription + answers from open models.
"""

import logging

from groq import APIConnectionError, Groq, InternalServerError, RateLimitError
from providers.base import AIProvider

log = logging.getLogger("audio_detector")


def _reasoning_options(model):
    """Options for the least reasoning. Other models get none, because they could reject the request."""
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": "low", "include_reasoning": False}
    if model.startswith("qwen/qwen3"):
        return {"reasoning_effort": "none"}
    return {}


class GroqProvider(AIProvider):
    """Groq: fast inference for Whisper + open models."""

    DEFAULT_MODELS = {
        "transcription": "whisper-large-v3",
        "answer": "openai/gpt-oss-120b",
        "vision": "qwen/qwen3.8-27b",  # preview model: Groq can retire it at short notice
        "correction": "openai/gpt-oss-20b",
    }

    def __init__(self, api_key=None, **kwargs):
        super().__init__(api_key=api_key, **kwargs)
        if not api_key:
            raise ValueError("Groq requires an API key. Set GROQ_API_KEY in ~/.audio_detector.env")
        
        # Split comma-separated keys and strip whitespace
        if isinstance(api_key, str):
            self.api_keys = [k.strip() for k in api_key.split(",") if k.strip()]
        elif isinstance(api_key, list):
            self.api_keys = api_key
        else:
            self.api_keys = [api_key]

        if not self.api_keys:
            raise ValueError("Groq requires at least one valid API key.")

        self.current_key_index = 0
        self.client = Groq(api_key=self.api_keys[self.current_key_index])

    def _execute_with_retry(self, api_call_func):
        """Run api_call_func(client) with one key after the other until a key works.

        Only the last key waits and retries. The keys can belong to one organization,
        and then they share its rate limit: without that wait, all of them fail at once.
        """
        first, count = self.current_key_index, len(self.api_keys)
        errors = []
        for attempt in range(count):
            index = (first + attempt) % count
            is_last = attempt == count - 1
            client = self.client.with_options(api_key=self.api_keys[index],
                                              max_retries=self.client.max_retries if is_last else 0)
            try:
                result = api_call_func(client)
            except (RateLimitError, APIConnectionError, InternalServerError) as e:
                log.warning(f"[Groq] Key {index + 1} of {count} failed: {type(e).__name__}")
                errors.append(e)
            else:
                self.current_key_index = index
                return result

        if count > 1 and all(isinstance(e, RateLimitError) for e in errors):
            raise RuntimeError("All Groq API keys are currently rate-limited.") from errors[-1]
        raise errors[-1]

    def transcribe(self, wav_buffer, language="en", prompt="") -> str:
        def _do_transcribe(client):
            wav_buffer.seek(0)
            kwargs = {
                "file": wav_buffer,
                "model": self.models["transcription"],
                "response_format": "text",
                "prompt": prompt,
                "temperature": 0.0
            }
            if language:
                kwargs["language"] = language
            return client.audio.transcriptions.create(**kwargs)

        transcription = self._execute_with_retry(_do_transcribe)
        return transcription.strip() if transcription else ""

    def answer_stream(self, messages, model=None, **kwargs):
        model = model or self.models["answer"]

        def _get_stream(client):
            return client.chat.completions.create(
                messages=messages,
                model=model,
                temperature=kwargs.get("temperature", 0.7),
                max_completion_tokens=kwargs.get("max_tokens", 1000),
                top_p=kwargs.get("top_p", 0.9),
                stream=True,
                **_reasoning_options(model)
            )

        stream = self._execute_with_retry(_get_stream)
        for chunk in stream:
            token = chunk.choices[0].delta.content or ""
            if token:
                yield token

    def supports_vision(self) -> bool:
        return True

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        """Analyze an image using Groq's vision-capable model."""
        vision_model = model or self.models["vision"]
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Analyze this screenshot and provide your response:"
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_base64}",
                        }
                    }
                ]
            }
        ]

        def _get_vision_stream(client):
            return client.chat.completions.create(
                messages=messages,
                model=vision_model,
                temperature=kwargs.get("temperature", 0.3),
                max_completion_tokens=kwargs.get("max_tokens", 2000),
                stream=True,
                **_reasoning_options(vision_model)
            )

        stream = self._execute_with_retry(_get_vision_stream)
        for chunk in stream:
            token = chunk.choices[0].delta.content or ""
            if token:
                yield token

    def correct_text(self, text) -> str:
        """Correct raw transcribed text."""
        if not text:
            return ""
        
        def _do_correct(client):
            correction = client.chat.completions.create(
                messages=[
                    {"role": "system", "content":
                        "You are a speech recognition text corrector.\n"
                        "Strict rules:\n"
                        "1. Fix ONLY individual words that are obviously garbled IT terms\n"
                        "2. NEVER add new words or sentences\n"
                        "3. NEVER delete words\n"
                        "4. NEVER explain or expand the text\n"
                        "5. The word count in your response must match the original\n"
                        "6. If the text is already correct, return it unchanged\n"
                        "Examples: 'paithan' → 'Python', 'rest apay' → 'REST API', 'dokker' → 'Docker'."},
                    {"role": "user", "content": text}
                ],
                model=self.models["correction"],
                temperature=0.0,
                max_completion_tokens=1000,
                **_reasoning_options(self.models["correction"])
            )
            return (correction.choices[0].message.content or "").strip()

        return self._execute_with_retry(_do_correct)


