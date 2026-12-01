# V124 – OpenAI drawing analysis (based on V123)

## Install without losing data
Stop both local servers. Back up the existing source, private `.env` files, `backend/data`, local storage, and Firebase credentials. Extract this source ZIP into a separate directory, or copy only the modified/new files listed below into your existing project. Never overwrite your real `.env` with `.env.example` and never replace your existing data with test data. The app uses the same dependency manifests and lockfiles; no new package is required. Use your existing Python virtual environment and Node 22 setup, or follow the existing README installation instructions.

## Configure
In your **existing** `backend/.env`, set (edit an existing assignment rather than adding duplicate keys):

```env
OPENAI_API_KEY=your_actual_secret_key
ENABLE_OPENAI=true
OPENAI_MODEL=gpt-6.2-sol
OPENAI_REASONING_EFFORT=medium
ALLOW_EXTERNAL_AI_FOR_DRAWINGS=true
OPENAI_ALLOW_OTHER_PROVIDERS=false
OPENAI_TIMEOUT_SECONDS=120
OPENAI_MAX_OUTPUT_TOKENS=16000
OPENAI_MAX_PAGES=20
```

Enable external processing only with authorization to submit company/customer drawings to OpenAI. API billing is separate from ChatGPT. Your key needs Responses write permission; direct PDF/image input does not require Files write permission. Keep key and Firebase credentials server-side. Do not expose this unauthenticated local app publicly. Requests set `store: false`; this does not guarantee zero retention under the API data controls. Only current drawing and built-in manufacturing guidance are sent to OpenAI, not stored training examples. Default policy: when OpenAI is enabled, other external providers are disabled to prevent unnecessary disclosure or cost. To restore old external-provider behavior, set `ENABLE_OPENAI=false`, or explicitly opt into other providers using `OPENAI_ALLOW_OTHER_PROVIDERS=true` (may incur additional costs). Native text/OCR and CAD geometry processing are retained.

Start the existing backend (`cd backend`, activate `.venv`, `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`) and frontend (`cd frontend`, `npm run dev`). In existing Service connections use Check configuration > OpenAI GPT > Test API. Alternatively, run `Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/integrations/openai/test` from PowerShell. The synthetic probe sends no customer drawing; it consumes API tokens. A passing test checks known drawing identity and thickness. Test an actual authorized PDF using New Quotation > category > upload > Analyze. For a saved result use Reanalyze explicitly; engineer-approved memory remains intact. Check the extraction report for OpenAI and verify every drawing field before costing. Cache reuse requires a successful provider record and matching configured OpenAI model; persisted caching still depends on Firebase availability. Failed calls return warnings and local extraction, not fabricated AI data. 429 triggers a 60-second per-process cooldown; it does not repair billing or exhausted credits.

The API reads complete PDFs (high detail) or images and returns structured data for existing review fields, manufacturing categories, material, identity, dimensions, thickness, printed mass, holes, threads, bends, welds, slots, studs, chamfers, finish, assembly parts, tolerances/notes, processes and explicit stock roles. Local evidence wins on conflicting scalar measurements; OpenAI supplies gaps and category candidates, with disagreements retained for review. Stock roles are validated against explicit labels/units and never overwrite native conflicts. Rates, derived calculations and final quotation remain the app's existing logic. Drawing inputs are bounded to 20 MB, 20 pages by default and 14 megapixels for single images; split larger or multi-frame files by part or convert to PDF. Unknown and uncertain values require manual review. PDF/image only for OpenAI; existing STEP/DXF handling retained. API inference is not a measurement certification or guarantee of accuracy. No Firebase migration or quota fix included.

## Changed files
- `backend/.env.example`
- `backend/app/main.py`
- `backend/app/extraction/cloud_providers.py`
- `backend/app/extraction/openai_reader.py` (new)
- `backend/app/extraction/provider_probe.py`
- `backend/tests/test_v124_openai.py` (new)
- `frontend/lib/api.ts`
- `frontend/components/IntegrationChecks.tsx`
- this setup document

## Verification
9 new OpenAI regression tests pass using mocked HTTP responses, including the actual FastAPI Analyze route, complete PDF input, image probe, stock-role validation, authorization, quota cooldown, incomplete/refusal responses, and invalid page citations. Existing frontend regression checks: 63 passed. Broad backend run before last stock-only test/adjustment: 237 passed, 1 failed (missing private historical quotation fixture in `test_exact_history_no_fuzzy`), 1 skipped (customer STEP fixture not provided). Production build attempted offline, blocked at npm dependency installation (ENOTCACHED); full Next.js build, audit and framework type/lint checks not completed. Live OpenAI API, Firebase and real drawing accuracy not tested; no private keys are included.
