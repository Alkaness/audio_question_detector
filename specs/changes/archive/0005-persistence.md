# 0005 Saved files: crash-safe and private, resume errors, history, updates, interview type

Status: implemented
Capabilities: persistence, answer-generation, ui-sessions

## Why

- **A crash while saving loses the settings or the resume.** `save_config` (`audio_detector_gui.py:148-154`) and `save_context` (`context_manager.py:49-55`) empty the file and then write it. If the app dies in between, the file is empty or cut off, and the next start falls back to the default settings or to no resume.
- **The resume and the interview history can be readable by other users.** The context file holds the resume text, and the history holds every question and answer. Both are created with the default umask, usually 0644. Where other users can enter the home folder (mode 0755 on many distributions), they can read both files.
- **One bad line hides the whole history.** `HistoryWindow.load_history` (`:2381-2396`) parses all lines inside one `try`. A line cut off by a crash or edited by hand stops the loading at that line. A line that is valid JSON but not an object, such as `42`, makes the window raise while it displays the entries.
- **Resume errors are saved as the resume.**
  - The parsers return error text such as "Error reading PDF: …" (`context_manager.py:82-126`).
  - `upload_resume` (`:1401-1404`) only rejects text that starts with "Error:" or "Unsupported". "Error reading PDF: …" is stored as the resume and sent to the model with every question.
  - The file dialog offers `.doc`, which python-docx cannot read.
  - A scanned PDF has no text layer. It yields an empty resume, and the app reports "Successfully loaded resume".
- **False update prompt.** `check_for_updates` (`:1249-1263`) offers an update whenever the latest release tag differs from `APP_VERSION`. An older tag, or a tag that is not a version number, prompts too.
- **Non-Coding resets to Coding on every start, and the type does not change the answers.**
  - The combo is restored with `setCurrentText(saved.capitalize())` (`:1022-1025`). The saved value `non_coding` becomes `Non_coding`, which matches no item.
  - The worker stores `mode` (`:279`) but never reads it. The README promises prompts tailored to each interview type, yet every answer prompt invites a code example.

## Requirement deltas

### ADDED

#### PER-004 Crash-safe saves
WHEN the app saves the settings or the context, THE app SHALL write the new content to a temporary file in the same folder and then replace the old file with it. IF writing fails, THEN THE old file SHALL stay unchanged and no temporary file SHALL remain.
Verify: test

#### PER-005 Private files
WHERE the system has POSIX file permissions, WHEN the app saves the settings or the context, or adds an entry to the history, THE file SHALL be readable and writable by its owner only, also when an older version created it with wider permissions.
Known gap: on Windows the files keep the access rules of the user's profile folder.
Verify: test

#### PER-006 Unreadable history lines
WHEN the history window loads the history, THE window SHALL skip every line that is not a JSON object, show the other entries, and say how many lines it skipped.
Verify: test

#### ANS-006 Interview type in the prompt
WHERE the interview type is Coding, THE answer prompt SHALL allow a code example; WHERE it is Non-Coding, THE prompt SHALL NOT mention code.
Verify: test

#### UI-008 Interview type is remembered
WHEN a session starts, THE settings window SHALL save the chosen interview type, and WHEN the settings window opens, it SHALL show the saved type.
Verify: test

#### UI-009 Update check
WHERE update checks are on, WHEN the settings window opens, THE app SHALL offer an update only if the tag of the latest GitHub release is a higher version number than the running app. Tags that are not version numbers SHALL NOT prompt.
Verify: test

### MODIFIED

#### PER-003 Resume parsing
WHEN the user uploads a `.pdf`, `.docx` or `.txt` resume, THE app SHALL extract its text and store it with the file path in the context file. IF the file has another format, cannot be read, or contains no text (such as a scanned PDF), THEN THE app SHALL show the reason and keep the stored resume unchanged. THE file dialog SHALL offer only these three formats.
Verify: test

## Tasks

- [x] Tests for every delta, named after the requirement ID, failing before the change
- [x] Code change
- [x] Deltas merged into `specs/capabilities/`
- [x] This file moved to `specs/changes/archive/`

## Verification

- `.venv/bin/python -m pytest -q` and the ruff command from `CLAUDE.md`.
- Manual:
  1. Upload a scanned PDF as the resume. An error dialog says that it contains no text, and the resume line keeps its previous value.
  2. Choose Non-Coding, start a session, quit the app and start it again. Interview Type shows Non-Coding.
  3. On Linux, start a session and get one answer, then run `ls -l ~/.audio_detector_*`. Each file shows `-rw-------`.
