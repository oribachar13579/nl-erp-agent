## What
<!-- What changed, in one or two sentences. Put file names in backticks. -->

## Why
<!-- The reason for the change. -->

## How to check
<!-- Steps for the reviewer. -->

---

## Review checklist (for the reviewer)
- [ ] **Files:** only the files the task asked for were changed ("Files changed" tab).
- [ ] **Behavior:** no existing behavior changed that was not part of the task.
- [ ] **Tests:** no test was deleted, skipped or weakened; `pytest` and `ruff check .` pass.
- [ ] **Constants and secrets:** no key, personal path or unexplained number was added.
- [ ] **Edge cases:** empty, missing and invalid input are handled.