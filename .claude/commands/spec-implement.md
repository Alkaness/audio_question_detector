---
description: Implement an approved spec change proposal, tests first
argument-hint: <proposal number, for example 0010> [(base: <branch>)]
---

Implement the change proposal in `specs/changes/` given by: $ARGUMENTS

The base is the branch the arguments name, otherwise the branch this work was cut from.

1. Read the proposal and the capability files it changes. Have the `lookup` subagent locate the code involved, then read the parts you will change.
2. Have the `spec-test-writer` subagent write the tests first, from the proposal path. It names each test after the requirement it checks (`test_det_004_...`). When it returns, run `git status --porcelain`: only files under `tests/` may have changed. Confirm from its report and a test run that the new tests fail for the reason the proposal gives. If one fails for another reason, send it back with that reason.
3. Make the smallest code change that makes them pass. Do not edit a new test to make it pass. If a test is wrong, say why, then fix it. Then run `.venv/bin/ruff check --select E9,F .` and `.venv/bin/python -m pytest -q`.
4. If the change alters what a window shows, look at it. Write a throwaway `tests/test_zz_snapshot.py` that builds the window with the `make_test_window` or `make_overlay` fixture, feeds it the requirement's example and saves `window.grab()` as a PNG in your scratchpad. Run it with `.venv/bin/python -m pytest -q tests/test_zz_snapshot.py`, read the PNG and fix what looks wrong. Then delete the file.
5. Merge the deltas into `specs/capabilities/`: add ADDED requirements, replace MODIFIED ones in place, delete REMOVED ones.
6. Tick the proposal's tasks, set `Status: implemented`, and move it to `specs/changes/archive/`.
7. Start the `spec-verifier` subagent with the proposal number and the base. While it runs, run the `code-review` skill at `high` on the uncommitted diff. Fix every FAIL and every review finding you confirm in the code, and say why you reject the others. Run the verifier again until it says READY.
8. Report what changed, the test results, the verifier's verdict, each review finding with what you did about it, and which manual checks are still open.
