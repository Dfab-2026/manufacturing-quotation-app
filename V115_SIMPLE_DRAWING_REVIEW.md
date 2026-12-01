# v115 — Simple Drawing Review

Apply this patch to v114. The existing project theme, STEP renderer, Rate Master, Cost Sheet, quotation/export workflow, Firebase configuration, and dependencies are unchanged.

- Drawing Review returns to a single compact form beside the original document/3D preview. Category and scope remain editable; only applicable costing inputs are shown. Missing input values use the literal `Enter manually` placeholder.
- Exact reviewed drawing recognition and Reanalyze remain. Detailed API diagnostics are accessible through Settings, and explicit review-learning approval through Dataset Learning. Evidence remains accessible in existing evidence/DFM/BOM views.
- Named dimensions and CAD axes can fill relevant fields; generic or conflicting dimension labels do not substitute for a named stock measurement. The existing AI prompt now explicitly requests area, linear section mass and purchasing weight only with the relevant printed callout and units. No new provider, secret, or dependency is required.
- Filename-only PDF drawing identity, revision, material and description are not treated as extracted data where the original extraction marks them unverified. Actual cited candidates remain editable. Previously saved reviewed data is not discarded.
- Explicitly cleared values and reviewed inputs are preserved at Save Review and exact-file reuse. Current Rate Master and reviewed material cost calculation remain in use.

## Verification
- Frontend Node regression tests: 53 passed (including the simple-review and dimension-field tests).
- Strict standalone TypeScript check for reviewCosting.ts/types.ts passed. Syntax/transpilation checks passed for all modified TS/TSX files.
- Backend regression suite: 155 passed, 1 failed (existing `test_manual_rfq.py::test_exact_history_no_fuzzy`, missing historical private quotation fixture). Includes the customer STEP acceptance test using the locally supplied STEP fixture, and four new stock/review tests.
- New stock/provider tests use synthetic evidence and mocked responses, not live provider credentials. Full production frontend build, browser rendering and live AI/Firebase validation are pending on the configured installation. Existing npm dependencies were not available in the test runtime.

## Install
Stop both servers and extract the update patch into the v114 project root, overwriting matching source files. Do not delete .env, .venv, node_modules, credentials, local_storage or database files. Restart backend and frontend. Verify one real PDF by reanalyzing it and editing a missing field before continuing to Cost Sheet. Check provider access in Settings if extraction fails.
