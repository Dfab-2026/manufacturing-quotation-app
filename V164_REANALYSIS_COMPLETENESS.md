# V164 — Category reanalysis completeness

Base: V163 Firebase quota efficiency, unchanged outside the targeted files.

## Changes
- Explicit category reanalysis continues to read the original source, bypassing saved extraction caches and checking the returned file hash and selected category before replacing the review.
- OpenAI's selected-category instructions request every relevant field and paired scalar/named-dimension evidence for unlabeled finished axial length and rod diameter. Matching visible numerical callouts with named dimensions on the same page are provisional candidates, never verified purchasing stock. Other configured/authorized provider policies are unchanged.
- Fresh measurements take priority. Missing fields can use previously extracted measurements from the exact same file: category-compatible fields, or independently named overall length/finished diameter. Conflicts and manual clears are not replaced by reused geometry. Earlier drawing identity and explicitly printed weight can fill missing independent fields. Prior estimated geometry is not reused as a verified measurement.
- For explicitly straight single pipes/tubes without bends/fittings/assembly, the overall axial and developed centreline lengths may be inferred from each other. This estimate is stored with a formula and recomputed after edits, and removed when geometry no longer qualifies.
- For positively identified simple solid cylindrical rods/shafts, finished diameter and length with known material density provide an approximate gross weight. Finished size is not automatically relabelled as purchasing stock. No invented machining allowance, unknown yield or unsupported numeric estimate.
- The existing review success message identifies still-unresolved visible fields. Existing mandatory material/process costing validation remains active.

## Validation
- 192 frontend regression tests passed.
- 33 focused backend tests passed, one optional real-drawing test skipped (not supplied).
- Strict TypeScript check of the calculation module and syntax transpilation of the modified page passed; modified Python source compiled.
- Full production build not verified: offline dependency installation failed on uncached undici-types. Run npm run build from frontend in the user's normal Node 22 environment before deployment.
- Live AI credentials, the original problem drawings and live Firebase were not available for verification.

Deploy frontend and backend together. Keep existing environment files and Firebase data. No migrations or new mandatory environment variables. Use an original file and explicitly select the corrected manufacturing category, then click Reanalyze. Check predicted fields and any remaining missing values before issuing a quotation.
