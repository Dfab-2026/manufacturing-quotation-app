# V160 — Weight prediction and mandatory material costing

Base: V159 direct access without login. No deployment/security configuration or database migration changes.

## Weight resolution

- Preserve manually reviewed and drawing-stated mass. Keep CAD and current-drawing geometry predictions separate from drawing-stated values.
- When backend analysis has no positive mass, try existing approved reference samples and curated quotation training metadata with explicitly reviewed/printed weights. The bounded lookup checks manufacturing category, material grade and at least two matching dimensions (within 2%). At least two independent file hashes must agree within 10% of their median mass. These values are **historical estimates**, not measurements; review before use. Previously predicted weights do not qualify as ground truth in the curated training fallback. Ambiguous, conflicting, assembly and purchased-component cases are not force-matched. Large legacy Firebase training metadata stored as separate blobs is skipped; no original drawing downloads are needed for the lookup.
- The estimate is per piece. Geometry/grade edits invalidate incompatible history. Quantity edits do not alter the per-piece mass. Missing or conflicting evidence must remain visible instead of inventing a weight.

## Costing

- Recreate missing raw-material obligations in complete-manufacturing workspaces, including inactive batch items. Preserve explicit quantities, negotiated/manual prices and multi-material BOM rows.
- Link kg prices to the correct active grade and refresh automatic linked prices from the Rate Master. Missing/disabled/incompatible prices remain pending. Correct the backend stainless-grade matching so SS316L and SS304L cannot silently fall back to SS316 and SS304.
- For simple sheet/plate rows, align automatic kg quantity to reviewed net mass × order quantity. Compatible sheet stock still uses the existing V152 formula: reviewed mass × order quantity × full sheet price / stock sheet mass. Where only a sheet price is configured, thickness and mass are known but blank size is incomplete, show a provisional proportional sheet price with **sheet fit pending**, not a fabricated pieces-per-sheet count. Physical fit, purchasing quantity and offcut allowances remain distinct. Other manufacturing categories retain their existing stock-specific purchasing calculations.
- Check material grade, positive weight and quantity, raw-material rows, positive rates, and consistent extended costs for each complete-manufacturing drawing before final quotation, PDF download and approval. Drafts, engineering Excel exports, customer-supplied/service-only and standard-component workflows retain their existing behaviour. Older API clients that do not send scope metadata retain legacy export compatibility; the current application sends this metadata.

## Verification

- Full existing and new frontend regression suite: 182 passed.
- Targeted backend regression tests (history, material, stock, rate master persistence, learning, exports): 42 passed on isolated local SQLite.
- Strict standalone TypeScript check for reviewCosting.ts and types.ts passed; TS/TSX syntax transpilation for modified frontend files passed. Python syntax/import checks passed.
- Full production release check stopped at dependency installation: undici-types 6.21.0 was not available in the npm cache, and npm registry DNS lookup returned EAI_AGAIN. Full Next.js production build, full-project type checking, dependency audit, live browser and live Firebase/Render/Vercel integration remain unverified. No dependencies or lockfiles were changed to bypass these checks.

Run with existing backend/.env and frontend/.env.local; keep Firebase credentials and existing records. Before deployment use Node 22 and run `npm run release:check` inside frontend with registry access. Keep frontend and backend versions matched. This calculation release does not repair independent Vercel account 2FA, backend gateway or origin configuration problems.
