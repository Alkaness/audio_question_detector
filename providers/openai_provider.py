"""
OpenAI Provider — transcription + GPT answers.
"""

try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

from providers.base import AIProvider


def _reasoning_options(model):
    """Options for the least reasoning. Other models get none, because not every model accepts `none`."""
    return {"reasoning_effort": "none"} if model.startswith("gpt-6-luna") else {}


class OpenAIProvider(AIProvider):
    """OpenAI: transcription + GPT."""

    DEFAULT_MODELS = {
        "transcription": "gpt-transcribe",
        "answer": "gpt-6-luna",
        "vision": "gpt-6-luna",
        "correction": "gpt-6-luna",
    }

    def __init__(self, api_key=None, **kwargs):
        super().__init__(api_key=api_key, **kwargs)
        if not OPENAI_AVAILABLE:
            raise ImportError("OpenAI package not installed. Run: pip install openai")
        if not api_key:
            raise ValueError("OpenAI requires an API key. Set OPENAI_API_KEY in ~/.audio_detector.env")
        self.client = OpenAI(api_key=api_key)

    def transcribe(self, wav_buffer, language="en", prompt="") -> str:
        wav_buffer.seek(0)
        model = self.models["transcription"]
        kwargs = {
            "file": wav_buffer,
            "model": model,
            "prompt": prompt
        }
        if language and model.startswith("gpt-transcribe"):
            kwargs["languages"] = [language]
        elif language:
            kwargs["language"] = language
        return self.client.audio.transcriptions.create(**kwargs).text.strip()

    def answer_stream(self, messages, model=None, **kwargs):
        model = model or self.models["answer"]
        stream = self.client.chat.completions.create(
            messages=messages,
            model=model,
            max_completion_tokens=kwargs.get("max_tokens", 1000),
            stream=True,
            **_reasoning_options(model)
        )
        for chunk in stream:
            token = chunk.choices[0].delta.content or ""
            if token:
                yield token

    def supports_vision(self) -> bool:
        return True

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        """Analyze an image using OpenAI's vision-capable model."""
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
                            "detail": "high"
                        }
                    }
                ]
            }
        ]
        stream = self.client.chat.completions.create(
            messages=messages,
            model=vision_model,
            max_completion_tokens=kwargs.get("max_tokens", 2000),
            stream=True,
            **_reasoning_options(vision_model)
        )
        for chunk in stream:
            token = chunk.choices[0].delta.content or ""
            if token:
                yield token

    def correct_text(self, text) -> str:
        """Correct raw transcribed text."""
        if not text:
            return ""
        correction = self.client.chat.completions.create(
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
            max_completion_tokens=1000,
            **_reasoning_options(self.models["correction"])
        )
        return (correction.choices[0].message.content or "").strip()


