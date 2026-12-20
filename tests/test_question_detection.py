import pytest

from fakes import make_worker

# Sample for DET-007, rebuilt for proposal 0012 because the 2026-12-13 copy is lost.
# Spoken interviewer prompts, mostly without a trailing `?`: all are questions.
SAMPLE_PROMPTS = [
    "Okay, tell me about your last project.",
    "Thanks for that. What is a closure? Take your time.",
    "So, how would you scale it.",
    "Great. Next, can you explain REST.",
    "Give me an example of a race condition.",
    "Let's talk about Kafka.",
    "Alright, walk me through how you would design a rate limiter.",
    "Interesting. And why did you pick Postgres over MongoDB.",
    "I see, you used Redis there. How did you handle cache invalidation.",
    "Right, I'd like you to design a URL shortener.",
    "Good. Let's discuss your experience with Docker.",
    "Explain the difference between a process and a thread.",
]
# Candidate answers and interviewer remarks: none is a question.
SAMPLE_STATEMENTS = [
    "I worked on payments for three years. It was fun.",
    "So I worked at a bank.",
    "What we did was cache the hot keys in Redis.",
    "So what we did was move the queue to Kafka.",
    "How we scaled it was mostly by sharding the database.",
    "Okay.",
    "Thanks, that makes sense.",
    "We used Postgres and Redis. It worked well for us.",
    "Have to say, the on-call rotation was rough.",
    "I'd like to add one more thing about testing.",
    "Great, let's move on to the next topic.",
    "When I joined, the team had no tests at all.",
    "Can't say I enjoyed writing the migration scripts.",
    "Right, I mostly wrote the backend in Go.",
    "My last project was a recommendation engine.",
    "Where I really grew was in code reviews.",
]
LEAD_INS = ["so", "okay", "ok", "well", "and", "now", "alright", "right", "great", "then", "but", "also", "please",
            "next"]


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
    ("Tell us about your team", True),
    ("Explain how DNS works", True),
    ("Walk us through the outage", True),
    ("Talk me through your design", True),
    ("Give me an example of a race condition.", True),
    ("Give us a quick overview of the system", True),
    ("Let's talk about Kafka.", True),
    ("Let’s talk about Kafka.", True),
    ("LET'S DISCUSS your last role", True),
    ("I'd like you to design a URL shortener", True),
    ("I’d like you to design a URL shortener", True),
    ("I want you to write a function that reverses a list", True),
    ("Give me a second.", True),  # known false positive
    ("I want you to know we use Go.", True),  # known false positive
    ("Describing it is hard", False),
])
def test_det_006_interview_prompts(text, expected):
    assert make_worker().is_question(text) is expected


@pytest.mark.parametrize("language, text, expected", [
    ("English", "Thanks for that. What is a closure? Take your time.", True),
    ("English", "What is a closure? Take your time.", True),
    ("English", "You used Kafka? Nice.", True),
    ("English", "Great answer! Why did you pick Go", True),
    ("English", "Thanks. Tell me about yourself.", True),
    ("ukrainian", "Дякую. Що таке замикання", True),
    ("Arabic", "شكرا. تعرف بايثون؟ خذ وقتك.", True),
    ("Chinese", "你会Python吗？我做过后端。", True),
    ("Chinese", "我做过后端。为什么选择Go", True),
    ("Chinese", "太好了！什么是闭包", True),
    ("English", "I worked on payments. It was fun.", False),
    ("English", "Hm? I worked on payments.", False),  # each sentence needs 4 characters (DET-003)
    ("English", "I set up docs.how-to.dev for the team.", False),  # no whitespace after `.`: one sentence
])
def test_det_007_each_sentence_counts(language, text, expected):
    assert make_worker(language=language).is_question(text) is expected


def test_det_007_sample_prompts_found():
    worker = make_worker()
    assert [p for p in SAMPLE_PROMPTS if not worker.is_question(p)] == []


def test_det_007_sample_statements_mostly_not_flagged():
    worker = make_worker()
    flagged = [s for s in SAMPLE_STATEMENTS if worker.is_question(s)]
    assert len(flagged) <= 7, flagged


@pytest.mark.parametrize("text, expected", [
    ("Okay, tell me about your last project.", True),
    ("So, how would you scale it.", True),
    ("Great. Next, can you explain REST.", True),
    ("Okay so, please explain REST", True),
    ("WELL, why did you leave", True),
    ("Alright now describe your role", True),
    ("So what we did was cache it.", True),  # known false positive
    ("So I worked at a bank.", False),
    ("Okay.", False),
    ("Sowhat is it", False),  # lead-ins are whole words
])
def test_det_008_english_lead_ins(text, expected):
    assert make_worker().is_question(text) is expected


@pytest.mark.parametrize("lead_in", LEAD_INS)
def test_det_008_each_lead_in_is_skipped(lead_in):
    worker = make_worker()
    assert worker.is_question(f"{lead_in.capitalize()}, tell me about Kafka.")
    assert worker.is_question(f"{lead_in} how does it scale")


def test_det_008_only_where_english_is_a_detection_language():
    assert make_worker(language="ukrainian").is_question("Okay, what is a closure")
    spanish = make_worker(language="English", speech_language="Spanish")
    assert not spanish.is_question("Okay, ¿por qué elegiste Go")
    assert spanish.is_question("Okay, ¿por qué elegiste Go?")
