## Context

Modal state lives in `store.Model` as two fields, `modal_open: Bool` and `modal_content: ModalContent`, plus `fail_reason: String` for fail prompts. `main.update_inner` handles `store.OnRouteChange` and `store.ConfirmModalAction`. Today `should_close_modal` only covers `was_preloading` and `store.CreateRecord(_)`, leaving `ConfirmDelete` and `FailRecordPrompt` open across route changes. `ConfirmModalAction` matches only on `model.modal_content` and ignores `model.modal_open`, so a stale `modal_content` left behind by `delegate_preload` (which can set `modal_open: False` without clearing `modal_content`, `main.gleam` preload delegation) can still execute.

Restart on `/records` (`pages/records/list.gleam`) currently calls `records.restart_record` directly from a `Restart(record_id)` message with no confirmation, while `pages/records/execute.gleam` already opens `ConfirmDelete("record-restart", model.record_id)` via `RequestRestart` and then handled `execute.Restart` page-locally.

All decisions below were **Approved by operator in task brief** and are binding.

## Goals / Non-Goals

**Goals:**

- Prevent stale confirm/fail modals from surviving navigation and acting on the wrong target (#840).
- Prevent `ConfirmModalAction` from acting when the modal is closed, even if `modal_content` is stale (#840).
- Make row Restart on `/records` open the existing `"record-restart"` confirmation without side effects (#841).
- Execute a confirmed Restart once, by the modal's stored `record_id`, from a single root-level path whose result handling updates cache/buckets and toasts independently of the currently mounted page (#841).

**Non-Goals:**

- Backend/Python, cookie, `gleam_formosh`, dependency or lockfile changes (scope of #654 and separate PRs).
- View changes for `model.loading`, rewriting `FailRecordResult` cache refresh, adding a global guard in `ConfirmFailRecord`, refactoring `delegate_preload` itself, or changing `redirect_to`, `url.replace_route`, `router`, or filter/sort sync.
- Esc/backdrop closing or changing the `"record-restart"` modal text, labels, or i18n keys.
- Converting `ConfirmDelete(resource, id)` into a typed ADT.
- Adding new `FetchBucketMsg` calls or changing `Stale` bucket refetch semantics.

## Decisions

### D-1: Close confirm and fail prompts on route change (#840)

Approved by operator in task brief.

In `store.OnRouteChange`, include `store.ConfirmDelete(_, _)` and `store.FailRecordPrompt(_)` alongside `was_preloading` and `store.CreateRecord(_)` in `should_close_modal`. When `should_close_modal` is `True`, set `modal_open: False`, `modal_content: store.NoModal`, and `fail_reason: ""` together; otherwise preserve all three model values. Update the stale comment claiming `ConfirmDelete` / `FailRecordPrompt` are stateless markers.

- Alternative rejected: leave `ConfirmDelete` open across record-to-record or list transitions — rejected because `ConfirmDelete` stores the target `id` and page-local branches would act on a different mounted page.

### D-2: Guard `ConfirmModalAction` on `modal_open` and matching content (#840)

Approved by operator in task brief.

Execute `ConfirmModalAction` branches only when `model.modal_open == True` and `model.modal_content` matches that branch. Otherwise return `#(model, effect.none())` with no page messages and no side effects. `ConfirmModalAction` does not close `FailRecordPrompt` via a generic fallback; its only mutation is closing the modal when a matched confirm branch runs.

- Alternative rejected: refactor `delegate_preload` so it always clears `modal_content` — rejected for this PR to keep scope minimal; the `ConfirmModalAction` guard closes the exploit path directly.

### D-3: Keep Delete/Unassign page-local (#840)

Approved by operator in task brief.

`ConfirmDelete` branches for `"patient"`, `"study"`, `"record"`, and `"record-user"` continue dispatching `store.PatientDetailMsg(patient_detail.Delete)`, `store.StudyDetailMsg(study_detail.Delete)`, `store.RecordExecuteMsg(record_execute.Delete)`, and `store.RecordExecuteMsg(record_execute.UnassignUser)`. D-1 guarantees their target page cannot be swapped underneath an open confirm via `OnRouteChange`, while their existing side effects (`Navigate(back_target)`, `ReloadPatients`/`Navigate(Patients)`, `ReloadStudies`/`Navigate(Studies)`, `int.parse` in unassign, and the 409 subtree `inwork` message) remain untouched.

- Alternative rejected: root-level Delete/Unassign rewrite with id parameters in page messages — rejected as unnecessary scope creep with higher regression risk to existing navigation and error handling.

### D-4: Root-level restart-by-id with explicit `id` (#841, Option A)

Approved by operator in task brief.

Add to `store.Msg`: `ConfirmRestartRecord(record_id: String)` and `RestartRecordResult(Result(Record, ApiError))`.

In `ConfirmModalAction`, when `modal_open == True`, branch `store.ConfirmDelete("record-restart", id)` returns a closed model (`modal_open: False`, `modal_content: store.NoModal`) and effect `dispatch_msg(store.ConfirmRestartRecord(id))` using the modal's stored `id`. Using `dispatch_msg` (`effect.from`) closes the modal synchronously so a second `ConfirmModalAction` is a no-op, and lets unit tests observe `[store.ConfirmRestartRecord(id)]` via `effect.perform` without network access.

In `update_inner` (independent of `model.page`):

- `store.ConfirmRestartRecord(record_id)` returns `#(store.set_loading(model, True), eff)` where `eff` uses `effect.from` + `records.restart_record(record_id)` + `promise.tap(fn(result) { dispatch(store.RestartRecordResult(result)) })`.
- `store.RestartRecordResult(Ok(record))` delegates to `apply_out_msgs(model, [shared.SetLoading(False), shared.CacheRecord(record), shared.ShowSuccess(i18n.translate(model.locale, i18n.RecordsMsgRestarted)), shared.InvalidateAllRecordBuckets])`. `apply_out_msgs` handles `CacheRecord` via `cache.put_record |> cache.upsert_record_in_buckets` and dispatches bucket and filter-option invalidation.
- `store.RestartRecordResult(Error(err))` delegates to `handle_api_error(model, err, i18n.translate(model.locale, i18n.RecordsMsgRestartFailed))`.

- Alternative rejected: pass `id` in `RecordExecuteMsg(Restart)` — rejected because it still delegates to the mounted execute page and fails when `model.page` is the records list or a different record.
- Alternative rejected (Option B): a separate `"record-list-restart"` key routed to `RecordsListMsg` — rejected because it duplicates two restart execution paths and leaves results tied to list-page lifetime instead of one shared root path.
- Alternative rejected: copy root `FailRecordResult(Ok)` — rejected because `FailRecordResult` only calls `cache.put_record` plus `cache.LoadRecords`, which is a no-op in `cache.gleam`, and hardcodes an unlocalized English toast.

### D-5: Records list opens restart confirmation (#841)

Approved by operator in task brief.

Add `RequestRestart(record_id: String)` to `pages/records/list.gleam` `Msg` returning `#(model, effect.none(), [shared.OpenDeleteConfirm("record-restart", record_id)])`. In `actions_cell`, bind the Restart button (`btn btn-sm btn-warning`, label `shared.translate(i18n.BtnRestart)`) to `event.on_click(RequestRestart(record_id_str))`. Remove `Restart` and `RestartResult` from `list.Msg` and `list.update` after verifying no references remain. Keep `RequestFail` unchanged.

### D-6: Execute page uses the same root restart path (#841)

Approved by operator in task brief.

Keep `execute.RequestRestart` and its button binding unchanged (it already emits `shared.OpenDeleteConfirm("record-restart", model.record_id)`). Remove `execute.Restart` and `execute.RestartResult` and their `update` arms after verifying no references remain. Existing test `execute_request_restart_opens_confirm_test` in `test/unassign_user_test.gleam` must pass unchanged. Consequence: execute-page restart toasts now come from `i18n.RecordsMsgRestarted` / `i18n.RecordsMsgRestartFailed` (same English success text, localized instead of hardcoded).

## Risks / Trade-offs

- **Stale bucket semantics:** `InvalidateAllRecordBucketsMsg` (`cache.gleam`) marks buckets `Stale` rather than refetching immediately; visible refresh happens on SSE debounce or subsequent mount/fetch, and `upsert_record_in_buckets` updates a row in place while a later refetch drops rows that no longer match active filters. This matches the existing list restart behavior and is not a regression.
- **Closing `FailRecordPrompt` on navigation:** closing on `OnRouteChange` discards a prompt opened for another record along with any typed `fail_reason` (`fail_reason: ""`). This is intentional: preserving the prompt across navigation risks failing a different record; an unsubmitted reason is local to the abandoned page context.
- **`OnRouteChange` guard redirects:** existing `redirect_to` branches build from the pre-navigation `model` and are out of scope; non-redirecting transitions are the protected path.

## Migration Plan

No migration, schema, or API compatibility change. Rollback is a plain `git revert` of the branch commits.

## Open Questions

None.
