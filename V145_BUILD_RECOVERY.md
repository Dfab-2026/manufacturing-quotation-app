# V145 — production build recovery (base V144)

## Verified cause and scope
V144's pinned dependency manifests are consistent: `npm ci --dry-run --offline --ignore-scripts --include=dev --no-audit --no-fund` exited 0. A fresh `npm ping --fetch-retries=0 --fetch-timeout=5000` failed with `EAI_AGAIN` / `getaddrinfo` for registry.npmjs.org. An actual `npm run build` attempt with network fetch enabled did not finish dependency retrieval within the test timeout. An offline `npm run build` exited 1 at release step 1/9 with `ENOTCACHED` for undici-types 6.21.0; an alternative cache contained that package but lacked TypeScript 5.9.3 and other pinned packages. These are package retrieval blockers, not demonstrated Next.js compilation errors. No dependency versions or lockfile integrity entries were changed.

## Changes
- Validate exact pinned root dependency versions in the committed lock and reject missing direct dependencies.
- Check every nonoptional locked package's installed metadata, key framework/compiler/CSS/runtime files, and the hashes of the installed and copied OCCT CAD assets before reusing an install.
- Repair partial or stale installs with `npm ci` using the committed lockfile, preferring valid cached packages, with limited fetch retries. Report registry/cache diagnostics on failure. Preserve mandatory security audit, Next build and final TypeScript checks; no failure is silently accepted.
- Windows standard launchers use the same locked dependency check; failed installs stop startup instead of proceeding with a partially populated node_modules directory. PowerShell and CMD runtime execution were not available in this Linux test environment.
- Added regression tests for exact-version drift, missing executable repair, and stale CAD asset repair. Installation-repair tests use isolated simulated npm installations, not actual network downloads.

## Test results
- Full frontend regression suite: 133 passed, 0 failed (Node 22.16.0).
- All 26 application TypeScript/TSX files: no syntax errors using available TypeScript 5.8.3 transpilation. This is NOT a full semantic TypeScript check with the locked dependencies.
- Release script syntax checks: passed.
- npm lockfile dry-run: passed; no actual installation implied.
- Full Next.js production build: BLOCKED at dependency retrieval. Security audit, full semantic typecheck, lint, browser and live Firebase verification remain outstanding. Backend unchanged; V144's backend result was 300 passed, 5 skipped, not rerun for V145.

## Windows verification
Extract into a new directory; preserve the existing frontend/backend .env settings and local data. Use Node.js 22 LTS. From the extracted project directory:

```powershell
cd frontend
node -v
npm -v
npm config get registry
npm ping
npm cache verify
npm run release:install
npm run build
```

If npm ping fails, resolve internet/DNS/approved corporate proxy access to the configured registry first. Do not disable TLS, npm audit, or type checks, and do not remove package-lock.json. If the network works but package installation or compilation fails, retain the first failing release stage and full npm/Next error. A successful build must report all nine release gates passed. For normal development, use START_APP.ps1 after dependency access is restored.

No new API keys, database migrations, gateway configuration changes, UI redesign, or application workflow changes. Existing V144 hosted private-gateway requirements and other outstanding release gates still apply. This is a build-recovery update, not a certified production build.
