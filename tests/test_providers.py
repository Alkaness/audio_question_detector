from io import BytesIO
from types import SimpleNamespace

import pytest
import requests

from providers import ANSWER_PROVIDERS, TRANSCRIPTION_PROVIDERS, get_provider, groq_provider, ollama_provider, openai_provider
from providers.groq_provider import GroqProvider
from providers.openai_provider import OpenAIProvider


class FakeClient:
    """Stand-in for the Groq and OpenAI SDK clients. Keys in `rate_limited` fail with a 429."""

    rate_limited = set()

    def __init__(self, api_key=None, **kwargs):
        self.api_key = api_key
        self.transcribe_kwargs = []
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._transcribe))

    def _transcribe(self, **kwargs):
        self.transcribe_kwargs.append(kwargs)
        if self.api_key in self.rate_limited:
            raise RuntimeError("Error code: 429 - rate limit reached")
        return " hello "


@pytest.fixture(autouse=True)
def fake_clients(monkeypatch):
    monkeypatch.setattr(groq_provider, "Groq", FakeClient)
    monkeypatch.setattr(openai_provider, "OpenAI", FakeClient)
    monkeypatch.setattr(openai_provider, "OPENAI_AVAILABLE", True)
    monkeypatch.setattr(FakeClient, "rate_limited", set())


def wav():
    buffer = BytesIO(b"RIFF....WAVE")
    buffer.name = "audio.wav"
    return buffer


def test_prv_001_groq_rotates_to_next_key_on_rate_limit():
    FakeClient.rate_limited = {"k1"}
    provider = GroqProvider(api_key="k1, k2")
    assert provider.transcribe(wav()) == "hello"
    assert provider.client.api_key == "k2"


def test_prv_001_groq_gives_up_after_every_key():
    provider = GroqProvider(api_key="k1,k2")

    def always_limited():
        raise RuntimeError("429 Too Many Requests")

    with pytest.raises(Exception, match="All Groq API keys are currently rate-limited."):
        provider._execute_with_retry(always_limited)


@pytest.mark.parametrize("cls", [GroqProvider, OpenAIProvider])
def test_prv_002_language_param_only_when_set(cls):
    provider = cls(api_key="k")
    assert provider.transcribe(wav(), language=None) == "hello"
    assert provider.transcribe(wav(), language="uk") == "hello"
    without, with_language = provider.client.transcribe_kwargs
    assert "language" not in without
    assert with_language["language"] == "uk"


def test_prv_003_capabilities():
    assert TRANSCRIPTION_PROVIDERS == ["groq", "openai"]
    assert ANSWER_PROVIDERS == ["groq", "openai", "ollama"]
    for key in ("groq", "openai"):
        provider = get_provider(key, api_key="k")
        assert provider.supports_transcription() and provider.supports_answer() and provider.supports_vision()
    ollama = get_provider("ollama")
    assert not ollama.supports_transcription()
    assert ollama.supports_answer() and ollama.supports_vision()
    with pytest.raises(NotImplementedError):
        ollama.transcribe(wav())


class BrokenClient:
    """Groq and OpenAI SDK client whose every request fails like a bad API key."""

    def __init__(self, api_key=None, **kwargs):
        def fail(**kwargs):
            raise RuntimeError("Error code: 401 - Invalid API Key")

        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=fail))
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=fail))


@pytest.mark.parametrize("cls", [GroqProvider, OpenAIProvider])
def test_prv_004_cloud_providers_raise(monkeypatch, cls):
    monkeypatch.setattr(groq_provider, "Groq", BrokenClient)
    monkeypatch.setattr(openai_provider, "OpenAI", BrokenClient)
    provider = cls(api_key="k")
    calls = [
        lambda: provider.transcribe(wav()),
        lambda: list(provider.answer_stream([{"role": "user", "content": "Q"}])),
        lambda: list(provider.analyze_image("aGk=", "Describe it.")),
        lambda: provider.correct_text("paithan"),
    ]
    for call in calls:
        with pytest.raises(RuntimeError, match="401"):
            call()


def test_prv_004_ollama_raises_http_errors(monkeypatch):
    def server_error(*args, **kwargs):
        response = requests.Response()
        response.status_code = 500
        return response

    monkeypatch.setattr(ollama_provider.requests, "post", server_error)
    provider = get_provider("ollama")
    with pytest.raises(requests.HTTPError):
        list(provider.answer_stream([{"role": "user", "content": "Q"}]))
    with pytest.raises(requests.HTTPError):
        list(provider.analyze_image("aGk=", "Describe it."))


def test_prv_005_ollama_not_running_says_how_to_start(monkeypatch):
    def refused(*args, **kwargs):
        raise requests.ConnectionError("Connection refused")

    monkeypatch.setattr(ollama_provider.requests, "post", refused)
    provider = get_provider("ollama")
    with pytest.raises(RuntimeError, match="ollama serve"):
        list(provider.answer_stream([{"role": "user", "content": "Q"}]))
    with pytest.raises(RuntimeError, match="ollama serve"):
        list(provider.analyze_image("aGk=", "Describe it."))
