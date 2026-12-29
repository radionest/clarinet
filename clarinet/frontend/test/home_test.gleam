// Unit tests for the non-admin "take a task" picker on the home page. The
// picked pool type lives in localStorage, so it survives the claim → answer
// → back loop that remounts the page — unless the pool no longer offers the
// type. Storage effects are performed against an in-memory localStorage
// (storage_mock); HTTP effects are never run.
import api/models
import api/types
import cache
import cache/bucket
import clarinet_frontend/i18n
import gleam/dict
import gleam/dynamic
import gleam/int
import gleam/list
import gleam/option.{type Option, None, Some}
import gleam/string
import gleeunit/should
import lustre/effect.{type Effect}
import lustre/element
import pages/home
import router
import shared
import storage_mock

fn make_user() -> models.User {
  models.User(
    id: "u1",
    email: "u@example.com",
    is_active: True,
    is_superuser: False,
    is_verified: True,
    role_names: [],
    capabilities: [],
  )
}

fn make_shared() -> shared.Shared {
  shared.Shared(
    user: Some(make_user()),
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
    translate: i18n.translate(i18n.En, _),
    locale: i18n.En,
  )
}

fn make_admin_shared() -> shared.Shared {
  let user = models.User(..make_user(), is_superuser: True)
  shared.Shared(..make_shared(), user: Some(user))
}

fn make_record(id: Int) -> models.Record {
  models.Record(
    id: Some(id),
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

fn with_total(
  shared: shared.Shared,
  key: bucket.BucketKey,
  rows: Int,
  total: Option(Int),
) -> shared.Shared {
  let items = {
    use acc, id <- int.range(from: 0, to: rows, with: [])
    [make_record(id), ..acc]
  }
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Live(0),
      items: items,
      next_cursor: Some("c"),
      total: total,
    )
  let updated_cache =
    cache.Model(
      ..shared.cache,
      record_buckets: dict.insert(
        shared.cache.record_buckets,
        bucket.key_to_topic(key),
        b,
      ),
    )
  shared.Shared(..shared, cache: updated_cache)
}

/// A fresh mount of the home page, as after claim → answer → back.
fn mount() -> home.Model {
  let #(model, _eff, _out) = home.init(make_shared())
  model
}

/// Pick a type in the dropdown and let the page save it.
fn pick(model: home.Model, name: String) -> home.Model {
  let #(model, eff, _out) =
    home.update(model, home.PoolTypeSelected(name), make_shared())
  perform(eff)
  model
}

/// The available-types request resolves with `type -> claimable count`.
fn pool_loaded(model: home.Model, counts: List(#(String, Int))) -> home.Model {
  let #(model, _eff, _out) =
    home.update(
      model,
      home.AvailableTypesLoaded(Ok(dict.from_list(counts))),
      make_shared(),
    )
  model
}

fn render_with(model: home.Model, shared: shared.Shared) -> String {
  element.to_string(home.view(model, shared))
}

fn render(model: home.Model) -> String {
  render_with(model, make_shared())
}

/// Whether the `<option>` that renders `label` carries `selected`. Attribute
/// order is the renderer's business, so the option is located by its label.
fn option_is_selected(html: String, label: String) -> Bool {
  let found =
    html
    |> string.split("<option")
    |> list.drop(1)
    |> list.find_map(fn(chunk) {
      case string.split_once(chunk, ">") {
        Ok(#(attrs, rest)) ->
          case string.starts_with(rest, label <> "</option>") {
            True -> Ok(string.contains(attrs, "selected"))
            False -> Error(Nil)
          }
        Error(_) -> Error(Nil)
      }
    })
  let assert Ok(selected) = found
  selected
}

/// Run an effect's synchronous actions the way the Lustre runtime does.
///
/// `effect.perform` is Lustre-internal and its parameter list can change in
/// any minor release (5.7.0 added `subscribe` and `unsubscribe`), which is
/// why `gleam.toml` holds lustre below 5.9. The stubs follow that list:
/// dispatch, emit, select, root, provide, subscribe, unsubscribe.
fn perform(eff: Effect(a)) -> Nil {
  // Only dispatch is used by the effects under test.
  effect.perform(
    eff,
    fn(_) { Nil },
    fn(_, _) { Nil },
    fn(_) { Nil },
    fn() { dynamic.string("") },
    fn(_, _) { Nil },
    fn(_, _) { Nil },
    fn(_) { Nil },
  )
}

// --- Restored across remounts ---

pub fn nothing_is_picked_without_a_stored_type_test() {
  storage_mock.install()
  mount().selected_type |> should.equal("")
}

pub fn picked_type_survives_remount_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount().selected_type |> should.equal("ct_seg")
}

pub fn picked_placeholder_clears_the_stored_type_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let _ = pick(mount(), "")
  mount().selected_type |> should.equal("")
}

// --- Reconciled against the loaded pool ---

pub fn offered_type_stays_selected_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount()
  |> pool_loaded([#("ct_seg", 2), #("mr_seg", 1)])
  |> fn(m) { m.selected_type }
  |> should.equal("ct_seg")
}

pub fn drained_type_is_deselected_test() {
  // The last ct_seg record was answered, so the pool no longer offers it.
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount()
  |> pool_loaded([#("ct_seg", 0), #("mr_seg", 1)])
  |> fn(m) { m.selected_type }
  |> should.equal("")
}

// --- Rendered state ---

const enabled_take_task_button =
  "<button class=\"btn btn-primary\" type=\"button\">Take a task</button>"

const disabled_take_task_button =
  "<button class=\"btn btn-primary\" disabled type=\"button\">Take a task</button>"

pub fn restored_type_is_rendered_selected_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let html = mount() |> pool_loaded([#("ct_seg", 2), #("mr_seg", 1)]) |> render
  option_is_selected(html, "ct_seg (2)") |> should.be_true
  option_is_selected(html, "Select task type") |> should.be_false
  option_is_selected(html, "mr_seg (1)") |> should.be_false
  // The next task is one click away: the claim button stays enabled.
  html |> string.contains(enabled_take_task_button) |> should.be_true
}

pub fn drained_type_leaves_the_button_disabled_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let html = mount() |> pool_loaded([#("ct_seg", 0), #("mr_seg", 1)]) |> render
  html |> string.contains(disabled_take_task_button) |> should.be_true
}

// --- Server-backed counters ---

pub fn admin_records_stat_shows_the_server_total_test() {
  let key = bucket.Records(bucket.default_query())
  let shared = make_admin_shared() |> with_total(key, 100, Some(250))
  let #(model, _eff, _out) = home.init(shared)

  render_with(model, shared)
  |> string.contains("<div class=\"stat-value\">250</div>")
  |> should.be_true
}

pub fn worklist_badge_shows_the_server_total_test() {
  storage_mock.install()
  let key =
    bucket.Records(
      bucket.RecordsQuery(
        ..bucket.default_query(),
        user_id: Some("u1"),
        record_status: Some("pending"),
        wo_user: Some(False),
      ),
    )
  let shared = make_shared() |> with_total(key, 100, Some(180))
  let #(model, _eff, _out) = home.init(shared)

  render_with(model, shared)
  |> string.contains("<span class=\"worklist-group-count\">180</span>")
  |> should.be_true
}

pub fn counter_falls_back_to_loaded_rows_without_a_total_test() {
  let key = bucket.Records(bucket.default_query())
  let shared = make_admin_shared() |> with_total(key, 3, None)
  let #(model, _eff, _out) = home.init(shared)

  render_with(model, shared)
  |> string.contains("<div class=\"stat-value\">3</div>")
  |> should.be_true
}

pub fn worklist_failed_more_renders_retry_without_sentinel_test() {
  storage_mock.install()
  let key =
    bucket.Records(
      bucket.RecordsQuery(
        ..bucket.default_query(),
        user_id: Some("u1"),
        record_status: Some("pending"),
        wo_user: Some(False),
      ),
    )
  let seed = fn(failed: Bool) {
    let b =
      bucket.Bucket(
        ..bucket.new(key),
        status: bucket.Live(0),
        items: [make_record(1)],
        next_cursor: Some("c"),
        load_more_failed: failed,
      )
    let c =
      cache.Model(
        ..cache.init(),
        record_buckets: dict.insert(
          cache.init().record_buckets,
          bucket.key_to_topic(key),
          b,
        ),
      )
    let s = shared.Shared(..make_shared(), cache: c)
    let #(model, _eff, _out) = home.init(s)
    render_with(model, s)
  }

  seed(False) |> string.contains("clarinet-sentinel") |> should.be_true
  let failed_html = seed(True)
  failed_html |> string.contains(">Load more</button>") |> should.be_true
  failed_html |> string.contains("clarinet-sentinel") |> should.be_false
}
