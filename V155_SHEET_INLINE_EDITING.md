# V155 — Sheet Rate Master inline editing

- Editable sheet grade, format, length, width, thickness, density, stock price, rate/kg, critical score and active status in the existing Sheets table.
- Each row has Save and Cancel; no network write on each keystroke. Save awaits the existing rate API, updates linked costing and preserves record IDs. Failed saves retain the draft for retry.
- Stock weight is derived from dimensions and density; rate/kg and stock price are linked. Existing source metadata is preserved but is not displayed or required.
- Add Sheet Rate remains available with no source requirement. Existing custom-sheet deletion behavior is retained.
- Existing Firebase compression and backend schema unchanged; no migration. Update frontend with existing environment configuration.
- Verification: 165 frontend tests, 8 targeted backend tests (local SQLite). Production build blocked at npm dependency installation by uncached undici-types; full build, lint, browser and live Firebase checks not verified.
