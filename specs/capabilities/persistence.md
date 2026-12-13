# Persistence

Files in the user's home directory:

| File | Content |
|---|---|
| `~/.audio_detector_config.json` | settings |
| `~/.audio_detector_history.json` | answered questions, one JSON object per line |
| `~/.audio_detector_context.json` | resume text and job description |

Code: `load_config`, `save_config`, `AudioDetectorWorker._save_to_history` and `HistoryWindow` in `audio_detector_gui.py`; `context_manager.py`.

## Requirements

### PER-001 Settings defaults
WHEN the settings file is missing or unreadable, THE app SHALL use the default settings, and WHEN it is readable, THE app SHALL apply the saved values over the defaults and keep keys it does not know.
Verify: test

### PER-002 History log
WHEN an answer is saved, THE app SHALL append one JSON object per line with `timestamp`, `question`, `answer`, `language` and `topic`, and THE history window SHALL also read the older format of one JSON array.
Verify: test

### PER-003 Resume parsing
WHEN the user uploads a `.pdf`, `.docx` or `.txt` resume, THE app SHALL extract its text and store it with the file path in the context file. IF the file has another format, cannot be read, or contains no text (such as a scanned PDF), THEN THE app SHALL show the reason and keep the stored resume unchanged. THE file dialog SHALL offer only these three formats.
Verify: test

### PER-004 Crash-safe saves
WHEN the app saves the settings or the context, THE app SHALL write the new content to a temporary file in the same folder and then replace the old file with it. IF writing fails, THEN THE old file SHALL stay unchanged and no temporary file SHALL remain.
Verify: test

### PER-005 Private files
WHERE the system has POSIX file permissions, WHEN the app saves the settings or the context, or adds an entry to the history, THE file SHALL be readable and writable by its owner only, also when an older version created it with wider permissions.
Known gap: on Windows the files keep the access rules of the user's profile folder.
Verify: test

### PER-006 Unreadable history lines
WHEN the history window loads the history, THE window SHALL skip every line that is not a JSON object, show the other entries, and say how many lines it skipped.
Verify: test

### PER-009 Unreadable files are kept
IF the settings or the context file exists but is unreadable, for example because of a typo, THEN THE app SHALL keep it under its name plus `.bak` before it continues with the defaults. Later saves SHALL NOT change that copy. It SHALL be private as in PER-005, and it replaces an older copy.
Verify: test
