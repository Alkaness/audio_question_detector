import json
import os
import re
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import docx
import numpy as np
import pytest
from PIL import Image

import audio_detector_gui as app
import context_manager
import screen_capture
from context_manager import load_context, parse_resume, save_context
from fakes import REPO_ROOT, FakeProvider, answer_waiting, make_worker, run_isolated
from providers import get_provider

TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}")
KEY_FILE_NAME = "~/.audio_detector.env"


def make_pdf(text):
    """A one-page PDF with `text` in Helvetica and a correct cross-reference table."""
    stream = f"BT /F1 18 Tf 20 60 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


def test_per_001_defaults_when_missing_or_corrupt():
    config = app.load_config()
    assert config["language"] == "English"
    assert config["theme"] == "dark"
    assert config["interview_mode"] == "coding"
    assert config["minimize_to_tray"] is True
    app.CONFIG_FILE.write_text("{not json", encoding="utf-8")
    assert app.load_config() == config


def test_per_001_saved_values_override_defaults_and_unknown_keys_survive():
    app.CONFIG_FILE.write_text(json.dumps({"theme": "light", "future_key": 7}), encoding="utf-8")
    config = app.load_config()
    assert config["theme"] == "light"
    assert config["future_key"] == 7
    assert config["language"] == "English"
    config["topic"] = "Databases"
    app.save_config(config)
    assert app.load_config() == config


def test_per_002_history_appends_one_json_object_per_line():
    worker = make_worker(topic="Databases", answer_provider=FakeProvider(tokens=["A lookup structure."]))
    worker.answer_question("What is an index?")
    worker.answer_question("Why is it fast?")
    entries = [json.loads(line) for line in app.HISTORY_FILE.read_text(encoding="utf-8").splitlines()]
    assert [e["question"] for e in entries] == ["What is an index?", "Why is it fast?"]
    assert set(entries[0]) == {"timestamp", "question", "answer", "language", "topic"}
    assert entries[0]["answer"] == "A lookup structure."
    assert entries[0]["language"] == "English"
    assert entries[0]["topic"] == "Databases"


def test_per_002_history_window_reads_legacy_json_array():
    legacy = [{"question": "Q1", "answer": "A1"}, {"question": "Q2", "answer": "A2"}]
    app.HISTORY_FILE.write_text(json.dumps(legacy), encoding="utf-8")
    window = app.HistoryWindow()
    assert [e["question"] for e in window.all_entries] == ["Q1", "Q2"]
    assert window.count_label.text() == "2 entries"


def test_per_003_extracts_text_from_txt_docx_and_pdf(tmp_path):
    txt = tmp_path / "cv.txt"
    txt.write_text("  Jane Doe\nPython  ", encoding="utf-8")
    assert parse_resume(txt) == "Jane Doe\nPython"

    document = docx.Document()
    for line in ("Jane Doe", "", "Kafka"):
        document.add_paragraph(line)
    document.save(tmp_path / "cv.docx")
    assert parse_resume(tmp_path / "cv.docx") == "Jane Doe\nKafka"

    (tmp_path / "cv.pdf").write_bytes(make_pdf("Jane Doe Resume"))
    assert "Jane Doe Resume" in parse_resume(tmp_path / "cv.pdf")


def test_per_003_context_round_trip():
    context = {"resume_text": "Jane Doe", "resume_file": "/home/jane/cv.pdf", "job_description": "Backend"}
    save_context(context)
    assert load_context() == context


@pytest.mark.parametrize("name, content, reason", [
    ("cv.doc", b"\xd0\xcf\x11\xe0", "Unsupported file format: .doc"),
    ("cv.pdf", b"not a pdf", "Could not read cv.pdf"),
    ("cv.pdf", make_pdf(""), "No text found in cv.pdf"),
    ("cv.txt", b" \n ", "No text found in cv.txt"),
], ids=["doc", "broken pdf", "scanned pdf", "blank txt"])
def test_per_003_unusable_resume_raises_with_reason(tmp_path, name, content, reason):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(ValueError, match=reason):
        parse_resume(path)


def test_per_003_failed_upload_keeps_the_stored_resume(make_config_window, monkeypatch, tmp_path):
    save_context({"resume_text": "Jane Doe", "resume_file": "/old/cv.txt", "job_description": ""})
    window = make_config_window()
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(make_pdf(""))
    filters = []

    def choose(parent, caption, folder, file_filter):
        filters.append(file_filter)
        return str(scan), ""

    shown = []
    monkeypatch.setattr(app.QFileDialog, "getOpenFileName", staticmethod(choose))
    monkeypatch.setattr(app, "ModernDialog",
                        lambda title, message, *args: SimpleNamespace(exec_=lambda: shown.append((title, message))))
    window.upload_resume()
    assert filters[0].startswith("Documents (*.pdf *.docx *.txt)")
    assert len(shown) == 1 and shown[0][0] == "Resume Error" and "No text found in scan.pdf" in shown[0][1]
    assert load_context()["resume_text"] == "Jane Doe"


def test_per_004_failed_save_keeps_the_old_file(isolated_files):
    app.save_config({"theme": "light"})
    save_context({"resume_text": "Jane Doe"})
    app.save_config({"theme": object()})  # json.dump fails halfway through
    save_context({"resume_text": object()})
    assert app.load_config()["theme"] == "light"
    assert load_context()["resume_text"] == "Jane Doe"
    assert sorted(path.name for path in isolated_files.iterdir()) == ["config.json", "context.json"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX file permissions")
def test_per_005_saved_files_are_private():
    files = (app.CONFIG_FILE, context_manager.CONTEXT_FILE, app.HISTORY_FILE)
    for path in files:
        path.write_text("{}\n", encoding="utf-8")
        path.chmod(0o644)  # as older versions left them
    app.save_config(app.load_config())
    save_context({"resume_text": "Jane Doe"})
    make_worker().answer_question("What is an index?")
    assert {path.name: oct(stat.S_IMODE(path.stat().st_mode)) for path in files} == {
        path.name: "0o600" for path in files}


def test_per_006_unreadable_history_lines_are_skipped():
    lines = ['{"question": "Q1", "answer": "A1"}', '{"question": "Q2", "ans', "42", "",
             '{"question": "Q3", "answer": "A3"}']
    app.HISTORY_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    window = app.HistoryWindow()
    assert [entry["question"] for entry in window.all_entries] == ["Q1", "Q3"]
    assert window.count_label.text() == "2 entries, 2 unreadable lines skipped"


@pytest.mark.parametrize("module, name, load, save", [
    (app, "CONFIG_FILE", app.load_config, app.save_config),
    (context_manager, "CONTEXT_FILE", load_context, save_context),
], ids=["settings", "context"])
def test_per_009_unreadable_file_is_kept(module, name, load, save, caplog):
    path = getattr(module, name)
    defaults = load()
    typo = '{"theme": "light", "resume_text": "Jane Doe",}'
    path.write_text(typo, encoding="utf-8")
    path.chmod(0o644)
    copy = path.with_name(path.name + ".bak")
    copy.write_text("an older copy", encoding="utf-8")

    assert load() == defaults
    assert str(copy) in caplog.text  # the app logs it (PER-007)
    save(load())  # the app loads the settings twice when it starts
    assert load() == defaults
    assert copy.read_text(encoding="utf-8") == typo
    if os.name != "nt":
        assert oct(stat.S_IMODE(copy.stat().st_mode)) == "0o600"


def test_per_009_app_starts_when_the_file_cannot_be_kept(monkeypatch):
    def in_use(*args):
        raise PermissionError("another program uses the file")

    defaults = app.load_config()
    app.CONFIG_FILE.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(context_manager.os, "replace", in_use)
    assert app.load_config() == defaults


def log_lines_with(text):
    """The lines of the log file that contain `text`."""
    return [line for line in app.LOG_FILE.read_text(encoding="utf-8").splitlines() if text in line]


def import_copy_of_app(tmp_path, packaged=False):
    """Import a copy of the app in a fresh interpreter whose working directory is `work`; return its files and Groq key.

    The copy's folder `app` and `work` each hold a .env, so the search for .env never reaches the repo's own.
    """
    for folder in ("app", "work"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / ".env").write_text("AQD_TEST_ONLY=1\n", encoding="utf-8")
    shutil.copy(REPO_ROOT / "audio_detector_gui.py", tmp_path / "app")
    (tmp_path / "work" / "start.py").write_text(textwrap.dedent(f"""
        import json, sys
        sys.path[:0] = [{str(tmp_path / "app")!r}, {str(REPO_ROOT)!r}]
        if {packaged}:
            sys.frozen = True  # what PyInstaller sets
        import audio_detector_gui as app
        print(json.dumps({{name: str(getattr(app, name)) for name in
                          ("DOTENV_FILE", "KEY_FILE", "LOG_FILE", "GROQ_API_KEY")}}))
    """), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "start.py"], cwd=tmp_path / "work",
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "tests" / "stubs")},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.splitlines()[-1])


def test_per_007_log_file_is_in_the_home_folder(tmp_path):
    assert import_copy_of_app(tmp_path)["LOG_FILE"] == str(Path.home() / ".audio_detector.log")


@pytest.mark.parametrize("make_window", ["make_test_window", "make_overlay"])
def test_per_007_session_window_warnings_and_errors_go_to_the_log_file(request, make_window):
    app.setup_logging()
    window = request.getfixturevalue(make_window)()
    window.log_message("Transcription: what is a mutex", "info")
    window.log_message("Corrected: what is a semaphore", "success")
    window.log_message("Forced split (max duration)", "warning")
    window.log_message("Transcription error: connection refused", "error")
    for text, level in (("Forced split (max duration)", "WARNING"),
                        ("Transcription error: connection refused", "ERROR")):
        lines = log_lines_with(text)
        assert len(lines) == 1 and level in lines[0] and TIMESTAMP.search(lines[0]), lines
    assert not log_lines_with("mutex") and not log_lines_with("semaphore")


@pytest.mark.parametrize("fail, text", [
    (lambda: app.save_config({"theme": object()}), "[Config]"),
    (lambda: save_context({"resume_text": object()}), "not JSON serializable"),
    (lambda: screen_capture.image_to_base64(object()), "has no attribute 'size'"),
], ids=["settings", "context", "screenshot"])
def test_per_007_console_problems_go_to_the_log_file(fail, text):
    app.setup_logging()
    fail()
    lines = log_lines_with(text)
    assert len(lines) == 1 and re.search(r"WARNING|ERROR", lines[0]) and TIMESTAMP.search(lines[0]), lines


def test_per_007_console_messages_go_through_the_logger():
    """The only print() reports that the log file itself cannot be written."""
    files = [path for path in REPO_ROOT.glob("*.py") if path.name != "build.py"] + list(REPO_ROOT.glob("providers/*.py"))
    prints = [line.strip() for path in files for line in path.read_text(encoding="utf-8").splitlines()
              if re.search(r"\bprint\(", line)]
    assert len(prints) == 1 and "Cannot write the log file" in prints[0], prints


def test_per_007_startup_warnings_go_to_the_log_file():
    # Runs main() in its own process; the settings window quits the app as soon as it is shown.
    app.KEY_FILE.write_bytes(b"\xff\xff\xff")
    result = run_isolated(f"""
        import os
        from pathlib import Path
        from PyQt5.QtCore import QTimer
        import audio_detector_gui as app

        app.LOG_FILE = Path({str(app.LOG_FILE)!r})
        app.DOTENV_FILE, app.KEY_FILE = "", Path({str(app.KEY_FILE)!r})
        app.IS_LINUX, app.EVDEV_AVAILABLE = True, False
        os.environ["XDG_SESSION_TYPE"] = "wayland"
        app.portal_available = lambda: False
        app.get_audio_sources = lambda: []
        app.ConfigWindow.check_for_updates = lambda self: None
        app.ConfigWindow.show = lambda self: QTimer.singleShot(0, app.QApplication.quit)
        app.main()
    """)
    assert result.returncode == 0, result.stderr[-2000:]
    for text in (str(app.KEY_FILE), "evdev not installed", "Wayland session detected", "No API keys set"):
        assert len(log_lines_with(text)) == 1, text


@pytest.mark.parametrize("provider, text", [
    (FakeProvider(tokens=["Use a heap"], error=RuntimeError("rate limited")), "rate limited"),
    (FakeProvider(tokens=[]), "The model returned an empty answer"),
], ids=["provider error", "empty answer"])
def test_per_007_screen_analysis_errors_go_to_the_log_file_without_the_answer(provider, text):
    app.setup_logging()
    screen_capture.analyze_screenshot(provider, Image.new("RGB", (40, 30), "white"))
    lines = log_lines_with(text)
    assert len(lines) == 1 and "ERROR" in lines[0], lines
    assert not log_lines_with("heap")


def test_per_007_overlay_capture_problems_go_to_the_log_file(make_overlay):
    app.setup_logging()
    make_overlay(answer_provider=FakeProvider(vision=False))._capture_screen()
    overlay = make_overlay()
    overlay._launch_selector_overlay(FakeProvider())
    overlay.selector.close()
    overlay.selector.callback(Image.new("RGB", (40, 30), "black"))
    for text in ("Vision provider not available", "screenshot is black"):
        lines = log_lines_with(text)
        assert len(lines) == 1 and "ERROR" in lines[0], (text, lines)


def test_per_007_no_transcript_answer_or_resume_in_the_log_file(make_test_window, make_overlay, monkeypatch):
    monkeypatch.setattr(app, "WEBRTC_VAD_AVAILABLE", False)
    app.setup_logging()
    windows = [make_test_window(), make_overlay()]
    worker = make_worker(
        transcription_provider=FakeProvider(transcript="What is a mutex?"),
        answer_provider=FakeProvider(tokens=["A lock", " for one thread."], error=RuntimeError("rate limited")),
        context_prompt="Resume: Jane Doe, Kafka at Initech",
    )
    worker.process_chunk(np.full(2 * 16000, 0.5, dtype=np.float32))  # loud enough for the volume-based check
    answer_waiting(worker)
    for name, *args in worker.signals.events:  # what the connections in start_detection deliver
        for window in windows:
            getattr(window, "log_message" if name == "log" else f"on_{name}")(*args)
    assert len(log_lines_with("Answer generation error: rate limited")) == 2
    text = app.LOG_FILE.read_text(encoding="utf-8")
    assert [content for content in ("mutex", "A lock", "one thread", "Jane Doe", "Initech") if content in text] == []


@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX file permissions")
@pytest.mark.parametrize("older", [False, True], ids=["new file", "older file with 0644"])
def test_per_007_log_file_is_private(older):
    if older:
        app.LOG_FILE.write_text("an older line\n", encoding="utf-8")
        app.LOG_FILE.chmod(0o644)
    app.setup_logging()
    app.log.warning("[Audio] Could not restore the default source")
    assert oct(stat.S_IMODE(app.LOG_FILE.stat().st_mode)) == "0o600"


def test_per_007_keeps_one_older_log_file_of_at_most_1_mb():
    app.setup_logging()
    for number in range(2500):  # about 2.5 MB
        app.log.warning(f"line {number} " + "x" * 990)
    files = sorted(app.LOG_FILE.parent.glob(app.LOG_FILE.name + "*"))
    assert len(files) == 2 and app.LOG_FILE in files, [path.name for path in files]
    assert all(path.stat().st_size <= 1_000_000 for path in files), [path.stat().st_size for path in files]
    assert log_lines_with("line 2499 ")
    if os.name != "nt":
        assert [oct(stat.S_IMODE(path.stat().st_mode)) for path in files] == ["0o600", "0o600"]


def test_per_007_loaded_api_keys_are_written_as_stars(make_test_window, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_first, gsk_fake_second")  # Groq takes several keys
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake-openai-key")
    app.setup_logging()
    make_test_window().log_message("Transcription error: Invalid API Key (gsk_fake_second)", "error")
    app.log.warning("[Groq] key gsk_fake_first failed")
    app.log.error("Answer generation error: %s", "Incorrect API key provided: sk-fake-openai-key")
    text = app.LOG_FILE.read_text(encoding="utf-8")
    assert [key for key in ("gsk_fake_first", "gsk_fake_second", "sk-fake-openai-key") if key in text] == []
    assert "Invalid API Key (***)" in text
    assert "[Groq] key *** failed" in text
    assert "Incorrect API key provided: ***" in text


def write_env_file(path, **values):
    path.write_text("".join(f"{name}={value}\n" for name, value in values.items()), encoding="utf-8")


def test_per_008_keys_are_read_from_the_key_file(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.delenv("OPENAI_API_KEY")
    write_env_file(app.KEY_FILE, GROQ_API_KEY="gsk_fake_key_file", OPENAI_API_KEY="sk-fake-key-file")
    app.load_api_keys()
    assert (os.environ.get("GROQ_API_KEY"), os.environ.get("OPENAI_API_KEY")) == (
        "gsk_fake_key_file", "sk-fake-key-file")


def test_per_008_a_key_from_an_earlier_source_is_kept(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_environment")
    monkeypatch.delenv("OPENAI_API_KEY")
    dotenv = tmp_path / "project.env"
    monkeypatch.setattr(app, "DOTENV_FILE", str(dotenv))
    write_env_file(dotenv, GROQ_API_KEY="gsk_fake_dotenv", OPENAI_API_KEY="sk-fake-dotenv")
    write_env_file(app.KEY_FILE, GROQ_API_KEY="gsk_fake_key_file", OPENAI_API_KEY="sk-fake-key-file")
    app.load_api_keys()
    assert os.environ.get("GROQ_API_KEY") == "gsk_fake_environment"  # environment before .env and the key file
    assert os.environ.get("OPENAI_API_KEY") == "sk-fake-dotenv"  # .env before the key file


def test_per_008_an_empty_value_in_dotenv_does_not_hide_the_key_file(monkeypatch, tmp_path):
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.delenv("OPENAI_API_KEY")
    dotenv = tmp_path / "project.env"
    monkeypatch.setattr(app, "DOTENV_FILE", str(dotenv))
    write_env_file(dotenv, GROQ_API_KEY="")
    write_env_file(app.KEY_FILE, GROQ_API_KEY="gsk_fake_key_file", OPENAI_API_KEY="")
    app.load_api_keys()
    assert os.environ.get("GROQ_API_KEY") == "gsk_fake_key_file"
    assert "OPENAI_API_KEY" not in os.environ  # empty in the key file: no key either


def test_per_008_an_empty_variable_in_the_environment_is_kept(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    write_env_file(app.KEY_FILE, GROQ_API_KEY="gsk_fake_key_file")
    app.load_api_keys()
    assert os.environ.get("GROQ_API_KEY") == ""


@pytest.mark.parametrize("encoding, mark", [
    ("utf-16-le", b"\xff\xfe"),  # what > writes in Windows PowerShell 5
    ("utf-16-be", b"\xfe\xff"),
    ("utf-8", b"\xef\xbb\xbf"),
])
def test_per_008_key_files_with_a_byte_order_mark_are_read(monkeypatch, caplog, encoding, mark):
    monkeypatch.delenv("GROQ_API_KEY")
    app.KEY_FILE.write_bytes(mark + "GROQ_API_KEY=gsk_fake_key_file\r\n".encode(encoding))
    app.load_api_keys()
    assert os.environ.get("GROQ_API_KEY") == "gsk_fake_key_file"
    assert caplog.records == []  # nor does the missing .env log anything


@pytest.mark.parametrize("content", [
    b"\xff\xff\xff", "GROQ_API_KEY=gsk_fake_dotenv\n".encode("utf-16-le"), None,
], ids=["not text", "utf-16 without a byte order mark", "a folder"])
def test_per_008_an_unreadable_file_is_logged_and_skipped(monkeypatch, tmp_path, caplog, content):
    monkeypatch.delenv("GROQ_API_KEY")
    dotenv = tmp_path / "project.env"
    monkeypatch.setattr(app, "DOTENV_FILE", str(dotenv))
    if content is None:
        dotenv.mkdir()  # reading it raises an OSError
    else:
        dotenv.write_bytes(content)
    write_env_file(app.KEY_FILE, GROQ_API_KEY="gsk_fake_key_file")
    app.load_api_keys()
    assert os.environ.get("GROQ_API_KEY") == "gsk_fake_key_file"
    assert [record.levelname for record in caplog.records] == ["WARNING"]
    assert str(dotenv) in caplog.text and "gsk_fake" not in caplog.text


@pytest.mark.parametrize("packaged", [False, True], ids=["from source", "packaged"])
def test_per_008_dotenv_and_key_file_locations(tmp_path, packaged):
    names = import_copy_of_app(tmp_path, packaged)
    expected = tmp_path / ("work" if packaged else "app") / ".env"  # working directory, or the script's folder
    assert names["DOTENV_FILE"] and Path(names["DOTENV_FILE"]).resolve() == expected.resolve(), names
    assert names["KEY_FILE"] == str(Path.home() / ".audio_detector.env")


def test_per_008_the_app_reads_the_key_file_when_it_starts(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    write_env_file(tmp_path / ".audio_detector.env", GROQ_API_KEY="gsk_fake_key_file")
    assert import_copy_of_app(tmp_path)["GROQ_API_KEY"] == "gsk_fake_key_file"


@pytest.mark.parametrize("provider", ["groq", "openai"])
def test_per_008_missing_key_error_names_the_key_file(provider):
    with pytest.raises(ValueError, match=re.escape(KEY_FILE_NAME)):
        get_provider(provider, api_key="")


@pytest.mark.parametrize("provider", ["groq", "openai"])
def test_per_008_session_without_a_key_names_the_key_file(make_config_window, monkeypatch, provider):
    app.save_config({"transcription_provider": provider, "answer_provider": provider})
    monkeypatch.setitem(app.API_KEYS, provider, "")
    monkeypatch.setattr(app.ConfigWindow, "get_device_config", lambda self: None)
    shown = []
    monkeypatch.setattr(app, "ModernDialog",
                        lambda title, message, *args: SimpleNamespace(exec_=lambda: shown.append((title, message))))
    make_config_window().launch_mode()
    assert len(shown) == 1 and shown[0][0] == "Provider Error", shown
    assert KEY_FILE_NAME in shown[0][1], shown[0][1]
