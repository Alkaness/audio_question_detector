import json
import os
import stat
from types import SimpleNamespace

import docx
import pytest

import audio_detector_gui as app
import context_manager
from context_manager import load_context, parse_resume, save_context
from fakes import FakeProvider, make_worker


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
def test_per_009_unreadable_file_is_kept(module, name, load, save, capsys):
    path = getattr(module, name)
    defaults = load()
    typo = '{"theme": "light", "resume_text": "Jane Doe",}'
    path.write_text(typo, encoding="utf-8")
    path.chmod(0o644)
    copy = path.with_name(path.name + ".bak")
    copy.write_text("an older copy", encoding="utf-8")

    assert load() == defaults
    assert str(copy) in capsys.readouterr().out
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
