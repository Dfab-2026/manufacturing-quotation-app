# V149 material weight repair
- Preserve independent CAD mass when only stock dimensions conflict. Use a provisional finished-mass lower bound for qualifying single-material parts when purchasing geometry is absent or underestimates finished mass.
- Repair zero automatic kg quantities in new, active and restored batch workspaces; retain existing rate and row identity. Manual quantities, multi-material BOMs, assemblies with unresolved component masses, and non-complete manufacturing scopes are protected.
- Prevent an old automatic zero from overwriting a newly available quantity.
- Net weight is not guaranteed purchased stock weight. Confirm stock allowance before manufacturing; unresolved inputs and valid price warnings remain.
- Frontend regression tests: 148 passed; changed helper strict TypeScript and page syntax checks run. Backend unchanged. Full browser, production build and live Firebase not verified. Screenshot source CAD not supplied; regression uses 5.684 kg synthetic data.
