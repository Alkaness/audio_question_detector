# CLAUDE.md

Guidance for AI coding agents working in this repository.

## What this is

A PyQt5 desktop app that listens to interview audio, transcribes it with Whisper, detects questions and streams short answers from an LLM. It shows them in Test Mode (a normal window) or Overlay Mode (a frameless window driven by global hotkeys).

Pipeline: `sounddevice` capture → pause-based chunking and VAD → transcription provider → optional correction → question detection → streamed answer.

| File | Role |
|---|---|
| `audio_detector_gui.py` | worker, hotkeys, all windows, `main()` |
| `languages.py` | language registry and question words |
| `screen_capture.py` | region capture and vision prompts |
| `context_manager.py` | resume and job description parsing and storage |
| `providers/` | Groq, OpenAI and Ollama adapters behind `AIProvider` |
| `modern_widgets.py`, `styles.py` | widgets and theme |
| `specs/` | requirements: the source of truth for behavior |

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python audio_detector_gui.py                        # run (needs GROQ_API_KEY or OPENAI_API_KEY in .env)
.venv/bin/python -m pytest -q                                 # tests, offscreen, no network
.venv/bin/ruff check --select E9,F .                          # the lint CI runs
```

Run these and the git commands `.claude/settings.json` allows (`status`, `diff`, `log`, `show`, `add`, `commit`, `mv`, `merge`, `rebase --abort`, `rebase --continue`) as written, with nothing appended (no `; echo`, no `|| true`). The allow rules match the command text. Starting a rebase waits for a person, because `git rebase --exec` runs any command. Any other command can wait for a person, and a background session stalls: search with the Grep and Glob tools, or where you lack them with plain `grep -rn` and `ls` inside the checkout, not with `git grep` or `find`, and change files with Edit and Write, not with scripts. Reading outside the checkout waits too. In a worktree, `.venv` links to the main checkout's environment: use it only through these commands. Do not query this machine's audio devices: checks on real hardware go into a proposal's manual steps.

## Spec-driven workflow

Behavior changes follow `specs/README.md`:

1. Write a proposal in `specs/changes/NNNN-name.md` from `specs/changes/TEMPLATE.md` (or run `/spec-change`). Stop for review.
2. Write tests named after the requirement IDs (`test_det_004_...`) and see them fail.
3. Implement, then merge the deltas into `specs/capabilities/` and move the proposal to `specs/changes/archive/` (or run `/spec-implement NNNN`).

`tests/test_spec_traceability.py` fails when a requirement has no test or a test names an unknown ID. Do not edit `specs/capabilities/` without a proposal, except for typos.

## Agents

Project subagents in `.claude/agents/`:

- `spec-test-writer` writes the failing tests from the proposal. `.claude/hooks/test_writer_paths.py` refuses its edits outside `tests/`.
- `spec-verifier` checks the finished branch against the proposal and the definition of done. It only reads and reports.
- `lookup` (Haiku) returns exact text with `path:line`: where code is, a function, a proposal section, the failing lines of a saved log. Use it for lookups only, never for reviews, designs or verdicts. Read a file yourself before you edit it.

`/spec-implement` uses all three, and runs the `code-review` skill while the verifier runs. `/spec-batch` runs several changes at once. Each change gets its own branch, a worktree under `.claude/worktrees/` and a background session (`claude --bg`). The main session coordinates them and never edits files inside a worktree.

One checkout has one writer: the session that works in it writes the app code there. Never let two agents edit the same checkout, because almost every change touches `audio_detector_gui.py`. Read-only work can run in parallel: locating code, drafting proposals, reviews.

Do not use `isolation: worktree` for stacked branches. Such a worktree starts from `main`, not from the branch you are on.

## Branches and pull requests

- Branches are stacked: each change starts from the branch before it, and its pull request targets that branch. The user merges them in stack order with "Create a merge commit". A squash merge makes the branches above it conflict.
- Rebase only a branch that was never pushed. A fix to a pushed branch reaches the branches above it through `git merge`, never through a rebase or a force-push.
- Commit or push only when the user or the running command asks for it. Never merge a pull request: the user merges.
- `gh pr edit` fails, because it calls GitHub's retired classic Projects API. Change a pull request's text with `gh api -X PATCH repos/Alkaness/audio_question_detector/pulls/N -F body=@file`.

## Testing rules

- Tests never call real providers, the network or audio devices. Use `FakeProvider`, `StubSignals` and `make_worker` from `tests/fakes.py`.
- `tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen`, a temporary `HOME`, and empty API keys before the app is imported, and points the config, history and context files at each test's `tmp_path`.
- A bug that aborts the process (a Python exception inside a Qt virtual method such as `paintEvent`, or a running `QThread` being destroyed) must be tested with `run_isolated()` so the abort does not kill the test run.
- Patch a method that the app passes to `QTimer.singleShot` or `connect` with a module-level function such as `do_nothing` in `tests/conftest.py`, never a lambda. PyQt keeps no reference to that function, so a timer that fires after monkeypatch restores the method calls freed memory and crashes a later test.
- Refer to the Test Mode window as `app.TestModeWindow`. Importing the bare name into a test module makes pytest try to collect it as a test class.
- On the Windows CI runner, offscreen Qt has no fonts and draws each character as a box: `QRawFont.pixelSize()` returns -1 and text is wider than on Linux. A test that measures text must pass there too. To see the same here, point `FONTCONFIG_FILE` at a file that holds only `<fontconfig></fontconfig>`.

## Gotchas

- `audio_detector_gui` loads API keys (`load_api_keys()`) at import time and computes file paths from `HOME`. Set the environment first.
- Keep a reference to every running `QThread` until it finishes. Start screen analyses with `_start_screen_analysis()`, which does this.
- End a session with `close()`. Its `closeEvent` stops capture and hotkeys and calls `ConfigWindow.session_ended()`, which restores the default audio source and shows the settings window.
- Providers raise on failure. The worker and `analyze_screenshot` catch the error and show it in the window. Do not return error text as a result.
- Never commit `.env`. It holds API keys.
