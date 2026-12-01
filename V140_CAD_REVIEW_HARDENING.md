# V140 CAD review hardening

Based on V139. Changes are restricted to the CAD upload, engineering-role mapping and reviewed mass/material calculation; existing quotation layout, Firebase, history, automatic candidate capture and unrelated workflows retain their existing implementations.

## Changes
- Send original STEP/STP/IGES/IGS to the server even when browser inspection fails; retry failed browser inspection rather than permanently caching it. Existing parsed browser geometry remains a fallback.
- Use compatible paired coaxial or toroidal wall evidence for OD/ID/thickness; do not infer thickness from unrelated cylinder diameters. Named pipe/tube geometry is provisionally classified as Piping. For an aligned uniform straight tube, cross-check the envelope against volume/annular area before inferring cut length. Expose semantic review dimension rows and retain original CAD metadata.
- Use the reviewed geometry after a dimensional edit, not stale source solid volume. Preserve the CAD source volume for auditing. Align CAD SS316 density between backend and frontend. Unknown dimensions/materials remain review-required.
- Reject mismatched SHA256 browser summary, limit CAD file read to 100 MB + 1, reject category reanalysis with no recovered geometry.

## Tests / release gate
113 frontend tests passed. Selected backend suite: 29 passed, 3 skipped (optional fixture availability). Real generated hollow cylinder uploaded to `/api/analyze-cad-file`, including category reanalysis and order quantity. Core TypeScript checks for reviewCosting and cad passed. Full release build cannot install uncached undici-types 6.21.0 in this environment. Live browser, cloud persistence, paid AI and representative customer STEP/IGES/PDF/image/CAD corpus must be verified before production approval. No new paid API or migration. Existing local OCP installation is required for the server CAD kernel; browser fallback is limited to usable parsed geometry.

## Local validation
Copy environment configuration from the existing installation. Run START_APP.ps1. Check /api/health for v140-cad-review-hardening. Upload a new STEP file, confirm category, edit wall/OD/length and verify Cost Sheet, Quotation, exports and reopening. Do not release a quote based on unverified material, missing rates or ambiguous stock geometry. Do not upload confidential files to third-party services without authorization.
