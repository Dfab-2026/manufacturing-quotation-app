# V111 targeted review and PDF provider recovery

Apply over v110 only. Stop both servers. Copy the backend and frontend directories in this patch into the existing project root, replacing matching files. No credentials, local data, dependencies, lockfiles, storage files or unrelated source files are included. Existing STEP geometry modules are unchanged.

Changes: distinct stable sibling React keys; retry other configured Gemini models after per-model quota/access failure; prefer recent stable discovered Flash models; align OCR page rotation with source preview; preserve native scalar fields on partial cloud OCR reparse when not conflicting; keep named AI dimensions as provisional candidates rather than discarding them when generic native dimensions exist; retry cached PDF/image extraction when enabled Gemini did not complete.

Checks: backend suite 128 passed, 1 skipped (optional real STEP file); separately STEP parity suite with customer PID15948 file 6 passed; frontend 39 regression checks (16 release, 14 locator, 6 routing, 2 IndexedDB, 1 review-key source check), TSX transpilation zero errors. Full Next build/browser and live provider calls were not verified in this environment. The real failing PDF was not supplied; route test uses a generated PDF and mocked Gemini result, not an actual cloud result.

Restart backend/frontend. Open /api/integrations/gemini/models on port 8000. Use Reanalyze for the failing PDF (unsaved review changes will be replaced). Inspect provider status and verified field evidence. Do not release quotations from unverified dimensions. If extraction still fails, collect the exact provider diagnostic and the original permitted PDF, not credentials. Keep backup and run npm run release:check locally before deployment.
