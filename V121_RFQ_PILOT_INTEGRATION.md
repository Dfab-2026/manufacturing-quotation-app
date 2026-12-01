# v121 — RFQ Pilot vision integration

## Scope

This release integrates the image-first approach from the standalone RFQ Pilot Web v1 into the existing v120 application's `POST /api/analyze` route. It uses the same Gemini Developer API, not an additional hosted service, separate AI process, or newly trained model. The RFQ Pilot image preprocessing is retained exactly for supported page sizes: 200 DPI rendering, RGB, unsharp mask (radius 1, percent 150, threshold 3), contrast 1.2, brightness 1.1, PNG transport. The estimator instructions are adapted from the standalone web application's prompt to the existing engineering JSON schema and evidence requirements; the standalone prompt/schema and report are not reproduced verbatim. The existing native/OCR and Gemini/Groq merge, material formulas, rate master, drawing review and persistence are retained. No desktop GUI code or external third-party repository code is copied.

## Install

Stop both servers. Back up the existing folder. Apply the update patch over v120 (replace matching files). Keep the existing `.env`, dependencies, Firebase credential file, local storage, workspace data and rate master. The full source archive is an alternative for a clean checkout, not a replacement for live data.

In the existing backend `.env` use the same working key and exact model as RFQ Pilot Web. The existing app uses `GEMINI_API_KEY`; Pilot may use `GOOGLE_API_KEY`. Do not expose either value. Ensure `ENABLE_GEMINI=true` and, only with company authorization, `ALLOW_EXTERNAL_AI_FOR_DRAWINGS=true`. Set `GEMINI_MODEL` to the model that worked in Pilot, or leave it blank for discovery. Explicit `GEMINI_ADVANCED_MODEL` remains supported. `GEMINI_DRAWING_MODE=pilot` is the default, even if omitted; `native` is an optional rollback for PDF input. Other OCR and provider settings are unchanged.

Restart the backend, then run Settings > Gemini provider connection test (synthetic drawing). Reanalyze an authorized sample drawing. Compare the review fields with the working Pilot results. The API's `ai_raw.provider_runs` records Gemini `input_mode` as `pilot_images` or `native_pdf`, plus the actual model and status; all AI values remain subject to existing review and evidence validation.

## Resource and fallback limits

Up to three pages by default are rendered individually, bounded to 14 megapixels per page. `AI_MAX_PAGES` can set the limit within 1–10, but higher values consume more memory. The encoded visual request has an 18-million-character budget. Larger/multi-page PDF requests use the complete original PDF if it fits the existing 12 MiB native limit; otherwise the provider reports that the document must be split. There is no silent page truncation. Multi-frame images require conversion to PDF. Corrupt or encrypted input is not sent. Approved engineer reviews are retained; PDF/image extraction caches from previous semantic versions are refreshed. STEP cache/version and geometry implementation are unchanged. Model discovery attempts stable Flash and Flash-Lite before additional variants. API failures still result in local/OCR fallback and review-required values. External processing requires the existing opt-in setting.

## Verification

- Backend pytest: 216 passed, 1 failed. Failure `test_manual_rfq.py::test_exact_history_no_fuzzy` requires the absent private historical quotation reference. The previously supplied STEP acceptance file was included in the test run, not bundled in the release.
- New integration tests: 8 passed, including pixel parity with the Pilot preprocessing, orientation, page coverage, size limits, permission check, model selection, malformed file rejection, and raster-only PDF upload with mocked Gemini response mapped into the existing engineering review.
- Frontend Node regression tests: 57 passed. No frontend source changes or dependency changes.
- Python compilation passed. ZIP files verified.
- Live Gemini / Firebase, real engineering accuracy and full Next.js production build not verified here. Do not interpret mocked response tests as proof of drawing recognition accuracy. The exact successful model from the user's Pilot run was not provided. Gemini availability and evidence differences may affect results. No new paid API or packages required by this change.
