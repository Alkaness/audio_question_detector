import pytest

from fakes import make_worker


@pytest.mark.parametrize("text", ["What is Docker?", "So you used Kafka?", "  Really?  ", "什么是闭包？", "هل تعرف بايثون؟"])
def test_det_001_trailing_question_mark(text):
    assert make_worker().is_question(text)


@pytest.mark.parametrize("text, expected", [
    ("How does garbage collection work", True),
    ("WHY did you leave your last job", True),
    ('"Why, though', True),
    ("I like Python", False),
    ("Somehow it works", False),
])
def test_det_002_leading_question_word(text, expected):
    assert make_worker().is_question(text) is expected


@pytest.mark.parametrize("language, text, expected", [
    ("Spanish", "¿Por qué elegiste Go", True),
    ("Polish", "Po co ci Kafka", True),
    ("Portuguese", "O que é um closure", True),
    ("Hindi", "कब आप शुरू कर सकते हैं", True),
    ("Hindi", "कबूतर उड़ गया", False),
])
def test_det_002_phrases_and_combining_marks(language, text, expected):
    assert make_worker(language=language).is_question(text) is expected


@pytest.mark.parametrize("text", ["", "   ", "How", "Hm?"])
def test_det_003_too_short_is_not_a_question(text):
    assert not make_worker().is_question(text)


def test_det_003_four_characters_are_enough():
    assert make_worker().is_question("Why?")


def test_det_004_auto_uses_english_and_answer_language_words():
    worker = make_worker(language="ukrainian")
    assert worker.is_question("Що таке замикання")
    assert worker.is_question("What is a closure")
    assert not worker.is_question("On my last project we used Kafka")


def test_det_004_set_speech_language_uses_only_its_words():
    worker = make_worker(language="English", speech_language="Ukrainian")
    assert worker.is_question("Що таке замикання")
    assert not worker.is_question("What is a closure")


@pytest.mark.parametrize("language, text, expected", [
    ("Chinese", "什么是闭包", True),
    ("Chinese", "你会Python吗。", True),
    ("Chinese", "我喜欢Python", False),
    ("Japanese", "Pythonを知っていますか", True),
    ("Japanese", "なぜGoを選んだ", True),
    ("Japanese", "かなり難しいです", False),
    ("Thai", "ทำไมคุณเลือกภาษา Go", True),
])
def test_det_005_languages_without_spaces(language, text, expected):
    assert make_worker(language=language).is_question(text) is expected


@pytest.mark.parametrize("text, expected", [
    ("Tell me about yourself.", True),
    ("Walk me through your last project", True),
    ("Describe a conflict in your team", True),
    ("Describing it is hard", False),
])
def test_det_006_interview_prompts(text, expected):
    assert make_worker().is_question(text) is expected
