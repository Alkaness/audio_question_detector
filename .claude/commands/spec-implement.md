---
description: Implement an approved spec change proposal, tests first
argument-hint: <proposal number, for example 0010>
---

Implement the change proposal numbered $ARGUMENTS in `specs/changes/`.

1. Read the proposal, the capability files it changes, and the code involved.
2. Write or update the tests first. Name each test after the requirement it checks (`test_det_004_...`). Run them and confirm that the new ones fail for the reason the proposal gives.
3. Make the smallest code change that makes them pass. Then run `ruff check --select E9,F63,F7,F82 .` and `python -m pytest -q`.
4. Merge the deltas into `specs/capabilities/`: add ADDED requirements, replace MODIFIED ones in place, delete REMOVED ones.
5. Tick the proposal's tasks, set `Status: implemented`, and move it to `specs/changes/archive/`.
6. Report what changed, the test results, and which manual checks are still open.
