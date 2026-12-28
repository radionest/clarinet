## Why

Confirm and fail prompts currently survive route changes, so a confirmation opened for one target can stay open after Back or navigation and act on the wrong page context (#840). On `/records`, the row Restart button also skips confirmation entirely and runs a page-local restart instead of sharing the confirmed Restart flow used by the record execute page (#841).

## What Changes

- Close `ConfirmDelete` and `FailRecordPrompt` modals on `OnRouteChange` together with their paired `modal_open` / `modal_content` state, and reset `fail_reason` when closing on route change.
- Guard `ConfirmModalAction` so branches execute only when `modal_open` is `True` and `modal_content` matches the branch; otherwise return the model unchanged (or closed for confirm-close semantics) with no page dispatch. Specifically, `ConfirmModalAction` is a no-op (`#(model, effect.none())`) whenever `modal_open` is `False` or the modal content does not match an executable branch.
- Keep patient/study/record delete and record-user unassign confirmations page-local (`PatientDetailMsg(Delete)`, `StudyDetailMsg(Delete)`, `RecordExecuteMsg(Delete)`, `RecordExecuteMsg(UnassignUser)`).
- Add root-level `store.ConfirmRestartRecord(record_id)` and `store.RestartRecordResult(Result(Record, ApiError))` messages. Confirming `"record-restart"` dispatches `ConfirmRestartRecord(id)` for the id stored in the modal via `dispatch_msg`, closing the modal synchronously so a duplicate confirm is inert.
- Handle confirmed restart and its result at root level in `main.gleam`, independent of `model.page`, updating cache and buckets via `apply_out_msgs` (`CacheRecord`, `SetLoading(False)`, `ShowSuccess` with `i18n.RecordsMsgRestarted`, `InvalidateAllRecordBuckets`) and routing errors through `handle_api_error` with `i18n.RecordsMsgRestartFailed`.
- Change the `/records` row Restart button to emit `list.RequestRestart(record_id)` which opens `shared.OpenDeleteConfirm("record-restart", record_id)` without network or loading side effects. Remove dead `Restart`/`RestartResult` variants from `pages/records/list.gleam` and `pages/records/execute.gleam` while keeping `execute.RequestRestart` unchanged.
- Intentional toast text unification on the execute page: success toast now uses `i18n.RecordsMsgRestarted` (same English text `"Record restarted successfully"` and Russian translation) and error toast uses `i18n.RecordsMsgRestartFailed` instead of hardcoded strings.

## Capabilities

### New Capabilities

- `ui-confirmation-modals`: route-bound lifetime and confirm guard for confirmation modals, and shared confirmed restart-by-id behavior across list and execute pages.

### Modified Capabilities

None — `openspec/specs/` has no UI confirmation-modal capability today.

## Impact

- Frontend Gleam source: `clarinet/frontend/src/main.gleam`, `clarinet/frontend/src/store.gleam`, `clarinet/frontend/src/pages/records/list.gleam`, `clarinet/frontend/src/pages/records/execute.gleam`.
- Frontend tests: new `clarinet/frontend/test/confirm_modal_test.gleam`, new `clarinet/frontend/test/dispatch_capture.gleam` and `clarinet/frontend/test/dispatch_capture.ffi.mjs`; existing tests continue to pass unmodified.
- Docs: `.claude/rules/frontend-page-contract.md`, `CHANGELOG.md`, and this OpenSpec change folder (`openspec/changes/ui-confirm-target-safety/`).
- No backend, API, DB schema, RBAC, dependency or lockfile change.

## Non-Goals

- No backend/Python, cookie (`clarinet_storage_path_client`, session cookie, `_scope_cookie_name`), `gleam_formosh`, `gleam.toml`, `manifest.toml`, `uv.lock`, or `pyproject.toml` changes (scope of #654 and separate PRs).
- No `model.loading` view changes (no button/spinner reads it today), no `FailRecordResult` cache-refresh rewrite, no global guard in `ConfirmFailRecord`, no `delegate_preload` refactor beyond the D-2 guard protection, and no `redirect_to`, `url.replace_route`, `router`, or filter/sort sync changes.
- No Esc/backdrop close behavior and no text, label, or i18n-key changes for the `"record-restart"` modal.
- No refactor of stringly typed `ConfirmDelete(resource: String, id: String)` into a typed ADT.
- No new `FetchBucketMsg` calls beyond the existing invalidation/`CacheRecord` behavior: `InvalidateAllRecordBucketsMsg` marks buckets `Stale` (refetch on SSE debounce or next mount/fetch), and `upsert_record_in_buckets` updates a row in place while a bucket refetch later removes records that no longer match the active filter.
