# V128 — direct drawing upload + enhanced OpenAI visual analysis

This is the V127 website with the V122-style direct-upload entry screen restored (the earliest available website archive in this session was V122). The existing review, source queue, cost sheet, Firebase and quotation/history implementations remain in place. Previously saved category filters can be cleared; new quotes infer category from the drawing and still require category review when unknown. Existing eDOCr2 remains optional.

## Windows setup
Extract into a new folder; keep the previous project and its data. Copy your existing private backend `.env` and frontend environment configuration as appropriate; do not overwrite the database, Firebase project settings or credentials. If you use local SQLite rather than Firebase, back up and migrate your existing local data separately. Do not copy test data. In backend `.env`, set the following keys, retaining your existing secret and other settings:

```dotenv
ENABLE_OPENAI=true
OPENAI_API_KEY=YOUR_EXISTING_KEY
OPENAI_MODEL=gpt-5.4
ALLOW_EXTERNAL_AI_FOR_DRAWINGS=true
OPENAI_ALLOW_OTHER_PROVIDERS=false
OPENAI_DETAIL_MAX_PAGES=3
OPENAI_MAX_PAGES=20
OPENAI_REASONING_EFFORT=medium
OPENAI_TIMEOUT_SECONDS=120
```

Only enable external AI with company/customer permission. API billing is separate from ChatGPT; extra image crops may increase cost. Check account access to the model. Set `OPENAI_DETAIL_MAX_PAGES=0` to disable supplementary crops. Start via `powershell -ExecutionPolicy Bypass -File .\START_APP.ps1` from the extracted folder, or run in separate terminals:

```powershell
cd backend
py -3.12 bootstrap.py
```

```powershell
cd frontend
npm ci
npm run dev
```

If dependencies are installed already, the backend can run directly from its backend directory with `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload`. URLs: http://localhost:3000 and http://127.0.0.1:8000/docs. Startup subprocess handling now passes argument lists and an explicit working directory to avoid splitting paths with spaces; the PowerShell backend script path is also quoted. Windows execution itself was not tested in this Linux environment.

## Extraction
The original complete PDF or image is always the first model input. For up to three pages by default, four overlapping quadrants per PDF page are rendered at up to 300 dpi and 1800 pixels per side. Large single images also get overlapping detail crops. Each crop is labelled with its original page; the prompt prohibits counting overlapping regions as new parts. The supplementary request budget is 8 million base64 characters. When the crop page or size budget is exceeded, or crop rendering fails, the entire original document still goes to the API; the report records zero supplemental crops. The existing strict JSON response, evidence validation, local extraction, OCR, eDOCr2 supplementation, stock roles, conflict handling and costing are reused. The candidate cache is versioned so older requests cannot silently mask the new visual path. No new inference claims are made: drawing evidence and inferred process candidates still need review. The app does not reproduce the consumer ChatGPT interface or guarantee identical model results.

Test Settings > service connections > OpenAI API, then New Quotation > upload > Analyze. Inspect the OpenAI provider record for crop count, compare fields against the actual drawing, review stock inputs and proceed to costing. The configuration probe itself may consume API tokens. Keep eDOCr2 disabled unless its separate runtime and model files are installed (see V127_EDOCR2_SETUP.md). Do not deploy publicly without authentication and appropriate authorization controls.

## Release verification
49 selected backend tests passed (including four new crop and request tests), 72 Node frontend regression tests passed, Python compilation passed. Mocked HTTP tests verify request/response wiring, not real inference accuracy. npm ci --offline failed because a dependency was not cached; full Next.js build, framework type-check, lint and live browser checks are unverified. No live OpenAI, Firebase or eDOCr2 inference was performed. No credentials are bundled or deployment performed.
