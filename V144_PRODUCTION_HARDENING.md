# V144 production hardening

Base: V143. No original files removed; no extraction-engine changes, UI redesign, Firebase schema migration, or Rate Master price changes. History Select All stays in place.

## Fixes
- History creates, draft replacement, rename and deletion now commit targeted mutations. SQLite obtains its writer lock before reading; Firebase uses document transactions rather than replacing the entire collection. Local History no longer uses a stale in-memory collection or falsely confirms a failed write. Same-draft competing content edits still use last committed write; this is not optimistic version control. Historical quotes remain immutable for draft replacement.
- Hosted access fails closed unless a trusted authenticated gateway injects a server-only secret. No broad Vercel wildcard CORS; cross-origin browser mutations are rejected. A separate minimal liveness route is provided. Local loopback workflow unchanged. Caddy starting config and deployment instructions under `deployment/`.
- STEP/IGES and PDF uploads now share the configured size limit and empty-file validation. Export and restored-file download headers sanitize filenames.
- Historical RFQ reference can be provisioned from a private path; authenticated `/api/health` reports missing reference. A synthetic exact-ID regression test runs independently; the real private reference acceptance test is skipped when the original file is absent. No historical customer data was invented.
- Release checker runs the entire frontend regression suite in addition to existing checks. Dependency audit, build and final TypeScript gates remain mandatory.

## Verification
- Frontend Node suite: 130 passed, 0 failed.
- Full backend pytest suite on isolated SQLite: 300 passed, 5 skipped, 0 failed. Added actual API tests for simultaneous create/rename/delete, write failure, gateway authentication, cross-origin rejection, PDF/STEP upload limits, export filename handling, calculation-to-history-to-PDF consistency. Firestore targeted-mutation contract tested with simulated transactions only; Firestore SDK not available in the development runtime.
- Build attempted with network fetch enabled; npm ci failed with `Exit handler never called`. Offline prior releases were blocked by unavailable `undici-types@6.21.0`. No full Next build, dependency audit, full typecheck, lint or real browser test was completed. Caddy binary and live Firebase credentials were unavailable. Do not claim production readiness.

## Local setup
Extract alongside V143. Back up local SQLite/storage and copy existing environment settings. Start via `START_APP.ps1`. Do not enable gateway locally unless using a configured gateway. Existing extraction pipeline version stays v140-cad-review-hardening because extraction code is unchanged.

## Hosted deployment (breaking security change)
Do not deploy blindly over a working hosted site. Configure staging gateway first; hosted direct URLs intentionally return 401/503. Follow `deployment/PRIVATE_GATEWAY.md`, use same server-only gateway secret across components, set frontend `NEXT_PUBLIC_PRIVATE_GATEWAY=true` before build, and set backend `FRONTEND_ORIGIN` to gateway origin. No secret should appear in frontend bundle. Use a private Firebase staging project with Storage. Configure Render liveness `/healthz`. Single-account sample gateway is not user/tenant RBAC; real staff access needs identity provider and permissions.

## Outstanding release gates
1. Network-enabled Node 22 installation, `npm run build` and full type/lint/dependency checks. Validate Caddy or organizational gateway and test unauthenticated bypass rejection.
2. Original `manual_quotation.json` (or `MANUAL_RFQ_REFERENCE_PATH`) and its known historical drawing; restart backend after provision. Private reference integration must pass.
3. Live browser acceptance: single/multi upload PDF and STEP, change type/reanalyze/cancel, edit all dimension/material/rate/quantity/amount fields, verify quote/PDF/Excel, End Process, refresh, History Select All and reopen; test missing rates and offline recovery. Run on staging only.
4. Firebase staging transaction concurrency, workspace and source file persistence, quotas, backup/restore, failure recovery. Same-record concurrent review edits and Rate Master concurrency still need independent verification.
5. Real approved drawing examples across all categories and reference costing comparisons. Unverified predictions are not manufacturing specifications. Dataset collection is not actual model training; only approved labels may be used for later model training and held-out evaluation.
