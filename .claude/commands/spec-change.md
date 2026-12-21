---
description: Draft a spec change proposal for a behavior change, then stop for review
argument-hint: <what should change>
---

Draft a change proposal for: $ARGUMENTS

1. Read `specs/README.md` and the files in `specs/capabilities/` that the change touches. Have the `lookup` subagent find the code involved, with `file:line` references. Read those parts and confirm the current behavior.
2. Use the number the arguments give. Otherwise take the next number: one more than the highest `NNNN` in `specs/changes/` and `specs/changes/archive/`.
3. Copy `specs/changes/TEMPLATE.md` to `specs/changes/NNNN-<short-name>.md` and fill it in:
   - **Why**: the problem as the user sees it, with `file.py:line` references.
   - **Requirement deltas** in EARS form. New IDs continue the numbering of their capability. Never reuse an ID. A MODIFIED requirement contains its full new text.
   - **Tasks** and **Verification**, including manual steps for anything that needs real hardware.
4. Do not change code, tests or `specs/capabilities/`. Show the proposal and stop for review.
