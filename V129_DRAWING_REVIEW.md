# V129 — Drawing review and material costing inputs

Scope: Step 2 Drawing Review, weight evidence handling, and the existing material-row handoff. All other V128 files and workflows are retained.

## Review layout
The original preview remains on the left. The independently scrollable right side contains two cards:
1. Drawing information: manufacturing type, drawing class/source format, quotation scope, customer/project, drawing number, revision and description.
2. Material and costing inputs: material, applicable thickness, quantity, stated/predicted/selected unit mass, applicable stock dimensions, density, matching rate and order material amount.

Missing text and numeric inputs remain empty in the saved data and display `---` as their placeholder. The manufacturing classification remains selectable; unknown classification is shown as a missing value, not forced to a category. Quantity retains the existing editable order-quantity default.

## Weight selection
- A source-tagged drawing-stated mass is preferred. OpenAI's explicit weight citation is separately checked for a matching numeric value and units (kg, g or lb) and displayed as an AI-read candidate, not independently verified native text.
- A geometry estimate is calculated when sufficient material and geometry information exists. Plate and developed-blank calculations are gross estimates, before cutouts. The original backend geometry result is also available when its source and material are suitable. Missing or conflicting geometry is not filled with a fabricated number.
- All weights in the review are per piece. Costing multiplies by order quantity once; the previous 1 kg allowance is not added to drawing weight.
- Users can override the selected weight (commit on blur or Enter). The original drawing weight is retained separately. A manually cleared value remains cleared.
- Material costing prefers explicit purchasing weight or calculable stock geometry. If those are unavailable, an available finished weight may be used as a **provisional** basis for a single-material part. The resulting cost row explicitly notes that purchasing allowance remains pending. Actual stock weight can be entered in the review. Unresolved conflicting stock data, explicitly cleared stock fields, unknown material, and assemblies are not assigned a fabricated aggregate material cost. Multiple material rows remain separate. Stock weight below the selected finished mass requires review.
- A material rate comes only from the matching active per-kg Rate Master entry. Missing or ambiguous rates remain unresolved, not a displayed zero-price quote.

## Setup
Extract into a new folder. Retain your existing authorized `backend/.env`, `frontend/.env.local` and Firebase configuration; no database migration or new API key is required. Start using `powershell -ExecutionPolicy Bypass -File .\START_APP.ps1` from the project root. See V128_VISION_SETUP.md for the existing vision and OCR configuration.

## Verification
- All 79 frontend regression tests passed (including seven new V129 tests).
- 52 selected backend tests passed (including eleven V129 visual-weight tests).
- Strict standalone TypeScript check of the changed review calculation/type modules passed; all four changed TS/TSX sources parsed successfully. Python compilation passed.
- Full Next.js release build, project-wide type/lint checks and live browser/provider verification are not established in this environment. Required npm package `undici-types@6.21.0` was absent from the offline cache. A live API key and authorized customer sample drawings are required for real-world OCR/AI accuracy testing.
- Original file comparison: eight existing files modified, no original files deleted. Three files added (this release note and two regression test files).
