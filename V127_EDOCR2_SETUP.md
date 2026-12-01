# V127 — optional local engineering OCR integration

This release extends the existing V126 website. Existing native PDF/OCR, AI, Firebase, quotation history, and costing routes are retained. eDOCr2 adds independent engineering OCR candidates, not confirmed dimensions. It does not automatically select stock, associate all physical features, infer wall thickness, or certify quotes. No OCR API key is needed for this worker. Existing cloud AI providers may still charge when enabled.

## Setup (recommended on a sufficiently resourced Linux/WSL backend)

The original eDOCr2 installation guide uses Python 3.11 and Tesseract with TensorFlow. Keep that environment separate from the existing Python 3.12 application backend. On Windows, use WSL for both backend and worker if native installation fails. A Windows backend cannot directly execute a Linux Python path. Do not overwrite the existing `.env`, database, or saved quotations.

1. Follow https://github.com/javvi51/edocr2/blob/main/docs/install.md in a separate environment. Clone https://github.com/javvi51/edocr2 and install its requirements, including system Tesseract dependencies. Download the recognizer weights from https://github.com/javvi51/edocr2/releases into `edocr2/models/`. The worker expects `recognizer_dimensions_2.keras` and `recognizer_gdts.keras`. The upstream Detector may also download its default detector weights on first use. Review model and dependency licenses and record the upstream commit and model hashes before production use.
2. Verify the upstream example `python test_drawing.py` from the repository directory before enabling this integration. The sample uses TensorFlow and can require substantial RAM. The worker defaults to CPU, not GPU. Do not deploy it to a small serverless function or a 512 MB instance.
3. Add the following to your existing `backend/.env` (absolute paths on the machine hosting the backend):

```
EDOCR2_ENABLED=true
EDOCR2_PYTHON=/absolute/path/to/edocr2-env/bin/python
EDOCR2_REPO=/absolute/path/to/edocr2
EDOCR2_MODELS=/absolute/path/to/edocr2/edocr2/models
EDOCR2_MAX_PAGES=3
EDOCR2_DPI=300
EDOCR2_TIMEOUT_SECONDS=180
```

For a native Windows installation, use the environment's `python.exe` and Windows paths. Use the existing project startup instructions for frontend/backend. For local-only processing keep `ALLOW_EXTERNAL_AI_FOR_DRAWINGS=false`; eDOCr2 still runs, while existing cloud AI processing stays disabled.

4. Open New Quotation and upload an authorized PDF. Click Analyze. No manual crops are required. On fresh PDF analyses the backend renders up to the configured page limit, invokes eDOCr2 in an isolated subprocess and records the result under `ai_raw.edocr2_evidence`. The Settings extraction report displays provider status and expandable candidate evidence. Existing approved reviews are never overwritten by the new OCR pass. Where cloud AI is already authorized, candidates are supplied as untrusted supplementary context to existing providers; they must be reviewed against the PDF. For multi-page files above the configured limit, status is partial. Use a long-running backend with adequate request timeout. No change to deployed configuration has been performed.

## Safety and limitations

- Optional and disabled by default; enable after installing the upstream environment.
- Local OCR does not guarantee raw material estimation, feature association, or accurate BOM quantities. No candidate is directly inserted into approved costing dimensions.
- Local subprocess concurrency is bounded to one per backend process, and rendering and timeout limits are configurable. Production deployment should use restricted worker containers and resource quotas; this adapter is not an OS security sandbox.
- Upstream models and dependencies are not bundled. Network access was unavailable in the authoring environment. The real eDOCr2 runtime and accuracy have not been verified. Adapter tests simulate its JSON output while using actual PDF rendering. See test results below.
- The original project already has cloud API configuration. No credentials are added by this update. Enable cloud providers only when customer authorization and usage budgets allow.

## Verification

Run from `backend`: `python -m pytest -q tests/test_v127_edocr2.py` and `python -m compileall -q app tools`. The adapter tests cover disabled/missing configuration, rendering, partial results, timeout, malformed worker response and removal of application API secrets from the worker environment. Full frontend build and existing integration tests require installed dependencies and configured services.

Recorded release checks: 58 selected backend tests passed (including the six new adapter tests, existing OpenAI, Pilot, positioned fields, PDF provider and native callout tests). Python compilation passed. Frontend build attempt timed out during dependency installation; TypeScript compiler was not installed, so type checking and full frontend build are unverified. No live inference or deployment was performed.
