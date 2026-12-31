"""
Context Manager — resume and job description context for personalized answers.
Parses PDF, DOCX, and TXT files. Stores context for prompt injection.
"""

import json
import logging
import os
import tempfile
from pathlib import Path

CONTEXT_FILE = Path.home() / ".audio_detector_context.json"
log = logging.getLogger("audio_detector")

# Lazy imports for optional dependencies
PYPDF_AVAILABLE = False
DOCX_AVAILABLE = False

try:
    import pypdf
    PYPDF_AVAILABLE = True
except ImportError:
    pass

try:
    import docx
    DOCX_AVAILABLE = True
except ImportError:
    pass


def load_context():
    """Load saved context (resume + job description) from disk.

    Returns:
        dict with keys: resume_text, resume_file, job_description
    """
    defaults = {
        "resume_text": "",
        "resume_file": "",
        "job_description": "",
    }
    try:
        if CONTEXT_FILE.exists():
            with open(CONTEXT_FILE, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            defaults.update(saved)
    except Exception as e:
        log.error(f"[ContextManager] Error loading context: {e}")
        keep_unreadable(CONTEXT_FILE)
    return defaults


def save_context(context):
    """Save context to disk."""
    try:
        write_json_atomic(CONTEXT_FILE, context)
    except Exception as e:
        log.error(f"[ContextManager] Error saving context: {e}")


def write_json_atomic(path, data):
    """Save `data` as JSON that only the owner can read and write.

    The data goes to a temporary file that then replaces `path`, so a crash
    leaves the old file or the new one, never a partial one.
    """
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")  # mkstemp uses mode 0600
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def keep_unreadable(path):
    """Rename a file that cannot be read to `<name>.bak`, so that the next save does not erase its content."""
    copy = path.with_name(path.name + ".bak")
    try:
        os.replace(path, copy)
        log.warning(f"The unreadable file is kept as {copy}")
        os.chmod(copy, 0o600)
    except OSError as e:
        log.error(f"Problem while keeping {path}: {e}")


def parse_resume(file_path):
    """Extract the text of a .pdf, .docx or .txt resume.

    Raises ValueError with a message for the user if the file has another
    format, cannot be read, or contains no text.
    """
    path = Path(file_path)
    parser = {'.txt': _parse_txt, '.pdf': _parse_pdf, '.docx': _parse_docx}.get(path.suffix.lower())
    if not parser:
        raise ValueError(f"Unsupported file format: {path.suffix or path.name}. Use .pdf, .docx or .txt")
    try:
        text = parser(path)
    except Exception as e:
        raise ValueError(f"Could not read {path.name}: {e}") from e
    if not text:
        raise ValueError(f"No text found in {path.name}. A scanned PDF has none: "
                         "use a PDF with selectable text, a .docx or a .txt file.")
    return text


def _parse_txt(path):
    """Parse plain text file."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except UnicodeDecodeError:
        with open(path, 'r', encoding='latin-1') as f:
            return f.read().strip()


def _parse_pdf(path):
    """Parse PDF file using pypdf."""
    if not PYPDF_AVAILABLE:
        raise RuntimeError("pypdf is not installed. Run: pip install pypdf")
    text_parts = []
    with open(path, 'rb') as f:
        reader = pypdf.PdfReader(f)
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
    return '\n'.join(text_parts).strip()


def _parse_docx(path):
    """Parse DOCX file using python-docx."""
    if not DOCX_AVAILABLE:
        raise RuntimeError("python-docx is not installed. Run: pip install python-docx")
    doc = docx.Document(str(path))
    text_parts = []
    for para in doc.paragraphs:
        if para.text.strip():
            text_parts.append(para.text)
    return '\n'.join(text_parts).strip()


def build_context_prompt(context, max_chars=2000):
    """Build a context string for injection into the LLM system prompt.

    Truncates long texts to avoid exceeding token limits.

    Args:
        context: dict from load_context()
        max_chars: Maximum characters per section.

    Returns:
        Context string to append to system prompt, or empty string.
    """
    parts = []

    resume = context.get("resume_text", "").strip()
    if resume:
        truncated = resume[:max_chars]
        if len(resume) > max_chars:
            truncated += "... [truncated]"
        parts.append(
            f"CANDIDATE'S RESUME/BACKGROUND:\n{truncated}"
        )

    jd = context.get("job_description", "").strip()
    if jd:
        truncated = jd[:max_chars]
        if len(jd) > max_chars:
            truncated += "... [truncated]"
        parts.append(
            f"TARGET JOB DESCRIPTION:\n{truncated}"
        )

    if parts:
        return (
            "\n\n--- PERSONALIZATION CONTEXT ---\n"
            "Use the following background to tailor your answers. "
            "Reference the candidate's experience when relevant, and align answers "
            "with the job requirements.\n\n"
            + "\n\n".join(parts)
            + "\n--- END CONTEXT ---\n"
        )
    return ""


def get_resume_summary(context):
    """Get a brief summary string for UI display.

    Returns:
        e.g. "✅ Resume loaded (324 words)" or "No resume loaded"
    """
    resume = context.get("resume_text", "").strip()
    if resume:
        word_count = len(resume.split())
        filename = context.get("resume_file", "")
        name_part = Path(filename).name if filename else "uploaded"
        return f"✅ {name_part} ({word_count} words)"
    return "No resume loaded"


def get_jd_summary(context):
    """Get a brief summary string for JD display.

    Returns:
        e.g. "✅ JD loaded (156 words)" or "No job description"
    """
    jd = context.get("job_description", "").strip()
    if jd:
        word_count = len(jd.split())
        return f"✅ Job description ({word_count} words)"
    return "No job description"
