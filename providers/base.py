"""
Abstract base class for AI providers.
"""

from abc import ABC, abstractmethod


class AIProvider(ABC):
    """Base class for all AI providers."""

    DEFAULT_MODELS = {}  # model ID for each use: transcription, answer, vision, correction

    def __init__(self, api_key=None, models=None, **kwargs):
        self.api_key = api_key
        # An empty value in `models` means the default
        self.models = {**self.DEFAULT_MODELS, **{use: model for use, model in (models or {}).items() if model}}

    @abstractmethod
    def transcribe(self, wav_buffer, language="uk", prompt="") -> str:
        """Transcribe audio from a WAV buffer.
        
        Args:
            wav_buffer: BytesIO object with WAV audio data (.name must be set)
            language: ISO language code for transcription
            prompt: Context prompt to improve accuracy
            
        Returns:
            Transcribed text string. Raises on failure; the caller shows the error.
        """
        pass

    @abstractmethod
    def answer_stream(self, messages, model=None, **kwargs):
        """Generate an answer with streaming tokens.
        
        Args:
            messages: List of message dicts [{"role": "...", "content": "..."}]
            model: Optional model override
            
        Yields:
            String tokens as they arrive.
        """
        pass

    def supports_transcription(self) -> bool:
        """Override to return False if provider doesn't support transcription."""
        return True

    def supports_answer(self) -> bool:
        """Override to return False if provider doesn't support answers."""
        return True

    def supports_vision(self) -> bool:
        """Override to return True if provider supports image analysis."""
        return False

    def analyze_image(self, image_base64, system_prompt, model=None, **kwargs):
        """Analyze an image using a vision-capable model.

        Args:
            image_base64: Base64-encoded JPEG image string.
            system_prompt: System prompt for analysis context.
            model: Optional model override.

        Yields:
            String tokens as they arrive.
        """
        raise NotImplementedError("This provider does not support image analysis.")

    def correct_text(self, text) -> str:
        """Correct raw transcribed text (default: no-op).

        Args:
            text: Raw text to correct.

        Returns:
            Corrected text.
        """
        return text

