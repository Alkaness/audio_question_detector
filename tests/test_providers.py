import json
import re
import time
from io import BytesIO
from itertools import repeat
from types import SimpleNamespace

import groq
import httpx
import openai
import pytest
import requests

from providers import ANSWER_PROVIDERS, TRANSCRIPTION_PROVIDERS, get_provider, groq_provider, ollama_provider, openai_provider

FORM_FIELD = re.compile(rb'name="([^"]+)"\r\n\r\n(.*?)\r\n--', re.S)


class FakeApi:
    """Stands in for the Groq and OpenAI servers. The real client libraries call it, without a network."""

    def __init__(self):
        self.keys = []      # the API key of every request
        self.bodies = []    # the fields of every successful request
        self.failures = {}  # API key -> iterator of failures, each an HTTP status or an exception class
        self.waits = []     # seconds the library waited before each retry

    def __call__(self, request):
        key = request.headers["Authorization"].removeprefix("Bearer ")
        self.keys.append(key)
        failure = next(self.failures.get(key, iter(())), None)
        if isinstance(failure, int):
            return httpx.Response(failure, headers={"retry-after": "2"}, json={"error": {"message": "Not now"}})
        if failure:
            raise failure("Connection dropped")

        if request.url.path.endswith("/audio/transcriptions"):
            body = {name.decode(): value.decode() for name, value in FORM_FIELD.findall(request.content)}
            self.bodies.append(body)
            if body.get("response_format") == "text":
                return httpx.Response(200, text=" hello ")
            return httpx.Response(200, json={"text": " hello "})

        body = json.loads(request.content)
        self.bodies.append(body)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"index": 0, "message": {"content": " Python "}}]})
        deltas = [{"reasoning": "Let me think."}, {"content": "Hi"}, {"content": " there"}, {}]
        events = [json.dumps({"choices": [{"index": 0, "delta": delta}]}) for delta in deltas] + ["[DONE]"]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text="".join(f"data: {event}\n\n" for event in events))


@pytest.fixture(autouse=True)
def api(monkeypatch):
    server = FakeApi()

    def connected(client_class):
        return lambda **kwargs: client_class(http_client=httpx.Client(transport=httpx.MockTransport(server)), **kwargs)

    monkeypatch.setattr(groq_provider, "Groq", connected(groq.Groq))
    monkeypatch.setattr(openai_provider, "OpenAI", connected(openai.OpenAI))
    monkeypatch.setattr(time, "sleep", server.waits.append)
    return server


def wav():
    buffer = BytesIO(b"RIFF....WAVE")
    buffer.name = "audio.wav"
    return buffer


# One call for each use that the `models` setting knows
CALLS = {
    "transcription": lambda provider: provider.transcribe(wav()),
    "answer": lambda provider: "".join(provider.answer_stream([{"role": "user", "content": "Q"}])),
    "vision": lambda provider: "".join(provider.analyze_image("aGk=", "Describe it.")),
    "correction": lambda provider: provider.correct_text("paithan"),
}


@pytest.mark.parametrize("failure", [429, 503, httpx.ConnectError], ids=["rate limit", "server error", "dropped connection"])
def test_prv_001_next_key_is_tried_at_once(api, failure):
    api.failures["k1"] = repeat(failure)
    provider = get_provider("groq", api_key="k1, k2, k3")
    assert provider.transcribe(wav()) == "hello"
    assert CALLS["answer"](provider) == "Hi there"
    assert api.keys == ["k1", "k2", "k2"]  # the second call starts with the key that worked
    assert api.waits == []


def test_prv_001_last_key_waits_and_retries(api):
    # Keys of one organization share its limit, which resets here after the 2 seconds in `retry-after`
    api.failures.update(k1=repeat(429), k2=iter([429]))
    assert get_provider("groq", api_key="k1,k2").transcribe(wav()) == "hello"
    assert api.keys == ["k1", "k2", "k2"]
    assert api.waits == [2]


def test_prv_001_groq_gives_up_after_every_key(api):
    api.failures.update(k1=repeat(429), k2=repeat(429))
    with pytest.raises(Exception, match="All Groq API keys are currently rate-limited."):
        get_provider("groq", api_key="k1,k2").transcribe(wav())
    assert api.keys == ["k1", "k2", "k2", "k2"]


@pytest.mark.parametrize("keys, failures, error", [
    ("k1", {"k1": 429}, groq.RateLimitError),
    ("k1,k2", {"k1": 429, "k2": 503}, groq.InternalServerError),
], ids=["single key", "last key fails for another reason"])
def test_prv_001_other_failures_keep_their_own_error(api, keys, failures, error):
    api.failures = {key: repeat(status) for key, status in failures.items()}
    with pytest.raises(error):
        get_provider("groq", api_key=keys).transcribe(wav())
    assert api.waits == [2, 2]


@pytest.mark.parametrize("name, models, field", [
    ("groq", {}, "language"),
    ("openai", {}, "languages[]"),
    ("openai", {"transcription": "whisper-1"}, "language"),
], ids=["groq", "gpt-transcribe", "other OpenAI model"])
def test_prv_002_language_hint_only_when_set(api, name, models, field):
    provider = get_provider(name, api_key="k", models=models)
    assert provider.transcribe(wav(), language=None) == "hello"
    assert provider.transcribe(wav(), language="uk") == "hello"
    without, with_language = [{key: value for key, value in body.items() if key.startswith("language")}
                              for body in api.bodies]
    assert without == {}
    assert with_language == {field: "uk"}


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


@pytest.mark.parametrize("use", CALLS)
@pytest.mark.parametrize("name", ["groq", "openai"])
def test_prv_004_cloud_providers_raise(api, name, use):
    api.failures["k"] = repeat(401)
    with pytest.raises(Exception, match="401"):
        CALLS[use](get_provider(name, api_key="k"))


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


TOKEN_LINE = b'{"message": {"content": "Hi"}, "done": false}'
ERROR_LINE = b'{"error": "model runner has unexpectedly stopped"}'


@pytest.mark.parametrize("lines, message", [
    ([TOKEN_LINE, ERROR_LINE], "model runner has unexpectedly stopped"),
    ([TOKEN_LINE], "before the answer was complete"),
    ([ERROR_LINE], "model runner has unexpectedly stopped"),
])
def test_prv_004_ollama_raises_when_the_answer_is_cut_off(monkeypatch, lines, message):
    monkeypatch.setattr(ollama_provider.requests, "post", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, iter_lines=lambda: lines))
    provider = get_provider("ollama")
    for stream in (provider.answer_stream([{"role": "user", "content": "Q"}]),
                   provider.analyze_image("aGk=", "Describe it.")):
        if TOKEN_LINE in lines:
            assert next(stream) == "Hi"
        with pytest.raises(RuntimeError, match=message):
            next(stream)


def test_prv_005_ollama_not_running_says_how_to_start(monkeypatch):
    def refused(*args, **kwargs):
        raise requests.ConnectionError("Connection refused")

    monkeypatch.setattr(ollama_provider.requests, "post", refused)
    provider = get_provider("ollama")
    with pytest.raises(RuntimeError, match="ollama serve"):
        list(provider.answer_stream([{"role": "user", "content": "Q"}]))
    with pytest.raises(RuntimeError, match="ollama serve"):
        list(provider.analyze_image("aGk=", "Describe it."))


@pytest.mark.parametrize("use", CALLS)
@pytest.mark.parametrize("name", ["groq", "openai"])
def test_prv_006_setting_changes_the_model_of_one_use(api, name, use):
    others = [other for other in CALLS if other != use]
    for models in (None, {use: "my-model", others[0]: ""}):  # an empty value means the default
        provider = get_provider(name, api_key="k", models=models)
        for call in CALLS.values():
            call(provider)
    used = [body["model"] for body in api.bodies]
    defaults, changed = dict(zip(CALLS, used[:4])), dict(zip(CALLS, used[4:]))
    assert all(defaults.values())
    assert changed == {**defaults, use: "my-model"}


def test_prv_006_setting_changes_the_ollama_models(monkeypatch):
    used = []

    def post(url, json, **kwargs):
        used.append(json["model"])
        return SimpleNamespace(raise_for_status=lambda: None,
                               iter_lines=lambda: [b'{"message": {"content": "Hi"}, "done": true}'])

    monkeypatch.setattr(ollama_provider.requests, "post", post)
    for models in (None, {"answer": "my-model"}, {"vision": "my-model"}):
        provider = get_provider("ollama", models=models)
        assert CALLS["answer"](provider) == CALLS["vision"](provider) == "Hi"
    assert used == ["llama3.2", "llava", "my-model", "llava", "llama3.2", "my-model"]


def reasoning_options(body):
    return {name: value for name, value in body.items() if "reasoning" in name}


@pytest.mark.parametrize("name, use, options", [
    ("groq", "answer", {"reasoning_effort": "low", "include_reasoning": False}),
    ("groq", "correction", {"reasoning_effort": "low", "include_reasoning": False}),
    ("groq", "vision", {"reasoning_effort": "none"}),
    ("openai", "answer", {"reasoning_effort": "none"}),
    ("openai", "correction", {"reasoning_effort": "none"}),
    ("openai", "vision", {"reasoning_effort": "none"}),
])
def test_prv_007_default_models_reason_as_little_as_possible(api, name, use, options):
    CALLS[use](get_provider(name, api_key="k"))
    assert reasoning_options(api.bodies[0]) == options
    assert api.bodies[0]["max_completion_tokens"] >= 1000  # the reasoning counts against this limit


@pytest.mark.parametrize("name", ["groq", "openai"])
def test_prv_007_unknown_model_gets_no_reasoning_options(api, name):
    provider = get_provider(name, api_key="k", models=dict.fromkeys(CALLS, "my-model"))
    for call in CALLS.values():
        call(provider)
    assert [reasoning_options(body) for body in api.bodies] == [{}] * 4


@pytest.mark.parametrize("name", ["groq", "openai"])
def test_prv_007_only_the_answer_text_is_yielded(name):
    provider = get_provider(name, api_key="k")
    assert list(provider.answer_stream([{"role": "user", "content": "Q"}])) == ["Hi", " there"]
    assert list(provider.analyze_image("aGk=", "Describe it.")) == ["Hi", " there"]
