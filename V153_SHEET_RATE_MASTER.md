# V153 — Structured sheet stock rate master

## Use
1. Back up your existing Firebase data, then update both backend and frontend together. Retain your existing environment files (no credentials are included in this archive).
2. Start the application as usual. Open Rate Master → Sheet Rate Master. Filter by Full, Half, Quarter or Custom and search by grade/dimensions.
3. Add or edit a sheet with its grade, length, width, thickness, density, stock-unit price, source note and active status. Theoretical stock weight and INR/kg recalculate in the form. Save confirms a backend/database write. Existing built-in stock records can be deactivated; custom records may be deleted.
4. The first successful Rate Master refresh adds missing starter rows and backfills structured metadata onto existing compatible stock-rate IDs. Existing positive prices, IDs, and custom rates are preserved. The 499 starter sheet entries cover ten nominal grades; they are not a claim that every thickness/size is stocked. Check grade/temper/finish, size, coating, taxes, freight, and actual supplier offer before use. Half/quarter values are estimated unless explicitly confirmed by the user. Legacy starter formats remain for compatibility.

## Pricing and weight
- Sheet weight kg = length(mm) × width(mm) × thickness(mm) × density(kg/m³) / 1,000,000,000.
- Sheet material price/kg = approved stock-unit price / stock-unit weight.
- Existing V152 reviewed-weight rule: material cost = reviewed per-piece weight × order quantity × applicable stock price/kg, after exact grade/thickness and fit validation. Reviewed drawing weight remains unchanged. Offcut cost remains excluded on that path.
- Custom sheet grades can supply their own density; pricing requires an exact grade match and compatible geometry. Other manufacturing categories retain their existing pricing paths.

## Storage
- Firebase: each modified rate record is written as a gzip-compressed JSON byte payload if it is smaller than the compact JSON payload. The existing reader supports both original JSON and compressed payloads. Unmodified legacy records remain readable; no whole-database rewrite is performed. Backfilling metadata does write affected sheet records. Compression reduces stored payload bytes, not Firestore document read/write counts. Existing quota guards remain in place.
- Local SQLite mode: sheet metadata is stored in the existing system-state table in the same transaction as rate edits. No SQL migration required. Existing rate table and IDs are retained.
- Important: older backend releases cannot read the new gzip field. Back up data before upgrading; do not roll back to an older backend without restoring or converting affected documents. No live Firebase credentials were available in this environment; the compressed decoder and local persistence/API paths were tested, not live cloud writes.

## Reference sources checked 2026-11-30
- Sachiya Steel: https://www.sachiyasteelintl.com/stainless-steel-sheet-price.html — indicative SS304/202/316 prices, including 4×8 formats; not a binding offer.
- https://www.sachiyasteelintl.com/stainless-steel-304-sheet.html and https://www.sachiyasteelintl.com/stainless-steel-316-sheet.html — imperial sheet formats.
- https://www.ostravametals.com/stainless-steel-sheet-standard-size-chart.html — metric stainless sheet formats.
- https://cst.gr/sheets/?lang=en — stainless grades, dimensions and thicknesses.
- https://www.greatmetal.com/stainless-steel-plate-sheet.html — nominal stainless sheet weight tables.
- https://www.navkarmet.com/aluminium-sheets.html — grade-dependent aluminium dimensions and thicknesses.
- https://sheetgauge.com/aluminum-sheet-weight-calculator/ — nominal aluminium density.
- https://sheetgauge.com/steel-sheet-thickness-standards/ — common steel sheet formats.
- https://www.gangametals.com/bangalore/copper-sheets.html — copper sheet format; https://www.shlionmetal.com/copper/c11000-copper-alloy-technical-data-sheet/ — C11000 nominal density.
- https://www.aalco.co.uk/datasheets/Copper-and-Copper-Alloys-CW508L-Sheet_114.ashx — CW508L nominal density.
- https://sheetgauge.com/metal-cost-estimator-weight-x-per-kg-price/ — approximate April 2026 Indian pricing for several metals. Existing V152 budget rates are retained; extrapolated rates are not supplier quotations.

## Verification
- Frontend node regression tests: 161 passed.
- Backend targeted stock master / persistence / export tests: 9 passed (temporary local database).
- TypeScript/TSX transpilation: checked changed source files. Full type checking, lint and browser validation not completed because production dependency installation was blocked by uncached `undici-types@6.21.0`; run the project's release check on a machine with npm registry access.
