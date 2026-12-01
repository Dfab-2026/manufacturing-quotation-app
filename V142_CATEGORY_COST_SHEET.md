# V142 — Category-specific cost sheet
- Hide irrelevant empty feature tables while keeping every populated feature table visible. Remove the separate Needs Review list from the engineering cost sheet; source evidence and missing-cost safeguards remain.
- Display standard-component purchase details even when the extracted purchase list is empty, using the classified product identity as one item per product. Order quantity and exact matching per-piece rates feed the costing row. Unknown or ambiguous prices remain unresolved.
- Initialize applicable feature cost rows before opening the individual review, including batch drawings. Standard complete-manufacturing scope begins with procurement rows only; manual standard purchase edits are retained on subsequent review updates.
- Expose additional category-specific costing inputs and preserve the reference table layout.
- Verification: 128 frontend tests passed, strict checks on changed helpers and TSX transpilation passed. Full release build blocked at npm ci (undici-types 6.21.0 not cached); full type/lint/browser and live Firebase checks not completed. No backend changes.
