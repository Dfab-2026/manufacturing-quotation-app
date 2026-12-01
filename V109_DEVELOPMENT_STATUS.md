# v109 development snapshot — not production approved

This archive contains the user's latest uploaded source plus work in progress on server-side Firebase persistence and cloud drawing extraction. Existing frontend is retained. The archive is deliberately delivered before full regression and cloud testing at the user's request.

## Changes
- `backend/app/firebase_store.py`: Firestore repository with Cloud Storage for binary/large objects.
- `backend/app/db.py`: Firebase dispatch for existing persistence interfaces; SQLite retained for offline testing.
- `backend/app/extraction/cloud_providers.py`: Gemini, OCR.Space, Groq and Google Cloud Vision adapters.
- `backend/app/main.py`: integration status and hybrid extraction wiring for PDFs/images; STEP remains outside cloud extraction branch.
- Environment templates and dependency declarations added for the new integrations.

## Setup (development only)
1. Extract into a fresh directory. Keep the existing project and data backup.
2. Copy `backend/.env.example` to `backend/.env` and `frontend/.env.example` to `frontend/.env.local`.
3. Create a Firebase project, Firestore and Storage bucket. Provide server-side service-account credentials. Keep credentials outside version control. The frontend does not directly access Firestore.
4. Enter Gemini and OCR keys and model identifiers available in your provider accounts. Optional providers may remain disabled. External processing is disabled until explicitly approved (`ALLOW_EXTERNAL_AI_FOR_DRAWINGS=true`). Do not enable this for confidential drawings without approval.
5. Use Python 3.12 and a fresh virtual environment. Install `backend/requirements.txt` from the backend directory. Install frontend dependencies with Node 22, following the existing release workflow.
6. Start backend from `backend`: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. Start frontend from `frontend`: `npm run dev`.
7. Before testing Firebase, use a separate test Firebase project/workspace. Do not expose unauthenticated endpoints or deploy with live credentials until access controls have been reviewed.

## Limitations / release blockers
- No end-to-end live Firebase or provider calls verified. Model defaults in adapter code have not been verified against current provider catalogs; set valid model IDs explicitly.
- Full regression, production build and security review pending. The legacy Supabase directories and SQLAlchemy local test compatibility code remain; removal is not complete.
- Existing Render configuration and older deployment instructions have not been fully migrated. Do not deploy this snapshot directly.
- Historical Supabase records have not been migrated. No existing cloud data was deleted.
- Source archive omits copied virtual environments, caches and confidential `backend/private_reference` files. Preserve your original private reference files separately if needed for optional reference-driven costing.
- Existing data JSON files are retained from your source; review them before publishing any repository or importing into Firebase.
- No actual `.env` secrets are included. Only templates.
