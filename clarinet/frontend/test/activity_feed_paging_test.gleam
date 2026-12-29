import api/models
import api/types.{AuthError, NetworkError, ServerError}
import clarinet_frontend/i18n
import components/activity_feed
import gleam/int
import gleam/list
import gleam/option.{None}
import gleam/string
import gleeunit/should
import lustre/element
import shared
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
        model.events_more_gen,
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
        model.events_more_gen,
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
      activity_feed.MoreRunsLoaded(model.runs_more_gen, Ok(raw)),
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

pub fn silent_refresh_keeps_in_flight_page_and_page_still_applies_test() {
  let model0 =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1), make_event(2)],
      events_status: load_status.Loaded,
      events_has_more: True,
      events_offset: 2,
    )
  let #(loading_model, _eff, _out) =
    activity_feed.update(
      model0,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  loading_model.events_loading_more |> should.be_true
  let dispatched_more_gen = loading_model.events_more_gen

  let #(after_refresh, _eff2, _out2) =
    activity_feed.update(
      loading_model,
      activity_feed.RefreshTick(activity_feed.EventsTab),
    )
  // The in-flight page keeps `loading_more` True across a silent refresh...
  after_refresh.events_loading_more |> should.be_true
  after_refresh.events_gen |> should.equal(model0.events_gen + 1)

  // ...so a second LoadMore while it is still in flight is ignored.
  let #(second_model, _eff3, _out3) =
    activity_feed.update(
      after_refresh,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  second_model |> should.equal(after_refresh)

  // Even if the silent refresh result lands first, the page is not stale.
  let refreshed_rows = [make_event(1), make_event(2), make_event(99)]
  let #(after_events_loaded, _eff4, _out4) =
    activity_feed.update(
      second_model,
      activity_feed.EventsLoaded(
        after_refresh.events_gen,
        Ok(#(refreshed_rows, True)),
      ),
    )
  after_events_loaded.events_loading_more |> should.be_true

  let #(completed, _eff5, _out5) =
    activity_feed.update(
      after_events_loaded,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        dispatched_more_gen,
        Ok([make_event(100), make_event(99)]),
      ),
    )
  completed.events_loading_more |> should.be_false
  completed.events
  |> list.map(fn(event) { event.id })
  |> should.equal([1, 2, 99, 100])
}

pub fn filter_change_invalidates_in_flight_events_page_test() {
  let model0 =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1)],
      events_status: load_status.Loaded,
      events_has_more: True,
      events_offset: 1,
    )
  let #(loading_model, _eff, _out) =
    activity_feed.update(
      model0,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  loading_model.events_loading_more |> should.be_true
  loading_model.events_more_gen
  |> should.equal(model0.events_more_gen + 1)
  let old_more_gen = loading_model.events_more_gen

  let #(after_filter, _eff2, _out2) =
    activity_feed.update(
      loading_model,
      activity_feed.EventKindSelected("created"),
    )
  after_filter.events_loading_more |> should.be_false
  after_filter.events_offset |> should.equal(0)
  after_filter.events_more_gen |> should.not_equal(old_more_gen)

  let #(after_late, _eff3, _out3) =
    activity_feed.update(
      after_filter,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        old_more_gen,
        Ok([make_event(50)]),
      ),
    )
  after_late |> should.equal(after_filter)

  let #(restarted, _eff4, _out4) =
    activity_feed.update(
      after_filter,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  restarted.events_loading_more |> should.be_true
  restarted.events_more_gen |> should.equal(after_filter.events_more_gen + 1)
}

pub fn runs_filter_change_invalidates_in_flight_page_test() {
  let model0 =
    activity_feed.Model(
      ..make_model(),
      runs: [make_run("r1")],
      runs_status: load_status.Loaded,
      runs_has_more: True,
      runs_offset: 1,
    )
  let #(loading_model, _eff, _out) =
    activity_feed.update(model0, activity_feed.LoadMore(activity_feed.RunsTab))
  loading_model.runs_loading_more |> should.be_true
  loading_model.runs_more_gen |> should.equal(model0.runs_more_gen + 1)
  let old_more_gen = loading_model.runs_more_gen

  let #(after_filter, _eff2, _out2) =
    activity_feed.update(loading_model, activity_feed.RunStatusSelected("done"))
  after_filter.runs_loading_more |> should.be_false
  after_filter.runs_offset |> should.equal(0)
  after_filter.runs_more_gen |> should.not_equal(old_more_gen)

  let #(after_late, _eff3, _out3) =
    activity_feed.update(
      after_filter,
      activity_feed.MoreRunsLoaded(old_more_gen, Ok([make_run("old")])),
    )
  after_late |> should.equal(after_filter)
  after_late.runs |> list.map(fn(r) { r.id }) |> should.equal(["r1"])

  let #(restarted, _eff4, _out4) =
    activity_feed.update(
      after_filter,
      activity_feed.LoadMore(activity_feed.RunsTab),
    )
  restarted.runs_loading_more |> should.be_true
  restarted.runs_more_gen |> should.equal(after_filter.runs_more_gen + 1)
}

pub fn retry_resets_offset_and_more_gen_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1)],
      events_loading_more: True,
      events_offset: 1,
    )
  let old_more_gen = model.events_more_gen
  let #(retried, _eff, _out) =
    activity_feed.update(model, activity_feed.Retry(activity_feed.EventsTab))

  retried.events_offset |> should.equal(0)
  retried.events_loading_more |> should.be_false
  retried.events_more_gen |> should.not_equal(old_more_gen)
  retried.events_gen |> should.equal(model.events_gen + 1)

  let #(after_late, _eff2, _out2) =
    activity_feed.update(
      retried,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        old_more_gen,
        Ok([make_event(9)]),
      ),
    )
  after_late |> should.equal(retried)
}

pub fn failed_events_load_more_surfaces_error_and_disables_sentinel_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1), make_event(2)],
      events_status: load_status.Loaded,
      events_gen: 1,
      events_more_gen: 5,
      events_loading_more: True,
      events_has_more: True,
      events_offset: 2,
    )
  let #(updated, _eff, out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_more_gen,
        Error(NetworkError("offline")),
      ),
    )

  out
  |> should.equal([activity_feed.ShowError("Failed to load more events")])

  let html =
    activity_feed.view(updated, i18n.translate(i18n.En, _), [], [])
    |> element.to_string
  html |> string.contains("clarinet-sentinel") |> should.be_false
  html |> string.contains(">Load more</button>") |> should.be_true

  updated.events_loading_more |> should.be_false
  updated.events_more_failed |> should.be_true
  updated.events |> list.map(fn(e) { e.id }) |> should.equal([1, 2])
  updated.events_has_more |> should.be_true
  updated.events_offset |> should.equal(2)
}

pub fn failed_runs_load_more_surfaces_error_and_disables_sentinel_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      tab: activity_feed.RunsTab,
      runs: [make_run("r1")],
      runs_status: load_status.Loaded,
      runs_gen: 1,
      runs_more_gen: 4,
      runs_loading_more: True,
      runs_has_more: True,
      runs_offset: 1,
    )
  let #(updated, _eff, out) =
    activity_feed.update(
      model,
      activity_feed.MoreRunsLoaded(
        model.runs_more_gen,
        Error(ServerError(500, "boom")),
      ),
    )

  out
  |> should.equal([activity_feed.ShowError("Failed to load more pipeline runs")])

  let html =
    activity_feed.view(updated, i18n.translate(i18n.En, _), [], [])
    |> element.to_string
  html |> string.contains("clarinet-sentinel") |> should.be_false
  html |> string.contains(">Load more</button>") |> should.be_true

  updated.runs_loading_more |> should.be_false
  updated.runs_more_failed |> should.be_true
  updated.runs |> list.map(fn(r) { r.id }) |> should.equal(["r1"])
  updated.runs_has_more |> should.be_true
  updated.runs_offset |> should.equal(1)
}

pub fn auth_error_on_load_more_emits_only_auth_expired_test() {
  let model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1)],
      events_status: load_status.Loaded,
      events_more_gen: 4,
      events_loading_more: True,
      events_has_more: True,
      events_offset: 1,
    )
  let #(updated, _eff, out) =
    activity_feed.update(
      model,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        model.events_more_gen,
        Error(AuthError("expired")),
      ),
    )

  out |> should.equal([activity_feed.AuthExpired])
  out |> list.length |> should.equal(1)
  updated.events_more_failed |> should.be_true
  updated.events_loading_more |> should.be_false
  updated.events_offset |> should.equal(1)
  updated.events_has_more |> should.be_true

  let runs_model =
    activity_feed.Model(
      ..make_model(),
      tab: activity_feed.RunsTab,
      runs: [make_run("r1")],
      runs_status: load_status.Loaded,
      runs_more_gen: 4,
      runs_loading_more: True,
      runs_has_more: True,
      runs_offset: 1,
    )
  let #(runs_updated, _eff, runs_out) =
    activity_feed.update(
      runs_model,
      activity_feed.MoreRunsLoaded(
        runs_model.runs_more_gen,
        Error(AuthError("expired")),
      ),
    )
  runs_out |> should.equal([activity_feed.AuthExpired])
  runs_updated.runs_more_failed |> should.be_true
  runs_updated.runs_loading_more |> should.be_false
  runs_updated.runs_offset |> should.equal(1)
}

pub fn shared_activity_out_maps_feed_signals_test() {
  shared.activity_out([activity_feed.ShowError("boom")])
  |> should.equal([shared.ShowError("boom")])
  shared.activity_out([activity_feed.AuthExpired])
  |> should.equal([shared.Logout])
  shared.activity_out([]) |> should.equal([])
}

pub fn success_and_restart_clear_more_failed_flag_test() {
  let failed_model =
    activity_feed.Model(
      ..make_model(),
      events: [make_event(1)],
      events_status: load_status.Loaded,
      events_has_more: True,
      events_more_failed: True,
      runs_more_failed: True,
      runs_has_more: True,
    )

  // Accepted LoadMore start clears the flag so the spinner replaces retry-only.
  let #(started, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.LoadMore(activity_feed.EventsTab),
    )
  started.events_more_failed |> should.be_false
  let #(runs_started, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.LoadMore(activity_feed.RunsTab),
    )
  runs_started.runs_more_failed |> should.be_false

  // A successful load-more clears the flag (e.g. after silent refresh left it).
  let #(more_ok, _eff, out) =
    activity_feed.update(
      started,
      activity_feed.MoreLoaded(
        activity_feed.EventsTab,
        started.events_more_gen,
        Ok([make_event(2)]),
      ),
    )
  more_ok.events_more_failed |> should.be_false
  out |> should.equal([])

  // A first-page / refresh Ok clears it too.
  let #(events_ok, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.EventsLoaded(
        failed_model.events_gen,
        Ok(#([make_event(1)], True)),
      ),
    )
  events_ok.events_more_failed |> should.be_false

  // Filter reload and Retry clear both flags and reset offsets.
  let #(reloaded, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.EventKindSelected("created"),
    )
  reloaded.events_more_failed |> should.be_false
  let #(retried, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.Retry(activity_feed.RunsTab),
    )
  retried.runs_more_failed |> should.be_false

  // Remaining tab/branches: runs MoreLoaded Ok, events/runs first-page Ok arms
  // (silent added / cold), runs filter reload, and events Retry.
  let #(runs_more_ok, _eff, _out) =
    activity_feed.update(
      runs_started,
      activity_feed.MoreRunsLoaded(
        runs_started.runs_more_gen,
        Ok([make_run("r2")]),
      ),
    )
  runs_more_ok.runs_more_failed |> should.be_false

  let #(events_added_ok, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.EventsLoaded(
        failed_model.events_gen,
        Ok(#([make_event(1), make_event(2)], True)),
      ),
    )
  events_added_ok.events_more_failed |> should.be_false

  let cold_events_model =
    activity_feed.Model(..failed_model, events_status: load_status.Loading)
  let #(events_cold_ok, _eff, _out) =
    activity_feed.update(
      cold_events_model,
      activity_feed.EventsLoaded(
        cold_events_model.events_gen,
        Ok(#([make_event(1)], True)),
      ),
    )
  events_cold_ok.events_more_failed |> should.be_false

  let #(runs_ok, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.RunsLoaded(
        failed_model.runs_gen,
        Ok(#([make_run("r1")], True)),
      ),
    )
  runs_ok.runs_more_failed |> should.be_false

  let silent_runs_model =
    activity_feed.Model(
      ..failed_model,
      runs: [make_run("r1")],
      runs_status: load_status.Loaded,
    )
  let #(runs_same_ok, _eff, _out) =
    activity_feed.update(
      silent_runs_model,
      activity_feed.RunsLoaded(
        silent_runs_model.runs_gen,
        Ok(#([make_run("r1")], True)),
      ),
    )
  runs_same_ok.runs_more_failed |> should.be_false

  let #(runs_added_ok, _eff, _out) =
    activity_feed.update(
      silent_runs_model,
      activity_feed.RunsLoaded(
        silent_runs_model.runs_gen,
        Ok(#([make_run("r1"), make_run("r2")], True)),
      ),
    )
  runs_added_ok.runs_more_failed |> should.be_false

  let #(runs_reloaded, _eff, _out) =
    activity_feed.update(failed_model, activity_feed.RunStatusSelected("done"))
  runs_reloaded.runs_more_failed |> should.be_false

  let #(events_retried, _eff, _out) =
    activity_feed.update(
      failed_model,
      activity_feed.Retry(activity_feed.EventsTab),
    )
  events_retried.events_more_failed |> should.be_false
}
