# V159 — Direct browser access without application login

Based on V158. Removes browser Basic authentication. Only hosted access policy, frontend environment template and associated tests change. Existing backend, costing, database and UI remain unchanged.

## Vercel production environment

Keep existing settings, including FASTAPI_INTERNAL_URL=https://ai-quotation-api.onrender.com, REQUIRE_PRIVATE_GATEWAY=true, NEXT_PUBLIC_PRIVATE_GATEWAY=true, and QUOTATION_GATEWAY_SECRET (exact existing Render secret, server-only, minimum 32 characters). Add QUOTATION_PUBLIC_ACCESS=true. Remove QUOTATION_LOGIN_USERNAME and QUOTATION_LOGIN_PASSWORD if previously added. No password prompt is used. Without explicit public opt-in, trusted external gateway access is still required. Missing gateway secret fails closed.

WARNING: public access allows anyone who can reach the Vercel site to read or modify the application data and invoke extraction APIs through the frontend proxy. Render still requires the server-only secret but that is not end-user authentication. Use company-approved network or platform access controls if confidentiality is required. Never expose the secret as a NEXT_PUBLIC variable. Cross-origin browser mutation checks remain enabled but do not authenticate callers.

## Render

Keep the existing protected backend and Firebase credentials unchanged. No new environment variables or database migration needed. Deploy Vercel latest commit after saving production variables. Test from an incognito browser, verify the existing dashboard, Firebase data, rate edit and restore, sample upload and PDF export. Direct protected Render API requests without the secret should remain blocked. Full production build and actual hosting behavior require verification.
