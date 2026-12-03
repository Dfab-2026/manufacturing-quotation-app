# V158 — Vercel / Render direct browser access

Base: V157 rate master autosave. No backend, database, costing, extraction, or UI component changes. V158 keeps the existing Render origin protection and adds a browser-native HTTP Basic authentication prompt on the frontend. This is a shared employee credential, not individual accounts or roles. HTTPS is required in production. Use a separate, randomly generated password (at least 24 characters); do not reuse the gateway secret. Rotate the password when access should be revoked. Browsers may cache credentials until the browser session closes; use a private window for testing.

## Existing Render service

Keep all working backend variables and the currently deployed backend. Confirm:
- `QUOTATION_GATEWAY_SECRET`: existing secret, at least 32 characters
- `REQUIRE_PRIVATE_GATEWAY=true`
- `FRONTEND_ORIGIN=https://dfab-quotation.vercel.app` (comma-separated exact authorized frontend origins if necessary)
- Existing Firebase credentials and workspace settings unchanged.

No new Render variable, storage bucket, database migration, or backend code is required. If FRONTEND_ORIGIN changes, deploy Render again.

## Existing Vercel service

Keep `Root Directory=frontend`, existing build settings and Node 22.x. Set Production variables:

```
FASTAPI_INTERNAL_URL=https://ai-quotation-api.onrender.com
NEXT_PUBLIC_API_BASE_URL=https://ai-quotation-api.onrender.com
NEXT_PUBLIC_FASTAPI_URL=https://ai-quotation-api.onrender.com
REQUIRE_PRIVATE_GATEWAY=true
NEXT_PUBLIC_PRIVATE_GATEWAY=true
QUOTATION_GATEWAY_SECRET=<exact existing Render secret>
QUOTATION_LOGIN_USERNAME=dfab
QUOTATION_LOGIN_PASSWORD=<new separate random password, 24+ characters>
```

Generate a separate password in PowerShell using `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Paste only the generated value into Vercel. Do not put either secret in Git, frontend public variables or screenshots. Keep local .env files and credentials unchanged. For a normal local run leave local REQUIRE_PRIVATE_GATEWAY and NEXT_PUBLIC_PRIVATE_GATEWAY false as before.

## Deploy and verify

Commit V158 into the existing repository (preserve its .git folder, do not copy over local secrets). Push the same production branch. Deploy the latest V158 commit on Vercel with build cache disabled. The login prompt should appear on the production URL. Enter the configured username and separate password. Invalid credentials must not load the app. The frontend uses `/backend-api` exclusively on hosted browser requests; proxy authenticates first, strips browser credentials, and adds the existing gateway secret to upstream request headers. The gateway secret never belongs in a browser header supplied by the user or in a public environment variable. Existing trusted external gateway header access remains supported.

Verification checklist after deployment:
1. Render `/healthz` returns healthy without credentials; `/api/rates` directly returns 401 without the gateway header.
2. Incognito Vercel home challenges with a browser login. Wrong password is rejected. Correct password opens the original app.
3. Authenticated `/backend-api/api/health` succeeds. Unauthenticated request is rejected. No gateway secret appears in browser request/response headers or JS bundles.
4. Confirm existing Firebase data, edit a test rate and restore it, refresh, run a representative drawing upload, download a quotation PDF. Test the largest expected drawing; platform proxy size and timeout constraints still apply.

## Verification limitations

Frontend regression tests run with Node's TypeScript stripping. Full dependency installation/build and real Vercel-to-Render rewrite behavior cannot be verified in this environment. Vercel production build and the above authenticated live tests are required before declaring deployment successful. Shared authentication is appropriate only for a small trusted internal group; individual access auditing/revocation requires a separate identity system.
