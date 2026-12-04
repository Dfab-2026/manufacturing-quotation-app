# V165 — Piping dimension recovery

Base: V164. Focus: native and model-assisted piping measurements and the existing engineering review form.

- Expanded explicit pipe length, width, cut/developed length, wall and diameter annotation recognition; support suffix notation, common units and symmetric tolerances.
- OpenAI: request separate envelope, tube cut length and same-section diameter evidence. Recover uniquely supported named visual dimensions if the redundant scalar/evidence entry is omitted; reject incompatible values and mismatched citations. Cache version bumped to avoid reusing older automatic extraction results. Gemini/Pilot also requests overall width separately.
- Preserve the original PDF and all manually confirmed values. Display overall envelope width separately from OD, and label straight single-tube dimensional estimates as predicted. No envelope-to-cut-length or flange-to-OD substitution for complex fittings or assemblies.
- Propagate final recovered wall thickness into the Drawing/review model; keep existing conflict guards and material/process costing rules.
- No Firebase changes, migrations, API keys or new environment variables.

Validation: 195 frontend regression tests passed; 84 targeted backend tests passed, 2 optional real-drawing tests skipped. TypeScript calculation module check passed. Native PDF fixture passed both initial and selected-category Analyze endpoints. The full production build is unverified because offline npm installation lacks undici-types. Actual customer drawings and live provider results have not been tested. Use a fresh analysis/reanalysis; old saved engineer reviews are preserved.
