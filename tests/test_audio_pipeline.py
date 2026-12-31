import contextlib
import threading
import time

import numpy as np
import pytest

import audio_detector_gui as app
from fakes import FakeProvider, Pactl, make_worker, run_isolated

RATE = 16000


def tone(seconds, level=0.5):
    return np.full(int(RATE * seconds), level, dtype=np.float32)


class FakeVad:
    speech = True

    def __init__(self, mode):
        pass

    def is_speech(self, frame, sample_rate):
        return self.speech


def test_cap_001_webrtc_vad_when_installed(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", True)
    monkeypatch.setattr(app, "webrtcvad", type("vad_module", (), {"Vad": FakeVad}), raising=False)
    worker = make_worker()
    assert ("Using WebRTC VAD (ML-based speech detection)", "success") in worker.signals.of("log")
    assert worker.has_speech(tone(1, level=0.0))  # the VAD decides, not the RMS level
    worker._vad.speech = False
    assert not worker.has_speech(tone(1))


def test_cap_001_rms_fallback(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker()
    assert worker._vad is None
    assert ("Using volume-based speech detection: webrtcvad is not installed", "info") in worker.signals.of("log")
    assert worker.has_speech(tone(1, level=0.02))
    assert not worker.has_speech(tone(1, level=0.005))


@pytest.mark.parametrize("rate", [44100, 22050])
def test_cap_001_rms_when_vad_does_not_support_the_rate(monkeypatch, rate):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", True)
    monkeypatch.setattr(app, "webrtcvad", type("vad_module", (), {"Vad": FakeVad}), raising=False)
    worker = make_worker(sample_rate=rate)
    assert worker._vad is None
    assert (f"Using volume-based speech detection: WebRTC VAD does not support {rate} Hz",
            "info") in worker.signals.of("log")


def test_cap_002_cuts_at_first_pause_after_two_seconds():
    worker = make_worker()
    buffer = np.concatenate([tone(2.5), tone(1, level=0.0)])
    # The first silent 0.6 s window starts where the speech ends (2.5 s); the cut is at its end.
    assert worker.detect_silence_split(buffer) == int(RATE * 2.5) + int(RATE * 0.6)
    assert worker.detect_silence_split(tone(3)) is None
    assert worker.detect_silence_split(np.concatenate([tone(0.5), tone(1.2, level=0.0)])) is None


def test_cap_002_forced_cut_at_fifteen_seconds(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    worker = make_worker()
    chunks = []

    def record(chunk):
        chunks.append(chunk)
        worker.stop()

    worker.process_chunk = record
    for _ in range(150):  # 150 blocks of 0.1 s of continuous speech
        worker.audio_queue.put(np.full((1600, 1), 0.5, dtype=np.float32))
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(10)
    worker.stop()
    thread.join(5)
    assert [len(c) for c in chunks] == [15 * RATE]
    assert ("Forced split (max duration)", "warning") in worker.signals.of("log")


def test_cap_003_silent_chunk_is_not_transcribed():
    provider = FakeProvider(transcript="What is Docker?")
    worker = make_worker(transcription_provider=provider)
    worker.process_chunk(tone(2, level=0.0))
    assert provider.transcribe_calls == []
    assert worker.signals.of("transcription") == []


def test_cap_004_transcription_error_is_logged_once_until_success():
    provider = FakeProvider(error=RuntimeError("Error code: 401 - Invalid API Key"))
    worker = make_worker(transcription_provider=provider)
    for _ in range(3):
        assert worker.transcribe_audio(tone(1)) == ""
    provider.error, provider.transcript = None, "hello"
    assert worker.transcribe_audio(tone(1)) == "hello"
    provider.error = RuntimeError("Error code: 401 - Invalid API Key")
    worker.transcribe_audio(tone(1))
    errors = [args for args in worker.signals.of("log") if args[1] == "error"]
    assert errors == [("Transcription error: Error code: 401 - Invalid API Key", "error")] * 2


def test_cap_004_answer_errors_do_not_repeat_a_transcription_error(monkeypatch):
    # The answer thread fails between two failing transcriptions; the transcription error still shows once.
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker(transcription_provider=FakeProvider(error=RuntimeError("stt down")),
                         answer_provider=FakeProvider(tokens=[], error=RuntimeError("llm down")))
    worker.transcribe_audio(tone(1))
    worker.answer_question("What is Kafka?")
    worker.transcribe_audio(tone(1))
    errors = [message for message, level in worker.signals.of("log") if level == "error"]
    assert errors == ["Transcription error: stt down", "Answer generation error: llm down"]


def test_cap_005_stopped_once_when_stream_fails(monkeypatch):
    def broken_stream(**kwargs):
        raise RuntimeError("Invalid sample rate")

    monkeypatch.setattr(app.sd, "InputStream", broken_stream)
    worker = make_worker()
    worker.run()
    assert worker.signals.of("stopped") == [("error",)]


def test_cap_005_stopped_once_when_stopped(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    worker = make_worker()
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    while not worker.is_running and thread.is_alive():
        thread.join(0.01)
    worker.stop()
    thread.join(5)
    assert not thread.is_alive()
    assert worker.signals.of("stopped") == [("stopped",)]


@pytest.mark.parametrize("speech_language, code", [("Auto", None), ("Ukrainian", "uk"), ("german", "de")])
def test_cap_006_whisper_language_follows_speech_language(speech_language, code):
    provider = FakeProvider(transcript="hello")
    worker = make_worker(transcription_provider=provider, language="English", speech_language=speech_language)
    worker.transcribe_audio(tone(1))
    assert provider.transcribe_calls[0][0] == code


@pytest.fixture
def pactl(monkeypatch):
    fake = Pactl("alsa_input.headset")
    monkeypatch.setattr(app, "IS_LINUX", True)
    monkeypatch.setattr(app.subprocess, "run", fake)
    monkeypatch.setattr(app.sd, "query_devices", lambda *args: {"default_samplerate": 16000})
    return fake


def test_cap_007_default_source_restored_when_session_ends(pactl, make_config_window, make_test_window, monkeypatch):
    monkeypatch.setattr(app, "get_provider", lambda key, **kwargs: FakeProvider())
    settings = make_config_window()
    settings.mode_combo.setCurrentIndex(0)
    settings.launch_mode()
    assert pactl.default == "mic"
    settings.session.close()
    assert pactl.default == "alsa_input.headset"


def test_cap_007_default_source_restored_on_quit():
    # Runs main() in its own process; the settings window quits the app as soon as it is shown.
    result = run_isolated("""
        from PyQt5.QtCore import QTimer
        import audio_detector_gui as app

        app.get_audio_sources = lambda: []
        app.ConfigWindow.check_for_updates = lambda self: None
        app.ConfigWindow.show = lambda self: QTimer.singleShot(0, app.QApplication.quit)
        app.restore_default_source = lambda: print("RESTORED", flush=True)
        app.main()
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "RESTORED" in result.stdout


def listed():
    """The source list as (display name, device) pairs."""
    return [(source[0], source[-1]) for source in app.get_audio_sources()]


MME, DIRECTSOUND, WASAPI, WDM_KS = "MME", "Windows DirectSound", "Windows WASAPI", "Windows WDM-KS"
MME_NAME_LENGTH = 31


def test_cap_008_device_under_four_host_apis_is_listed_once(connect_sources):
    mic, mix = "Microphone (USB Audio)", "Stereo Mix (Realtek Audio)"
    connect_sources("WINDOWS", *[
        device for api in (MME, DIRECTSOUND, WASAPI, WDM_KS)
        for device in ((mic, api, 1), ("Speakers (USB Audio)", api, 0), (mix, api, 2))])
    assert listed() == [(f"System Audio ({mix})", 8), (mic, 6)]  # the WASAPI entries


def test_cap_008_first_entry_without_wasapi(connect_sources):
    connect_sources("WINDOWS", ("Line In (Realtek Audio)", WASAPI, 2),
                    ("Webcam", MME, 1), ("Webcam", DIRECTSOUND, 1), ("Webcam", WDM_KS, 1))
    assert listed() == [("Line In (Realtek Audio)", 0), ("Webcam", 1)]


def test_cap_008_name_cut_by_mme_is_the_same_device(connect_sources):
    name = "Microphone (Yeti Stereo Microphone)"
    connect_sources("WINDOWS", (name[:MME_NAME_LENGTH], MME, 2), (name, DIRECTSOUND, 2), (name, WASAPI, 2))
    assert listed() == [(name, 2)]


def test_cap_008_shorter_mme_name_is_a_separate_device(connect_sources):
    short = "Headset Microphone (USB Audio)"
    assert len(short) == MME_NAME_LENGTH - 1
    longer = short + " Pro"
    connect_sources("WINDOWS", (short, MME, 1), (longer, DIRECTSOUND, 1), (longer, WASAPI, 1))
    assert sorted(listed()) == [(short, 0), (longer, 2)]


def test_cap_008_only_mme_names_count_as_cut(connect_sources):
    short = "Headset Microphone (USB Audio4)"
    assert len(short) == MME_NAME_LENGTH
    longer = short + " Pro"
    connect_sources("WINDOWS", (short, DIRECTSOUND, 1), (longer, WASAPI, 1))
    assert listed() == [(short, 0), (longer, 1)]


def test_cap_008_devices_with_the_same_first_31_characters_both_stay(connect_sources):
    first, second = "Microphone (Logitech BRIO Ultra HD)", "Microphone (Logitech BRIO Ultra 4K)"
    cut = first[:MME_NAME_LENGTH]
    assert second.startswith(cut)
    connect_sources("WINDOWS", (cut, MME, 1), (cut, MME, 1), (first, WASAPI, 1), (second, WASAPI, 1))
    assert sorted(listed(), key=lambda source: source[1]) == [(first, 2), (second, 3)]


def test_cap_008_two_devices_with_the_same_name_are_numbered(connect_sources):
    name = "Headset (USB Audio)"
    connect_sources("WINDOWS", *[(name, api, 1) for api in (MME, DIRECTSOUND, WASAPI, WDM_KS) for _ in range(2)])
    assert listed() == [(name, 4), (f"{name} (2)", 5)]  # the WASAPI entries


def test_cap_008_two_devices_with_the_same_name_cut_by_mme_are_numbered(connect_sources):
    name = "Microphone (Yeti Stereo Microphone)"
    connect_sources("WINDOWS", *[(name[:MME_NAME_LENGTH] if api == MME else name, api, 1)
                                 for api in (MME, DIRECTSOUND, WASAPI, WDM_KS) for _ in range(2)])
    assert listed() == [(name, 4), (f"{name} (2)", 5)]


def test_cap_008_two_devices_with_the_same_name_without_wasapi(connect_sources):
    connect_sources("WINDOWS", *[("Webcam", api, 1) for api in (MME, DIRECTSOUND, WDM_KS) for _ in range(2)])
    assert listed() == [("Webcam", 0)]  # equal names outside WASAPI can be one device


def test_cap_008_two_loopback_devices_with_the_same_name_stay_in_device_order(connect_sources):
    connect_sources("WINDOWS", ("Line In", WASAPI, 1), ("Loopback", WASAPI, 2), ("Loopback", WASAPI, 2))
    assert listed() == [("System Audio (Loopback)", 1), ("System Audio (Loopback) (2)", 2), ("Line In", 0)]


@pytest.mark.parametrize("names", [("Headset", "Headset", "Headset (2)"), ("Headset (2)", "Headset", "Headset")],
                         ids=["last", "first"])
def test_cap_008_number_differs_from_a_real_name_that_ends_in_one(connect_sources, names):
    connect_sources("WINDOWS", *[(name, WASAPI, 1) for name in names])
    sources = listed()
    assert sorted(device for _, device in sources) == [0, 1, 2]
    assert len({name for name, _ in sources}) == 3


def test_cap_008_wasapi_decides_how_many_entries_a_name_gets(connect_sources):
    connect_sources("WINDOWS", ("Headset", MME, 1), ("Headset", MME, 1), ("Headset", WASAPI, 1))
    assert listed() == [("Headset", 2)]


def test_cap_008_macos_list_keeps_every_input(connect_sources):
    connect_sources("MACOS", ("USB Microphone", "Core Audio", 1), ("Speakers", "Core Audio", 0),
                    ("USB Microphone", "Core Audio", 1), ("Loopback Audio", "Core Audio", 2))
    assert listed() == [("System Audio (Loopback Audio)", 3), ("USB Microphone", 0), ("USB Microphone", 2)]


def test_cap_009_sources_are_named_by_description_with_monitors_first(connect_sources):
    connect_sources("LINUX",
                    ("alsa_input.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo"),
                    ("alsa_output.pci-0000_00_1f.3.analog-stereo.monitor", "Monitor of Built-in Audio Analog Stereo"),
                    ("alsa_input.usb-Blue_Yeti-00.analog-stereo", "Yeti: Stereo Microphone"),
                    ("effect_output.rnnoise", "Noise Canceling Source"),  # neither monitor nor input: not listed
                    ("bluez_output.AA_BB.1.monitor", "Monitor of WH-1000XM4"))
    assert listed() == [
        ("Monitor of Built-in Audio Analog Stereo", "alsa_output.pci-0000_00_1f.3.analog-stereo.monitor"),
        ("Monitor of WH-1000XM4", "bluez_output.AA_BB.1.monitor"),
        ("Built-in Audio Analog Stereo", "alsa_input.pci-0000_00_1f.3.analog-stereo"),
        ("Yeti: Stereo Microphone", "alsa_input.usb-Blue_Yeti-00.analog-stereo"),
    ]


@pytest.mark.parametrize("other", ["alsa_input.usb-2.mono", "alsa_output.usb-2.monitor"], ids=["input", "monitor"])
def test_cap_009_same_description_gets_a_number(connect_sources, other):
    connect_sources("LINUX", ("alsa_input.usb-1.mono", "USB Audio Device"), (other, "USB Audio Device"))
    sources = listed()
    assert {device for _, device in sources} == {"alsa_input.usb-1.mono", other}
    names = [name for name, _ in sources]
    assert [name[:len("USB Audio Device")] for name in names] == ["USB Audio Device"] * 2
    assert len(set(names)) == 2
    assert any(character.isdigit() for name in names for character in name)


@pytest.fixture
def warnings(monkeypatch):
    """Texts of the warning boxes the app shows."""
    shown = []
    monkeypatch.setattr(app.QMessageBox, "warning", lambda parent, title, text: shown.append(text))
    return shown


@pytest.mark.parametrize("platform, api", [("WINDOWS", WASAPI), ("MACOS", "Core Audio")])
@pytest.mark.parametrize("index", [0, 1])
def test_cap_014_session_starts_with_any_listed_device(make_config_window, make_test_window, connect_sources,
                                                       warnings, monkeypatch, platform, api, index):
    monkeypatch.setattr(app, "get_provider", lambda key, **kwargs: FakeProvider())
    connect_sources(platform, ("Microphone", api, 1), ("Line In", api, 2))
    settings = make_config_window()
    settings.mode_combo.setCurrentIndex(0)
    settings.source_combo.setCurrentIndex(index)
    settings.launch_mode()
    assert warnings == []
    assert settings.session.device_index == index


@pytest.mark.parametrize("platform", ["LINUX", "WINDOWS", "MACOS"])
def test_cap_014_no_session_without_a_source(make_config_window, make_test_window, connect_sources,
                                             warnings, monkeypatch, platform):
    monkeypatch.setattr(app, "get_provider", lambda key, **kwargs: FakeProvider())
    connect_sources(platform)
    settings = make_config_window()
    settings.mode_combo.setCurrentIndex(0)
    settings.launch_mode()
    assert len(warnings) == 1 and "select an audio source" in warnings[0]
    assert settings.session is None


def utterances(count):
    """0.1 s blocks of `count` utterances, each 2.5 s of speech and a 1 s pause, so each becomes one chunk (CAP-002)."""
    one = [np.full((1600, 1), 0.5, dtype=np.float32)] * 25 + [np.zeros((1600, 1), dtype=np.float32)] * 10
    return one * count


def wait_for(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


class Transcripts(FakeProvider):
    """Transcribes each chunk to the next of `texts`."""

    def __init__(self, *texts):
        super().__init__()
        self.texts = list(texts)

    def transcribe(self, wav_buffer, language="en", prompt=""):
        self.transcript = self.texts.pop(0) if self.texts else ""
        return super().transcribe(wav_buffer, language, prompt)


class HeldAnswers(FakeProvider):
    """Streams no answer until `release` is set, like a slow model."""

    def __init__(self, release):
        super().__init__()
        self.release = release

    def answer_stream(self, messages, model=None, **kwargs):
        self.release.wait(10)
        yield from super().answer_stream(messages, model, **kwargs)


def test_cap_010_transcribes_while_answering_and_answers_in_order(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    monkeypatch.setattr(app.sd, "InputStream", lambda **kwargs: contextlib.nullcontext())
    questions = ["What is Docker?", "What is Kafka?", "Why use Redis?"]
    release = threading.Event()
    worker = make_worker(transcription_provider=Transcripts(*questions), answer_provider=HeldAnswers(release))
    for block in utterances(3):
        worker.audio_queue.put(block)
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    try:
        wait_for(lambda: len(worker.signals.of("transcription")) == 3)
        release.set()
        wait_for(lambda: len(worker.signals.of("answer_done")) == 3)
    finally:
        release.set()
        worker.stop()
        thread.join(5)
    watched = ("transcription", "answer_start", "answer_done")
    events = [event[:2] for event in worker.signals.events if event[0] in watched]
    # The later chunks were transcribed while the first answer was held back.
    assert events.index(("transcription", questions[2])) < events.index(("answer_done", questions[0]))
    # One answer at a time, in the order the questions were detected.
    assert [e for e in events if e[0] != "transcription"] == [
        (name, question) for question in questions for name in ("answer_start", "answer_done")]
    worker.answer_thread.join(5)


class Device:
    """Stands in for sounddevice: the input `name` accepts `rates` and reports `default` as its default rate."""

    def __init__(self, name, default, rates):
        self.name, self.default, self.rates = name, default, rates

    def check_input_settings(self, device=None, channels=None, dtype=None, extra_settings=None, samplerate=None):
        if device != self.name or samplerate not in self.rates:
            raise app.sd.PortAudioError("Invalid sample rate")

    def query_devices(self, device=None, kind=None):
        return {"name": "Microphone", "default_samplerate": float(self.default)}


@pytest.mark.parametrize("rates, expected", [({16000, 44100}, 16000), ({44100}, 44100)],
                         ids=["accepts 16 kHz", "rejects 16 kHz"])
def test_cap_011_records_at_16_khz_when_the_device_accepts_it(make_config_window, monkeypatch, rates, expected):
    device = Device("mic", default=44100, rates=rates)
    monkeypatch.setattr(app, "IS_LINUX", False)  # the selected source is the device itself, no pactl
    monkeypatch.setattr(app, "IS_WINDOWS", False)  # the fake device has no host API
    monkeypatch.setattr(app.sd, "check_input_settings", device.check_input_settings)
    monkeypatch.setattr(app.sd, "query_devices", device.query_devices)
    assert make_config_window().get_device_config() == ("mic", "mic", expected)


@pytest.mark.parametrize("platform, api, converts", [
    ("WINDOWS", WASAPI, True), ("WINDOWS", MME, False), ("MACOS", "Core Audio", False)])
def test_cap_011_wasapi_converts_to_16_khz(make_config_window, connect_sources, monkeypatch, platform, api, converts):
    # Without conversion, shared-mode WASAPI refuses any rate but the device's own (48 kHz here).
    opened = []

    def open_input(extra_settings=None, samplerate=None, **kwargs):
        opened.append((samplerate, extra_settings))
        if api == WASAPI and samplerate != 48000 and not (extra_settings and extra_settings.auto_convert):
            raise app.sd.PortAudioError("Invalid sample rate")
        return contextlib.nullcontext()

    settings = make_config_window()
    connect_sources(platform, ("Microphone", api, 1))
    settings.refresh_sources()
    monkeypatch.setattr(app.sd, "check_input_settings", open_input)
    monkeypatch.setattr(app.sd, "InputStream", open_input)
    _, device_index, sample_rate = settings.get_device_config()
    assert sample_rate == 16000

    worker = make_worker(sample_rate=sample_rate)
    worker.device_index = device_index
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    wait_for(lambda: len(opened) == 2)
    worker.stop()
    thread.join(5)
    assert worker.signals.of("stopped") == [("stopped",)]
    assert [rate for rate, _ in opened] == [16000, 16000]
    assert [bool(extra and extra.auto_convert) for _, extra in opened] == [converts, converts]


class Corrector(FakeProvider):
    """Transcribes to `transcript` and corrects any text to `corrected`."""

    def __init__(self, transcript, corrected):
        super().__init__(transcript=transcript)
        self.corrected = corrected

    def correct_text(self, text):
        return self.corrected


def rejections(worker):
    return [args for args in worker.signals.of("log") if args[0].startswith("Correction rejected")]


@pytest.mark.parametrize("transcript, corrected", [
    ("How does garbage collection work?", "Як працює збирач сміття?"),
    ("What is a database index?", "What exactly is a database index?"),
], ids=["translated, one word fewer", "one word more"])
def test_cap_012_correction_with_other_word_count_is_rejected(monkeypatch, transcript, corrected):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker(transcription_provider=Corrector(transcript, corrected), auto_correct=True)
    worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [(transcript, True)]
    assert [level for _, level in rejections(worker)] == ["warning"]


def test_cap_012_correction_with_same_word_count_is_kept(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    corrected = "What is a Docker container?"
    worker = make_worker(transcription_provider=Corrector("what is a doker container", corrected), auto_correct=True)
    worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [(corrected, True)]
    assert rejections(worker) == []


@pytest.mark.parametrize("transcript, corrected", [
    ("什么是数据库索引？", "数据库索引是一种加快查询的数据结构。"),
    ("データベースのインデックスとは何ですか？", "検索を速くする仕組みです。"),
    ("ดัชนีฐานข้อมูลคืออะไร?", "ดัชนีช่วยให้ค้นหาข้อมูลได้เร็วขึ้น"),
], ids=["Chinese", "Japanese", "Thai"])
def test_cap_012_correction_with_other_letter_count_is_rejected(monkeypatch, transcript, corrected):
    # Written without spaces, so each of these texts is one word for str.split().
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker(transcription_provider=Corrector(transcript, corrected), auto_correct=True)
    worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [(transcript, True)]
    assert rejections(worker) == [("Correction rejected (word count changed)", "warning")]


@pytest.mark.parametrize("transcript, corrected", [
    ("什么是数据酷锁引", "什么是数据库索引？"),
    ("什么是 dokker compose 容起", "什么是DockerCompose容器？"),
    ("ดัชนีฐานขอมูลคืออะไร", "ดัชนีฐานข้อมูลคืออะไร?"),
], ids=["Chinese", "English words joined in Chinese text", "Thai tone mark added"])
def test_cap_012_correction_with_same_letter_count_is_kept(monkeypatch, transcript, corrected):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    worker = make_worker(transcription_provider=Corrector(transcript, corrected), auto_correct=True)
    worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [(corrected, True)]
    assert rejections(worker) == []


@pytest.mark.parametrize("hallucination", [
    "Thank you for watching!", "thank you for watching", "THANK YOU FOR WATCHING?",
    "  Subtitles by the Amara.org community. ", "Субтитры сделал DimaTorzok", "Редактор субтитров А. Синецкая",
])
def test_cap_013_hallucination_is_dropped(monkeypatch, hallucination):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    provider = FakeProvider()
    worker = make_worker(transcription_provider=provider)
    for text in (hallucination, "We use Postgres.", "What is Docker?"):
        provider.transcript = text
        worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [("We use Postgres.", False), ("What is Docker?", True)]
    next_prompt = provider.transcribe_calls[1][1].lower()
    assert "watching" not in next_prompt and "amara" not in next_prompt
    question, earlier = worker.questions.get_nowait()
    assert (question, list(earlier)) == ("What is Docker?", ["We use Postgres."])
    assert worker.questions.empty()


def test_cap_013_phrase_with_other_words_is_kept(monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    text = "Thank you for watching, what is Docker?"
    worker = make_worker(transcription_provider=FakeProvider(transcript=text))
    worker.process_chunk(tone(2))
    assert worker.signals.of("transcription") == [(text, True)]
    assert worker.questions.get_nowait()[0] == text


def broken_stream(**kwargs):
    raise RuntimeError("Device unavailable")


def test_cap_010_waiting_questions_are_answered_after_the_stream_fails(monkeypatch):
    monkeypatch.setattr(app.sd, "InputStream", broken_stream)
    worker = make_worker()
    for question in ("What is Docker?", "What is Kafka?"):
        worker.questions.put((question, []))
    worker.run()
    worker.answer_thread.join(5)
    assert [question for question, _ in worker.signals.of("answer_done")] == ["What is Docker?", "What is Kafka?"]
