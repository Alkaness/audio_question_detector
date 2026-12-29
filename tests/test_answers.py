import contextlib
import json
import threading

import numpy as np
import pytest

import audio_detector_gui as app
from context_manager import build_context_prompt
from fakes import FakeProvider, answer_waiting, make_worker

SPEECH = np.full(2 * 16000, 0.5, dtype=np.float32)  # 2 s, loud enough for the volume-based speech check
SETUP = "Let's say a service gets ten thousand requests a second."
QUESTION = "How would you cache its responses?"


@pytest.fixture
def hear(monkeypatch):
    """Run chunks through the worker's pipeline; each chunk is transcribed to the next text.

    A question is answered before the next chunk, unless `answer` is False: then questions stay queued.
    """
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)

    def hear(worker, *texts, answer=True):
        for text in texts:
            worker.transcription_provider.transcript = text
            worker.process_chunk(SPEECH)
            if answer:
                answer_waiting(worker)
    return hear


def text_of(messages, leave_out=()):
    """All text a request carries, minus the messages whose whole content is in `leave_out`."""
    return "\n".join(m["content"] for m in messages if m["content"] not in leave_out)


def assert_in_order(text, parts):
    positions = [text.find(part) for part in parts]
    assert -1 not in positions, [part for part in parts if part not in text]
    assert positions == sorted(positions)


def test_ans_001_streams_start_tokens_done():
    worker = make_worker(answer_provider=FakeProvider(tokens=["Hello", " world", "  "]))
    assert worker.answer_question("What is it?") == "Hello world"
    events = [e for e in worker.signals.events if e[0].startswith("answer_")]
    assert events == [
        ("answer_start", "What is it?"),
        ("answer_token", "Hello"),
        ("answer_token", " world"),
        ("answer_token", "  "),
        ("answer_done", "What is it?", "Hello world"),
    ]


def test_ans_002_prompt_names_answer_language():
    provider = FakeProvider()
    make_worker(language="Ukrainian", answer_provider=provider).answer_question("What is Docker?")
    system = provider.answer_calls[0][0]
    assert system["role"] == "system"
    assert "ALWAYS respond in Ukrainian, even if the question is in another language." in system["content"]


def test_ans_003_topic_resume_and_job_description_in_prompt():
    context_prompt = build_context_prompt({"resume_text": "R" * 2500, "job_description": "Backend role, Go and Kafka"})
    assert "R" * 2000 + "... [truncated]" in context_prompt
    assert "R" * 2001 not in context_prompt
    assert "TARGET JOB DESCRIPTION:\nBackend role, Go and Kafka" in context_prompt

    provider = FakeProvider()
    worker = make_worker(topic="System Design", context_prompt=context_prompt, answer_provider=provider)
    worker.answer_question("How would you shard it?")
    system = provider.answer_calls[0][0]["content"]
    assert "The conversation topic is: System Design." in system
    assert context_prompt in system


def test_ans_004_sends_last_ten_pairs():
    provider = FakeProvider(tokens=["A"])
    worker = make_worker(answer_provider=provider)
    for i in range(1, 13):
        worker.answer_question(f"Q{i}")
    messages = provider.answer_calls[-1]
    assert len(messages) == 1 + 2 * 10 + 1
    assert messages[1] == {"role": "user", "content": "Q2"}
    assert messages[2] == {"role": "assistant", "content": "A"}
    assert messages[-1] == {"role": "user", "content": "Q12"}


def test_ans_005_failed_answer_finishes_and_is_not_kept():
    provider = FakeProvider(tokens=["Part"], error=RuntimeError("Error code: 503 - Service Unavailable"))
    worker = make_worker(answer_provider=provider)
    worker.answer_question("What is Kafka?")
    worker.answer_question("What is Kafka?")
    events = worker.signals.events
    assert ("answer_token", "Part") in events  # streamed before the failure, so it stays on screen
    assert worker.signals.of("answer_done") == [("What is Kafka?", "")] * 2
    errors = [args for args in worker.signals.of("log") if args[1] == "error"]
    assert errors == [("Answer generation error: Error code: 503 - Service Unavailable", "error")]
    assert worker.conversation_history == []
    assert not app.HISTORY_FILE.exists()

    provider.error = None
    worker.answer_question("What is Kafka?")
    assert worker.conversation_history == [("What is Kafka?", "Part")]
    assert provider.answer_calls[-1][1:] == [{"role": "user", "content": "What is Kafka?"}]


@pytest.mark.parametrize("tokens", [[], [" ", "\n"]], ids=["nothing", "only whitespace"])
def test_ans_007_empty_answer_is_a_failure(tokens):
    worker = make_worker(answer_provider=FakeProvider(tokens=tokens))
    worker.answer_question("What is Kafka?")
    errors = [args for args in worker.signals.of("log") if args[1] == "error"]
    assert errors == [("Answer generation error: The model returned an empty answer.", "error")]
    assert worker.signals.of("answer_done") == [("What is Kafka?", "")]
    assert worker.conversation_history == []
    assert not app.HISTORY_FILE.exists()


@pytest.mark.parametrize("mode, mentions_code", [("coding", True), ("non_coding", False)])
def test_ans_006_interview_type_in_prompt(mode, mentions_code):
    provider = FakeProvider()
    make_worker(mode=mode, answer_provider=provider).answer_question("What is a closure?")
    assert ("code" in provider.answer_calls[0][0]["content"].lower()) is mentions_code


def test_ans_008_sends_speech_before_the_question(hear):
    provider = FakeProvider()
    worker = make_worker(answer_provider=provider)
    earlier = ["We are designing a product catalog.", SETUP]
    hear(worker, *earlier, QUESTION)
    assert len(provider.answer_calls) == 1
    messages = provider.answer_calls[0]
    assert_in_order(text_of(messages), earlier)
    assert text_of(messages).count(QUESTION) == 1  # the question is not also sent as earlier speech
    assert all(m["content"] not in earlier for m in messages)  # marked, not sent as a plain turn
    assert worker.conversation_history == [(QUESTION, "Fine.")]
    history = app.HISTORY_FILE.read_text(encoding="utf-8")
    assert [json.loads(line)["question"] for line in history.splitlines()] == [QUESTION]
    assert not any(s in history for s in earlier)


def test_ans_008_only_the_last_three_chunks(hear):
    provider = FakeProvider()
    worker = make_worker(answer_provider=provider)
    earlier = ["The service sells concert tickets.", "Most traffic comes when a sale opens.",
               "Prices change every few minutes.", "The data lives in Postgres.",
               "Reads outnumber writes a hundred to one."]
    hear(worker, *earlier, QUESTION)
    assert len(provider.answer_calls) == 1
    text = text_of(provider.answer_calls[0])
    assert [s for s in earlier if s in text] == earlier[-3:]
    assert_in_order(text, earlier[-3:])


def test_ans_008_earlier_questions_and_statements_both_count(hear):
    provider = FakeProvider()
    worker = make_worker(answer_provider=provider)
    first, second = "What database did you use?", "Why not MongoDB?"
    statements = ["We used Postgres.", "It held the orders."]
    hear(worker, first, *statements, second)
    assert len(provider.answer_calls) == 2
    # Leave out the plain conversation turns (ANS-004); the earlier speech remains.
    text = text_of(provider.answer_calls[1], leave_out=(first, "Fine.", second))
    assert_in_order(text, [first, *statements])
    assert worker.conversation_history == [(first, "Fine."), (second, "Fine.")]
    history = app.HISTORY_FILE.read_text(encoding="utf-8")
    assert [json.loads(line)["question"] for line in history.splitlines()] == [first, second]


def test_ans_008_new_session_starts_empty(hear):
    old_session = ["We are designing a ticket shop.", "The data lives in Postgres."]
    hear(make_worker(), *old_session)
    provider = FakeProvider()
    worker = make_worker(answer_provider=provider)
    hear(worker, SETUP, QUESTION)
    text = text_of(provider.answer_calls[0])
    assert SETUP in text
    assert not any(s in text for s in old_session)


def test_ans_008_waiting_question_gets_the_speech_before_it(hear):
    provider = FakeProvider()
    worker = make_worker(answer_provider=provider)
    opening, first, after = "We are designing a product catalog.", "What database would you use?", "Prices change often."
    # QUESTION waits while `first` is answered, and `after` is heard before either answer starts.
    hear(worker, opening, first, SETUP, QUESTION, after, answer=False)
    answer_waiting(worker)
    assert len(provider.answer_calls) == 2
    first_text = text_of(provider.answer_calls[0])
    assert opening in first_text
    assert not any(s in first_text for s in (SETUP, QUESTION, after))
    # Leave out the plain conversation turn for `first` (ANS-004); the earlier speech remains.
    second_text = text_of(provider.answer_calls[1], leave_out=(first, "Fine."))
    assert_in_order(second_text, [opening, first, SETUP, QUESTION])
    assert second_text.count(QUESTION) == 1
    assert after not in second_text


class EndsSessionAfterFirstToken(FakeProvider):
    """Streams an answer and ends the session after its first token, as closing the window does."""

    worker = None

    def answer_stream(self, messages, model=None, **kwargs):
        self.answer_calls.append(messages)
        yield "Kafka is"
        self.worker.stop()
        yield " a log"
        yield " of events."


def test_ans_009_ending_the_session_stops_the_answer(hear, monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    provider = EndsSessionAfterFirstToken()
    worker = make_worker(answer_provider=provider)
    provider.worker = worker
    hear(worker, "What is Kafka?", "What is Docker?", answer=False)  # both wait for the answer thread
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(3)
    worker.stop()
    thread.join(3)
    worker.answer_thread.join(5)
    assert not worker.answer_thread.is_alive()
    tokens = [token for (token,) in worker.signals.of("answer_token")]
    assert tokens in (["Kafka is"], ["Kafka is", " a log"])  # nothing after the token in progress
    assert worker.signals.of("answer_start") == [("What is Kafka?",)]  # the waiting question is not started
    assert not app.HISTORY_FILE.exists()


class EndsSessionAfterLastToken(FakeProvider):
    """Ends the session after the last token, before the stream reports that it is done."""

    worker = None

    def answer_stream(self, messages, model=None, **kwargs):
        yield "Kafka is a log of events."
        self.worker.stop()


def test_ans_009_answer_is_not_saved_when_the_session_ends_after_its_last_token(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    provider = EndsSessionAfterLastToken()
    worker = make_worker(answer_provider=provider)
    provider.worker = worker
    worker.questions.put(("What is Kafka?", []))
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(3)
    worker.stop()
    thread.join(3)
    worker.answer_thread.join(5)
    assert not app.HISTORY_FILE.exists()
    assert worker.conversation_history == []
