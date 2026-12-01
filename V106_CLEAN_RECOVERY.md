# V106 Clean Recovery

Base: last confirmed STEP-working v103.

Applied intentionally:
- v101 backend review extraction logic already present in base.
- v104 native PDF callout recovery in backend/app/main.py.
- v105 forward-only IndexedDB draft database fix in frontend/app/page.tsx.
- PDF native extraction regression test.
- IndexedDB regression test.

Not carried over: any unrelated mixed local working-tree changes.

Verification:
- Backend: 105 passed, 1 skipped.
- Customer STEP geometry acceptance: passed with PID#15948 STEP.
- Release policy: 16/16 passed.
- Drawing locator: 14/14 passed.
- API routing: 6/6 passed.
- IndexedDB regression: 2/2 passed.
