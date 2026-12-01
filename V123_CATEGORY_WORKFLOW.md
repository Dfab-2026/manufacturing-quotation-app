# V123 — Category-first quotation workflow (Sheet Metal first)

Base: V122 Pilot Primary. No database migration or new dependencies. Only two existing files changed (`frontend/app/page.tsx`, `frontend/app/globals.css`); the category helper and regression tests are new. Backend, extraction prompts, Firebase integration, dependency manifests/lockfiles, rate master, existing costing formulas, exports and other original files are unchanged byte-for-byte.

## Use
1. Click New Quotation, then choose Sheet Metal (first card) or another existing supported manufacturing category.
2. Upload your drawings using the existing upload queue. Analyze opens the existing Drawing Review. Detected categories are compared with the selected category before a result becomes an active workspace. A known mismatch is shown with the detected category and routing instruction. Use Back to Upload > Change category for a rejected single/all-failed batch, or remove the incorrect source from a partially successful batch. Unrecognized results require explicit category confirmation in Drawing type; inspect the source before confirming.
3. Review only the selected category's existing stock fields. Sheet Metal uses thickness, overall dimensions, developed blank dimensions/area and purchasing weight. Piping fields, for example, are not included in Sheet Metal's stock form. Existing scope controls still apply. Sheet Metal material costing uses developed blank geometry, density, order quantity and the existing Rate Master; it does not substitute the formed envelope for the flat blank.
4. Save Review & Continue and use the existing cost sheet and quotation flow. Selected category persists in local and remote workspace snapshots. Old analyzed drafts without category metadata continue in legacy mode. Final quote navigation/export/save is gated for new category workspaces with failed, unprocessed or unconfirmed sources.

The existing V122 analyzer and costing implementation are reused; this release does not train a new classifier or implement separate new AI engines per category. Detection depends on the existing extraction result and can misclassify an ambiguous drawing. Do not treat the selection as proof of the category or automatic measurements as engineer-certified.

## Verification
- Node.js 22.16.0: `node --experimental-strip-types --test tests/*.test.mjs` (from frontend): 63 passed, 0 failed (57 prior + 6 new).
- TypeScript transpile diagnostics for modified TSX and new TS helper: zero syntax errors. This is not a full type check.
- `npm run build`: attempted twice; dependency downloads from registry.npmjs.org failed with EAI_AGAIN. The Next.js build, dependency audit and full framework validation did not run. Standalone `tsc --noEmit --incremental false` also blocked by missing node/react/react-dom typings. No standalone lint script in active frontend. No browser end-to-end tests, real drawing inference or live Firebase checks performed.
- Original ZIP inventory compared byte-for-byte: only the two specified existing frontend files changed; all backend source and prior features' files preserved. Regression checks are not a guarantee that all flows work in a live deployment.

## Installation
Extract this full source archive into a separate folder. Keep the previous working installation as backup and preserve your existing private backend/frontend `.env` values and persistent data; do not put API keys in source or the frontend. On a network-enabled Node 22 installation, run `cd frontend`, `npm ci`, then `npm run build`. Run the existing backend setup/start instructions from README and `npm run dev` in frontend. Verify a matching sheet metal drawing, a piping mismatch, an unknown classification, batch removal and draft reopening before deployment. No database SQL or new API key required by this change.
