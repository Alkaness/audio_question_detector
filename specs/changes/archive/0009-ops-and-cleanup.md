# 0009 Log file, API keys for packaged builds, and cleanup

Status: implemented
Capabilities: persistence

## Why

Backlog from the repository review on 2026-10-21. Only the first two items change behavior. The rest are refactors and build changes. Those need no requirement deltas (see `specs/README.md`), so they are listed under Tasks.

This change ships in two pull requests. Part 1 (branch `0009-cleanup`) does the refactors and build changes and changes no behavior. Part 2 adds PER-007 and PER-008. This file stayed in `changes/` until part 2 was done. Part 1 is merged (#6). The references in the cleanup items were checked against `main` at 7a85ded, those of the first two items against `main` at f783b81, both on 2026-12-20.

- **Messages outside the windows are lost in packaged builds.**
  - 28 `print()` calls report problems: 18 in `audio_detector_gui.py`, 5 in `screen_capture.py`, 4 in `context_manager.py` and 1 in `providers/groq_provider.py`.
  - Examples: a config or history file that cannot be saved (`audio_detector_gui.py:162,452`), a failed update check (`:1390`), and a default source that cannot be restored (`:761`).
  - The packaged app has no console (`--windowed` in `build.py:36`). These messages go nowhere, and a bug report has no log to attach.
  - Errors and warnings in a session window, such as a failed transcription (`:354`) or answer (`:422`), are gone when the session ends. The overlay shows only errors (`:2318`).
- **Packaged builds may not find the API keys.**
  - In a packaged build, `load_dotenv()` (`audio_detector_gui.py:109`) looks for `.env` starting from the working directory. python-dotenv does this whenever `sys.frozen` is set.
  - A macOS app started from Finder has `/` as its working directory, and apps started from the Dock do not get shell variables. So the keys are not found.
  - Starting a session then shows "Groq requires an API key. Set GROQ_API_KEY in .env" (`providers/groq_provider.py:31`, `providers/openai_provider.py:34`). The user cannot follow it, because the file would have to be in `/`.
- **Dead code.** None of these has a caller, or they are never emitted or read:
  - `add_qa` in Test Mode and in the overlay (`audio_detector_gui.py:1870,2358`).
  - `_streaming_answer` in Test Mode, which is written but never read (`:1901,1906`). 0011 removed the overlay's.
  - `sig_hide` and `sig_show`, which are connected but never emitted (`:2015-2016`, `:2052-2053`).
  - `self.audio_sources` (`:1054`), `VISION_PROVIDERS` (`providers/__init__.py:30`), `analyze_screenshot_async` (`screen_capture.py:230`), and `get_all_question_words` and `get_iso_code` (`languages.py:162,178`).
- **Code that duplicates other code.**
  - Hotkey actions go through a `queue.Queue` that a timer polls every 100 ms (`:2037`, `:2067-2069`, `:2163-2183`). A `pyqtSignal(str)` with a queued connection does the same without the timer.
  - `AreaSelectionWindow` (`:992`) and `ScreenSelector` (`:876`) both draw a rectangle over the screen. They differ in ways the user sees: the overlay area covers only the primary screen, dims it less, shows no instructions, and lets the user drag again when the area is under 100×100 px (UI-011). The capture selector covers all screens, shows instructions and the size, and reports a cancel for 5×5 px or less (SCR-001).
- **Build and launch.**
  - `apply_theme_palette` sets the same application stylesheet twice (`styles.py:172,174`).
  - `AudioQuestionDetector.spec` is committed, but PyInstaller rewrites it on every `build.py` run, and CI builds with `build.py`. The committed copy dates from c7e7884 and has drifted: it lacks the `languages`, `context_manager` and `screen_capture` hidden imports, and the Windows and macOS ones.
  - `build.py` lists the app's own modules as hidden imports. PyInstaller finds them without help.
  - `launch.sh` and `launch.bat` use different folders for the virtual environment: `.venv` and `venv`. (0010 already made both install changed requirements.)
- **Dependencies and lint.**
  - PyPDF2 is deprecated and warns on every import. `pypdf` is its maintained successor and offers the same `PdfReader`.
  - CI runs only the syntax rules of ruff (`E9,F63,F7,F82`). The full pyflakes set (`--select F`) finds 16 unused imports and 3 f-strings without placeholders.

## Requirement deltas

### ADDED

#### PER-007 Log file
THE app SHALL write each warning and error that it prints to the console or shows in a session window to `~/.audio_detector.log`, with a timestamp and the level. The file SHALL be private to the user as in PER-005. THE app SHALL keep at most that file and one older file, each up to 1 MB. IF a message contains an API key that the app has loaded, THEN THE app SHALL write `***` in its place. THE app SHALL NOT write transcripts, answers or resume text to the file.
Verify: test

#### PER-008 API key file
THE app SHALL read API keys from the environment, then from `.env` (searched from the script's folder when run from source, from the working directory when packaged), then from `~/.audio_detector.env`. A key found in an earlier source SHALL NOT be replaced by a later one. An empty value in `.env` or `~/.audio_detector.env` SHALL count as no key. THE app SHALL read both files as UTF-8, with or without a byte order mark, or as UTF-16 with a byte order mark. IF a file exists but cannot be read, THEN THE app SHALL log a warning that names the file and go on without it. IF the selected provider has no key, THEN the error shown when a session starts SHALL name `~/.audio_detector.env`.
Known limit: a variable set in the environment counts even when it is empty.
Verify: test

## Changed in the code review, before the merge

- **PER-008: an empty value in `.env` or `~/.audio_detector.env` counts as no key.** A line such as `GROQ_API_KEY=` in `.env` set the variable to an empty string, and `load_dotenv` never replaces a variable that exists. The key in `~/.audio_detector.env` was ignored, while the error at session start told the user to put the key there. `load_api_keys()` now sets only non-empty values. An empty variable in the environment still counts as set: the tests rely on it to keep the real `.env` out.
- **PER-008: a key file in UTF-16 is read, and an unreadable one no longer stops the app.** In Windows PowerShell 5, `>` writes UTF-16, so the `echo` example in the README made a file that python-dotenv cannot decode. The app crashed at import, without a message in the packaged app. `load_api_keys()` now decodes the files itself, and logs a warning and skips a file that it cannot read. `main()` calls it a second time, after `setup_logging()`, because the first call runs at import, before the log file is set up. The second call replaces no key.
- **PER-007: three messages in session windows did not reach the log file.** They were a failed screen analysis in both modes, and in the overlay a provider without vision and a black screenshot. The code wrote them to the window without `log_message`. They are now logged as errors, and what the windows show is unchanged. The requirement text did not change.

## Open questions

- Should the settings window offer fields for the API keys? A key typed there needs a safe store, such as the system keychain through the `keyring` package.
  - Decided on 2026-12-13: no. The key file covers the need without a new dependency.
- **Log the error dialogs of the settings window too?** "Provider Error", "Resume Error" and "Export Error" stay open until the user closes them, so nothing is lost. Recommendation: no. PER-007 covers the console and the session windows.
  - Decided on 2026-12-20: no.
- **Log info messages?** The session window also shows progress such as "Raw text: …" and "Transcription: …". They contain transcripts, so PER-007 leaves them out. Info lines without content (for example "Capture stopped") are left out too, to keep one rule.
  - Decided on 2026-12-20: no info messages.
- **Merge `AreaSelectionWindow` into `ScreenSelector`?** One class would need options for the screen it covers, the dimming, the instructions, the size label, and what a small selection does. That keeps both looks and saves little code. Merging without the options changes what users see, which part 1 must not do.
  - Decided on 2026-12-20: dropped. Both selectors stay.
- **`launch.bat` moves from `venv` to `.venv`.** The first start after the update creates a new environment and installs everything again. The old `venv` folder stays until the user deletes it.
  - Decided on 2026-12-20: move it, and say so in the PR description.

## Tasks

Part 1, no behavior change. The existing tests must pass unchanged. Two read the hotkey queue and timer directly (`tests/test_ui.py:43,127`); they change to check the same actions through the new signal.

- [x] Delete the dead code listed above
- [x] Replace the hotkey action queue and its timer with a `pyqtSignal(str)`
- [x] Set the stylesheet once in `apply_theme_palette`
- [x] Remove `AudioQuestionDetector.spec` from git and add it to `.gitignore`; drop the app's own modules from the hidden imports in `build.py`
- [x] Launch scripts: use `.venv` in both
- [x] Replace PyPDF2 with pypdf in `requirements.txt` and `context_manager.py`
- [x] Fix the pyflakes findings, then run `ruff check --select F .` in CI and name it in `CLAUDE.md`

Part 2:

- [x] Tests for PER-007 and PER-008, failing before the change. `tests/conftest.py` points `LOG_FILE` and `KEY_FILE` at the test's `tmp_path`.
- [x] `setup_logging()`, called first in `main()`: a `RotatingFileHandler` on `LOG_FILE` (`maxBytes=1_000_000`, `backupCount=1`, level WARNING) whose file is created with mode 0600 and tightened if older, a filter that replaces loaded keys with `***`, and a console handler for every level
- [x] Replace the `print()` calls with the logger at the right level. The warnings printed at import time (no evdev, pynput or pyobjc) move into `main()` after `setup_logging()`. `log_message` in both session windows sends warnings and errors to the logger.
- [x] `load_api_keys()` replaces the `load_dotenv()` call: `.env` as today, then `KEY_FILE` (`~/.audio_detector.env`), neither overriding. The missing-key errors of Groq and OpenAI and the startup warning name `~/.audio_detector.env`; the README explains the file.
- [x] Add the log file and the key file to the table at the top of `specs/capabilities/persistence.md`
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and `.venv/bin/ruff check --select F .`.
- Part 1, manual:
  1. Build with `build.py` and start the packaged app. The settings window opens. A Test Mode session transcribes and answers. This checks the hidden imports.
  2. In Overlay Mode, each double-pressed hotkey from F1 to F12 still does its action.
  3. Load a PDF resume in the settings window. Its text is read as before.
  4. Start `launch.sh` once. On Windows, start `launch.bat` once: it creates `.venv`.
- Part 2, manual:
  1. Build with `build.py`. Put the keys only in `~/.audio_detector.env`, and start the packaged app from the file manager. A session transcribes.
  2. Cut the network during a session, then open `~/.audio_detector.log`. The error is there, and no transcript is.
