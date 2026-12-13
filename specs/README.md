# Specs

This folder is the source of truth for what the app does. Code and tests follow the specs, not the other way round.

```
specs/
  capabilities/      current behavior, one file per capability
  changes/           proposed changes (one file each), reviewed before any code is written
  changes/archive/   implemented changes, kept as the history of why behavior changed
```

| Capability | File | ID prefix |
|---|---|---|
| Question detection | `capabilities/question-detection.md` | `DET` |
| Audio capture and transcription | `capabilities/audio-capture.md` | `CAP` |
| Answer generation | `capabilities/answer-generation.md` | `ANS` |
| Screen analysis | `capabilities/screen-analysis.md` | `SCR` |
| AI providers | `capabilities/providers.md` | `PRV` |
| Persistence | `capabilities/persistence.md` | `PER` |
| Windows, sessions, tray and hotkeys | `capabilities/ui-sessions.md` | `UI` |

## Workflow

Every change to behavior goes through these steps. Pure refactors, docs and build changes skip them.

1. **Propose.** Copy `changes/TEMPLATE.md` to `changes/NNNN-short-name.md`. NNNN is one more than the highest number in `changes/` and `changes/archive/`. Describe why, then write the requirement deltas (ADDED, MODIFIED, REMOVED) in EARS form.
2. **Review.** A person reads the proposal before any code is written. Edit the proposal until it is right.
3. **Test first.** Write or update tests named after the requirement IDs. Run them and see the new ones fail for the reason the proposal gives.
4. **Implement** the smallest change that makes the tests pass.
5. **Merge the deltas** into `capabilities/`: add ADDED requirements, replace MODIFIED ones in place, delete REMOVED ones.
6. **Archive.** Move the proposal to `changes/archive/` and tick its tasks.
7. **Pull request.** Name the change in the PR description (see `.github/pull_request_template.md`).

With Claude Code, `/spec-change <idea>` drafts step 1 and `/spec-implement <NNNN>` runs steps 3 to 6.

## Writing requirements

Each requirement is a level-3 heading with its ID and a short title, one EARS statement, optional examples, and a `Verify:` line:

```markdown
### DET-001 Question mark
WHEN a trimmed transcription ends with `?`, THE detector SHALL classify it as a question.
Examples: `What is Docker?` is a question.
Verify: test
```

EARS patterns:

| Pattern | Form |
|---|---|
| Ubiquitous | THE `<system>` SHALL `<response>` |
| Event-driven | WHEN `<trigger>`, THE `<system>` SHALL `<response>` |
| State-driven | WHILE `<state>`, THE `<system>` SHALL `<response>` |
| Unwanted behavior | IF `<condition>`, THEN THE `<system>` SHALL `<response>` |
| Optional feature | WHERE `<feature is present>`, THE `<system>` SHALL `<response>` |

Rules:

- One behavior per requirement. If you need "and" for two unrelated things, write two requirements.
- Say what the user or a caller can observe, not how the code does it.
- IDs are never reused. A removed requirement leaves a gap in the numbering.
- Known limits belong in the requirement (for example, which false positives are accepted).

## Verification and traceability

- `Verify: test` means at least one test function is named `test_<id>_...`, with the ID in lower case and the dash replaced by an underscore. For `DET-001` that is `test_det_001_...`.
- `Verify: manual` is only for behavior that needs real hardware or a desktop session (sound devices, keyboards, a system tray). Write the manual steps on the same line or right below it.
- `tests/test_spec_traceability.py` enforces both directions: every `Verify: test` requirement has a test, and every ID-named test points at a requirement that exists.

## Definition of done

- The deltas are merged into `capabilities/` and the proposal is in `changes/archive/`.
- `ruff check --select E9,F63,F7,F82 .` passes.
- `python -m pytest -q` passes, including the traceability test.
- The manual steps of any `Verify: manual` requirement you touched were run, and the PR says so.
