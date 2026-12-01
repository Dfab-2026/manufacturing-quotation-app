# V138 — Live quotation costing

Based on V137. Only the active Next.js frontend and its regression tests are changed; backend, extraction, Firebase configuration and history routes are unchanged.

- Use AG Grid read-only edit requests in the cost sheet and single/batch quotation grids to avoid mutating React state. Editing amount computes total costing quantity = amount / existing rate; quantity and rate edits still compute amount = quantity × rate. Invalid/negative values and amount edits without a positive rate are rejected. For kg rows this is total purchased/costing weight, not net drawing weight per piece.
- Update rows, analysis summary and active batch snapshot together; retain per-drawing commercial overrides on navigation and remote snapshot persistence. Existing percentage edits, including 0%, survive later recalculations. Changes to cost inputs release a previously fixed selling price; descriptive edits do not. Explicit final price override remains available.
- Display costing mass separately from drawing mass; choose a drawing in a batch quotation to edit its lines. Working review saving now covers Step 4 as well as Step 3. Existing autosave still handles local and remote persistence; cloud synchronization is not instantaneous.
- Quotation navigation no longer waits for a working-review network request. Premium estimate refreshes also on Step 4 and rejects stale responses.

Verification: 110 frontend tests passed (including new pure formula tests and wiring assertions); strict type check on costLineEdit.ts and TSX syntax check passed. Full release build attempted but offline npm cache lacks undici-types 6.21.0. Full application type check, lint, browser, live Firebase, backend integration and independent BOM/DFM report synchronization remain unverified. No backend changes or additional API keys/migrations.
