# V132 extraction correction

Run the existing START_APP.ps1. Preserve backend/frontend environment files. No database migration. Re-upload the original drawing and use force reanalysis if a saved review is reused. Existing history is not deleted. The extraction cache version is updated.

The vector recovery engine detects straight vertical tube drawings with two matching end-liner callouts, nested dimension baselines, consistent scale and end-length arithmetic. It uses printed values, not pixel-derived dimensions. Unmatched drawings continue through existing engines. Local weight OCR uses Tesseract if on PATH, otherwise existing RapidOCR. The actual PDF test used Tesseract. Install Tesseract locally if the weight is not recovered; restart terminal and verify `tesseract --version`. No additional paid API is required for this specific vector recovery. Existing OpenAI configuration remains optional for other drawings.

PID 15996 test: overall 1493 ±1, tube cut length 1450, OD 101.6, two 21.5 end liners, 7.67 kg assembly mass, AISI 316, PID 15996, release 2.01 (printed release field). Wall and ID remain unknown until approved tube specification is entered. Assembly mass is not tube purchasing mass. The review derives ID from entered wall thickness. Confirm liner MAKE/BUY, process rates and quantities before issuing quotation.

To repeat actual-file test in backend PowerShell: `$env:V132_TEST_DRAWING='C:\path\to\authorized-drawing.pdf'`; `python -m pytest tests/test_v132_tube.py -q`. Customer drawing is not bundled. Frontend: `node --experimental-strip-types --test tests/*.test.mjs`.

Limitations: targeted vector recovery, not universal CAD interpretation. Live cloud API, Firebase, full production build and browser verification are not performed. No new UI outside piping review fields.
