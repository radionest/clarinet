## ADDED Requirements

### Requirement: Confirm modal closes on route change

`OnRouteChange` SHALL close an open `ConfirmDelete` modal for any supported resource (`"patient"`, `"study"`, `"record"`, `"record-user"`, `"record-restart"`) and any open `FailRecordPrompt` on non-redirecting route transitions, setting `modal_open` to `False` and `modal_content` to `store.NoModal` together. When closing `FailRecordPrompt` on route change, `fail_reason` MUST also be reset to `""`. Explicit `CloseModal` (Cancel button) MUST continue to close the modal without any API request.

#### Scenario: Confirm modal closes when navigating to another record

- **WHEN** a `ConfirmDelete(resource, "200")` modal is open on `RecordDetail("200")` for any supported `resource` and `OnRouteChange` navigates to `RecordDetail("100")`
- **THEN** `modal_open` becomes `False`
- **AND** `modal_content` becomes `store.NoModal`

#### Scenario: Restart confirm closes when navigating back to records list

- **WHEN** `ConfirmDelete("record-restart", "200")` is open on `RecordDetail("200")` and `OnRouteChange` navigates to `Records` (`/records`)
- **THEN** `modal_open` is `False` and `modal_content` is `store.NoModal`
- **AND** the mounted page becomes the records list page

#### Scenario: Confirm after route change performs no action

- **WHEN** a confirm modal was closed by `OnRouteChange` and `ConfirmModalAction` is dispatched afterwards
- **THEN** no delete, unassign, or restart message is dispatched and no network request is started
- **AND** `modal_open` remains `False`

#### Scenario: Fail prompt closes and resets reason on route change

- **WHEN** a `FailRecordPrompt("200")` modal is open with non-empty `fail_reason` and `OnRouteChange` navigates to another non-redirecting route
- **THEN** `modal_open` is `False`, `modal_content` is `store.NoModal`, and `fail_reason` is `""`

#### Scenario: Cancel closes without request

- **WHEN** `CloseModal` is dispatched while a confirm or fail modal is open
- **THEN** `modal_open` is `False`, `modal_content` is `store.NoModal`, and `fail_reason` is `""`
- **AND** no delete, unassign, restart, or fail API request is triggered

### Requirement: Modal confirm ignores actions when no modal is open

`ConfirmModalAction` SHALL execute a confirm branch only when `model.modal_open` is `True` and `model.modal_content` matches that branch. When `modal_open` is `False` (even if `modal_content` holds a stale `ConfirmDelete`) or content does not match an executable branch, it MUST return `#(model, effect.none())` and MUST NOT dispatch page or root action messages.

#### Scenario: Closed modal with stale confirm content is inert

- **WHEN** `modal_open` is `False` and `modal_content` is `ConfirmDelete("record-restart", "200")` (or any other `ConfirmDelete` variant) and `ConfirmModalAction` is dispatched
- **THEN** no messages are dispatched from the effect and no page update runs
- **AND** the returned model and effect cause no side effects

### Requirement: Row Restart requests confirmation without side effects

The Restart button on `/records` SHALL dispatch `list.RequestRestart(record_id)` and SHALL NOT restart directly. `list.update` for `RequestRestart(record_id)` MUST return `OutMsg` `[shared.OpenDeleteConfirm("record-restart", record_id)]` with `effect.none()` and MUST NOT emit `shared.SetLoading(True)` or call `records.restart_record`.

#### Scenario: Row Restart opens confirm without network or loading

- **WHEN** `list.RequestRestart("42")` is handled on the records list page
- **THEN** the returned `OutMsg` list is exactly `[shared.OpenDeleteConfirm("record-restart", "42")]`
- **AND** no `SetLoading(True)` is emitted and no restart HTTP request runs

#### Scenario: Cancelling row Restart makes no API call

- **WHEN** the user cancels the `"record-restart"` modal opened from `/records`
- **THEN** `CloseModal` closes the modal without dispatching `ConfirmRestartRecord` or any API call

### Requirement: Confirmed Restart runs for the stored id from shared root path

Confirming `ConfirmDelete("record-restart", id)` with `modal_open == True` SHALL synchronously close the modal (`modal_open: False`, `modal_content: store.NoModal`) and dispatch `store.ConfirmRestartRecord(id)` through `dispatch_msg` for the id stored in the modal, regardless of `model.page`. Root `store.ConfirmRestartRecord(record_id)` SHALL set `loading` to `True` and call `records.restart_record(record_id)` once, emitting `store.RestartRecordResult(result)` on completion. A repeated `ConfirmModalAction` after the modal closed MUST be a no-op. `execute.RequestRestart` SHALL continue to open `ConfirmDelete("record-restart", model.record_id)` with the existing `"Restart"` label.

#### Scenario: Confirm from records list uses stored modal id

- **WHEN** `model.page` is the records list page, `modal_open` is `True`, and `modal_content` is `ConfirmDelete("record-restart", "200")` and `ConfirmModalAction` is dispatched
- **THEN** the returned model has `modal_open == False` and `modal_content == store.NoModal`
- **AND** executing the returned effect dispatches exactly `[store.ConfirmRestartRecord("200")]`

#### Scenario: Confirm on another mounted execute page still targets modal id

- **WHEN** `model.page` is `RecordExecutePage` for `"100"`, the open modal holds `ConfirmDelete("record-restart", "200")`, and `ConfirmModalAction` is dispatched
- **THEN** executing the returned effect dispatches exactly `[store.ConfirmRestartRecord("200")]` and not `"100"`

#### Scenario: Duplicate confirm after close dispatches nothing

- **WHEN** a first `ConfirmModalAction` closed the restart modal and a second `ConfirmModalAction` is sent on the resulting model
- **THEN** the second effect dispatches no messages and triggers no restart request

#### Scenario: Execute page RequestRestart opens the same modal

- **WHEN** `execute.RequestRestart` is handled on an execute model for record `"42"`
- **THEN** `OutMsg` is `[shared.OpenDeleteConfirm("record-restart", "42")]`
- **AND** the rendered modal for `ConfirmDelete("record-restart", "42")` shows `"Restart Record"` and a confirm button labelled `"Restart"` (not `"Delete"`) and mentions `"42"`

### Requirement: Restart result handling is independent of mounted page

`store.RestartRecordResult(Ok(record))` SHALL be handled in root `update_inner` regardless of `model.page` by setting `loading` to `False`, caching and upserting the record in `cache` and buckets via `apply_out_msgs` (`shared.CacheRecord`), showing the localized `i18n.RecordsMsgRestarted` success toast, and invalidating record buckets and filter options. `store.RestartRecordResult(Error(err))` SHALL use `handle_api_error` with fallback `i18n.RecordsMsgRestartFailed`, setting `loading` to `False` and `error` for non-Auth errors and performing the existing AuthError logout/login flow for `AuthError`.

#### Scenario: Success updates cache and toast away from origin page

- **WHEN** `store.RestartRecordResult(Ok(record))` (with `record.id == Some(42)`) arrives while `loading` is `True` and the user is on a different page (list or another record)
- **THEN** `loading` becomes `False` and `success_message` equals `i18n.translate(model.locale, i18n.RecordsMsgRestarted)`
- **AND** `dict.get(new_model.cache.records, "42")` equals `Ok(record)` (`dict.get` returns `Result` in this Gleam stdlib) and bucket/filter invalidation messages are part of the effect

#### Scenario: Non-Auth error resets loading and shows localized error

- **WHEN** `store.RestartRecordResult(Error(types.ServerError(500, "boom")))` arrives while `loading` is `True` on any page
- **THEN** `loading` becomes `False` and `error` equals `Some(i18n.translate(model.locale, i18n.RecordsMsgRestartFailed))`
