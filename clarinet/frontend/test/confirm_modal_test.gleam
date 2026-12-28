// Tests for issue #840: confirm and fail-prompt modals close on route change,
// and ConfirmModalAction is inert unless a matching modal is actually open.
import api/models
import dispatch_capture as effect_capture
import gleam/dict
import gleam/dynamic
import gleam/list
import gleam/option.{Some}
import gleeunit/should
import lustre/effect.{type Effect}
import main
import router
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
