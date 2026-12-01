# V126 — History quota handling

Based on V125. Only frontend history reads, history status messaging and Turbopack root configuration changed. Both lockfiles retained. Concurrent history reads share one request; HTTP 429/503 honors Retry-After (60-second default). Retry refresh or reopen History after cooldown. Existing local records remain visible with explicit incomplete-history notice; no fabricated cloud records or successful writes. This does not reset Firebase quotas. Preserve existing environment files, credentials, browser profile and backend local storage/cache directories. Do not clear site data while drafts are unsynced.

Validation: 71 frontend tests passed; standalone strict TypeScript check for historyRefresh and Node configuration syntax passed. Full production build and live cloud verification not performed (dependencies/credentials unavailable).
