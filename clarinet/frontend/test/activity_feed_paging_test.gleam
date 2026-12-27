import api/models
import components/activity_feed
import gleam/int
import gleam/list
import gleam/option.{None}
import gleeunit/should
import utils/load_status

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

fn make_run(id: String) -> models.PipelineRun {
  models.PipelineRun(
    id: id,
    task_name: "task",
    queue: "default",
    status: "done",
    record_id: None,
    patient_id: None,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: None,
    execution_time: None,
    retry_count: 0,
    error_type: None,
    error_message: None,
  )
}

fn int_range(start: Int, stop: Int) -> List(Int) {
  case start > stop {
    True -> []
    False -> [start, ..int_range(start + 1, stop)]
  }
}

fn make_runs(from start: Int, to stop: Int) -> List(models.PipelineRun) {
  int_range(start, stop)
  |> list.map(fn(i) { make_run("run-" <> int.to_string(i)) })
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

pub fn all_duplicate_page_advances_server_offset_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: int_range(1, 100) |> list.map(make_event),
      events_loading_more: True,
      events_has_more: True,
      events_offset: 100,
    )
  let raw = int_range(1, 101) |> list.map(make_event)
  let #(updated, _eff, _out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_gen,
        Ok(raw),
      ),
    )

  updated.events_offset |> should.equal(200)
  updated.events
  |> list.map(fn(event) { event.id })
  |> should.equal(int_range(1, 100))
  updated.events_has_more |> should.be_true
  updated.events_loading_more |> should.be_false
}

pub fn top_insert_burst_advances_offset_by_fetched_page_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: int_range(1, 100) |> list.map(make_event),
      events_loading_more: True,
      events_has_more: True,
      events_offset: 100,
    )
  let raw = int_range(5, 105) |> list.map(make_event)
  let #(updated, _eff, _out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_gen,
        Ok(raw),
      ),
    )

  updated.events_offset |> should.equal(200)
  updated.events
  |> list.map(fn(event) { event.id })
  |> should.equal(int_range(1, 104))
  updated.events_has_more |> should.be_true
}

pub fn runs_page_advances_runs_offset_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      tab: activity_feed.RunsTab,
      runs: make_runs(1, 100),
      runs_loading_more: True,
      runs_has_more: True,
      runs_offset: 100,
    )
  let raw = make_runs(1, 101)
  let #(updated, _eff, _out) =
    activity_feed.update(
      model,
      activity_feed.MoreRunsLoaded(model.runs_gen, Ok(raw)),
    )

  updated.runs_offset |> should.equal(200)
  updated.runs |> list.length |> should.equal(100)
  updated.runs_has_more |> should.be_true
}

pub fn first_page_and_silent_refresh_set_server_offset_test() {
  let initial =
    activity_feed.Model(..make_model(), events_offset: 40, runs_offset: 30)
  let page_rows = int_range(1, 120) |> list.map(make_event)
  let #(loaded, _eff, _out) =
    activity_feed.update(
      initial,
      activity_feed.EventsLoaded(initial.events_gen, Ok(#(page_rows, True))),
    )
  loaded.events_offset |> should.equal(120)

  // Silent refresh with no new rows (set.is_empty(added) True branch).
  let refreshed_model =
    activity_feed.Model(
      ..loaded,
      events: int_range(1, 80) |> list.map(make_event),
      events_status: load_status.Loaded,
      events_offset: 80,
    )
  let #(same_rows, _eff, _out) =
    activity_feed.update(
      refreshed_model,
      activity_feed.EventsLoaded(
        refreshed_model.events_gen,
        Ok(#(int_range(1, 100) |> list.map(make_event), True)),
      ),
    )
  same_rows.events_offset |> should.equal(100)

  let run_rows = make_runs(1, 75)
  let #(runs_loaded, _eff, _out) =
    activity_feed.update(
      activity_feed.Model(..make_model(), runs_offset: 10),
      activity_feed.RunsLoaded(initial.runs_gen, Ok(#(run_rows, True))),
    )
  runs_loaded.runs_offset |> should.equal(75)
}
