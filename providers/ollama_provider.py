"""
Ollama Provider — Local models via HTTP API.
No API key needed. Requires Ollama running on localhost.
"""

import json
import requests
from providers.base import AIProvider


class OllamaProvider(AIProvider):
    """Ollama: local models via HTTP API (no API key needed)."""

    DEFAULT_MODELS = {"answer": "llama3.2", "vision": "llava"}
    BASE_URL = "http://localhost:11434"

    def __init__(self, api_key=None, **kwargs):
        super().__init__(api_key=api_key, **kwargs)
        self.base_url = kwargs.get("base_url", self.BASE_URL)

    def transcribe(self, wav_buffer, language="uk", prompt="") -> str:
        """Ollama doesn't support audio transcription natively."""
        raise NotImplementedError(
            "Ollama does not support audio transcription. "
            "Use Groq or OpenAI for transcription."
        )

    def supports_transcription(self) -> bool:
        return False

    def _post_chat(self, payload, timeout):
        try:
            resp = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                stream=True,
                timeout=timeout
            )
        except requests.ConnectionError as e:
            raise RuntimeError("Cannot connect to Ollama. Is it running? (ollama serve)") from e
        resp.raise_for_status()

        for line in resp.iter_lines():
            if line:
                data = json.loads(line)
                if data.get("error"):  # a failure after the 200 status was sent
                    raise RuntimeError(f"Ollama error: {data['error']}")
                token = data.get("message", {}).get("content", "")
                if token:
                    yield token
                if data.get("done", False):
                    return
        raise RuntimeError("Ollama closed the connection before the answer was complete.")

    def answer_stream(self, messages, model=None, **kwargs):
        # Ollama uses /api/chat with OpenAI-compatible message format
        payload = {
            "model": model or self.models["answer"],
            "messages": messages,
            "stream": True,
            "options": {
                "temperature": kwargs.get("temperature", 0.7),
                "top_p": kwargs.get("top_p", 0.9),
                "num_predict": kwargs.get("max_tokens", 300),
            }
        }
        yield from self._post_chat(payload, timeout=30)

    def supports_vision(self) -> bool:
        return True

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        """Analyze an image using Ollama's vision-capable model (e.g., llava)."""
        vision_model = model or self.models["vision"]
        payload = {
            "model": vision_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": "Analyze this screenshot and provide your response:",
                    "images": [image_base64]
                }
            ],
            "stream": True,
            "options": {
                "temperature": kwargs.get("temperature", 0.3),
                "num_predict": kwargs.get("max_tokens", 2000),
            }
        }
        yield from self._post_chat(payload, timeout=60)

