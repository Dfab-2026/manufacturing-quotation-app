# v114 UI and provider checks

Apply the patch over v113 with servers stopped. Preserve backend/.env, frontend/.env.local, credentials, local_storage, databases and dependency lockfiles. Full source archive is for a fresh installation.

Changes: premium review and costing layout, provider connection checks, failure-aware extraction caching. Existing STEP engine and Firebase repository unchanged.

Prior validation reported 151 backend tests passed, one historical fixture test failed (missing private reference), and 11 provider tests passed using mocks. Full Next.js production build and live provider checks remain unverified. This is a development release.

Run backend from backend with the existing virtual environment: python -m uvicorn app.main:app --host 127.0.0.1 --port 8000. Run npm run release:check and npm run dev from frontend. Use Settings provider checks to verify live credentials.
