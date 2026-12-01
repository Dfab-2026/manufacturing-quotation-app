# V125 — Firebase quota protection and offline draft recovery

Base: `manufacturing-quotation-app-v124-openai.zip`. Existing Firebase workspace, collection names, OpenAI configuration, engineering fields, rate formulas, navigation, quotation/export and CAD workflows are retained. The only UI changes are sync/cache notices and counters in the existing Service connections section.

## Windows installation

1. Stop the old frontend and backend (Ctrl+C). Back up the original project, especially `backend/.env`, `frontend/.env.local` (or the frontend environment file in use), any Firebase credentials, `backend/local_storage`, existing private references, `backend/data/*.sqlite3*`, and any existing cache. Do not delete, reset or migrate Firestore collections. Keep the browser origin the same to retain IndexedDB drafts.
2. Extract the new folder; preferably merge the source into a backed-up copy of the existing installation so that local file references and the Python environment remain intact. Never replace an existing environment file with the `.env.example` template. Copy credentials locally only; do not commit them to GitHub.
3. Optional additions to the existing backend `.env` (defaults already implemented):

```env
FIREBASE_CACHE_TTL_SECONDS=120
FIREBASE_QUOTA_COOLDOWN_SECONDS=60
OPENAI_EXTRACTION_CACHE_ENABLED=true
OPENAI_CACHE_TTL_HOURS=168
```

`QUOTATION_CACHE_DIR` optionally points to a private local folder. Default is `backend/quota_cache`. No new package or database migration is required by the V125 changes. If using a fresh checkout, install the existing requirements and npm dependencies normally. On a new location create/reinstall a Python venv rather than copying a venv with absolute paths.

4. Start backend:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

5. In a second terminal start frontend from the project root:

```powershell
cd frontend
npm run dev
```

6. Verify from PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/database/quota-status
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

`circuit=open` means quota protection is active; `retry_after_seconds` is the remaining cooldown. `remote_operations`, `blocked_operations`, `cache_hits`, and `quota_errors` are in-process counters, not billed Firestore document counts. The existing Settings > Service connections > Check configuration also displays the counters. The real daily usage must still be checked in the Firebase console. The service does not reset or bypass Google's quota.

## Behavior

- Firestore RPCs use explicit bounded deadlines and disable SDK automatic retry for guarded operations. RESOURCE_EXHAUSTED/429 opens a process-local circuit with exponential backoff (default 60s, up to 900s). Concurrent cloud requests do not continuously hammer Firestore during the cooldown. Workspace quota errors return a controlled HTTP 503 and Retry-After instead of an unhandled 500.
- Rates, settings and workbook marker use a short-lived private read-through cache. Verified entries persist in SQLite on local installs, scoped to Firebase project/workspace. On quota exhaustion, previously confirmed rates/settings are served with a cached-source indication; stale master entries are limited to 30 days. Cold cache does not present starter rates as actual cloud Rate Master data. Analysis can still use starter estimates, which require verification. Mutations must reach Firestore, and rate replacement checks the previously loaded baseline against current remote data before applying changes. No offline rate or final-quotation writes are claimed successful. Local development persistence remains the existing implementation. Startup no longer scans the entire history on Firebase. Aggregate counts and health probes have short in-memory caches.
- Browser draft storage remains the existing IndexedDB stores and versions. Local autosave still occurs independently, including before long Analyze calls. Remote autosave is debounced and coalesces the latest pending edit per workspace, rather than queueing every intermediate edit. Quota/network errors defer sync and retry with backoff while the app is open; HTTP 4xx permission/validation errors (other than 408/429) require correction. Failed uploads do not count as confirmed remote file references. If the browser is closed, reopen the local draft to resume its sync; inactive historical drafts are not all automatically uploaded. Final quotation/review/approval writes are not replayed blindly. Only successful Firestore writes are acknowledged as saved. IndexedDB can be unavailable due to browser settings/storage limits; keep the tab open and resolve any local-storage warning.
- Upload requests from the initial picker and autosave share an in-flight promise and a bounded successful upload cache keyed by workspace, file content SHA-256 and metadata. Backend deduplicates confirmed existing workspace-file metadata and content-addressed blobs. On a browser without Web Crypto, file identity is used for in-browser coalescing and the backend still hashes the bytes. Existing file IDs and database layout are unchanged.
- OpenAI successful visual candidates are cached by drawing content, file format, model, prompt/schema, supplemental context, workspace and key fingerprint. Cache excludes raw key and is not a cost/approved-review cache. Current native analysis/cost calculations still run on normal analysis; explicit Reanalyze bypasses the candidate cache and refreshes it. Provider diagnostics remain live. Failed or empty candidates are not cached. External authorization remains required. On hosted ephemeral workers caches are in memory, per process; they are not a durable distributed cache.

## Privacy and operational limits

The SQLite cache may contain confidential drawing extraction data and company rate information. It is gitignored but not encrypted by the application; restrict OS permissions, use encrypted storage if required, and never place it on a public/shared drive. The default cache uses bounded entries and time-to-live; deleting only the cache is safe (but removes offline read recovery and AI reuse). Do not delete local drawing storage or browser site data. Cache configuration does not alter Firebase billing or remove OpenAI charges for a fresh analysis. Multiple backend instances have independent circuit breakers; a shared distributed limiter would be needed for multi-worker production. V125 is not a full offline database replica and does not automatically replay final quotations or cloud deletions.

## Verification

- New V125 backend quota/cache tests: 10 passed (simulated Firestore and OpenAI, no real credentials).
- Full backend suite: 248 passed, 1 skipped, 1 failed. The failure is the pre-existing `tests/test_manual_rfq.py::test_exact_history_no_fuzzy` requiring a private historical reference absent from this distributable source archive. No private fixture has been fabricated.
- Frontend regression suite: 68/68 passed, including five new queue tests.
- Python compile checks and changed TypeScript syntax checks passed; standalone strict type check for the sync queue passed. Full Next production build, full project type checking and dependency audit remain unverified: dependency installation cannot complete in the available npm environment (offline cache missing `undici-types` and other packages). No dependency versions were changed. Run `npm ci` and `npm run build` with working registry connectivity before deployment.
- No live Firestore or OpenAI account was used. Validate quota reset/recovery with the actual configured project; no claims about actual quota savings or drawing extraction accuracy are made.
