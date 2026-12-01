# v120 — Local positioned RFQ extraction recovery

Based on v119. This is a targeted backend improvement, not a fine-tuned model or a new specialist OCR installation.

## Changes
- Recover same-page adjacent label/value cells, including weight units in labels, drawing identity, revision, title, material, named dimensions and explicit stock annotations. Reject conflicting nearby OCR readings and do not jump across an intervening cell. Original source regions remain available.
- Predict manufacturing category from unambiguous current-drawing terminology; mixed evidence remains unresolved by the new rule.
- Supply title-block metadata and product callouts separately to the existing external providers. Canonicalize recognized provider category labels and allow an unknown category to be filled.
- Validate cloud stock measurements against the numeric value and unit printed in the cited role annotation.
- Invalidate prior automatic PDF/image semantic caches (v120); leave approved review memory and STEP pipeline version unchanged. Reanalyze to bypass reviewed memory only when desired.
- No frontend, Firebase adapter, CAD engine, rates or dependency changes.

## Setup
Apply the v120 patch over v119. Keep backend/.env, credentials, node_modules, .venv, data and local_storage. No new keys or packages needed. For a fresh full source folder, restore authorized existing configuration and persistent data separately; the full ZIP omits runtime extraction/review/history JSON and SQLite databases.

Use LOCAL_OCR_ENABLED=true. Gemini and OCR.Space use the existing keys, and Groq is optional. Enable external processing only for drawings you are authorized to submit to those providers; otherwise keep ALLOW_EXTERNAL_AI_FOR_DRAWINGS=false. Free tiers are limited and subject to provider terms. eDOCr2 and PaddleOCR are evaluation candidates, not integrated or tested in this version.

Run backend: python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
Run frontend: npm run dev (existing dependencies). Run npm run release:check locally before deployment.

## Verification
- Python: 208 passed, 1 failed, including the supplied customer STEP fixture. Existing test_exact_history_no_fuzzy requires private_reference/manual_quotation.json, absent in v119 and v120.
- Frontend: 57 passed (Node built-in test runner). No frontend source changed.
- New suite: 23 passed, including a synthetic PDF sent through /api/analyze with external AI disabled, plus classification, ambiguity, and unit checks.
- Full Next.js production build and live cloud provider/Firebase validation not run. Real production drawing accuracy has not been benchmarked. No new guarantee of complete field extraction.
