import pytest

import audio_detector_gui as app
from context_manager import build_context_prompt
from fakes import FakeProvider, make_worker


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
    assert ("answer_done", "What is Kafka?", "Part") in events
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
