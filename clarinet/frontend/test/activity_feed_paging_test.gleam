import api/models
import components/activity_feed
import gleam/list
import gleam/option.{None}
import gleeunit/should

fn make_event(id: Int) -> models.RecordEvent {
  models.RecordEvent(
    id: id,
    record_id: None,
    record_key: None,
    record_type_name: None,
    patient_id: None,
    kind: "updated",
    actor_name: None,
    from_status: None,
    to_status: None,
    reason: None,
    occurred_at: "2026-01-01T00:00:00Z",
  )
}

fn make_model() -> activity_feed.Model {
  let #(model, _eff, _out) = activity_feed.init(activity_feed.GlobalSource)
  model
}

pub fn load_more_is_ignored_while_a_page_is_in_flight_test() {
  let model = activity_feed.Model(..make_model(), events_has_more: True)
  let #(loading_model, _eff, _out) =
    activity_feed.update(model, activity_feed.LoadMore(activity_feed.EventsTab))
  loading_model.events_loading_more |> should.be_true

  let #(second_model, _eff, _out) =
    activity_feed.update(
      loading_model,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  second_model |> should.equal(loading_model)
}

pub fn appended_rows_drop_repeats_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1), make_event(2)],
      events_loading_more: True,
      events_has_more: True,
    )
  let #(updated, _eff, _out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_gen,
        Ok([make_event(3), make_event(2), make_event(4)]),
      ),
    )

  updated.events
  |> list.map(fn(event) { event.id })
  |> should.equal([1, 2, 3, 4])
  updated.events_loading_more |> should.be_false
  updated.events_has_more |> should.be_false
}

pub fn stale_generation_is_dropped_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1), make_event(2)],
      events_loading_more: True,
      events_has_more: True,
    )
  let #(updated, _eff, _out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_gen + 1,
        Ok([make_event(3)]),
      ),
    )

  updated |> should.equal(model)
}
