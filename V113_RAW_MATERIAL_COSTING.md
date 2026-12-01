# V113 — Manufacturing classification and raw material costing

Apply the update patch from the existing project root with both servers stopped. Back up the project first. Do not replace .env files, credentials, local_storage, database files, node_modules or virtual environments. The full archive is based on V112 and includes the original source assets.

Changes: category-specific review fields, reviewed stock weight and rate matching, raw material row refresh, simplified costing UI, exact drawing recognition notice and retained approved-reference learning. Existing AI provider implementations, STEP geometry, Firebase repository and lockfiles are unchanged.

Verification: seven material costing unit tests rerun successfully. Previous development run reported 48 frontend regression tests passing and backend 139 passed, 1 failed (missing historical quotation fixture), 1 skipped. Full Next.js production build, real AI calls, real customer PDF accuracy, and end-to-end deployment have not been verified. Not production-certified.

From frontend run `node --experimental-strip-types --test tests/reviewCosting.test.mjs`, then `npm run release:check`. Start backend from backend with `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`; start frontend with `npm run dev`. Verify manual material and weight changes propagate to Cost Sheet and Quotation, and test both PDF and STEP. No new API keys are needed for these changes. Existing provider 503/403 errors require independent live verification.
