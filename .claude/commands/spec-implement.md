---
description: Implement an approved spec change proposal, tests first
argument-hint: <proposal number, for example 0010>
---

Implement the change proposal numbered $ARGUMENTS in `specs/changes/`.

1. Read the proposal, the capability files it changes, and the code involved.
2. Have the `spec-test-writer` subagent write the tests first, from the proposal path. It names each test after the requirement it checks (`test_det_004_...`). When it returns, run `git status --porcelain`: only files under `tests/` may have changed. Confirm from its report and a test run that the new tests fail for the reason the proposal gives. If one fails for another reason, send it back with that reason.
3. Make the smallest code change that makes them pass. Do not edit a new test to make it pass. If a test is wrong, say why, then fix it. Then run `ruff check --select E9,F63,F7,F82 .` and `python -m pytest -q`.
4. Merge the deltas into `specs/capabilities/`: add ADDED requirements, replace MODIFIED ones in place, delete REMOVED ones.
5. Tick the proposal's tasks, set `Status: implemented`, and move it to `specs/changes/archive/`.
6. Have the `spec-verifier` subagent check the branch, with the proposal number and the branch this work was cut from. Fix every FAIL, then run it again until it says READY.
7. Report what changed, the test results, the verifier's verdict, and which manual checks are still open.
