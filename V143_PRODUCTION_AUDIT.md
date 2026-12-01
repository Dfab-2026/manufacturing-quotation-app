# V143 — production readiness audit and History selection

Scope: source audit of V142's active frontend and FastAPI backend, full available frontend and backend test suites; no live hosted URL or production credentials supplied. No real browser or cloud data was modified. This is not production certification.

## Implemented
- Quotation History only: individual row checkboxes, Select All / Deselect All for the current search/status filter, selection count and Delete Selected with explicit confirmation. Changing filters clears selection. Dashboard Recent layout unchanged.
- Both individual and bulk deletion use the existing delete API sequentially (the endpoint rewrites a collection snapshot); local-only records use IndexedDB. Failures remain visible, completed deletions are counted, and cleanup failures are reported. In-flight lock prevents repeat submissions. No backend/schema changes.

## Audit findings and release gates
| Priority | Area | Finding / required verification |
|---|---|---|
| P0 | Build | Release check failed during npm ci: undici-types 6.21.0 is not available in the offline cache. Next build, full typecheck, lint, dependency vulnerability audit and browser checks remain unverified. Run release check on a network-enabled Node 22 environment. |
| P0 | Security | backend/app/main.py explicitly states the app has no login and requires a private or identity-aware gateway. CORS includes a broad vercel.app regex, which is not authentication. Protect all frontend and API endpoints, restrict origin and verify per-user/tenant access before public deployment. |
| P1 | Historical RFQ | backend/app/manual_rfq.py reads backend/private_reference/manual_quotation.json, absent from the supplied release. Full backend suite fails test_exact_history_no_fuzzy for drawing 3AUA0000031989. Provision the original private reference securely; do not invent records. |
| P1 | History concurrency | Existing DELETE endpoint uses load/filter/save on the quotation collection; multiple clients can race. V143 serializes one client's requests, not concurrent clients. Use atomic per-record storage operations/transactions and test simultaneous mutations before production. |
| P1 | Upload/extraction | PDF, image and CAD regression coverage exists, but customer samples across all categories and formats have not been validated; test real bent pipes, assemblies, sheet metal, scanned PDFs and STEP PMI. Unsupported inputs need explicit manual review. |
| P1 | Review and cost synchronization | Shared applyReviewEdit path and regression tests exist; verify real browser editing, navigation, manual overrides, batch totals, and refresh persistence. Never treat uncertain predictions as verified specifications. |
| P1 | Costing/quotation | Test actual Rate Master matching for materials, standard parts and unit-specific rates; missing rates must not silently become valid zero-cost lines. Compare PDF/Excel totals with independently calculated estimates. |
| P1 | Firebase | No live Firebase tests were performed. Verify access, quota, interrupted writes, simultaneous edits, reopen/history, backup and restoration using a staging project. |
| P2 | Dataset | Automatic capture is not AI fine-tuning. Require approved examples, held-out benchmarks, confidential-data authorization and measured extraction accuracy before training. |

## Actual verification
- Frontend: 130 passed, 0 failed (Node test runner; includes source-contract assertions, not browser interaction).
- Backend: 290 passed, 1 failed, 4 skipped (full pytest suite with isolated local SQLite).
- Changed TSX: transpile syntax diagnostics 0; not full typechecking.
- Production build: blocked as above. No public production certification.

## Commands
Frontend: `node --experimental-strip-types --test tests/*.test.mjs`, `npm run build` (network access required for uncached dependencies).
Backend: from backend, `python -m pytest -q` using a separate local test database and no production credentials. Set PERSISTENCE_BACKEND=local and LOCAL_DATABASE_PATH to an isolated path. Do not run regression tests against production.
