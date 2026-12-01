# V131 — targeted review, autosave and History repair

Base: V130. Review hides Description and Drawing class / format only; those fields remain in the internal record for extraction, classification and exports. Weight edits now update working data on change. Reviewed stock fields are carried into both canonical engineering data and manual review overrides. Original extraction evidence remains available.

Local workspace autosaves use an ordered IndexedDB transaction as soon as committed state changes; Firebase workspace updates keep the existing coalesced queue. Current totals are used for saved snapshots, PDF history and batch selection. Older calculation responses cannot override newer edits through the guarded paths.

End Process archives the source and reviewed state in local History before clearing the active workspace. Ended records are not automatically restored via the ongoing shortcut, browser navigation or workspace fallback. Explicit History Continue remains available. Existing cloud draft IDs are reused when the saved batch shape matches; completed records cannot be overwritten through this mechanism. Local-only records support Rename and Delete without requesting nonexistent server IDs. Completed downloads now save source snapshots for future revisions. Older records without saved source/details can still have limited restoration. Removing the final uploaded source retains its existing discard behavior.

Existing supported formats use the same reviewed-data quotation pipeline. Formats without reliable parsing require manual engineering/category/quantity/rate review. Batch quotation generation checks pending quantities and rates for every drawing. No claims of universal automatic CAD parsing are made.

Run both updated frontend and backend together with existing environment files. No database schema migration or new API key required. Local-only history is on the current browser/device, and cloud archival may remain pending when Firebase is unavailable. The local archive can be reopened and saved again after recovery. Production browser/build verification is required before deployment.

Validation: 88 frontend tests (including source-level regression checks), 31 selected backend tests passed, 1 optional customer STEP test skipped, TS/TSX transpilation and Python syntax passed. Full release build attempted but npm offline cache lacked undici-types 6.21.0, so build, dependency audit, full TypeScript checking and browser tests were not completed. No live Firebase/OpenAI calls were made. Test-generated SQLite database is excluded.
