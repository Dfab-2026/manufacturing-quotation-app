# V141 — Quotation material synchronization

Based on V140. Changes limited to material defaults, editable quotation material,
material rate reconciliation and batch quotation PDF export.

- Resolve available structured material family/grade/specification and prevent
  placeholder family values from masking the extracted grade.
- Initialize material rows and calculated summaries for every newly analyzed
  drawing, including inactive batch drawings. Do not insert a raw material row
  for standard components or a customer-supplied/non-complete scope.
- Match active per-kg master prices by exact grade/alias, not fuzzy tokens.
  Duplicate/ambiguous prices require manual selection. Preserve manual rates
  (including zero) and previously entered costing quantities.
- Display a material column in merged/separate batch quotation lists. The active
  drawing has an editable material input with Rate Master suggestions; the edit
  uses the same review transaction as Step 2. For multiple independent material
  rows, edit the individual rows instead of replacing the entire assembly grade.
- Material edits calculate the reviewed geometry basis and rate where supported.
  Printed drawing weight remains source evidence; unsupported weights and missing
  rates are not fabricated. Amount edits retain the existing Amount / Rate rule.
- Include material in merged and separate PDF exports and fix the existing missing
  safe-filename helper in the separate export endpoint.

Validation: 124 frontend tests passed, selected backend quotation tests 6 passed,
1 skipped. Strict checks on changed core TypeScript helpers and TSX syntax passed.
Full production build blocked by unavailable npm package undici-types 6.21.0;
live browser, Firebase and full typecheck/lint not verified. Extraction version
remains v140-cad-review-hardening; no change to extraction engine or schema.
