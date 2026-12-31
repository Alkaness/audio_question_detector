#!/usr/bin/env python3
"""
Audio Question Detector — GUI Application
Cross-platform: auto-detects Linux/Windows for hotkeys, audio sources, and stealth.
Multi-window architecture: Config → Test Mode / Overlay Mode
"""

import sys, os, time, queue, threading, subprocess, html, shutil
import wave, json, platform, logging, codecs
from logging.handlers import RotatingFileHandler
from collections import deque
from io import BytesIO, StringIO
from datetime import datetime
from pathlib import Path
import requests  # For auto-update check

# Process name masking (optional stealth feature)
try:
    import setproctitle
    SETPROCTITLE_AVAILABLE = True
except ImportError:
    SETPROCTITLE_AVAILABLE = False

from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QLabel, QComboBox,
                             QTextEdit, QGroupBox, QMessageBox,
                             QDialog, QScrollArea, QCheckBox,
                             QRubberBand, QSystemTrayIcon, QMenu, QAction,
                             QFileDialog, QGridLayout, QLayout, QSizePolicy)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot, QObject, QPoint, QRect, QSize, QUrl, QThread
from PyQt5.QtGui import QFont, QTextCursor, QColor, QPainter, QPen, QDesktopServices, QIcon, QPixmap
try:
    from PyQt5.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
    QTDBUS_AVAILABLE = True
except ImportError:  # no D-Bus, so no screenshot portal (SCR-009)
    QDBusMessage = object  # stands in for the portal slot's argument type
    QTDBUS_AVAILABLE = False

import sounddevice as sd
import numpy as np
from dotenv import dotenv_values, find_dotenv
from providers import get_provider, PROVIDER_NAMES, TRANSCRIPTION_PROVIDERS, ANSWER_PROVIDERS
from styles import COLORS, get_stylesheet, apply_theme_palette
from modern_widgets import (ModernButton, ModernInput, ModernToggle, ModernCard,
                            ModernComboBox, ModernDialog, ModernConfirmDialog, AnswerView)
from languages import (count_words, get_language_names, get_whisper_code, looks_like_question, question_cues,
                       SENTENCE_END)
from context_manager import (load_context, save_context, parse_resume, write_json_atomic, keep_unreadable,
                             build_context_prompt, get_resume_summary)
import screen_capture

IS_WINDOWS = platform.system() == 'Windows'
IS_LINUX = platform.system() == 'Linux'
IS_MACOS = platform.system() == 'Darwin'

# Platform-specific hotkey backend
EVDEV_AVAILABLE = False
PYNPUT_AVAILABLE = False
WIN32_AVAILABLE = False
OBJC_AVAILABLE = False

if IS_LINUX:
    try:
        import evdev
        from evdev import ecodes
        EVDEV_AVAILABLE = True
    except ImportError:
        pass  # main() warns once the log file is set up
else:
    # Windows and macOS both use pynput
    try:
        from pynput import keyboard as pynput_keyboard
        PYNPUT_AVAILABLE = True
    except ImportError:
        pass  # main() warns once the log file is set up

# Windows screen capture exclusion API
if IS_WINDOWS:
    import ctypes
    try:
        user32 = ctypes.windll.user32
        WDA_EXCLUDEFROMCAPTURE = 0x00000011
        WIN32_AVAILABLE = True
    except AttributeError:
        pass

# macOS screen capture exclusion via PyObjC
if IS_MACOS:
    try:
        from AppKit import NSApplication
        OBJC_AVAILABLE = True
    except ImportError:
        pass  # main() warns once the log file is set up

# WebRTC VAD for better speech detection
WEBRTC_VAD_AVAILABLE = False
try:
    import webrtcvad
    WEBRTC_VAD_AVAILABLE = True
except ImportError:
    pass  # Falls back to RMS-based VAD

# History and config file paths (JSONL for history: append-only, crash-safe)
HISTORY_FILE = Path.home() / ".audio_detector_history.json"
CONFIG_FILE = Path.home() / ".audio_detector_config.json"
LOG_FILE = Path.home() / ".audio_detector.log"
KEY_FILE = Path.home() / ".audio_detector.env"
DOTENV_FILE = find_dotenv()  # from this file's folder, or from the working directory when packaged
APP_VERSION = "2.0.0"
GITHUB_REPO = "Alkaness/audio_question_detector"

log = logging.getLogger("audio_detector")


def load_api_keys():
    """The environment, then .env, then ~/.audio_detector.env: a later source never replaces a key (PER-008).

    An empty value in a file counts as no key. A variable set in the environment is kept even when it is empty.
    A file that cannot be read is logged and skipped.
    """
    for path in filter(None, (DOTENV_FILE, KEY_FILE)):  # find_dotenv() returns "" when there is no .env
        try:
            data = Path(path).read_bytes()
            # Windows PowerShell 5 writes UTF-16 with >
            utf16 = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
            text = data.decode("utf-16" if utf16 else "utf-8-sig")
            for name, value in dotenv_values(stream=StringIO(text)).items():
                if value and name not in os.environ:
                    os.environ[name] = value
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:  # ValueError: undecodable, or UTF-16 without a byte order mark
            log.warning(f"[Config] Cannot read the keys in {path}: {e}")


class _HideApiKeys(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        for name in ("GROQ_API_KEY", "OPENAI_API_KEY"):
            for key in os.environ.get(name, "").split(","):  # Groq takes several keys
                if key.strip():
                    message = message.replace(key.strip(), "***")
        record.msg, record.args = message, None
        return True


class _PrivateLogFile(RotatingFileHandler):
    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.chmod(self.baseFilename, 0o600)  # also when an older version created it wider (PER-005)
        return os.fdopen(fd, self.mode, encoding=self.encoding, errors=self.errors)


def setup_logging():
    """Every message to the console; warnings and errors also to LOG_FILE (PER-007)."""
    for handler in log.handlers[:]:
        log.removeHandler(handler)
        handler.close()
    log.setLevel(logging.INFO)
    handlers = [logging.StreamHandler()] if sys.stderr else []  # a windowed build has no console
    try:
        file_handler = _PrivateLogFile(LOG_FILE, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
        file_handler.setLevel(logging.WARNING)
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handlers.append(file_handler)
    except OSError as e:
        print(f"Cannot write the log file {LOG_FILE}: {e}", file=sys.stderr)
    for handler in handlers:
        handler.addFilter(_HideApiKeys())
        log.addHandler(handler)


load_api_keys()
GROQ_API_KEY = os.getenv('GROQ_API_KEY', '')
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')

API_KEYS = {
    "groq": GROQ_API_KEY,
    "openai": OPENAI_API_KEY,
    "ollama": None,  # No API key needed
}


def esc(text):
    """Sanitize text for safe insertion into HTML strings."""
    return html.escape(str(text)) if text else ""


# Overlay actions: ID -> (label in the settings, default key) (UI-001)
HOTKEY_ACTIONS = {
    "hide": ("Hide overlay", "F1"),
    "show": ("Show overlay", "F2"),
    "kill": ("Quit app", "F3"),
    "copy": ("Copy last answer", "F4"),
    "toggle_interactive": ("Toggle click-through", "F5"),
    "capture": ("Capture screen", "F6"),
    "opacity_up": ("Increase opacity", "F7"),
    "opacity_down": ("Decrease opacity", "F8"),
    "font_up": ("Increase font size", "F9"),
    "font_down": ("Decrease font size", "F10"),
    "scroll_up": ("Scroll up", "F11"),
    "scroll_down": ("Scroll down", "F12"),
}

# Keys the settings offer: name -> (evdev name, pynput name). None that normal typing presses twice (UI-013).
HOTKEY_KEYS = {
    **{f"F{n}": (f"KEY_F{n}", f"f{n}") for n in range(1, 13)},
    "Insert": ("KEY_INSERT", "insert"),
    "Home": ("KEY_HOME", "home"),
    "End": ("KEY_END", "end"),
    "Page Up": ("KEY_PAGEUP", "page_up"),
    "Page Down": ("KEY_PAGEDOWN", "page_down"),
    "Pause": ("KEY_PAUSE", "pause"),
    "Scroll Lock": ("KEY_SCROLLLOCK", "scroll_lock"),
}


def default_hotkeys():
    return {action: key for action, (_, key) in HOTKEY_ACTIONS.items()}


def _hotkeys_usable(hotkeys):
    """True if `hotkeys` gives every action its own offered key. The file can be edited by hand."""
    return (isinstance(hotkeys, dict) and hotkeys.keys() == HOTKEY_ACTIONS.keys()
            and all(key in list(HOTKEY_KEYS) for key in hotkeys.values())  # a list: the key may be unhashable
            and len(set(hotkeys.values())) == len(hotkeys))


def load_config():
    """Load saved settings from config file."""
    defaults = {
        "language": "English",  # answer language
        "speech_language": "Auto",  # "Auto" = Whisper detects it
        "topic": "",
        "whisper_prompt": "",
        "font_size": 16,
        "theme": "dark",
        "minimize_to_tray": True,
        "transcription_provider": "groq",
        "answer_provider": "groq",
        "models": {},  # {provider: {use: model ID}}, edited by hand as the README describes
        "overlay_geometry": None,  # None = fullscreen
        "source_name": None,
        "interview_mode": "coding",  # "coding" or "non_coding"
        "show_all_transcriptions": True,
        "overlay_opacity": 0.85,
        "auto_correct": True,
        "check_updates": True,
        "hotkeys": default_hotkeys(),  # {action: key}
    }
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            defaults.update(saved)
    except Exception as e:
        log.warning(f"[Config] Warning loading config: {e}")
        keep_unreadable(CONFIG_FILE)
    if not _hotkeys_usable(defaults["hotkeys"]):
        log.warning("[Config] The saved hotkeys are not usable. Using the default keys.")
        defaults["hotkeys"] = default_hotkeys()
    return defaults


def save_config(config):
    """Save settings to config file."""
    try:
        write_json_atomic(CONFIG_FILE, config)
    except Exception as e:
        log.warning(f"[Config] Warning saving config: {e}")


def _version_tuple(version):
    """'2.10.0' -> (2, 10, 0), or None if it is not a version number."""
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return None

# Settings
SAMPLE_RATE = 16000
CHANNELS = 1
SILENCE_THRESHOLD = 0.01

# VAD-based chunking parameters
MIN_CHUNK_DURATION = 2
MAX_CHUNK_DURATION = 15
SILENCE_DURATION = 0.6
SILENCE_WINDOW = 0.05
VAD_THRESHOLD = 0.008

# Whisper prompt (default — can be overridden in config)
DEFAULT_WHISPER_PROMPT = (
    "Big Data, Python, JavaScript, TypeScript, React, Angular, Vue, Node.js, "
    "REST API, GraphQL, Docker, Kubernetes, DevOps, CI/CD, Git, GitHub, "
    "Machine Learning, Deep Learning, Neural Network, TensorFlow, PyTorch, "
    "SQL, NoSQL, MongoDB, PostgreSQL, Redis, AWS, Azure, Google Cloud, "
    "microservices, framework, backend, frontend, deploy, refactoring, "
    "algorithm, recursion, sprint, scrum, agile, waterfall"
)


def _bare(text):
    """Lower case without punctuation or spaces, so 'А. Синецкая!' equals 'а.синецкая'."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


# What Whisper writes for noise or silence; a transcript that is only one of these is dropped (CAP-013)
WHISPER_HALLUCINATIONS = {_bare(phrase) for phrase in (
    "Thank you for watching!", "Thanks for watching!", "Subtitles by the Amara.org community",
    "Субтитры сделал DimaTorzok", "Субтитры добавил DimaTorzok", "Субтитры создавал DimaTorzok",
    "Редактор субтитров А.Синецкая", "Редактор субтитров А.Синецкая Корректор А.Егорова",
    "Продолжение следует...",
)}



# ═══════════════════════════════════════════════════════════════
# Worker (unchanged from previous version)
# ═══════════════════════════════════════════════════════════════

class WorkerSignals(QObject):
    """Signals for GUI communication"""
    log = pyqtSignal(str, str)
    answer_start = pyqtSignal(str)           # streaming: question text, starts answer block
    answer_token = pyqtSignal(str)           # streaming: one token at a time
    answer_done = pyqtSignal(str, str)       # streaming: final (question, full_answer)
    transcription = pyqtSignal(str, bool)    # live transcript: (text, is_question)
    stopped = pyqtSignal(str)                # worker status: "stopped" or "error"


def is_image_black(img):
    if img is None:
        return True
    try:
        extrema = img.convert("L").getextrema()
        return extrema[1] == 0
    except Exception:
        return False


class ScreenAnalysisWorker(QObject):
    """Helper to run screen capture analysis on a background thread and emit signals safely."""
    sig_start = pyqtSignal(str)
    sig_token = pyqtSignal(str)
    sig_done = pyqtSignal(str, str)

    def __init__(self, provider, img, language, mode, topic):
        super().__init__()
        self.provider = provider
        self.img = img
        self.language = language
        self.mode = mode
        self.topic = topic

    def run(self):
        screen_capture.analyze_screenshot(
            provider=self.provider,
            img=self.img,
            language=self.language,
            mode=self.mode,
            topic=self.topic,
            callback_start=self.sig_start.emit,
            callback_token=self.sig_token.emit,
            callback_done=self.sig_done.emit
        )


# Keeps each running analysis (thread, worker) referenced until it finishes, even if its window is gone.
_analysis_threads = []


def _start_screen_analysis(window, provider, img):
    """Stream a screenshot analysis into `window`. Refuses while the window's last analysis still runs."""
    thread = getattr(window, "analysis_thread", None)
    if thread is not None and thread.isRunning():
        window.log_message("Screen analysis already running — wait for it to finish.", "error")
        return False

    window.analysis_thread = QThread()
    window.analysis_worker = ScreenAnalysisWorker(
        provider=provider,
        img=img,
        language=window.language,
        mode=window.interview_mode,
        topic=window.topic
    )
    window.analysis_worker.moveToThread(window.analysis_thread)
    window.analysis_worker.sig_start.connect(window.on_analysis_start, Qt.QueuedConnection)
    window.analysis_worker.sig_token.connect(window.on_analysis_token, Qt.QueuedConnection)
    window.analysis_worker.sig_done.connect(window.on_analysis_done, Qt.QueuedConnection)
    window.analysis_worker.sig_done.connect(window.analysis_thread.quit, Qt.QueuedConnection)
    window.analysis_thread.started.connect(window.analysis_worker.run)
    _analysis_threads[:] = [pair for pair in _analysis_threads if pair[0].isRunning()]
    _analysis_threads.append((window.analysis_thread, window.analysis_worker))
    window.analysis_thread.start()
    return True


class AnalysisSlots:
    """Slots for a screen analysis, so a window can tell its tokens from an audio answer's (SCR-006)."""

    ended = False  # set by ConfigWindow.session_ended (UI-023)
    selector = None  # the last region selector this window opened

    def on_analysis_start(self, question):
        self.on_answer_start(question, "screen")

    def on_analysis_token(self, token):
        self.on_answer_token(token, "screen")

    def on_analysis_done(self, question, answer):
        self.on_answer_done(question, answer, "screen")


class AudioDetectorWorker:
    """Worker for audio processing in a separate thread"""

    def __init__(self, device_index, signals, sample_rate=SAMPLE_RATE, language="Ukrainian", topic="", whisper_prompt="", transcription_provider=None, answer_provider=None, context_prompt="", mode="coding", auto_correct=True, speech_language="Auto"):
        self.device_index = device_index
        self.signals = signals
        self.sample_rate = sample_rate
        self.is_running = False
        self.transcription_provider = transcription_provider
        self.answer_provider = answer_provider
        self.audio_queue = queue.Queue()
        self.questions = queue.Queue()  # (question, earlier speech) waiting for the answer thread (CAP-010)
        self.answer_thread = None
        self.ended = False  # set by stop(): the running answer stops too (ANS-009)
        self.last_transcription = ""
        self.conversation_history = []
        self.recent_speech = deque(maxlen=3)  # transcriptions sent with the next question (ANS-008)
        self.language = language  # Answer language
        self.speech_language = speech_language  # "Auto" lets Whisper detect it
        self.topic = topic
        self.context_prompt = context_prompt  # Resume + JD context
        self.mode = mode  # "coding" or "non-coding"
        self.whisper_prompt = whisper_prompt.strip() if whisper_prompt else DEFAULT_WHISPER_PROMPT
        self.auto_correct = auto_correct
        # Auto-detect: the speech may be English or the answer language
        detection_languages = ["English", language] if speech_language == "Auto" else [speech_language]
        self.question_cues = question_cues(detection_languages)
        self._logged_errors = set()  # shown since the last success; the capture and answer threads both add (CAP-004)

        # WebRTC VAD (if available and the sample rate is one it supports)
        self._vad = None
        if not WEBRTC_VAD_AVAILABLE:
            self.signals.log.emit("Using volume-based speech detection: webrtcvad is not installed", "info")
        elif sample_rate not in (8000, 16000, 32000, 48000):
            self.signals.log.emit(f"Using volume-based speech detection: WebRTC VAD does not support {sample_rate} Hz", "info")
        else:
            self._vad = webrtcvad.Vad(2)  # aggressiveness 0-3 (2 = balanced)
            self.signals.log.emit("Using WebRTC VAD (ML-based speech detection)", "success")

        # Cached VAD parameters (computed once)
        self._min_frames = int(sample_rate * MIN_CHUNK_DURATION)
        self._max_frames = int(sample_rate * MAX_CHUNK_DURATION)
        self._silence_frames = int(sample_rate * SILENCE_DURATION)
        self._window_frames = int(sample_rate * SILENCE_WINDOW)

    def audio_callback(self, indata, frames, time_info, status):
        if status:
            self.signals.log.emit(f"Audio status: {status}", "warning")
        self.audio_queue.put(indata.copy())

    def save_audio_to_wav(self, audio_data, sample_rate):
        buf = BytesIO()
        with wave.open(buf, 'wb') as wav_file:
            wav_file.setnchannels(CHANNELS)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            audio_int16 = np.clip(audio_data * 32767, -32768, 32767).astype(np.int16)
            wav_file.writeframes(audio_int16.tobytes())
        buf.seek(0)
        return buf

    def transcribe_audio(self, audio_data):
        try:
            wav_buffer = self.save_audio_to_wav(audio_data, self.sample_rate)
            wav_buffer.name = "audio.wav"
            prompt = self.whisper_prompt
            if self.last_transcription:
                prev_context = self.last_transcription[-200:]
                prompt = prev_context + " " + self.whisper_prompt[:100]
            result = self.transcription_provider.transcribe(
                wav_buffer,
                language=None if self.speech_language == "Auto" else get_whisper_code(self.speech_language),
                prompt=prompt
            )
            if _bare(result or "") in WHISPER_HALLUCINATIONS:
                result = ""
            if result:
                self.last_transcription = result
            self._logged_errors.clear()
            return result
        except Exception as e:
            self._log_error(f"Transcription error: {e}")
            return ""

    def _log_error(self, message):
        """Log an error, but not again while it repeats (a bad API key fails every chunk)."""
        if message not in self._logged_errors:
            self.signals.log.emit(message, "error")
            self._logged_errors.add(message)

    def correct_transcription(self, raw_text):
        try:
            corrected = self.transcription_provider.correct_text(raw_text)
            if count_words(corrected) != count_words(raw_text):
                self.signals.log.emit("Correction rejected (word count changed)", "warning")
                return raw_text
            return corrected
        except Exception as e:
            self.signals.log.emit(f"Correction error: {e}", "warning")
            return raw_text

    def is_question(self, text):
        """Check if any sentence of the transcription is likely a question."""
        sentences = (s.strip() for s in SENTENCE_END.split((text or "").strip()))
        return any(len(s) >= 4 and (s.endswith(("?", "？", "؟")) or looks_like_question(s, self.question_cues))
                   for s in sentences)

    def answer_question(self, question, earlier=()):
        """Stream the answer to `question`; `earlier` is the speech before it (ANS-008)."""
        topic_ctx = ""
        if self.topic:
            topic_ctx = f"The conversation topic is: {self.topic}. Focus your answers on this domain. "
        code_ctx = ""
        if self.mode == "coding":
            code_ctx = "If the question is about technology/programming, you may include a code example. "
        system_prompt = (
            f"You are a helpful AI assistant that answers any questions. "
            f"ALWAYS respond in {self.language}, even if the question is in another language. "
            f"{topic_ctx}"
            f"Give concise, clear answers (2-3 sentences maximum). "
            f"{code_ctx}"
            f"Explain in simple terms so the person can quickly understand and respond in conversation. "
            f"Take into account the context of previous questions and answers in the conversation."
        )
        # Inject resume/JD context if available
        if self.context_prompt:
            system_prompt += "\n" + self.context_prompt
        messages = [{"role": "system", "content": system_prompt}]
        for prev_q, prev_a in self.conversation_history[-10:]:
            messages.append({"role": "user", "content": prev_q})
            messages.append({"role": "assistant", "content": prev_a})
        # Speech before the question, so a question split by a pause keeps its first half
        earlier = "\n".join(earlier)
        content = f"Earlier speech, for context:\n{earlier}\n\nQuestion: {question}" if earlier else question
        messages.append({"role": "user", "content": content})

        # Signal UI to prepare answer block
        self.signals.answer_start.emit(question)

        # Streaming response via provider
        full_answer = ""
        try:
            for token in self.answer_provider.answer_stream(messages):
                if self.ended:
                    return ""  # the session ended: show and save nothing more (ANS-009)
                full_answer += token
                self.signals.answer_token.emit(token)
            if not full_answer.strip():
                raise RuntimeError("The model returned an empty answer.")
        except Exception as e:
            # Finish the answer block, but keep the failed exchange out of history and memory
            self._log_error(f"Answer generation error: {e}")
            self.signals.answer_done.emit(question, "")  # empty means failed: nothing to copy (UI-024)
            return "Sorry, could not generate an answer."

        if self.ended:
            return ""  # the session ended after the last token (ANS-009)
        answer = full_answer.strip()
        self._logged_errors.clear()

        self.conversation_history.append((question, answer))
        if len(self.conversation_history) > 10:
            self.conversation_history = self.conversation_history[-10:]
        self._save_to_history(question, answer)

        # Signal UI that answer is complete (for confidence badge update)
        self.signals.answer_done.emit(question, answer)
        return answer

    def _save_to_history(self, question, answer):
        """Append Q&A to history JSONL file (append-only, crash-safe)."""
        try:
            entry = json.dumps({
                "timestamp": datetime.now().isoformat(),
                "question": question,
                "answer": answer,
                "language": self.language,
                "topic": self.topic
            }, ensure_ascii=False)
            with open(HISTORY_FILE, 'a', encoding='utf-8') as f:
                os.chmod(HISTORY_FILE, 0o600)  # private, also if an older version created it
                f.write(entry + '\n')
        except Exception as e:
            log.warning(f"[History] Warning saving to history: {e}")

    def has_speech(self, audio_data):
        """Detect speech using WebRTC VAD (preferred) or RMS fallback."""
        if self._vad and WEBRTC_VAD_AVAILABLE:
            return self._has_speech_webrtcvad(audio_data)
        # RMS fallback
        rms = np.sqrt(np.dot(audio_data, audio_data) / len(audio_data))
        return rms > SILENCE_THRESHOLD

    def _has_speech_webrtcvad(self, audio_data):
        """WebRTC VAD: check if audio contains speech."""
        try:
            audio_int16 = np.clip(audio_data * 32767, -32768, 32767).astype(np.int16)
            pcm_bytes = audio_int16.tobytes()
            frame_size = int(self.sample_rate * 0.03)  # 30ms
            frame_bytes = frame_size * 2
            speech_frames = 0
            total_frames = 0
            for i in range(0, len(pcm_bytes) - frame_bytes, frame_bytes):
                frame = pcm_bytes[i:i + frame_bytes]
                if len(frame) == frame_bytes:
                    total_frames += 1
                    if self._vad.is_speech(frame, self.sample_rate):
                        speech_frames += 1
            if total_frames == 0:
                return False
            return (speech_frames / total_frames) > 0.15
        except Exception:
            rms = np.sqrt(np.dot(audio_data, audio_data) / len(audio_data))
            return rms > SILENCE_THRESHOLD

    def detect_silence_split(self, buffer):
        buf_len = len(buffer)
        if buf_len < self._min_frames:
            return None
        search_start = self._min_frames
        search_end = buf_len - self._silence_frames
        if search_start >= search_end:
            return None
        pos = search_start
        sf = self._silence_frames
        wf = self._window_frames
        threshold_sq = VAD_THRESHOLD * VAD_THRESHOLD
        while pos < search_end:
            window = buffer[pos:pos + sf]
            mean_sq = np.dot(window, window) / sf
            if mean_sq < threshold_sq:
                return pos + sf
            pos += wf
        return None

    def process_chunk(self, chunk):
        if not self.has_speech(chunk):
            return
        chunk_duration = len(chunk) / self.sample_rate
        self.signals.log.emit(f"Processing audio ({chunk_duration:.1f}s)...", "info")
        raw_transcription = self.transcribe_audio(chunk)
        if not raw_transcription:
            return
        self.signals.log.emit(f"Raw text: {raw_transcription}", "info")
        if self.auto_correct:
            transcription = self.correct_transcription(raw_transcription)
            if transcription != raw_transcription:
                self.signals.log.emit(f"Corrected: {transcription}", "success")
        else:
            transcription = raw_transcription
        self.signals.log.emit(f"Transcription: {transcription}", "info")
        is_q = self.is_question(transcription)
        self.signals.transcription.emit(transcription, is_q)
        if is_q:
            self.questions.put((transcription, list(self.recent_speech)))
        self.recent_speech.append(transcription)

    def _answer_loop(self):
        """Answer queued questions one at a time, so the capture loop never waits for an answer (CAP-010)."""
        while not self.ended:
            try:
                question, earlier = self.questions.get(timeout=0.2)
            except queue.Empty:
                if not self.is_running:
                    return  # capture stopped and nothing waits
                continue
            if not self.ended:  # after a stream failure the waiting questions are still answered
                self.signals.log.emit("Generating answer...", "info")
                self.answer_question(question, earlier)

    def run(self):
        if self.ended:  # stopped before this thread got going (UI-023)
            return
        self.is_running = True
        self.answer_thread = threading.Thread(target=self._answer_loop, daemon=True)
        self.answer_thread.start()
        self.signals.log.emit(f"Starting capture from device {self.device_index}", "success")
        self.signals.log.emit(f"Sample rate: {self.sample_rate} Hz | VAD: {MIN_CHUNK_DURATION}-{MAX_CHUNK_DURATION}s", "info")
        status = "stopped"
        try:
            with sd.InputStream(
                device=self.device_index,
                channels=CHANNELS,
                samplerate=self.sample_rate,
                callback=self.audio_callback,
                blocksize=int(self.sample_rate * 0.1),
                extra_settings=_stream_settings(self.device_index)
            ):
                buffer_chunks = []
                buffer_len = 0

                # `ended` too: a stop() between the check above and `is_running = True` is overwritten
                while self.is_running and not self.ended:
                    try:
                        audio_data = self.audio_queue.get(timeout=1.0)
                        flat = audio_data.flatten()
                        buffer_chunks.append(flat)
                        buffer_len += len(flat)

                        if buffer_len >= self._min_frames:
                            buffer = np.concatenate(buffer_chunks)
                            split_point = self.detect_silence_split(buffer)

                            if split_point is not None:
                                chunk = buffer[:split_point]
                                rest = buffer[split_point:]
                                buffer_chunks = [rest] if len(rest) > 0 else []
                                buffer_len = len(rest)
                                self.process_chunk(chunk)
                            elif buffer_len >= self._max_frames:
                                self.signals.log.emit("Forced split (max duration)", "warning")
                                chunk = buffer[:self._max_frames]
                                rest = buffer[self._max_frames:]
                                buffer_chunks = [rest] if len(rest) > 0 else []
                                buffer_len = len(rest)
                                self.process_chunk(chunk)
                            else:
                                buffer_chunks = [buffer]
                    except queue.Empty:
                        continue
        except Exception as e:
            self.signals.log.emit(f"Error: {e}", "error")
            status = "error"
        finally:
            self.is_running = False
            self.signals.log.emit("Capture stopped", "info")
            self.signals.stopped.emit(status)

    def stop(self):
        self.ended = True
        self.is_running = False


# ═══════════════════════════════════════════════════════════════
# Hotkey Manager (cross-platform: evdev on Linux, pynput on Windows)
# ═══════════════════════════════════════════════════════════════

class HotkeyManager:
    """Global hotkey manager with double-press detection (cross-platform)"""

    DOUBLE_PRESS_THRESHOLD = 0.4
    REPEAT_TIMEOUT = 2.0  # longer than the delay before the first auto-repeat: up to 1 s on Windows, 1.8 s on macOS

    def __init__(self, hotkeys, on_action):
        """`hotkeys` is {action: key}. `on_action(action)` is called from the listener thread."""
        self._actions = {key: action for action, key in hotkeys.items()}
        self._on_action = on_action
        self._key_times = {}
        self._held = {}  # keys that pynput reports as down -> time of the last press event
        self._thread = None
        self._running = False
        self._listener = None

    def _trigger_key(self, name):
        now = time.time()
        last_time = self._key_times.get(name, 0.0)
        if now - last_time < self.DOUBLE_PRESS_THRESHOLD:
            action = self._actions.get(name)
            if action:
                self._on_action(action)
            self._key_times[name] = 0.0
        else:
            self._key_times[name] = now

    # ── Linux (evdev) ──
    def _find_keyboards(self):
        """Find keyboards in /dev/input/ (Linux only)"""
        keyboards = []
        try:
            for path in evdev.list_devices():
                device = evdev.InputDevice(path)
                caps = device.capabilities(verbose=False)
                if ecodes.EV_KEY in caps:
                    key_caps = caps[ecodes.EV_KEY]
                    if ecodes.KEY_F1 in key_caps and ecodes.KEY_F2 in key_caps:
                        keyboards.append(device)
        except Exception:
            pass
        return keyboards

    def _listen_loop_evdev(self, keyboards):
        """Main keyboard listener loop — Linux evdev"""
        log.info(f"[HotkeyManager] Found {len(keyboards)} keyboards active.")
        import select as sel
        
        # Map evdev codes to key names
        code_map = {getattr(ecodes, evdev_name): name for name, (evdev_name, _) in HOTKEY_KEYS.items()}

        while self._running and keyboards:
            r, _, _ = sel.select(keyboards, [], [], 0.1)
            for device in r:
                try:
                    events = list(device.read())
                except OSError:
                    # Unplugged: select() keeps reporting it readable, so the loop would spin
                    keyboards.remove(device)
                    continue
                for event in events:
                    if event.type == ecodes.EV_KEY and event.value == 1:
                        key_name = code_map.get(event.code)
                        if key_name:
                            self._trigger_key(key_name)

    # ── Windows / macOS (pynput) ──
    _PYNPUT_NAMES = {pynput_name: name for name, (_, pynput_name) in HOTKEY_KEYS.items()}
    # macOS reports these keys of a PC keyboard as F14, F15 and Help, and pynput has no name for Help
    _MACOS_KEYS = {"f14": "Scroll Lock", "f15": "Pause", 0x72: "Insert"}

    def _pynput_key_name(self, key):
        """The name in HOTKEY_KEYS of a pynput key, or None."""
        name = getattr(key, 'name', None)
        if IS_MACOS and (name or getattr(key, 'vk', None)) in self._MACOS_KEYS:
            return self._MACOS_KEYS[name or key.vk]
        return self._PYNPUT_NAMES.get(name)

    def _on_key_press_pynput(self, key):
        """Handle pynput key press (Windows/macOS)"""
        name = self._pynput_key_name(key)
        if not name:
            return
        now = time.monotonic()
        last_press = self._held.get(name)
        self._held[name] = now
        # pynput repeats the press while a key is held. An old press means that the release was missed.
        if last_press is None or now - last_press >= self.REPEAT_TIMEOUT:
            self._trigger_key(name)

    def _on_key_release_pynput(self, key):
        self._held.pop(self._pynput_key_name(key), None)

    # ── Cross-platform start/stop ──
    def start(self):
        """Start listening in the background. Returns False when no keyboard can be read."""
        if IS_LINUX and EVDEV_AVAILABLE:
            keyboards = self._find_keyboards()
            if not keyboards:
                return False
            self._running = True
            self._thread = threading.Thread(target=self._listen_loop_evdev, args=(keyboards,), daemon=True)
            self._thread.start()
        elif (IS_WINDOWS or IS_MACOS) and PYNPUT_AVAILABLE:
            self._listener = pynput_keyboard.Listener(on_press=self._on_key_press_pynput,
                                                      on_release=self._on_key_release_pynput)
            self._listener.daemon = True
            self._listener.start()
            log.info("[HotkeyManager] pynput listener started.")
        else:
            return False
        return True

    def stop(self):
        self._running = False
        if self._listener:
            self._listener.stop()
            self._listener = None
        self._thread = None


# ═══════════════════════════════════════════════════════════════
# Helper: get audio sources (pactl on Linux, sounddevice on Windows)
# ═══════════════════════════════════════════════════════════════

def get_audio_sources():
    """List audio sources as (display name, identifier to save, device to open) — cross-platform"""
    if IS_LINUX:
        return _get_audio_sources_linux()
    else:
        return _get_audio_sources_windows()

def _get_audio_sources_linux():
    """Linux: get sources via pactl"""
    if not shutil.which('pactl'):
        log.warning("[Audio] pactl command not found. Please install pulseaudio-utils or pipewire-pulse.")
        return []
    descriptions = {}  # source name -> description
    try:
        # LC_ALL=C because pactl translates the "Name" and "Description" labels. The descriptions are UTF-8.
        result = subprocess.run(['pactl', 'list', 'sources'], capture_output=True, check=True,
                                encoding='utf-8', errors='replace', env={**os.environ, 'LC_ALL': 'C'})
        for line in result.stdout.splitlines():
            if line.startswith('\tName: '):
                source_name = line.split(': ', 1)[1]
                descriptions[source_name] = source_name  # until its description follows
            elif line.startswith('\tDescription: ') and descriptions:
                descriptions[source_name] = line.split(': ', 1)[1]
    except Exception as e:
        log.warning(f"[Audio] Could not list the audio sources: {e}")
    monitors = [name for name in descriptions if 'monitor' in name.lower()]
    inputs = [name for name in descriptions
              if name not in monitors and ('input' in name.lower() or 'mic' in name.lower())]
    sources = {}  # display name -> source name
    for source_name in monitors + inputs:
        sources[_numbered(descriptions[source_name], sources)] = source_name
    return [(friendly, source_name, source_name) for friendly, source_name in sources.items()]


def _numbered(name, taken):
    """`name`, with the first free number from (2) on if it is already in `taken`."""
    numbered = name
    number = 2
    while numbered in taken:
        numbered = f"{name} ({number})"
        number += 1
    return numbered


# The default source that set_default_source() replaced
_saved_default_source = None


def set_default_source(source_name):
    """Linux: make `source_name` the default source, remembering the current one for restore_default_source()."""
    global _saved_default_source
    _saved_default_source = _get_default_source()
    subprocess.run(['pactl', 'set-default-source', source_name], check=True)


def restore_default_source():
    """Linux: make the source that set_default_source() replaced the default again."""
    global _saved_default_source
    if _saved_default_source:
        try:
            subprocess.run(['pactl', 'set-default-source', _saved_default_source], check=True)
        except Exception as e:
            log.warning(f"[Audio] Could not restore the default source: {e}")
    _saved_default_source = None


def _get_default_source():
    """The current default source, or None if pactl cannot tell."""
    try:
        # LC_ALL=C because pactl translates the "Default Source" label
        info = subprocess.run(['pactl', 'info'], capture_output=True, text=True, check=True,
                              env={**os.environ, 'LC_ALL': 'C'}).stdout
    except Exception:
        return None
    for line in info.splitlines():
        if line.startswith('Default Source:'):
            return line.split(':', 1)[1].strip()
    return None

SOURCE_ID_ROLE = Qt.UserRole + 1  # the saved identifier of a source list entry; its UserRole holds the device
MME_NAME_LENGTH = 31  # MME cuts longer device names


def _one_entry_per_device(entries):
    """Windows: keep one of the (index, name, host API) entries each device has, WASAPI if possible (CAP-008).

    WASAPI lists each device once, so its entries with equal names are different devices and all stay.
    Other host APIs can list one device several times: WDM-KS lists pins."""
    def is_cut(entry):
        return entry[2] == 'MME' and len(entry[1]) == MME_NAME_LENGTH

    devices = {entry[1]: [] for entry in entries if not is_cut(entry)}
    for entry in entries:
        name = entry[1]
        if is_cut(entry):
            matches = [full for full in devices if full.startswith(name)]
            if matches:
                # Devices can share their first 31 characters: prefer one that has no entry yet
                name = next((full for full in matches if not devices[full]), matches[0])
        devices.setdefault(name, []).append(entry)
    kept = []
    for group in sorted(devices.values()):
        kept += [entry for entry in group if entry[2] == 'Windows WASAPI'] or group[:1]
    return kept


def _get_audio_sources_windows():
    """Windows and macOS: get sources via sounddevice"""
    outputs, inputs = [], []  # the system audio entries come first
    try:
        entries = [(i, dev['name'], sd.query_hostapis(dev['hostapi'])['name'])
                   for i, dev in enumerate(sd.query_devices()) if dev['max_input_channels'] > 0]
        if IS_WINDOWS:
            entries = _one_entry_per_device(entries)
        for i, name, host_api in entries:
            source_id = f"{name} [{host_api}]"
            is_output = any(kw in name.lower() for kw in ['stereo mix', 'loopback', 'what u hear'])
            friendly = f"System Audio ({name})" if is_output else name
            if IS_WINDOWS:
                friendly = _numbered(friendly, [device[0] for device in outputs + inputs])
                source_id = _numbered(source_id, [device[1] for device in outputs + inputs])
            (outputs if is_output else inputs).append((friendly, source_id, i))
    except Exception as e:
        log.warning(f"[Audio] Could not list the audio sources: {e}")
    return outputs + inputs


def _stream_settings(device):
    """`extra_settings` to open `device` with. Shared-mode WASAPI refuses 16 kHz unless it converts (CAP-011)."""
    if IS_WINDOWS and device is not None:
        if sd.query_hostapis(sd.query_devices(device)['hostapi'])['name'] == 'Windows WASAPI':
            return sd.WasapiSettings(auto_convert=True)
    return None


PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
# The pending portal screenshot, if any. Also keeps it referenced until the portal answers (SCR-010).
_portal_request = None


def portal_available():
    """True in a Linux Wayland session whose desktop offers the screenshot portal (SCR-009)."""
    if not (QTDBUS_AVAILABLE and IS_LINUX and os.environ.get("XDG_SESSION_TYPE") == "wayland"):
        return False
    properties = QDBusInterface(PORTAL_SERVICE, PORTAL_PATH, "org.freedesktop.DBus.Properties",
                                QDBusConnection.sessionBus())
    reply = properties.call("Get", "org.freedesktop.portal.Screenshot", "version")
    return reply.type() == QDBusMessage.ReplyMessage


class PortalScreenshot(QObject):
    """One screenshot through org.freedesktop.portal.Screenshot, cropped to the selected region (SCR-009, SCR-011).

    Calls `callback(img)`, `callback(None)` when cancelled, or `callback(img_or_None, message)`.
    """

    def __init__(self, rect, desktop_width, callback):
        super().__init__()
        self.rect, self.desktop_width, self.callback = rect, desktop_width, callback
        self.started = time.time()

    def start(self):
        global _portal_request
        error = self.send()
        if error:
            self.callback(None, f"The desktop's screenshot service failed: {error}")
        else:
            _portal_request = self

    def send(self):
        """Ask for a full-screen screenshot without GNOME's dialog. Returns an error text, or None."""
        bus = QDBusConnection.sessionBus()
        token = f"aqd{os.getpid()}_{int(self.started * 1000)}"
        sender = bus.baseService()[1:].replace(".", "_")
        request = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        # Listen before asking, so a fast answer is not missed
        if not bus.connect(PORTAL_SERVICE, request, "org.freedesktop.portal.Request", "Response", self.on_response):
            return "could not listen for its answer"
        reply = QDBusInterface(PORTAL_SERVICE, PORTAL_PATH, "org.freedesktop.portal.Screenshot", bus).call(
            "Screenshot", "", {"handle_token": token, "interactive": False})
        return reply.errorMessage() if reply.type() == QDBusMessage.ErrorMessage else None

    @pyqtSlot(QDBusMessage)
    def on_response(self, message):
        self.finish(*message.arguments())

    def finish(self, code, results):
        global _portal_request
        _portal_request = None
        if code == 1:
            self.callback(None)  # cancelled, like a cancelled selection (SCR-001)
            return
        if code != 0:
            self.callback(None, f"The desktop refused the screenshot (portal code {code}).")
            return
        path = os.path.normpath(QUrl(results.get("uri", "")).toLocalFile())  # native separators, as Windows shows paths
        r = self.rect
        try:
            with screen_capture.Image.open(path) as full:
                # shortcut: one scale for the whole desktop; monitors with different scales would need per-monitor boxes
                scale = full.width / self.desktop_width
                box = (r.x(), r.y(), r.x() + r.width(), r.y() + r.height())
                img = full.convert("RGB").crop(tuple(round(v * scale) for v in box))
        except OSError as e:
            self.callback(None, f"Could not read the screenshot: {e}")
            return
        # The portal saves each picture of the interview screen in ~/Pictures: delete it if this request wrote it.
        try:
            if os.path.getmtime(path) > self.started - 0.1:  # file times come from a clock that lags by up to a tick
                os.remove(path)
        except OSError as e:
            self.callback(img, f"Could not delete the screenshot file {path}: {e.strerror or e}")
            return
        self.callback(img)


class ScreenSelector(QWidget):
    """Custom transparent overlay to select a screen region for vision LLM analysis"""
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.start_pos = QPoint()
        self.current_pos = QPoint()
        self.is_selecting = False
        
        # Cover virtual desktop across monitors
        screen = QApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.virtualGeometry())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(15, 15, 15, 180))

        painter.setRenderHint(QPainter.Antialiasing)
        instructions = "Drag a box around the question | Escape/Right-click to Cancel"
        font_family = "Segoe UI" if IS_WINDOWS else ("SF Pro" if IS_MACOS else "Cantarell")
        font = QFont(font_family, 12, QFont.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        w = metrics.horizontalAdvance(instructions) + 40
        h = metrics.height() + 20
        banner_rect = QRect((self.width() - w) // 2, 40, w, h)
        
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(30, 30, 30, 240))
        painter.drawRoundedRect(banner_rect, 8, 8)
        
        painter.setPen(QColor("#0A84FF"))
        painter.drawText(banner_rect, Qt.AlignCenter, instructions)

        # Selection rectangle
        if self.is_selecting and not self.start_pos.isNull() and not self.current_pos.isNull():
            rect = QRect(self.start_pos, self.current_pos).normalized()
            
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.fillRect(rect, Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            
            painter.setPen(QPen(QColor("#0A84FF"), 2))
            painter.drawRect(rect)
            
            size_text = f"{rect.width()} x {rect.height()}"
            font_size = QFont(font_family, 9)
            painter.setFont(font_size)
            sz_metrics = painter.fontMetrics()
            sz_w = sz_metrics.horizontalAdvance(size_text) + 16
            sz_h = sz_metrics.height() + 8
            
            sz_y = rect.bottom() + 5 if rect.bottom() + sz_h + 5 < self.height() else rect.top() - sz_h - 5
            sz_rect = QRect(rect.right() - sz_w, sz_y, sz_w, sz_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(15, 15, 15, 220))
            painter.drawRoundedRect(sz_rect, 4, 4)
            
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(sz_rect, Qt.AlignCenter, size_text)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.start_pos = event.pos()
            self.current_pos = event.pos()
            self.is_selecting = True
            self.update()
        elif event.button() == Qt.RightButton:
            self.close()
            self.callback(None)

    def mouseMoveEvent(self, event):
        if self.is_selecting:
            self.current_pos = event.pos()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.is_selecting:
            self.is_selecting = False
            rect = QRect(self.start_pos, self.current_pos).normalized()
            self.close()
            
            # capture region after window has closed to avoid capturing the selector itself
            QTimer.singleShot(100, lambda: self.capture_region(rect))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            self.callback(None)
        super().keyPressEvent(event)

    def capture_region(self, rect):
        if rect.width() > 5 and rect.height() > 5:
            global_pos = self.mapToGlobal(rect.topLeft())
            if portal_available():
                PortalScreenshot(QRect(global_pos, rect.size()), self.width(), self.callback).start()
                return
            x = global_pos.x()
            y = global_pos.y()
            w = rect.width()
            h = rect.height()
            
            img = screen_capture.capture_region(x, y, w, h)
            self.callback(img)
        else:
            self.callback(None)


# ═══════════════════════════════════════════════════════════════
# Window 1: Configuration (Entry Point)
# ═══════════════════════════════════════════════════════════════

class AreaSelectionWindow(QWidget):
    """Transparent overlay for selecting screen area"""
    def __init__(self, parent=None):
        super().__init__()
        self.parent_config = parent
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowState(Qt.WindowFullScreen)
        self.setCursor(Qt.CrossCursor)
        self.rubberband = QRubberBand(QRubberBand.Rectangle, self)
        self.origin = QPoint()
        self.setGeometry(QApplication.primaryScreen().geometry())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 100))  # Dim background

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.pos()
            self.rubberband.setGeometry(QRect(self.origin, QSize()))
            self.rubberband.show()
        elif event.button() == Qt.RightButton:
            self.close()
            self.parent_config.show()

    def mouseMoveEvent(self, event):
        if not self.origin.isNull():
            self.rubberband.setGeometry(QRect(self.origin, event.pos()).normalized())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            rect = self.rubberband.geometry()
            if rect.width() < 100 or rect.height() < 100:
                self.rubberband.hide()  # too small to show answers in: let the user drag again
                return
            top_left = self.mapToGlobal(rect.topLeft())
            self.close()
            # Save geometry to config, in screen coordinates
            self.parent_config.config["overlay_geometry"] = [top_left.x(), top_left.y(), rect.width(), rect.height()]
            save_config(self.parent_config.config)
            self.parent_config.show()
            ModernDialog(
                "Area Set", 
                "Overlay area updated.\nStart Overlay Mode to see changes.",
                self.parent_config.theme, self.parent_config
            ).exec_()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            self.parent_config.show()

class ConfigWindow(QWidget):
    """Configuration window — application entry point"""
    update_available = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("ConfigWindow")
        self.config = load_config()
        self.user_context = load_context()  # Resume + JD
        self.session = None  # the running Test Mode or Overlay window
        self.history_window = None
        self._force_quit = False  # True when user explicitly quits
        self.init_ui()
        self.setup_tray()
        # Wire update signal to handler
        self.update_available.connect(self.on_update_available)
        if self.config.get("check_updates", True):
            self.check_for_updates()

    def init_ui(self):
        self.setWindowTitle("Audio Question Detector — Settings")
        self.setMinimumWidth(520)
        self.theme = self.config.get("theme", "dark")
        
        # Apply base stylesheet
        self.setStyleSheet(get_stylesheet(self.theme))

        main_layout = QVBoxLayout()
        main_layout.setSpacing(15)
        main_layout.setContentsMargins(24, 24, 24, 24)
        self.setLayout(main_layout)

        # Header
        header = QHBoxLayout()
        title = QLabel("Audio Detector")
        title.setObjectName("Title")
        subtitle = QLabel(f"v{APP_VERSION}")
        subtitle.setObjectName("Subtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        
        # Theme Toggle
        self.theme_toggle = ModernToggle(self.theme)
        self.theme_toggle.setChecked(self.theme == "light")
        self.theme_toggle.stateChanged.connect(self.toggle_theme)
        header.addWidget(self.theme_toggle)
        
        main_layout.addLayout(header)

        # Settings Card
        self.settings_card = ModernCard(self.theme)
        card_layout = QVBoxLayout()
        card_layout.setSpacing(12)
        card_layout.setContentsMargins(20, 16, 20, 20)
        self.settings_card.setLayout(card_layout)

        # 1. Device Selection
        lbl = QLabel("Audio Source")
        lbl.setObjectName("Subtitle")
        card_layout.addWidget(lbl)
        
        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        self.source_combo = ModernComboBox(self.theme)
        # The closed list cuts long names, which often differ only at the end
        self.source_combo.currentTextChanged.connect(self.source_combo.setToolTip)
        source_row.addWidget(self.source_combo)
        
        refresh_btn = ModernButton("↻", self.theme)
        refresh_btn.setFixedWidth(40)
        refresh_btn.clicked.connect(self.refresh_sources)
        source_row.addWidget(refresh_btn)
        card_layout.addLayout(source_row)

        # 2. Interview Mode & Display Row
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(12)
        
        # Interview Mode (Coding / Non-Coding)
        mode_layout = QVBoxLayout()
        mode_layout.setContentsMargins(0, 0, 0, 0)
        mode_layout.setSpacing(6)
        mode_lbl = QLabel("Interview Type")
        mode_lbl.setObjectName("Subtitle")
        mode_layout.addWidget(mode_lbl)
        
        self.interview_mode_combo = ModernComboBox(self.theme)
        self.interview_mode_combo.addItem("Coding", "coding")
        self.interview_mode_combo.addItem("Non-Coding", "non_coding")
        idx = self.interview_mode_combo.findData(self.config.get("interview_mode", "coding"))
        if idx >= 0:
            self.interview_mode_combo.setCurrentIndex(idx)
        mode_layout.addWidget(self.interview_mode_combo)
        row2.addLayout(mode_layout)

        # Display Mode
        dmode_layout = QVBoxLayout()
        dmode_layout.setContentsMargins(0, 0, 0, 0)
        dmode_layout.setSpacing(6)
        dmode_lbl = QLabel("Display")
        dmode_lbl.setObjectName("Subtitle")
        dmode_layout.addWidget(dmode_lbl)
        self.mode_combo = ModernComboBox(self.theme)
        self.mode_combo.addItems(["Test Mode", "Overlay Mode"])
        dmode_layout.addWidget(self.mode_combo)
        row2.addLayout(dmode_layout)

        card_layout.addLayout(row2)

        # 3. AI Provider Row
        row3 = QHBoxLayout()
        row3.setContentsMargins(0, 0, 0, 0)
        row3.setSpacing(12)

        # Transcription Provider
        tp_layout = QVBoxLayout()
        tp_layout.setContentsMargins(0, 0, 0, 0)
        tp_layout.setSpacing(6)
        tp_lbl = QLabel("Transcription")
        tp_lbl.setObjectName("Subtitle")
        tp_layout.addWidget(tp_lbl)
        self.tp_combo = ModernComboBox(self.theme)
        for key in TRANSCRIPTION_PROVIDERS:
            self.tp_combo.addItem(PROVIDER_NAMES[key], key)
        saved_tp = self.config.get("transcription_provider", "groq")
        idx = self.tp_combo.findData(saved_tp)
        if idx >= 0:
            self.tp_combo.setCurrentIndex(idx)
        tp_layout.addWidget(self.tp_combo)
        row3.addLayout(tp_layout)

        # Answer Provider
        ap_layout = QVBoxLayout()
        ap_layout.setContentsMargins(0, 0, 0, 0)
        ap_layout.setSpacing(6)
        ap_lbl = QLabel("Answers")
        ap_lbl.setObjectName("Subtitle")
        ap_layout.addWidget(ap_lbl)
        self.ap_combo = ModernComboBox(self.theme)
        for key in ANSWER_PROVIDERS:
            self.ap_combo.addItem(PROVIDER_NAMES[key], key)
        saved_ap = self.config.get("answer_provider", "groq")
        idx = self.ap_combo.findData(saved_ap)
        if idx >= 0:
            self.ap_combo.setCurrentIndex(idx)
        ap_layout.addWidget(self.ap_combo)
        row3.addLayout(ap_layout)

        card_layout.addLayout(row3)

        # Speech language (what Whisper listens for) & answer language
        lang_row = QHBoxLayout()
        lang_row.setContentsMargins(0, 0, 0, 0)
        lang_row.setSpacing(12)
        langs = get_language_names()

        speech_layout = QVBoxLayout()
        speech_layout.setContentsMargins(0, 0, 0, 0)
        speech_layout.setSpacing(6)
        speech_lbl = QLabel("Speech Language")
        speech_lbl.setObjectName("Subtitle")
        speech_layout.addWidget(speech_lbl)
        self.speech_lang_combo = ModernComboBox(self.theme)
        self.speech_lang_combo.addItem("Auto-detect", "Auto")
        for name in langs:
            self.speech_lang_combo.addItem(name, name)
        idx = self.speech_lang_combo.findData(self.config.get("speech_language", "Auto"))
        if idx >= 0:
            self.speech_lang_combo.setCurrentIndex(idx)
        speech_layout.addWidget(self.speech_lang_combo)
        lang_row.addLayout(speech_layout)

        lang_layout = QVBoxLayout()
        lang_layout.setContentsMargins(0, 0, 0, 0)
        lang_layout.setSpacing(6)
        lang_lbl = QLabel("Answer Language")
        lang_lbl.setObjectName("Subtitle")
        lang_layout.addWidget(lang_lbl)
        self.lang_combo = ModernComboBox(self.theme)
        self.lang_combo.addItems(langs)
        # Editable: the model can answer in any language, not only the listed ones
        self.lang_combo.setEditable(True)
        self.lang_combo.setInsertPolicy(QComboBox.NoInsert)
        self.lang_combo.setCurrentText(self.config.get("language", "English"))
        lang_layout.addWidget(self.lang_combo)
        lang_row.addLayout(lang_layout)

        card_layout.addLayout(lang_row)

        # 4. Topic
        lbl_topic = QLabel("Conversation Topic")
        lbl_topic.setObjectName("Subtitle")
        card_layout.addWidget(lbl_topic)
        self.topic_input = ModernInput(self.theme)
        self.topic_input.setPlaceholderText("e.g. System Design, React Interview...")
        self.topic_input.setText(self.config.get("topic", ""))
        card_layout.addWidget(self.topic_input)

        # 4. Whisper Prompt
        lbl_whisper = QLabel("Whisper Prompt")
        lbl_whisper.setObjectName("Subtitle")
        card_layout.addWidget(lbl_whisper)
        self.whisper_input = ModernInput(self.theme)
        self.whisper_input.setPlaceholderText("Keywords to improve transcription accuracy...")
        self.whisper_input.setText(self.config.get("whisper_prompt", ""))
        card_layout.addWidget(self.whisper_input)

        # 5. Overlay Area & Hotkeys
        overlay_row = QHBoxLayout()
        overlay_row.setContentsMargins(0, 0, 0, 0)
        overlay_row.setSpacing(12)
        self.area_btn = ModernButton("Set Overlay Area", self.theme)
        self.area_btn.clicked.connect(self.select_overlay_area)
        overlay_row.addWidget(self.area_btn)
        self.hotkeys_btn = ModernButton("Hotkeys", self.theme)
        self.hotkeys_btn.clicked.connect(self.show_hotkeys)
        overlay_row.addWidget(self.hotkeys_btn)
        card_layout.addLayout(overlay_row)

        # 6. Resume & Job Description
        context_lbl = QLabel("Personalization")
        context_lbl.setObjectName("Subtitle")
        card_layout.addWidget(context_lbl)

        resume_row = QHBoxLayout()
        resume_row.setContentsMargins(0, 0, 0, 0)
        self.resume_btn = ModernButton("Upload Resume", self.theme)
        self.resume_btn.clicked.connect(self.upload_resume)
        resume_row.addWidget(self.resume_btn)
        self.resume_status = QLabel(get_resume_summary(self.user_context))
        self.resume_status.setStyleSheet(f"font-size: 11px; color: {COLORS[self.theme]['text_secondary']};")
        resume_row.addWidget(self.resume_status)
        card_layout.addLayout(resume_row)

        self.jd_input = ModernInput(self.theme)
        self.jd_input.setPlaceholderText("Paste job description here...")
        self.jd_input.setText(self.user_context.get("job_description", ""))
        card_layout.addWidget(self.jd_input)

        # 7. Checkboxes in 2x2 Grid Layout
        checkbox_grid = QGridLayout()
        checkbox_grid.setContentsMargins(0, 0, 0, 0)
        checkbox_grid.setHorizontalSpacing(24)
        checkbox_grid.setVerticalSpacing(12)

        self.tray_toggle = QCheckBox("Minimize to tray on close")
        has_tray = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray_toggle.setChecked(has_tray and self.config.get("minimize_to_tray", True))
        self.tray_toggle.setEnabled(has_tray)
        if not has_tray:
            self.tray_toggle.setToolTip("No system tray on this desktop: closing this window quits the app.")
        self.tray_toggle.stateChanged.connect(self._on_tray_toggle)
        checkbox_grid.addWidget(self.tray_toggle, 0, 0)

        self.show_transcriptions_toggle = QCheckBox("Show live transcript")
        self.show_transcriptions_toggle.setChecked(self.config.get("show_all_transcriptions", True))
        checkbox_grid.addWidget(self.show_transcriptions_toggle, 0, 1)

        self.auto_correct_toggle = QCheckBox("Auto-correct transcriptions")
        self.auto_correct_toggle.setChecked(self.config.get("auto_correct", True))
        checkbox_grid.addWidget(self.auto_correct_toggle, 1, 0)

        self.check_updates_toggle = QCheckBox("Check updates on startup")
        self.check_updates_toggle.setChecked(self.config.get("check_updates", True))
        checkbox_grid.addWidget(self.check_updates_toggle, 1, 1)

        card_layout.addStretch()
        card_layout.addLayout(checkbox_grid)

        scroll = QScrollArea()
        scroll.setWidget(self.settings_card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        # Fit the card to the window width as before (wide combos shrink) and scroll only vertically
        self.settings_card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        main_layout.addWidget(scroll)

        # Action Buttons
        self.start_btn = ModernButton("Start Detection", self.theme, accent=True)
        self.start_btn.setFixedHeight(50)
        self.start_btn.clicked.connect(self.launch_mode)
        main_layout.addWidget(self.start_btn)
        
        bottom_row = QHBoxLayout()
        self.history_btn = ModernButton("History", self.theme)
        self.history_btn.clicked.connect(self.show_history)
        bottom_row.addWidget(self.history_btn)
        
        self.github_btn = ModernButton("GitHub", self.theme)
        self.github_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{GITHUB_REPO}")))
        bottom_row.addWidget(self.github_btn)
        
        main_layout.addLayout(bottom_row)

        # Populate sources
        self.refresh_sources()

        # Tall enough for every setting if the screen allows (80 px leave room for the title bar), centered.
        # Nested layouts still hold the sizes from before the stylesheet applied, so recompute them first.
        self.ensurePolished()
        for layout in self.findChildren(QLayout):
            layout.invalidate()
        # Two fields whose names do not fit side by side go one below the other (UI-019)
        row_width = (520 - 2 * 24 - 2 * 20 - 2  # the margins of the window and the card, and the card's border
                     - scroll.verticalScrollBar().sizeHint().width())
        for row in (row3, lang_row):
            if row.minimumSize().width() > row_width:
                row.setDirection(QHBoxLayout.TopToBottom)
        available = QApplication.primaryScreen().availableGeometry()
        full_height = (self.minimumSizeHint().height() - scroll.minimumSizeHint().height()
                       + self.settings_card.minimumSizeHint().height())
        self.resize(520, min(full_height, available.height() - 80))
        self.move(available.center() - self.rect().center())

    def apply_theme(self, theme):
        """Update theme for window and all modern widgets"""
        self.theme = theme
        apply_theme_palette(QApplication.instance(), theme)
        self.setStyleSheet(get_stylesheet(theme))
        for child in self.findChildren(QWidget):
            if hasattr(child, "theme"):
                child.theme = theme
                if hasattr(child, "update_style"):
                    child.update_style()
                else:
                    child.update()

    def toggle_theme(self, state):
        checked = self.theme_toggle.isChecked()
        theme = "light" if checked else "dark"
        self.config["theme"] = theme
        save_config(self.config)
        self.apply_theme(theme)

    def select_overlay_area(self):
        """Launch area selection overlay"""
        self.hide()
        self.area_selector = AreaSelectionWindow(self)
        self.area_selector.show()

    def show_hotkeys(self):
        HotkeyDialog(self.config, self.theme, self).exec_()

    def check_for_updates(self):
        """Check GitHub for newer version"""
        def check():
            try:
                url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
                resp = requests.get(url, timeout=3)
                if resp.status_code == 200:
                    data = resp.json()
                    latest_tag = data.get("tag_name", "").lstrip("v")
                    latest = _version_tuple(latest_tag)
                    if latest and latest > _version_tuple(APP_VERSION):
                        self.update_available.emit(latest_tag)
            except Exception as e:
                log.warning(f"[UpdateCheck] Error checking updates: {e}")
        
        threading.Thread(target=check, daemon=True).start()

    def on_update_available(self, version):
        ModernDialog(
            "Update Available",
            f"A new version ({version}) is available!\nCheck GitHub to download.",
            self.theme, self
        ).exec_()



    def refresh_sources(self):
        # The list is empty or shows "No devices found" when there is no choice to keep (UI-025)
        chosen = self.source_combo.currentData(SOURCE_ID_ROLE)
        self.source_combo.clear()
        sources = get_audio_sources()
        for friendly, source_id, device in sources:
            self.source_combo.addItem(friendly, device)
            self.source_combo.setItemData(self.source_combo.count() - 1, source_id, SOURCE_ID_ROLE)
        if not sources:
            self.source_combo.addItem("No devices found", None)
        for wanted in (chosen, self.config.get("source_name")):
            index = self.source_combo.findData(wanted, SOURCE_ID_ROLE) if wanted else -1
            if index >= 0:
                self.source_combo.setCurrentIndex(index)
                break

    def get_device_config(self):
        """Returns (source_name, device_index, sample_rate) or None on error"""
        source_name = self.source_combo.currentData()
        if source_name is None:
            QMessageBox.warning(self, "Error", "Please select an audio source!")
            return None

        # Provider validation is done later in launch_mode when providers are instantiated

        if IS_LINUX:
            # Linux: set as default source via pactl (restored when the session ends), use default device
            try:
                set_default_source(source_name)
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to set audio source:\n{e}")
                return None
            device_index = None  # use default input after pactl set
        else:
            # Windows and macOS: source_name is already a sounddevice index (int)
            device_index = source_name

        try:
            sd.check_input_settings(device=device_index, channels=CHANNELS, samplerate=SAMPLE_RATE,
                                    extra_settings=_stream_settings(device_index))
            sample_rate = SAMPLE_RATE  # Whisper's rate, which WebRTC VAD supports too (CAP-011)
        except Exception:
            try:
                device_info = sd.query_devices(device_index, 'input')
                sample_rate = int(device_info['default_samplerate'])
            except Exception:
                sample_rate = SAMPLE_RATE

        return source_name, device_index, sample_rate

    def launch_mode(self):
        mode = self.mode_combo.currentIndex()
        language = self.lang_combo.currentText().strip() or "English"
        speech_language = self.speech_lang_combo.currentData()
        topic = self.topic_input.text().strip()
        whisper_prompt = self.whisper_input.text().strip()
        interview_mode = self.interview_mode_combo.currentData()
        show_all_transcriptions = self.show_transcriptions_toggle.isChecked()
        auto_correct = self.auto_correct_toggle.isChecked()
        check_updates = self.check_updates_toggle.isChecked()

        # Save JD to context
        jd_text = self.jd_input.text().strip()
        if jd_text != self.user_context.get("job_description", ""):
            self.user_context["job_description"] = jd_text
            save_context(self.user_context)

        # Build context prompt from resume + JD
        context_prompt = build_context_prompt(self.user_context)

        # Save current settings
        tp_key = self.tp_combo.currentData()
        ap_key = self.ap_combo.currentData()
        self.config.update({
            "language": language,
            "speech_language": speech_language,
            "topic": topic,
            "whisper_prompt": whisper_prompt,
            # Without any source, keep the saved one for when its device is back
            "source_name": self.source_combo.currentData(SOURCE_ID_ROLE) or self.config.get("source_name"),
            "theme": "light" if self.theme_toggle.isChecked() else "dark",
            "transcription_provider": tp_key,
            "answer_provider": ap_key,
            "interview_mode": interview_mode,
            "show_all_transcriptions": show_all_transcriptions,
            "auto_correct": auto_correct,
            "check_updates": check_updates,
        })
        save_config(self.config)

        # Create provider instances
        try:
            tp = get_provider(tp_key, api_key=API_KEYS.get(tp_key), models=self.config["models"].get(tp_key))
        except Exception as e:
            ModernDialog("Provider Error", f"Transcription provider error:\n{e}", self.theme, self).exec_()
            return
        try:
            ap = get_provider(ap_key, api_key=API_KEYS.get(ap_key), models=self.config["models"].get(ap_key))
        except Exception as e:
            ModernDialog("Provider Error", f"Answer provider error:\n{e}", self.theme, self).exec_()
            return

        self.stop_session()  # one session at a time
        config = self.get_device_config()
        if not config:
            return
        source_name, device_index, sample_rate = config

        if self.tray_toggle.isChecked():
            self.hide()
        else:
            self.showMinimized()  # no tray icon could bring it back

        if mode == 0:
            # Test Mode
            self.session = TestModeWindow(
                device_index, sample_rate, self, language, topic,
                self.config.get("theme", "dark"), whisper_prompt, tp, ap,
                context_prompt=context_prompt, interview_mode=interview_mode,
                show_all_transcriptions=show_all_transcriptions,
                auto_correct=auto_correct, speech_language=speech_language
            )
        else:
            # Overlay Mode
            self.session = OverlayWindow(
                device_index, sample_rate, self, language, topic,
                self.config, tp, ap, context_prompt=context_prompt,
                interview_mode=interview_mode, auto_correct=auto_correct
            )
        self.session.show()

    def upload_resume(self):
        """Open file dialog to upload resume (PDF, DOCX, TXT)."""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Upload Resume",
            str(Path.home()),
            "Documents (*.pdf *.docx *.txt);;All Files (*)"
        )
        if not file_path:
            return

        try:
            resume_text = parse_resume(file_path)
        except ValueError as e:
            ModernDialog("Resume Error", str(e), self.theme, self).exec_()
            return

        self.user_context["resume_text"] = resume_text
        self.user_context["resume_file"] = file_path
        save_context(self.user_context)

        self.resume_status.setText(get_resume_summary(self.user_context))
        ModernDialog(
            "Resume Loaded",
            f"Successfully loaded resume.\n{get_resume_summary(self.user_context)}",
            self.theme, self
        ).exec_()

    def show_config(self):
        """Return to configuration"""
        self.showNormal()  # also undoes the minimize from launch_mode
        self.raise_()
        self.activateWindow()

    def setup_tray(self):
        """Create system tray icon with context menu"""
        # Create a simple app icon (colored circle)
        pixmap = QPixmap(64, 64)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#0A84FF"))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(4, 4, 56, 56)
        # White headphone shape
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(12, 28, 12, 16)
        painter.drawEllipse(40, 28, 12, 16)
        painter.setPen(QPen(QColor("#FFFFFF"), 3))
        painter.drawArc(16, 12, 32, 32, 30 * 16, 120 * 16)
        painter.end()
        icon = QIcon(pixmap)

        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip(f"Audio Question Detector v{APP_VERSION}")

        # Tray menu
        tray_menu = QMenu()
        show_action = QAction("Show Settings", self)
        show_action.triggered.connect(self.show_config)
        tray_menu.addAction(show_action)

        tray_menu.addSeparator()

        test_action = QAction("Start Test Mode", self)
        test_action.triggered.connect(lambda: self._tray_launch(0))
        tray_menu.addAction(test_action)

        overlay_action = QAction("Start Overlay Mode", self)
        overlay_action.triggered.connect(lambda: self._tray_launch(1))
        tray_menu.addAction(overlay_action)

        stop_action = QAction("Stop Session", self)
        stop_action.triggered.connect(self.stop_session)
        tray_menu.addAction(stop_action)

        tray_menu.addSeparator()

        history_action = QAction("History", self)
        history_action.triggered.connect(self.show_history)
        tray_menu.addAction(history_action)

        tray_menu.addSeparator()

        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self._quit_app)
        tray_menu.addAction(quit_action)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._tray_activated)
        # Only show tray icon if enabled in settings
        if self.tray_toggle.isChecked():
            self.tray_icon.show()

        # Set app icon too
        self.setWindowIcon(icon)

    def _tray_activated(self, reason):
        """Handle tray icon click"""
        if reason == QSystemTrayIcon.Trigger:  # Single click
            if self.isVisible():
                self.hide()
            else:
                self.show_config()

    def _tray_launch(self, mode_index):
        """Launch detection from tray menu"""
        self.mode_combo.setCurrentIndex(mode_index)
        self.launch_mode()

    def stop_session(self):
        """End the running session, if any."""
        if self.session:
            self.session.close()

    def session_ended(self, window):
        """Called from a session window's closeEvent."""
        window.ended = True  # whatever it still has pending checks this (UI-023)
        if window.selector:
            window.selector.close()
        if window is not self.session:
            return  # closed again: a newer session and its audio source stay as they are
        # Keep a reference: dropping a window's last one inside its own closeEvent can crash PyQt
        self._ended_session = window
        self.session = None
        restore_default_source()
        self.show_config()

    def _quit_app(self):
        """Actually quit the application"""
        self._force_quit = True
        self.tray_icon.hide()
        QApplication.quit()

    def _on_tray_toggle(self, state):
        """Save minimize-to-tray preference and show/hide tray icon"""
        enabled = self.tray_toggle.isChecked()
        self.config["minimize_to_tray"] = enabled
        save_config(self.config)
        # Show or hide the tray icon itself
        if enabled:
            self.tray_icon.show()
        else:
            self.tray_icon.hide()

    def closeEvent(self, event):
        """Minimize to tray or quit based on user preference"""
        if self._force_quit:
            event.accept()
            return
        if self.tray_toggle.isChecked():
            event.ignore()
            self.hide()
            self.tray_icon.showMessage(
                "Audio Question Detector",
                "App minimized to tray. Right-click the tray icon for options.",
                QSystemTrayIcon.Information,
                2000
            )
        else:
            self._quit_app()
            event.accept()

    def show_history(self):
        """Open history window — always recreate to ensure fresh theme"""
        self.history_window = HistoryWindow(self.theme, self)
        self.history_window.show()
        self.history_window.raise_()

# ═══════════════════════════════════════════════════════════════
# Window 2: Test Mode (Standard Window)
# ═══════════════════════════════════════════════════════════════

class TestModeWindow(AnalysisSlots, QMainWindow):
    """Test Mode — standard window with log, live transcript, and answers"""

    def __init__(self, device_index, sample_rate, config_window, language="English", topic="", theme="dark", whisper_prompt="", transcription_provider=None, answer_provider=None, context_prompt="", interview_mode="coding", show_all_transcriptions=True, auto_correct=True, speech_language="Auto"):
        super().__init__()
        self.config_window = config_window
        self.device_index = device_index
        self.sample_rate = sample_rate
        self.language = language
        self.speech_language = speech_language
        self.topic = topic
        self.theme = theme
        self.whisper_prompt = whisper_prompt
        self.transcription_provider = transcription_provider
        self.answer_provider = answer_provider
        self.context_prompt = context_prompt
        self.interview_mode = interview_mode
        self.show_all_transcriptions = show_all_transcriptions
        self.auto_correct = auto_correct
        self.worker = None
        self.worker_thread = None
        self.init_ui()
        # Auto-start
        QTimer.singleShot(100, self.start_detection)

    def init_ui(self):
        self.setWindowTitle("Test Mode — Audio Question Detector")
        # Smaller on a small screen, with room for the frame and the title bar, and centered (UI-018)
        available = QApplication.primaryScreen().availableGeometry()
        self.resize(QSize(950, 750).boundedTo(available.size() - QSize(20, 80)))
        self.move(available.center() - self.rect().center())

        self.setStyleSheet(get_stylesheet(self.theme))

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout()
        layout.setSpacing(10)
        layout.setContentsMargins(20, 20, 20, 20)
        central.setLayout(layout)

        # Header + status
        header = QHBoxLayout()
        title = QLabel("Test Mode")
        title.setObjectName("Title")
        header.addWidget(title)
        
        # Mode badge
        mode_badge = QLabel(f"  {self.interview_mode.upper()}  ")
        badge_color = "#34C759" if self.interview_mode == "coding" else "#007AFF"
        mode_badge.setStyleSheet(f"background-color: {badge_color}; color: white; border-radius: 4px; font-size: 11px; font-weight: bold; padding: 2px 8px;")
        header.addWidget(mode_badge)
        
        header.addStretch()

        self.status_label = QLabel("Listening...")
        self.status_label.setStyleSheet("color: #4CAF50; font-size: 14px; font-weight: bold;")
        header.addWidget(self.status_label)
        layout.addLayout(header)

        c = COLORS[self.theme]

        # Log (compact)
        log_group = QGroupBox("Log")
        log_layout = QVBoxLayout()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(120)
        self.log_text.setStyleSheet(f"""
            QTextEdit {{
                background-color: {c['input_bg']};
                color: {c['text_primary']};
                border: 1px solid {c['border']};
                border-radius: 6px;
                font-family: 'Consolas', 'Courier New', monospace; 
                font-size: 12px;
            }}
        """)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        layout.addWidget(log_group)

        # Live Transcript
        if self.show_all_transcriptions:
            transcript_group = QGroupBox("Live Transcript")
            transcript_layout = QVBoxLayout()
            self.transcript_text = QTextEdit()
            self.transcript_text.setReadOnly(True)
            self.transcript_text.setMaximumHeight(140)
            self.transcript_text.setStyleSheet(f"""
                QTextEdit {{
                    background-color: {c['input_bg']};
                    color: {c['text_primary']};
                    border: 1px solid {c['border']};
                    border-radius: 6px;
                    font-size: 13px;
                }}
            """)
            transcript_layout.addWidget(self.transcript_text)
            transcript_group.setLayout(transcript_layout)
            layout.addWidget(transcript_group)

        # Q&A
        qa_group = QGroupBox("Conversation & Answers")
        qa_layout = QVBoxLayout()
        self.qa_text = AnswerView(c['text_primary'])
        self.qa_text.setStyleSheet(f"""
            QTextEdit {{
                background-color: {c['input_bg']};
                color: {c['text_primary']};
                border: 1px solid {c['border']};
                border-radius: 6px;
                font-size: 13px;
            }}
        """)
        qa_layout.addWidget(self.qa_text)
        qa_group.setLayout(qa_layout)
        layout.addWidget(qa_group)

        # Bottom buttons row
        btn_row = QHBoxLayout()

        # Screen Capture button (coding mode)
        if self.interview_mode == "coding" and screen_capture.is_available():
            self.capture_btn = ModernButton("📸 Capture Screen", self.theme)
            self.capture_btn.setStyleSheet("""
                QPushButton {
                    background-color: #5856D6;
                    color: white;
                    border: none;
                    border-radius: 8px;
                    font-weight: 600;
                    padding: 10px 20px;
                    font-size: 14px;
                }
                QPushButton:hover { background-color: #4B49B6; }
            """)
            self.capture_btn.clicked.connect(self.capture_and_analyze)
            btn_row.addWidget(self.capture_btn)

        btn_row.addStretch()

        # Stop button
        self.stop_btn = ModernButton("Stop", self.theme)
        danger = COLORS[self.theme]['danger']
        self.stop_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {danger};
                color: white;
                border: none;
                border-radius: 8px;
                font-weight: 600;
                padding: 10px 30px;
                font-size: 14px;
            }}
            QPushButton:hover {{ background-color: #d32f2f; }}
        """)
        self.stop_btn.clicked.connect(self.close)
        btn_row.addWidget(self.stop_btn)

        layout.addLayout(btn_row)

    def log_message(self, message, level="info"):
        if level in ("warning", "error"):
            getattr(log, level)(message)  # PER-007
        colors = {"info": "#b0b0b0", "success": "#4CAF50", "warning": "#FF9800", "error": "#f44336"}
        color = colors.get(level, "#b0b0b0")
        self.log_text.append(f'<span style="color: {color};">{esc(message)}</span>')
        self.log_text.moveCursor(QTextCursor.End)

    def on_transcription(self, text, is_question):
        """Live transcript: show all transcribed speech."""
        if not self.show_all_transcriptions or not hasattr(self, 'transcript_text'):
            return
        c = COLORS[self.theme]
        if is_question:
            color = c['accent']
            prefix = "❓ "
        else:
            color = c['text_secondary']
            prefix = ""
        self.transcript_text.append(
            f'<span style="color: {color};">{prefix}{esc(text)}</span>'
        )
        self.transcript_text.moveCursor(QTextCursor.End)

    def on_answer_start(self, question, source="audio"):
        """Streaming: prepare question block, start empty answer"""
        if self.worker is None or self.worker.is_running:  # else keep the stream failure status
            self.status_label.setText("Processing...")
            self.status_label.setStyleSheet("color: #FF9800; font-size: 14px; font-weight: bold;")
        c = COLORS[self.theme]
        self.qa_text.start_answer(
            source,
            f'<b style="color: {c["accent"]};">TEXT:</b> <span style="color: {c["text_primary"]};">{esc(question)}</span>',
            f'<b style="color: {c["success"]};">ANSWER:</b> '
        )

    def on_answer_token(self, token, source="audio"):
        """Streaming: append one token to its answer"""
        self.qa_text.add_token(source, token)

    def on_answer_done(self, question, answer, source="audio"):
        """Streaming: finalize answer block"""
        if self.worker is None or self.worker.is_running:  # else keep the stream failure status
            self.status_label.setText("Listening...")
            self.status_label.setStyleSheet("color: #4CAF50; font-size: 14px; font-weight: bold;")
        self.qa_text.finish_answer(source)

    def capture_and_analyze(self):
        """Capture screen and analyze with vision LLM."""
        if _portal_request is not None:
            return  # one portal request at a time (SCR-010)
        if not screen_capture.is_available():
            self.log_message("Screen capture not available. Install: pip install mss Pillow", "error")
            return

        provider = self.answer_provider
        if not provider or not provider.supports_vision():
            self.log_message("Vision provider not available. Use OpenAI or Groq provider.", "error")
            return

        self.log_message("Please select the region to analyze...", "info")
        self.hide()
        QTimer.singleShot(300, lambda: self._launch_selector_test(provider))

    def _launch_selector_test(self, provider):
        if self.ended:
            return

        def on_captured(img, message=None):
            if not self.ended:
                self.show()
                self.raise_()
            if message:
                self.log_message(message, "error")
            if self.ended:  # UI-023: no window, no analysis
                return
            if img is None:
                if not message:
                    self.log_message("Screen capture cancelled.", "warning")
                return

            if is_image_black(img):
                self.log_message("⚠️ The screenshot is completely black, so it was not analyzed. Under Wayland, switch your session to X11 (Xorg) at the login screen.", "error")
                return

            if _start_screen_analysis(self, provider, img):
                self.log_message(f"Screenshot region captured ({img.size[0]}x{img.size[1]}). Analyzing...", "success")

        self.selector = ScreenSelector(on_captured)
        self.selector.show()

    def on_worker_stopped(self, status):
        if status == "error":
            self.status_label.setText("Error / Stopped")
            self.status_label.setStyleSheet("color: #f44336; font-size: 14px; font-weight: bold;")
        else:
            self.status_label.setText("Stopped")
            self.status_label.setStyleSheet("color: #8E8E93; font-size: 14px; font-weight: bold;")

    def start_detection(self):
        if self.ended:  # closed before the start timer fired (UI-023)
            return
        signals = WorkerSignals()
        signals.log.connect(self.log_message, Qt.QueuedConnection)
        signals.answer_start.connect(self.on_answer_start, Qt.QueuedConnection)
        signals.answer_token.connect(self.on_answer_token, Qt.QueuedConnection)
        signals.answer_done.connect(self.on_answer_done, Qt.QueuedConnection)
        signals.transcription.connect(self.on_transcription, Qt.QueuedConnection)
        signals.stopped.connect(self.on_worker_stopped, Qt.QueuedConnection)

        self.worker = AudioDetectorWorker(
            self.device_index, signals, self.sample_rate, self.language,
            self.topic, self.whisper_prompt, self.transcription_provider,
            self.answer_provider, context_prompt=self.context_prompt,
            mode=self.interview_mode, auto_correct=self.auto_correct,
            speech_language=self.speech_language
        )
        self.worker_thread = threading.Thread(target=self.worker.run, daemon=True)
        self.worker_thread.start()
        self.log_message("Detection started!", "success")
        if self.interview_mode == "coding" and screen_capture.is_available():
            self.log_message("📸 Screen capture available — click 'Capture Screen'", "info")

    def closeEvent(self, event):
        if self.worker:
            self.worker.stop()
        self.config_window.session_ended(self)
        event.accept()


# ═══════════════════════════════════════════════════════════════
# Window 3: Overlay Mode (Stealth Fullscreen)
# ═══════════════════════════════════════════════════════════════

def _overlay_rect(geometry):
    """The saved overlay area as a QRect, or None if it is malformed, smaller than 100x100 or on no screen."""
    try:
        rect = QRect(*geometry)
    except TypeError:
        return None
    if rect.width() < 100 or rect.height() < 100 or not QApplication.screenAt(rect.center()):
        return None
    return rect


class OverlayWindow(AnalysisSlots, QWidget):
    """Overlay Mode — transparent fullscreen window with stealth features"""

    hotkey_action = pyqtSignal(str)  # emitted from the hotkey thread, handled in the GUI thread


    def __init__(self, device_index, sample_rate, config_window, language="English", topic="", config=None, transcription_provider=None, answer_provider=None, context_prompt="", interview_mode="coding", auto_correct=True):
        super().__init__()
        self.setObjectName("OverlayWindow")
        self.config_window = config_window
        self.device_index = device_index
        self.sample_rate = sample_rate
        self.language = language
        self.topic = topic
        self.config = config or {}
        self.transcription_provider = transcription_provider
        self.answer_provider = answer_provider
        self.context_prompt = context_prompt
        self.interview_mode = interview_mode
        self.auto_correct = auto_correct
        self.worker = None
        self.worker_thread = None
        self.hotkey_manager = None
        self.is_silent = False
        self.is_interactive = False  # Toggle mouse input pass-through
        self.hotkey_action.connect(self._dispatch_action, Qt.QueuedConnection)
        self.last_answer = ""
        self.overlay_font_size = self.config.get("font_size", 16)
        self.overlay_opacity = self.config.get("overlay_opacity", 0.85)
        self.current_question = ""
        self.current_answer = ""

        # Config save debouncer (500ms)
        self._config_save_timer = QTimer()
        self._config_save_timer.setSingleShot(True)
        self._config_save_timer.setInterval(500)
        self._config_save_timer.timeout.connect(lambda: save_config(self.config))


        if SETPROCTITLE_AVAILABLE:
            setproctitle.setproctitle("System Service")

        self.init_ui()
        self.setup_stealth()
        if not self.setup_hotkeys():
            self.log_message(
                "Global hotkeys are off: this app cannot read the keyboard. On Linux, add your user to the "
                "input group (sudo usermod -aG input $USER; every program you run can then read the keyboard) "
                "and log in again. To stop this session, choose Stop Session in the tray menu, or close the "
                "settings window if there is no tray icon.", "error")

        QTimer.singleShot(200, self.start_detection)

    def init_ui(self):
        flags = Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool
        if not self.is_interactive:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowOpacity(self.overlay_opacity)
        self.setWindowTitle("")

        rect = _overlay_rect(self.config.get("overlay_geometry"))
        if rect:
            self.setGeometry(rect)
        else:
            screen = QApplication.primaryScreen()
            if screen:
                self.setGeometry(screen.geometry())

        layout = QVBoxLayout()
        layout.setContentsMargins(40, 40, 40, 40)
        self.setLayout(layout)

        self.text_display = AnswerView("#FFFFFF", max_answers=50)
        self._style_text_display()
        layout.addWidget(self.text_display)

        self.transcript_label = QLabel("")
        self.transcript_label.setStyleSheet("""
            QLabel {
                color: rgba(255, 255, 255, 120);
                font-size: 12px;
                padding: 4px 10px;
            }
        """)
        self.transcript_label.setTextFormat(Qt.PlainText)
        self.transcript_label.setWordWrap(True)
        self.transcript_label.setMaximumHeight(30)
        layout.insertWidget(0, self.transcript_label)

        self._transcript_timer = QTimer()
        self._transcript_timer.setSingleShot(True)
        self._transcript_timer.timeout.connect(lambda: self.transcript_label.setText(""))

    def _style_text_display(self):
        """Apply the font size. Text without its own size follows it, so all answers change (UI-015)."""
        self.text_display.setStyleSheet(f"""
            QTextEdit {{
                background-color: rgba(15, 15, 15, 180);
                color: #e0e0e0;
                border: none;
                border-radius: 10px;
                padding: 20px;
                font-family: 'Arial', 'Helvetica', sans-serif;
                font-size: {self.overlay_font_size}px;
                line-height: 1.6;
            }}
        """)

    def setup_stealth(self):
        if IS_WINDOWS:
            QTimer.singleShot(500, self._apply_win32_stealth)
        elif IS_MACOS:
            QTimer.singleShot(500, self._apply_macos_stealth)

    def _apply_win32_stealth(self):
        if not WIN32_AVAILABLE:
            return
        try:
            hwnd = int(self.winId())
            result = user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            if not result:
                user32.SetWindowDisplayAffinity(hwnd, 0x00000001)
        except Exception as e:
            log.warning(f"[Stealth] Win32 stealth error: {e}")

    def _apply_macos_stealth(self):
        if not OBJC_AVAILABLE:
            return
        try:
            qt_wid = int(self.winId())
            ns_app = NSApplication.sharedApplication()
            for ns_window in ns_app.windows():
                if hasattr(ns_window, 'windowNumber') and ns_window.windowNumber() == qt_wid:
                    if hasattr(ns_window, 'setSharingType_'):
                        ns_window.setSharingType_(0)
                        return
        except Exception as e:
            log.warning(f"[Stealth] macOS stealth error: {e}")

    def setup_hotkeys(self):
        """Start the global hotkey listener. Returns False when hotkeys are unavailable."""
        if not (EVDEV_AVAILABLE or PYNPUT_AVAILABLE):
            return False
        self.hotkey_manager = HotkeyManager(self.config.get("hotkeys") or default_hotkeys(), self.hotkey_action.emit)
        return self.hotkey_manager.start()

    def _dispatch_action(self, action):
        if self.ended:  # queued before the listener stopped (UI-023)
            return
        if action == 'hide':
            self._go_silent()
        elif action == 'show':
            self._restore()
        elif action == 'kill':
            self._kill_app()
        elif action == 'copy':
            self._copy_to_clipboard()
        elif action == 'toggle_interactive':
            self._toggle_interactivity()
        elif action == 'capture':
            self._capture_screen()
        elif action == 'opacity_up':
            self._change_opacity(0.1)
        elif action == 'opacity_down':
            self._change_opacity(-0.1)
        elif action == 'font_up':
            self._change_font_size(2)
        elif action == 'font_down':
            self._change_font_size(-2)
        elif action == 'scroll_up':
            self._scroll_overlay('up')
        elif action == 'scroll_down':
            self._scroll_overlay('down')

    def _toggle_interactivity(self):
        self.is_interactive = not self.is_interactive
        flags = Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool
        if not self.is_interactive:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        if not self.is_silent:
            self.show()  # setWindowFlags hides the window; a hidden overlay stays hidden (UI-021)
        msg = "Interactive Mode (Clicks active)" if self.is_interactive else "Stealth Pass-Through Mode"
        self.text_display.add_html(f'<div style="color: #34C759; font-size: 12px; text-align: center;">⚙ {msg}</div>')

    def _scroll_overlay(self, direction):
        bar = self.text_display.verticalScrollBar()
        if bar:
            step = max(20, bar.pageStep() // 2)
            if direction == 'up':
                bar.setValue(max(bar.minimum(), bar.value() - step))
            else:
                bar.setValue(min(bar.maximum(), bar.value() + step))

    def _go_silent(self):
        if not self.is_silent:
            self.is_silent = True
            self.hide()

    def _restore(self):
        if self.is_silent:
            self.is_silent = False
            self.show()
            self.raise_()

    def _kill_app(self):
        self.stop_detection()
        if self.hotkey_manager:
            self.hotkey_manager.stop()
        QApplication.quit()

    def _copy_to_clipboard(self):
        if self.last_answer:
            clipboard = QApplication.clipboard()
            clipboard.setText(self.last_answer)
            self.text_display.add_html(
                '<div style="color: #34C759; font-size: 12px; text-align: center;">'
                '📋 Answer copied to clipboard</div>'
            )
        else:
            self.text_display.add_html(
                '<div style="color: #FF453A; font-size: 12px; text-align: center;">'
                'No answer to copy yet</div>'
            )

    def _change_font_size(self, delta):
        self.overlay_font_size = max(10, min(60, self.overlay_font_size + delta))
        self.config["font_size"] = self.overlay_font_size
        self._config_save_timer.start()
        self._style_text_display()
        self.text_display.add_html(
            f'<div style="color: #98989D; font-size: 12px; text-align: center;">'
            f'Font size: {self.overlay_font_size}px</div>'
        )

    def _change_opacity(self, delta):
        self.overlay_opacity = max(0.2, min(1.0, self.overlay_opacity + delta))
        self.setWindowOpacity(self.overlay_opacity)
        self.config["overlay_opacity"] = self.overlay_opacity
        self._config_save_timer.start()
        self.text_display.add_html(
            f'<div style="color: #98989D; font-size: 12px; text-align: center;">'
            f'Opacity: {int(self.overlay_opacity * 100)}%</div>'
        )

    def _capture_screen(self):
        if _portal_request is not None or not screen_capture.is_available():
            return  # one portal request at a time (SCR-010)

        provider = self.answer_provider
        if not provider or not provider.supports_vision():
            log.error("Vision provider not available")  # PER-007
            self.text_display.add_html(
                '<div style="color: #FF453A; font-size: 12px; text-align: center;">'
                'Vision provider not available</div>'
            )
            return

        if self.isVisible():
            self.hide()
            QTimer.singleShot(300, lambda: self._launch_selector_overlay(provider))
        else:
            self._launch_selector_overlay(provider)

    def _launch_selector_overlay(self, provider):
        if self.ended:
            return

        def on_captured(img, message=None):
            # the hide hotkey during the capture keeps the overlay hidden (SCR-007)
            if not (self.ended or self.is_silent):
                self.show()
                self.raise_()
            if message:
                self.log_message(message, "error")
            if self.ended:  # UI-023: no window, no analysis
                return
            if img is None:
                return

            if is_image_black(img):
                log.error("The screenshot is black, so it was not analyzed.")  # PER-007
                self.text_display.add_html(
                    '<div style="color: #FF9500; font-size: 13px; text-align: center; font-weight: bold; margin: 10px 0;">'
                    '⚠️ The screenshot is black, so it was not analyzed.<br>'
                    'Under Wayland, switch your session to Xorg (X11) at the login screen.</div>'
                )
                return

            _start_screen_analysis(self, provider, img)

        self.selector = ScreenSelector(on_captured)
        self.selector.show()

    def on_transcription(self, text, is_question):
        if self.is_silent:
            return
        prefix = "❓ " if is_question else "🎤 "
        self.transcript_label.setText(f"{prefix}{text}")
        self._transcript_timer.stop()
        self._transcript_timer.start(5000)

    def log_message(self, message, level="info"):
        """Display error logs directly in overlay for feedback."""
        if level in ("warning", "error"):
            getattr(log, level)(message)  # PER-007
        if level == "error":
            self.text_display.add_html(
                f'<div style="color: #FF453A; font-size: 12px; margin: 4px 0;">⚠ {esc(message)}</div>'
            )

    def on_answer_start(self, question, source="audio"):
        self.text_display.start_answer(
            source,
            f'<b style="color: #0A84FF;">Q: {esc(question)}</b>',
            '<span style="color: #FFFFFF;">A: </span>'
        )

    def on_answer_token(self, token, source="audio"):
        self.text_display.add_token(source, token)

    def on_answer_done(self, question, answer, source="audio"):
        if answer:  # a failed answer is empty (UI-024)
            self.last_answer = answer
        self.text_display.finish_answer(source)

    def start_detection(self):
        if self.ended:  # closed before the start timer fired (UI-023)
            return
        signals = WorkerSignals()
        signals.log.connect(self.log_message, Qt.QueuedConnection)
        signals.answer_start.connect(self.on_answer_start, Qt.QueuedConnection)
        signals.answer_token.connect(self.on_answer_token, Qt.QueuedConnection)
        signals.answer_done.connect(self.on_answer_done, Qt.QueuedConnection)
        signals.transcription.connect(self.on_transcription, Qt.QueuedConnection)

        self.worker = AudioDetectorWorker(
            self.device_index, signals, self.sample_rate, self.language,
            self.topic, self.config.get("whisper_prompt", ""),
            self.transcription_provider, self.answer_provider,
            context_prompt=self.context_prompt, mode=self.interview_mode,
            auto_correct=self.auto_correct,
            speech_language=self.config.get("speech_language", "Auto")
        )
        self.worker_thread = threading.Thread(target=self.worker.run, daemon=True)
        self.worker_thread.start()

    def stop_detection(self):
        if self.worker:
            self.worker.stop()
            self.worker = None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        super().keyPressEvent(event)

    def closeEvent(self, event):
        self.stop_detection()
        if self.hotkey_manager:
            self.hotkey_manager.stop()
        self.config_window.session_ended(self)
        event.accept()


# ═══════════════════════════════════════════════════════════════
# Hotkey Settings
# ═══════════════════════════════════════════════════════════════

class HotkeyComboBox(ModernComboBox):
    """Changes only through its open list: each choice is saved at once, so a stray scroll must not make one."""

    def wheelEvent(self, event):
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Space, Qt.Key_F4):
            self.showPopup()
        else:
            event.ignore()  # the dialog handles Escape


class HotkeyDialog(QDialog):
    """Lets the user choose the key of each overlay action (UI-013). Changes `config` and saves it at once."""

    def __init__(self, config, theme="dark", parent=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Overlay Hotkeys")
        # Block only the settings: the capture hotkey can open the region selector during a session
        self.setWindowModality(Qt.WindowModal)
        self.setStyleSheet(get_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)

        hint = QLabel("Press a key twice to run its action. The app in front receives the key too. "
                      "Changes apply from the next session on.")
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # Two columns, so that the dialog fits on small screens
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self.combos = {}
        rows = len(HOTKEY_ACTIONS) // 2
        for i, (action, (label, _)) in enumerate(HOTKEY_ACTIONS.items()):
            combo = HotkeyComboBox(theme)
            combo.addItems(HOTKEY_KEYS)
            combo.setCurrentText(config["hotkeys"][action])
            combo.activated.connect(lambda _, action=action: self._choose(action))
            self.combos[action] = combo
            name = QLabel(label)
            name.setBuddy(combo)
            grid.addWidget(name, i % rows, i // rows * 2)
            grid.addWidget(combo, i % rows, i // rows * 2 + 1)
        layout.addLayout(grid)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {COLORS[theme]['danger']};")
        layout.addWidget(self.message)

        close_btn = ModernButton("Close", theme)
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn)

    def _choose(self, action):
        combo = self.combos[action]
        key = combo.currentText()
        hotkeys = self.config["hotkeys"]
        user = next((other for other, used in hotkeys.items() if used == key and other != action), None)
        if user:
            self.message.setText(f"{key} is already used for \"{HOTKEY_ACTIONS[user][0]}\".")
            combo.setCurrentText(hotkeys[action])
            return
        self.message.setText("")
        hotkeys[action] = key
        save_config(self.config)


# ═══════════════════════════════════════════════════════════════
# Answer History Window
# ═══════════════════════════════════════════════════════════════

class HistoryWindow(QDialog):
    """Browsable Q&A history window with search and clear"""

    def __init__(self, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setWindowTitle("Answer History")
        self.setMinimumSize(700, 500)
        
        self.setStyleSheet(get_stylesheet(theme))

        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)

        # Header
        header = QHBoxLayout()
        title = QLabel("History")
        title.setObjectName("Title")
        header.addWidget(title)
        header.addStretch()

        self.count_label = QLabel("")
        self.count_label.setObjectName("Subtitle")
        header.addWidget(self.count_label)
        layout.addLayout(header)

        # Search bar
        search_layout = QHBoxLayout()
        self.search_input = ModernInput(self.theme)
        self.search_input.setPlaceholderText("🔍 Search questions and answers...")
        self.search_input.textChanged.connect(self.filter_history)
        search_layout.addWidget(self.search_input)
        layout.addLayout(search_layout)

        # History display
        self.history_text = QTextEdit()
        self.history_text.setReadOnly(True)
        c = COLORS[self.theme]
        self.history_text.setStyleSheet(f"""
            QTextEdit {{
                background-color: {c['input_bg']};
                color: {c['text_primary']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 10px;
                font-size: 14px;
                line-height: 1.5;
            }}
        """)
        layout.addWidget(self.history_text)

        # Buttons
        btn_layout = QHBoxLayout()
        
        clear_btn = ModernButton("Clear All History", self.theme)
        danger = COLORS[self.theme]['danger']
        clear_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {danger};
                color: white;
                border: none;
                border-radius: 8px;
                font-weight: 600;
                padding: 5px 15px;
            }}
            QPushButton:hover {{ background-color: #d32f2f; }}
        """)
        clear_btn.clicked.connect(self.clear_history)
        btn_layout.addWidget(clear_btn)

        export_btn = ModernButton("Export to Markdown", self.theme)
        export_btn.clicked.connect(self.export_to_markdown)
        btn_layout.addWidget(export_btn)

        btn_layout.addStretch()

        close_btn = ModernButton("Close", self.theme)
        close_btn.clicked.connect(self.close)
        btn_layout.addWidget(close_btn)
        layout.addLayout(btn_layout)

        self.all_entries = []
        self.load_history()

    def load_history(self):
        """Load history from JSONL file with backward compatibility for legacy JSON array."""
        lines = []
        try:
            if HISTORY_FILE.exists():
                content = HISTORY_FILE.read_text(encoding='utf-8').strip()
                # The legacy format is one JSON array: read it as one line
                lines = [content] if content.startswith('[') else content.splitlines()
        except Exception as e:
            log.warning(f"[History] Warning loading history: {e}")
        items = []
        for line in lines:
            if line.strip():
                try:
                    parsed = json.loads(line)
                except ValueError:
                    parsed = None
                items.extend(parsed if isinstance(parsed, list) else [parsed])
        self.all_entries = [item for item in items if isinstance(item, dict)]
        self.display_entries(self.all_entries)
        skipped = len(items) - len(self.all_entries)
        if skipped:
            self.count_label.setText(f"{len(self.all_entries)} entries, {skipped} unreadable lines skipped")

    def display_entries(self, entries):
        """Display a list of history entries"""
        self.history_text.clear()
        self.count_label.setText(f"{len(entries)} entries")
        
        c = COLORS[self.theme]

        if not entries:
            self.history_text.setHtml(
                f'<div style="color: {c["text_secondary"]}; text-align: center; margin-top: 50px;">'
                'No history entries yet.<br>Start detecting questions to build history.</div>'
            )
            return

        for entry in reversed(entries):
            ts = entry.get("timestamp", "")
            q = entry.get("question", "")
            a = entry.get("answer", "")
            lang = entry.get("language", "")
            topic = entry.get("topic", "")

            try:
                dt = datetime.fromisoformat(ts)
                ts_fmt = dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                ts_fmt = ts
            
            meta_style = f"color: {c['text_secondary']}; font-size: 12px; margin-bottom: 4px;"
            q_style = f"color: {c['accent']}; font-weight: bold; margin-bottom: 2px;"
            a_style = f"color: {c['text_primary']}; margin-bottom: 15px;"

            meta = f"<div style='{meta_style}'>{esc(ts_fmt)}"
            if lang:
                meta += f" • {esc(lang)}"
            if topic:
                meta += f" • {esc(topic)}"
            meta += "</div>"

            self.history_text.append(
                f'<div style="margin-bottom: 15px;">'
                f'{meta}'
                f'<div style="{q_style}">Q: {esc(q)}</div>'
                f'<div style="{a_style}">A: {esc(a)}</div>'
                f'<hr style="border: 0; border-top: 1px solid {c["border"]}; margin: 10px 0;">'
                f'</div>'
            )

    def filter_history(self, text):
        """Filter history entries by search text"""
        if not text:
            self.display_entries(self.all_entries)
            return
        text_lower = text.lower()
        filtered = [
            e for e in self.all_entries
            if text_lower in e.get("question", "").lower()
            or text_lower in e.get("answer", "").lower()
            or text_lower in e.get("topic", "").lower()
        ]
        self.display_entries(filtered)

    def clear_history(self):
        """Clear all history after confirmation matching theme."""
        dialog = ModernConfirmDialog(
            "Clear History",
            "Are you sure you want to delete all Q&A history?",
            self.theme, self
        )
        if dialog.exec_() == QDialog.Accepted:
            try:
                with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
                    f.write('')
            except Exception as e:
                log.error(f"[History] Error clearing history: {e}")
            self.load_history()

    def export_to_markdown(self):
        """Export history to a Markdown file."""
        if not self.all_entries:
            ModernDialog("Export", "No history entries to export.", self.theme, self).exec_()
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export History",
            str(Path.home() / "interview_history.md"),
            "Markdown Files (*.md);;All Files (*)"
        )
        if not file_path:
            return

        try:
            lines = ["# Interview Q&A History\n"]
            lines.append(f"**Total entries:** {len(self.all_entries)}\n")

            current_date = ""
            for entry in self.all_entries:
                ts = entry.get("timestamp", "")
                try:
                    dt = datetime.fromisoformat(ts)
                    date_str = dt.strftime("%Y-%m-%d")
                    time_str = dt.strftime("%H:%M")
                except Exception:
                    date_str = "Unknown"
                    time_str = ""

                if date_str != current_date:
                    current_date = date_str
                    lines.append(f"\n## {date_str}\n")

                q = entry.get("question", "")
                a = entry.get("answer", "")
                topic = entry.get("topic", "")
                lang = entry.get("language", "")

                meta_parts = [time_str]
                if lang:
                    meta_parts.append(lang)
                if topic:
                    meta_parts.append(topic)
                meta = " • ".join(filter(None, meta_parts))

                lines.append(f"### Q: {q}\n")
                if meta:
                    lines.append(f"*{meta}*\n")
                lines.append(f"**A:** {a}\n")
                lines.append("---\n")

            with open(file_path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines))

            ModernDialog(
                "Export Complete",
                f"History exported to:\n{file_path}",
                self.theme, self
            ).exec_()
        except Exception as e:
            ModernDialog("Export Error", f"Failed to export:\n{e}", self.theme, self).exec_()


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main():
    setup_logging()
    load_api_keys()  # again: a warning about an unreadable file came before the log file was set up
    if IS_LINUX and not EVDEV_AVAILABLE:
        log.warning("evdev not installed. Hotkeys disabled. Install: pip install evdev")
    if not IS_LINUX and not PYNPUT_AVAILABLE:
        log.warning("pynput not installed. Hotkeys disabled. Install: pip install pynput")
    if IS_MACOS and not OBJC_AVAILABLE:
        log.warning("pyobjc not installed. Screen capture exclusion disabled. Install: pip install pyobjc-framework-Cocoa")

    app = QApplication(sys.argv)
    
    if IS_LINUX and os.environ.get('XDG_SESSION_TYPE') == 'wayland' and not portal_available():
        log.warning("[System Warning] Wayland session detected. If screen capture returns black images, switch session to Xorg (X11) at login.")

    config = load_config()
    theme = config.get("theme", "dark")
    
    if not GROQ_API_KEY and not OPENAI_API_KEY:
        log.warning("No API keys set. Put GROQ_API_KEY or OPENAI_API_KEY in ~/.audio_detector.env or .env")
    
    app.setStyle('Fusion')
    apply_theme_palette(app, theme)

    # Puts the default audio source back if the app quits during a session
    app.aboutToQuit.connect(restore_default_source)
    window = ConfigWindow()
    window.show()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

