// Layout of the entity detail pages (record, patient, study, series): the
// secondary sections (activity feed, workflow graph) sit after the page's
// actions as collapsed <details>, titles name the entity instead of its raw
// UID, and each related entity is linked once — no duplicate parent cards or
// per-row "View" buttons. Plus the app-root invariant that keeps those
// sections open when a modal appears. Views are rendered to HTML; effects
// never run.
import api/info
import api/models
import api/types
import cache
import cache/bucket
import clarinet_frontend/i18n
import gleam/dict
import gleam/int
import gleam/list
import gleam/option.{type Option, None, Some}
import gleam/string
import gleeunit/should
import lustre/element
import main
import pages/patients/detail as patient_detail
import pages/record_types/detail as record_type_detail
import pages/records/execute
import pages/series/detail as series_detail
import pages/studies/detail as study_detail
import router
import shared
import store
import utils/load_status
import utils/records_query

// --- Record page ---

pub fn record_page_collapses_activity_and_workflow_after_actions_test() {
  let html = render_record(make_record(42))
  let assert Ok(#(content, tail)) = string.split_once(html, "page-actions")
  content |> string.contains("<details") |> should.be_false
  let tags = details_tags(tail)
  tags |> list.length |> should.equal(2)
  tags |> list.any(string.contains(_, "open")) |> should.be_false
  let assert Ok(#(_, after_activity)) =
    string.split_once(tail, "<summary><h2>Activity</h2></summary>")
  after_activity
  |> string.contains("<summary><h2>Workflow</h2></summary>")
  |> should.be_true
}

// Regular users open this page to fill in the form; the audit trail behind
// the activity feed is for admins only.
pub fn record_page_hides_activity_from_non_admin_test() {
  let html = render_record_as(make_record(42), make_user(is_superuser: False))
  let assert Ok(#(content, tail)) = string.split_once(html, "page-actions")
  content |> string.contains("<details") |> should.be_false
  details_tags(tail) |> list.length |> should.equal(0)
  html
  |> string.contains("<summary><h2>Activity</h2></summary>")
  |> should.be_false
}

pub fn record_page_shows_activity_to_admin_role_test() {
  let admin =
    models.User(..make_user(is_superuser: False), role_names: ["admin"])
  render_record_as(make_record(42), admin)
  |> string.contains("<summary><h2>Activity</h2></summary>")
  |> should.be_true
}

pub fn record_page_names_study_without_description_test() {
  models.Record(..make_record(42), study: Some(make_study(None)))
  |> render_record
  |> string.contains(">Study (2024-03-01)<")
  |> should.be_true
}

pub fn record_page_title_is_record_type_label_test() {
  models.Record(..make_record(42), record_type: Some(make_record_type()))
  |> render_record
  |> h1_text
  |> should.equal("Liver segmentation")
}

pub fn record_page_title_falls_back_to_type_name_test() {
  make_record(42) |> render_record |> h1_text |> should.equal("liver_seg")
}

// --- Patient page ---

pub fn patient_page_ends_with_delete_then_collapsed_activity_test() {
  let html = render_patient()
  let assert Ok(#(_, after_records)) =
    string.split_once(html, "<h3>Records</h3>")
  let assert Ok(#(before_delete, after_delete)) =
    string.split_once(after_records, "Delete Patient")
  before_delete |> string.contains("<details") |> should.be_false
  let tags = details_tags(after_delete)
  tags |> list.length |> should.equal(1)
  tags |> list.any(string.contains(_, "open")) |> should.be_false
  after_delete
  |> string.contains("<summary><h3>Activity</h3></summary>")
  |> should.be_true
}

pub fn patient_page_searches_pacs_from_studies_card_test() {
  let assert Ok(#(_, from_studies)) =
    string.split_once(render_patient(), "<h3>Studies</h3>")
  let assert Ok(#(before_search, _)) =
    string.split_once(from_studies, "Search PACS")
  before_search |> string.contains("class=\"card\"") |> should.be_false
}

pub fn patient_page_links_each_study_and_record_once_test() {
  let html = render_patient()
  links_to(html, "/studies/1.2.3") |> should.equal(1)
  links_to(html, "/records/7") |> should.equal(1)
}

pub fn patient_page_records_cell_leads_with_study_date_test() {
  let record =
    models.Record(
      ..make_record(7),
      study: Some(make_study(Some("CT Chest"))),
      series: Some(models.Series(..make_series(Some("T2 AX")), records: None)),
    )
  render_patient_with([record], False)
  |> string.contains("2024-03-01 CT Chest / MR - T2 AX")
  |> should.be_true
}

/// Regression guard: records without a study (patient-level) keep rendering "-".
pub fn patient_page_records_cell_without_study_stays_dash_test() {
  let html = render_patient_with([make_record(7)], False)
  // The Study / Series header is sortable: the label is wrapped in a button.
  html |> string.contains(">Study / Series</button></th>") |> should.be_true
  // The study/series cell (the only class="cell-desc" cell in the table)
  // of a study-less record renders just the dash, not a joined summary.
  html |> string.contains("<td class=\"cell-desc\">-</td>") |> should.be_true
}

pub fn patient_page_renders_load_more_while_pages_remain_test() {
  render_patient_with([make_record(7)], True)
  |> string.contains("clarinet-sentinel")
  |> should.be_true
}

pub fn patient_page_renders_no_load_more_on_the_last_page_test() {
  render_patient_with([make_record(7)], False)
  |> string.contains("clarinet-sentinel")
  |> should.be_false
}

pub fn patient_page_has_role_level_and_study_series_filters_test() {
  let series =
    models.Series(..make_series(Some("T2 AX")), study: None, records: None)
  let study =
    models.Study(..make_study(Some("CT Chest")), series: Some([series]))
  let patient = models.Patient(..make_patient(), studies: Some([study]))
  let html = render_patient_page(patient, [make_record(7)])

  html |> string.contains("id=\"filter-role\"") |> should.be_true
  html |> string.contains("id=\"filter-level\"") |> should.be_true
  html |> string.contains("id=\"filter-study-series\"") |> should.be_true
  html |> string.contains("All Roles") |> should.be_true
  html |> string.contains("All Levels") |> should.be_true
  html |> string.contains("All Studies / Series") |> should.be_true
  html |> string.contains("value=\"study:1.2.3\"") |> should.be_true
  html |> string.contains("value=\"series:1.2.3.4\"") |> should.be_true
  html |> string.contains("2024-03-01 CT Chest") |> should.be_true
  html |> string.contains("MR - T2 AX") |> should.be_true
}

pub fn patient_filter_update_fetches_fresh_scoped_bucket_test() {
  let ctx = make_shared(cache.init())
  let #(model, _eff, _out) = patient_detail.init("P001", ctx)
  let #(updated, _eff, out) =
    patient_detail.update(
      model,
      patient_detail.AddFilter("study_series", "series:1.2.3.4"),
      ctx,
    )

  dict.get(updated.active_filters, "study_series")
  |> should.equal(Ok("series:1.2.3.4"))
  case out {
    [shared.FetchBucket(bucket.Records(query))] -> {
      query.patient_id |> should.equal(Some("P001"))
      query.study_uid |> should.equal(None)
      query.series_uid |> should.equal(Some("1.2.3.4"))
    }
    _ -> should.fail()
  }
}

// --- Study page ---

pub fn study_page_title_reads_description_and_date_test() {
  render_study(Some("CT Chest"))
  |> h1_text
  |> should.equal("CT Chest (2024-03-01)")
}

pub fn study_page_title_falls_back_to_study_and_date_test() {
  render_study(None) |> h1_text |> should.equal("Study (2024-03-01)")
}

pub fn study_page_links_patient_and_each_record_once_test() {
  let html = render_study(Some("CT Chest"))
  links_to(html, "/patients/P001") |> should.equal(1)
  links_to(html, "/records/7") |> should.equal(1)
}

pub fn study_page_puts_delete_after_records_test() {
  let assert Ok(#(_, after_records)) =
    string.split_once(render_study(Some("CT Chest")), "<h3>Records</h3>")
  after_records |> string.contains("Delete Study") |> should.be_true
}

pub fn study_page_shows_patient_anon_id_unless_per_study_test() {
  render_study_anon(anon_per_study: False)
  |> string.contains("ANON_7")
  |> should.be_true
  // Stable across a patient's studies, so per-study mode hides it.
  render_study_anon(anon_per_study: True)
  |> string.contains("ANON_7")
  |> should.be_false
}

pub fn study_page_shows_viewer_column_only_with_viewers_test() {
  render_study_series([])
  |> string.contains("<th>Actions</th>")
  |> should.be_false
  render_study_series([info.ViewerInfo(name: "ohif", pacs_name: None)])
  |> string.contains("<th>Actions</th>")
  |> should.be_true
}

pub fn study_page_renders_records_in_server_order_test() {
  let html =
    render_study_with_items([make_record(30), make_record(20), make_record(10)])
  assert_record_links_in_order(html, [30, 20, 10])
}

pub fn study_page_keeps_load_more_spinner_during_stale_next_page_test() {
  let key = bucket.Records(bucket.query_with_study("1.2.3"))
  let c =
    cache.init()
    |> cache.put_study(make_study(Some("CT Chest")))
    |> with_bucket(key, [make_record(7)], Some("c"))
  let #(fetching, _e1, _o1) = cache.update(c, cache.FetchMoreMsg(key))
  let #(stale_fetching, _e2, _o2) =
    cache.update(fetching, cache.InvalidateBucketMsg(key))
  let ctx = make_shared(stale_fetching)
  let html =
    study_detail.view(
      study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
      ctx,
    )
    |> element.to_string
  html |> string.contains("Loading...") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn study_page_failed_more_renders_retry_without_sentinel_test() {
  let key = bucket.Records(bucket.query_with_study("1.2.3"))
  let c =
    cache.init()
    |> cache.put_study(make_study(Some("CT Chest")))
    |> with_bucket_failed_more(key, [make_record(7)])
  let html =
    study_detail.view(
      study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
      make_shared(c),
    )
    |> element.to_string
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn patient_page_failed_more_renders_retry_without_sentinel_test() {
  let key =
    bucket.Records(records_query.with_patient_scope(
      records_query.from_filters(dict.new()),
      "P001",
    ))
  let c =
    cache.init()
    |> cache.put_patient(make_patient())
    |> with_bucket_failed_more(key, [make_record(7)])
  let ctx = make_shared(c)
  let #(model, _eff, _out) = patient_detail.init("P001", ctx)
  let html =
    patient_detail.view(
      patient_detail.Model(..model, patient_load_status: load_status.Loaded),
      ctx,
    )
    |> element.to_string
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

// --- Record type page ---

pub fn record_type_page_failed_more_renders_retry_without_sentinel_test() {
  let key = bucket.Records(bucket.query_with_record_type("liver_seg"))
  let c =
    cache.Model(
      ..cache.init(),
      record_type_stats: Some([make_record_type_stats()]),
    )
    |> with_bucket_failed_more(key, [make_record(7)])
  let html =
    record_type_detail.view(
      record_type_detail.Model(name: "liver_seg"),
      make_shared(c),
    )
    |> element.to_string
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn record_type_page_renders_records_in_server_order_test() {
  let html =
    render_record_type_with_items([
      make_record(30),
      make_record(20),
      make_record(10),
    ])
  assert_record_links_in_order(html, [30, 20, 10])
}

// --- Series page ---

pub fn series_page_title_reads_number_and_description_test() {
  render_series(Some("T2 AX")) |> h1_text |> should.equal("Series 3 — T2 AX")
}

pub fn series_page_title_falls_back_to_number_test() {
  render_series(None) |> h1_text |> should.equal("Series 3")
}

pub fn series_page_links_study_and_patient_once_test() {
  let html = render_series(Some("T2 AX"))
  links_to(html, "/studies/1.2.3") |> should.equal(1)
  links_to(html, "/patients/P001") |> should.equal(1)
}

// --- App root ---

// Opening a modal must not move the page within the root: Lustre would
// rebuild the whole page DOM, collapsing every expanded <details> above.
pub fn modal_keeps_page_at_the_same_root_position_test() {
  let closed = store.Model(..store.init(), checking_session: False)
  let open = store.Model(..closed, modal_open: True)
  [closed, open]
  |> list.each(fn(model) {
    element.to_string(main.view(model))
    |> string.starts_with("<div><div class=\"app-layout\">")
    |> should.be_true
  })
}

// --- Rendering ---

fn render_record(record: models.Record) -> String {
  render_record_as(record, make_user(is_superuser: True))
}

/// The record page as seen by `user`, with `record` already in the cache.
fn render_record_as(record: models.Record, user: models.User) -> String {
  let ctx =
    shared.Shared(
      ..make_shared(cache.put_record(cache.init(), record)),
      user: Some(user),
    )
  let #(model, _eff, _out) = execute.init("42", ctx)
  execute.view(
    execute.Model(..model, record_load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

fn render_patient() -> String {
  render_patient_with([make_record(7), make_record(8)], False)
}

fn render_patient_with(items: List(models.Record), has_more: Bool) -> String {
  render_patient_page_with_more(make_patient(), items, has_more)
}

fn render_patient_page(
  patient: models.Patient,
  items: List(models.Record),
) -> String {
  render_patient_page_with_more(patient, items, False)
}

fn render_patient_page_with_more(
  patient: models.Patient,
  items: List(models.Record),
  has_more: Bool,
) -> String {
  let key =
    bucket.Records(records_query.with_patient_scope(
      records_query.from_filters(dict.new()),
      patient.id,
    ))
  let next_cursor = case has_more {
    True -> Some("c")
    False -> None
  }
  let ctx =
    cache.init()
    |> cache.put_patient(patient)
    |> with_bucket(key, items, next_cursor)
    |> make_shared
  let #(model, _eff, _out) = patient_detail.init(patient.id, ctx)
  patient_detail.view(
    patient_detail.Model(..model, patient_load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

fn render_study(description: Option(String)) -> String {
  let key = bucket.Records(bucket.query_with_study("1.2.3"))
  let ctx =
    cache.init()
    |> cache.put_study(make_study(description))
    |> with_bucket(key, [make_record(7), make_record(8)], None)
    |> make_shared
  study_detail.view(
    study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

fn render_study_anon(anon_per_study anon_per_study: Bool) -> String {
  let patient = models.Patient(..base_patient(), anon_id: Some("ANON_7"))
  let study =
    models.Study(..make_study(Some("CT Chest")), patient: Some(patient))
  let ctx =
    shared.Shared(
      ..make_shared(cache.put_study(cache.init(), study)),
      anon_per_study: anon_per_study,
    )
  study_detail.view(
    study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

/// Study page with one series row, under the given viewer configuration.
fn render_study_series(viewers: List(info.ViewerInfo)) -> String {
  let series = models.Series(..make_series(None), study: None, records: None)
  let study = models.Study(..make_study(None), series: Some([series]))
  let ctx =
    shared.Shared(
      ..make_shared(cache.put_study(cache.init(), study)),
      viewers: viewers,
    )
  study_detail.view(
    study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

fn render_study_with_items(items: List(models.Record)) -> String {
  let key = bucket.Records(bucket.query_with_study("1.2.3"))
  let ctx =
    cache.init()
    |> cache.put_study(make_study(Some("CT Chest")))
    |> with_bucket(key, items, Some("c"))
    |> make_shared
  study_detail.view(
    study_detail.Model(study_uid: "1.2.3", load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

fn render_record_type_with_items(items: List(models.Record)) -> String {
  let key = bucket.Records(bucket.query_with_record_type("liver_seg"))
  let c =
    cache.Model(
      ..cache.init(),
      record_type_stats: Some([make_record_type_stats()]),
    )
  let ctx =
    c
    |> with_bucket(key, items, Some("c"))
    |> make_shared
  record_type_detail.view(record_type_detail.Model(name: "liver_seg"), ctx)
  |> element.to_string
}

fn assert_record_links_in_order(html: String, ids: List(Int)) -> Nil {
  let positions =
    ids
    |> list.map(fn(id) {
      let assert Ok(#(before, _)) =
        string.split_once(html, "/records/" <> int.to_string(id) <> "\"")
      string.length(before)
    })
  assert_strictly_increasing(positions)
}

fn assert_strictly_increasing(positions: List(Int)) -> Nil {
  case positions {
    [] | [_] -> Nil
    [a, b, ..rest] -> {
      should.be_true(a < b)
      assert_strictly_increasing([b, ..rest])
    }
  }
}

fn make_record_type_stats() -> models.RecordTypeStats {
  models.RecordTypeStats(
    name: "liver_seg",
    description: None,
    label: Some("Liver segmentation"),
    level: "series",
    role_name: None,
    min_records: None,
    max_records: None,
    total_records: 3,
    records_by_status: models.RecordTypeStatusCounts(
      preparing: 0,
      blocked: 0,
      pending: 3,
      inwork: 0,
      finished: 0,
      failed: 0,
      pause: 0,
    ),
    unique_users: 0,
  )
}

fn render_series(description: Option(String)) -> String {
  let ctx =
    make_shared(cache.put_series(cache.init(), make_series(description)))
  series_detail.view(
    series_detail.Model(series_uid: "1.2.3.4", load_status: load_status.Loaded),
    ctx,
  )
  |> element.to_string
}

// --- HTML probes ---

/// Opening `<details …>` tags, in document order.
fn details_tags(html: String) -> List(String) {
  string.split(html, "<details")
  |> list.drop(1)
  |> list.map(fn(chunk) {
    let assert Ok(#(attrs, _)) = string.split_once(chunk, ">")
    "<details" <> attrs <> ">"
  })
}

fn h1_text(html: String) -> String {
  let assert Ok(#(_, rest)) = string.split_once(html, "<h1>")
  let assert Ok(#(text, _)) = string.split_once(rest, "</h1>")
  text
}

/// Anchors pointing at `path`; suffix match keeps it base-path agnostic.
fn links_to(html: String, path: String) -> Int {
  list.length(string.split(html, path <> "\"")) - 1
}

// --- Fixtures ---

fn make_user(is_superuser is_superuser: Bool) -> models.User {
  models.User(
    id: "admin",
    email: "admin@example.com",
    is_active: True,
    is_superuser: is_superuser,
    is_verified: True,
    role_names: [],
    capabilities: [],
  )
}

fn make_shared(c: cache.Model) -> shared.Shared {
  shared.Shared(
    user: Some(make_user(is_superuser: True)),
    route: router.Home,
    previous_route: None,
    project_name: "",
    project_title: "",
    project_description: "",
    cache: c,
    viewers: [],
    anon_per_study: False,
    dicomweb_backend: "builtin",
    registration_enabled: False,
    translate: i18n.translate(i18n.En, _),
    locale: i18n.En,
  )
}

fn with_bucket(
  c: cache.Model,
  key: bucket.BucketKey,
  items: List(models.Record),
  next_cursor: Option(String),
) -> cache.Model {
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Live(0),
      items: items,
      next_cursor: next_cursor,
    )
  cache.Model(
    ..c,
    record_buckets: dict.insert(c.record_buckets, bucket.key_to_topic(key), b),
  )
}

fn with_bucket_failed_more(
  c: cache.Model,
  key: bucket.BucketKey,
  items: List(models.Record),
) -> cache.Model {
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Live(0),
      items: items,
      next_cursor: Some("c"),
      load_more_failed: True,
    )
  cache.Model(
    ..c,
    record_buckets: dict.insert(c.record_buckets, bucket.key_to_topic(key), b),
  )
}

fn base_patient() -> models.Patient {
  models.Patient(
    id: "P001",
    name: Some("Jane Roe"),
    anon_id: None,
    anon_name: None,
    auto_id: None,
    studies: None,
    records: None,
  )
}

fn make_patient() -> models.Patient {
  models.Patient(
    ..base_patient(),
    studies: Some([make_study(Some("CT Chest"))]),
  )
}

fn make_study(description: Option(String)) -> models.Study {
  models.Study(
    study_uid: "1.2.3",
    date: "2024-03-01",
    anon_uid: None,
    study_description: description,
    modalities_in_study: None,
    patient_id: "P001",
    patient: Some(base_patient()),
    series: None,
    records: None,
  )
}

fn make_series(description: Option(String)) -> models.Series {
  models.Series(
    series_uid: "1.2.3.4",
    series_description: description,
    series_number: 3,
    modality: Some("MR"),
    instance_count: None,
    anon_uid: None,
    study_uid: "1.2.3",
    study: Some(make_study(Some("CT Chest"))),
    records: Some([make_record(7), make_record(8)]),
  )
}

fn make_record(id: Int) -> models.Record {
  models.Record(
    id: Some(id),
    context_info: None,
    context_info_html: None,
    status: types.Pending,
    study_uid: Some("1.2.3"),
    series_uid: Some("1.2.3.4"),
    record_type_name: "liver_seg",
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

fn make_record_type() -> models.RecordType {
  models.RecordType(
    name: "liver_seg",
    description: None,
    label: Some("Liver segmentation"),
    slicer_script: None,
    slicer_script_args: None,
    slicer_result_validator: None,
    slicer_result_validator_args: None,
    data_schema: None,
    ui_schema: None,
    role_name: None,
    max_records: None,
    min_records: None,
    unique_by: None,
    parent_required: False,
    inherit_user_from_parent: False,
    editable: True,
    edit_window_days: None,
    viewer_mode: "single_series",
    allowed_viewers: None,
    level: types.Series,
    file_registry: None,
    constraint_role: None,
    records: None,
  )
}
