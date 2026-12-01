# V119 RFQ engineering extraction and raw material review

Cumulative update from V115, including the V116/V117/V118 working-source changes. No new dependency or credential requirements. Existing UI/navigation outside Drawing Review and its linked costing flow are unchanged. Existing CAD engine, exports, Firebase repository, dependency lockfiles and original seed JSON files are unchanged.

## Update existing project (recommended)
Stop both servers. Back up your current project and extract the **update patch** into the project root (the folder containing `backend` and `frontend`). Overwrite matching source files only. Keep `.env`, `.venv`, `node_modules`, local storage, private reference data and Firebase credentials. The full project ZIP has a containing folder; use the patch to avoid replacing your existing data.

Backend: from `backend`, with the existing virtual environment activated, run `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. Frontend: from `frontend`, run `npm run release:check` then `npm run dev`. Open http://localhost:3000. Reanalyze a drawing to use the new semantic rules; approved exact-file reviews are retained unless the user explicitly requests a new analysis.

## Engineering behavior
Native PDF/vector and OCR data, existing Gemini/Groq candidates, and CAD results remain inputs. Added stock measurement role and unit recognition, category-specific review fields, conflicts, source labels and deterministic estimates. Model values and computed suggestions are provisional unless supported as extracted; unknown or contradictory fields are blank. Manual values take precedence. Do not equate drawing/finished weight with gross purchased mass. A missing rate or stock mass remains a costing issue.

- Sheet/plate: developed or gross blank area × thickness × density / 1e9 (mm², mm, kg/m³). Never use formed enclosure bounding volume.
- Pipe: same-section wall = (OD-ID)/2; tube volume = π/4 × (OD²-ID²) × developed centreline length. Never infer diameters from numerical sorting. Complex assemblies require component-level review or approved raw weight.
- Turning/forging: π/4 × (stock OD²-stock bore²) × stock length; explicit zero bore for solid stock.
- Milling: stock L × W × H.
- Structural: total compatible member length in m × mass per m. Multiple profiles require separate material rows; not a single envelope.
- Extrusion: actual profile cross-section × stock length.
- Vessel: developed shell blank area × thickness × density plus explicitly entered other component purchasing mass; do not assume shell mass is full vessel mass. Mixed grades require separate rows.
- Casting: finished casting weight / confirmed yield fraction.
- Additive: finished part mass (or solid volume × density) / confirmed feedstock yield fraction. No assumed utilization.
- Assembly and standard components: preserve BOM and purchased-component workflow. Welding-only scope excludes parent material.

Manual raw weight is an override; predictions are not manufacturing release approvals. Rate matching uses existing grade-aware Rate Master. Machine hours, labor, tooling, process costs, supplier stock sizes, scrap and allowances still need confirmed company inputs. The new reference context is structured prompting and retrieval from approved examples, not neural-model fine-tuning.

## Verification in this environment
- Backend: 185 passed, 1 failed. The existing `test_exact_history_no_fuzzy` requires the omitted private file `backend/private_reference/manual_quotation.json` with actual history for drawing 3AUA0000031989. No fake history or skipped test was introduced.
- Existing customer STEP acceptance check included and passed (supplied PID#15948 STEP file, not packaged).
- Frontend: 57/57 Node regression checks passed.
- Strict standalone TypeScript typecheck of reviewCosting.ts and transpilation syntax checks of modified TS/TSX passed.
- Full Next build, browser interactions, live Firebase and external provider requests not verified here; this environment has no configured credentials or installed frontend dependencies. Local `npm run release:check` and real customer drawings must be used before production deployment.
- Real-world all-category drawing accuracy remains unmeasured. Do not interpret test totals as extraction accuracy.
