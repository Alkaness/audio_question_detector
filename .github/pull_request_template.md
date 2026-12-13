## Change

Spec change: `specs/changes/archive/NNNN-....md` (or "none": refactor, docs or build only)

What changes for the user:

## Checklist

- [ ] Requirement deltas merged into `specs/capabilities/` and the proposal moved to `specs/changes/archive/`
- [ ] Every new or changed requirement has a test named after its ID, or says `Verify: manual` with steps
- [ ] `ruff check --select E9,F63,F7,F82 .` passes
- [ ] `python -m pytest -q` passes
- [ ] Manual checks run (list them):
