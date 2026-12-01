# V107 PDF + STEP Recovery Patch

Targeted backend-only patch for the existing manufacturing quotation project.

Changes:
- Preserve browser OpenCascade/WASM STEP geometry as a successful fallback when optional PythonOCC is unavailable; keep the missing server B-Rep module as an internal diagnostic instead of a user-facing extraction failure when usable browser geometry exists.
- Recover native standalone mechanical PDF dimension values only when they are in approved product regions and spatially supported by nearby vector dimension baselines.
- Preserve existing title-block/revision/note exclusions and existing vector-callout logic.
- No frontend, credentials, environment, database, quotation, history, draft, costing, or navigation files changed.

Validation:
- Backend: 107 passed, 1 skipped.
- Existing anti-false-positive test remains passing.
- New PDF fallback tests: 2 passed.
- Frontend source unchanged by this patch.
