# V108 PDF semantic dimensions

Targeted backend-only patch. Preserves frontend, credentials, lockfiles, STEP browser geometry, quotation, costing, drafts/history and navigation.

Changes:
- Preserve orientation semantics for native CAD PDF dimensions backed by vector lines.
- Map strongest horizontal/vertical dimensions to provisional overall axes when explicit Length/Width labels are absent.
- For pipe/tube/elbow drawings only, derive wall thickness from exactly two supported single-diameter OD/ID callouts when geometrically plausible.
- Keep all derived values review-required and do not override explicit drawing values.

Validation: backend 108 passed, 1 skipped.
