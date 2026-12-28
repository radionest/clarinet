// Tests for issue #840: confirm and fail-prompt modals close on route change,
// and ConfirmModalAction is inert unless a matching modal is actually open.
import api/models
import api/types
import cache
import clarinet_frontend/i18n
import dispatch_capture as effect_capture
import gleam/dict
import gleam/dynamic
import gleam/list
import gleam/option.{None, Some}
import gleam/string
import gleeunit/should
import lustre/effect.{type Effect}
import lustre/element
import main
import pages/records/execute
import pages/records/list as records_list
import router
import shared
import store

fn make_admin() -> models.User {
  models.User(
    id: "u1",
    email: "admin@example.com",
    is_active: True,
    is_superuser: True,
    is_verified: True,
    role_names: ["admin"],
    capabilities: [],
  )
}

fn admin_model(route: router.Route) -> store.Model {
  store.Model(
    ..store.init(),
    user: Some(make_admin()),
    checking_session: False,
    route: route,
  )
}

fn perform_and_collect(eff: Effect(store.Msg)) -> List(store.Msg) {
  effect_capture.reset()
  effect.perform(
    eff,
    effect_capture.push,
    fn(_, _) { Nil },
    fn(_) { Nil },
    fn() { dynamic.string("") },
    fn(_, _) { Nil },
    fn(_, _) { Nil },
    fn(_) { Nil },
  )
  effect_capture.take_all()
}

/// A mounted record-detail model for "200" (page initialised, no effect run).
fn routed_record_model() -> store.Model {
  let #(routed, _eff) =
    main.update(
      admin_model(router.RecordDetail("200")),
      store.OnRouteChange(router.RecordDetail("200")),
    )
  routed
}

pub fn route_change_closes_confirm_for_every_resource_test() {
  let routed = routed_record_model()
  list.each(
    ["patient", "study", "record", "record-user", "record-restart"],
    fn(resource) {
      let model =
        store.Model(
          ..routed,
          modal_open: True,
          modal_content: store.ConfirmDelete(resource, "200"),
        )
      let #(new_model, _eff) =
        main.update(model, store.OnRouteChange(router.RecordDetail("100")))
      new_model.modal_open |> should.equal(False)
      new_model.modal_content |> should.equal(store.NoModal)
    },
  )
}

pub fn back_to_records_list_closes_restart_confirm_test() {
  let model =
    store.Model(
      ..routed_record_model(),
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(new_model, _eff) =
    main.update(model, store.OnRouteChange(router.Records(dict.new())))
  new_model.modal_open |> should.equal(False)
  new_model.modal_content |> should.equal(store.NoModal)
  let is_records_list = case new_model.page {
    store.RecordsListPage(_) -> True
    _ -> False
  }
  is_records_list |> should.equal(True)
}

pub fn confirm_after_route_change_does_not_act_or_dispatch_test() {
  let routed = routed_record_model()
  let open_model =
    store.Model(
      ..routed,
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(closed_model, _route_eff) =
    main.update(open_model, store.OnRouteChange(router.RecordDetail("100")))
  let #(new_model, eff) = main.update(closed_model, store.ConfirmModalAction)
  perform_and_collect(eff) |> should.equal([])
  new_model.modal_open |> should.equal(False)
  new_model.modal_content |> should.equal(store.NoModal)
}

pub fn closed_modal_with_stale_confirm_content_is_inert_test() {
  let model =
    store.Model(
      ..routed_record_model(),
      modal_open: False,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(new_model, eff) = main.update(model, store.ConfirmModalAction)
  perform_and_collect(eff) |> should.equal([])
  new_model.modal_open |> should.equal(False)
  new_model.modal_content
  |> should.equal(store.ConfirmDelete("record-restart", "200"))
}

pub fn route_change_closes_fail_prompt_and_resets_reason_test() {
  let routed = routed_record_model()
  list.each([router.RecordDetail("100"), router.Home], fn(target_route) {
    let model =
      store.Model(
        ..routed,
        modal_open: True,
        modal_content: store.FailRecordPrompt("200"),
        fail_reason: "some text",
      )
    let #(new_model, _eff) =
      main.update(model, store.OnRouteChange(target_route))
    new_model.modal_open |> should.equal(False)
    new_model.modal_content |> should.equal(store.NoModal)
    new_model.fail_reason |> should.equal("")
  })
}

pub fn close_modal_still_resets_state_test() {
  let base = routed_record_model()
  let confirm_model =
    store.Model(
      ..base,
      modal_open: True,
      modal_content: store.ConfirmDelete("record", "200"),
      fail_reason: "stale",
    )
  let #(closed_confirm, confirm_eff) =
    main.update(confirm_model, store.CloseModal)
  closed_confirm.modal_open |> should.equal(False)
  closed_confirm.modal_content |> should.equal(store.NoModal)
  closed_confirm.fail_reason |> should.equal("")
  perform_and_collect(confirm_eff) |> should.equal([])

  let fail_model =
    store.Model(
      ..base,
      modal_open: True,
      modal_content: store.FailRecordPrompt("200"),
      fail_reason: "some text",
    )
  let #(closed_fail, fail_eff) = main.update(fail_model, store.CloseModal)
  closed_fail.modal_open |> should.equal(False)
  closed_fail.modal_content |> should.equal(store.NoModal)
  closed_fail.fail_reason |> should.equal("")
  perform_and_collect(fail_eff) |> should.equal([])
}

fn make_shared() -> shared.Shared {
  shared.Shared(
    user: None,
    route: router.Home,
    previous_route: None,
    project_name: "",
    project_title: "",
    project_description: "",
    cache: cache.init(),
    viewers: [],
    anon_per_study: False,
    dicomweb_backend: "builtin",
    registration_enabled: False,
    translate: fn(_) { "translated" },
    locale: i18n.En,
  )
}

fn make_record() -> models.Record {
  models.Record(
    id: Some(42),
    context_info: None,
    context_info_html: None,
    status: types.Pending,
    study_uid: None,
    series_uid: None,
    record_type_name: "test_type",
    user_id: None,
    patient_id: "P001",
    parent_record_id: None,
    study_anon_uid: None,
    series_anon_uid: None,
    viewer_study_uids: None,
    viewer_series_uids: None,
    clarinet_storage_path: None,
    files: None,
    file_checksums: None,
    file_links: None,
    patient: None,
    study: None,
    series: None,
    record_type: None,
    data: None,
    created_at: None,
    changed_at: None,
    started_at: None,
    finished_at: None,
    radiant: None,
    display_anon_id: None,
    is_editable: True,
    shared_editing: False,
  )
}

pub fn confirm_action_with_open_non_confirm_content_is_inert_test() {
  list.each(
    [
      store.FailRecordPrompt("200"),
      store.ConfirmDelete("unknown-resource", "200"),
    ],
    fn(content) {
      let model =
        store.Model(
          ..routed_record_model(),
          modal_open: True,
          modal_content: content,
        )
      let #(new_model, eff) = main.update(model, store.ConfirmModalAction)
      perform_and_collect(eff) |> should.equal([])
      new_model.modal_open |> should.equal(True)
      new_model.modal_content |> should.equal(content)
    },
  )
}

pub fn list_request_restart_opens_confirm_without_side_effects_test() {
  let initial_filters = dict.from_list([#("status", "pending")])
  let #(list_model, _init_eff, _init_out) =
    records_list.init(initial_filters, make_shared())
  let #(new_list_model, _eff, out) =
    records_list.update(
      list_model,
      records_list.RequestRestart("42"),
      make_shared(),
    )
  new_list_model.active_filters |> should.equal(initial_filters)
  out |> should.equal([shared.OpenDeleteConfirm("record-restart", "42")])
}

pub fn confirm_restart_from_records_list_dispatches_stored_id_test() {
  let #(routed_model, _route_eff) =
    main.update(
      admin_model(router.Records(dict.new())),
      store.OnRouteChange(router.Records(dict.new())),
    )
  let is_records_list = case routed_model.page {
    store.RecordsListPage(_) -> True
    _ -> False
  }
  is_records_list |> should.equal(True)
  let model =
    store.Model(
      ..routed_model,
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(new_model, eff) = main.update(model, store.ConfirmModalAction)
  new_model.modal_open |> should.equal(False)
  new_model.modal_content |> should.equal(store.NoModal)
  perform_and_collect(eff) |> should.equal([store.ConfirmRestartRecord("200")])
}

pub fn confirm_restart_uses_stored_id_not_mounted_execute_page_id_test() {
  let #(routed_model, _route_eff) =
    main.update(
      admin_model(router.RecordDetail("100")),
      store.OnRouteChange(router.RecordDetail("100")),
    )
  let model =
    store.Model(
      ..routed_model,
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(_new_model, eff) = main.update(model, store.ConfirmModalAction)
  perform_and_collect(eff) |> should.equal([store.ConfirmRestartRecord("200")])
}

pub fn duplicate_confirm_after_close_dispatches_nothing_test() {
  let model =
    store.Model(
      ..routed_record_model(),
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "200"),
    )
  let #(closed_model, first_eff) = main.update(model, store.ConfirmModalAction)
  perform_and_collect(first_eff)
  |> should.equal([store.ConfirmRestartRecord("200")])

  let #(second_model, second_eff) =
    main.update(closed_model, store.ConfirmModalAction)
  perform_and_collect(second_eff) |> should.equal([])
  second_model.modal_open |> should.equal(False)
  second_model.modal_content |> should.equal(store.NoModal)
}

pub fn execute_page_restart_opens_same_record_restart_modal_test() {
  let #(execute_model, _init_eff, _init_out) = execute.init("42", make_shared())
  let #(_new_model, _eff, out) =
    execute.update(execute_model, execute.RequestRestart, make_shared())
  out |> should.equal([shared.OpenDeleteConfirm("record-restart", "42")])
}

pub fn restart_record_result_ok_updates_cache_outside_origin_page_test() {
  let record = make_record()
  let #(routed_model, _route_eff) =
    main.update(
      admin_model(router.RecordDetail("100")),
      store.OnRouteChange(router.RecordDetail("100")),
    )
  let model =
    store.Model(
      ..routed_model,
      loading: True,
      locale: i18n.En,
      success_message: None,
    )
  let #(new_model, _eff) =
    main.update(model, store.RestartRecordResult(Ok(record)))
  new_model.loading |> should.equal(False)
  new_model.success_message
  |> should.equal(
    Some(i18n.translate(new_model.locale, i18n.RecordsMsgRestarted)),
  )
  dict.get(new_model.cache.records, "42") |> should.equal(Ok(record))
}

pub fn restart_record_result_error_resets_loading_and_shows_error_test() {
  let #(routed_model, _route_eff) =
    main.update(
      admin_model(router.RecordDetail("100")),
      store.OnRouteChange(router.RecordDetail("100")),
    )
  let model =
    store.Model(..routed_model, loading: True, locale: i18n.En, error: None)
  let #(new_model, _eff) =
    main.update(
      model,
      store.RestartRecordResult(Error(types.ServerError(500, "boom"))),
    )
  new_model.loading |> should.equal(False)
  new_model.error
  |> should.equal(
    Some(i18n.translate(new_model.locale, i18n.RecordsMsgRestartFailed)),
  )
}

pub fn record_restart_modal_renders_restart_label_test() {
  let model =
    store.Model(
      ..admin_model(router.Records(dict.new())),
      modal_open: True,
      modal_content: store.ConfirmDelete("record-restart", "42"),
    )
  let html = main.view(model) |> element.to_string
  string.contains(html, "Restart Record") |> should.be_true
  string.contains(html, "Restart") |> should.be_true
  string.contains(html, ">Restart</button>") |> should.be_true
  string.contains(html, ">Delete</button>") |> should.be_false
}
