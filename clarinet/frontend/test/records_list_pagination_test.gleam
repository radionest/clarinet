// Retry-only load-more rendering on the shared records widget and its page callers.
import api/models
import api/types
import cache
import cache/bucket
import clarinet_frontend/i18n
import components/records_list
import gleam/dict
import gleam/option.{None, Some}
import gleam/string
import gleeunit/should
import lustre/element
import pages/admin
import pages/records/list as records_page
import router
import shared
import storage_mock
import utils/records_query

fn make_shared(c: cache.Model) -> shared.Shared {
  shared.Shared(
    user: None,
    route: router.Records(dict.new()),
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

fn with_page_bucket(
  c: cache.Model,
  key: bucket.BucketKey,
  load_more_failed: Bool,
) -> cache.Model {
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Live(0),
      items: [make_record(1)],
      next_cursor: Some("c"),
      load_more_failed: load_more_failed,
    )
  cache.Model(
    ..c,
    record_buckets: dict.insert(c.record_buckets, bucket.key_to_topic(key), b),
  )
}

fn render_widget(
  status: bucket.BucketStatus,
  loading_more: Bool,
  retry_only: Bool,
) -> String {
  let config =
    records_list.Config(
      show_type_filter: False,
      show_patient_filter: False,
      show_user_filter: False,
      additional_filters: [],
      show_patient_columns: False,
      show_study_series: False,
      show_modality: False,
      empty_message: "No records",
      has_more: True,
      loading_more: loading_more,
      load_more_retry_only: retry_only,
      on_add_filter: fn(_k, _v) { Nil },
      on_remove_filter: fn(_k) { Nil },
      on_clear_filters: Nil,
      on_column_click: fn(_c) { Nil },
      on_load_more: Nil,
      status_cell: fn(_r) { element.none() },
      user_cell: None,
      actions_cell: None,
    )
  records_list.view(
    [make_record(1)],
    status,
    dict.new(),
    make_shared(cache.init()),
    config,
  )
  |> element.to_string
}

pub fn records_list_idle_keeps_sentinel_test() {
  let html = render_widget(bucket.Live(0), False, False)
  html |> string.contains("clarinet-sentinel") |> should.be_true
  html |> string.contains(">Load more</button>") |> should.be_true
}

pub fn records_list_retry_only_hides_sentinel_test() {
  let html = render_widget(bucket.Live(0), False, True)
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn records_list_loading_more_hides_button_and_sentinel_test() {
  let html = render_widget(bucket.Stale(0), True, True)
  html |> string.contains("loading-indicator") |> should.be_true
  html |> string.contains(">Load more</button>") |> should.be_false
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

fn render_records_page(load_more_failed: Bool) -> String {
  let model = records_page.Model(active_filters: dict.new())
  let key = bucket.Records(records_query.from_filters(model.active_filters))
  let ctx =
    make_shared(cache.init() |> with_page_bucket(key, load_more_failed))
  records_page.view(model, ctx) |> element.to_string
}

pub fn records_page_idle_keeps_sentinel_test() {
  render_records_page(False)
  |> string.contains("clarinet-sentinel")
  |> should.be_true
}

pub fn records_page_failed_more_hides_sentinel_test() {
  let html = render_records_page(True)
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

fn render_admin_page(load_more_failed: Bool) -> String {
  storage_mock.install()
  let #(model, _e, _o) = admin.init(dict.new(), make_shared(cache.init()))
  let key = bucket.Records(records_query.from_filters(model.active_filters))
  let ctx =
    make_shared(cache.init() |> with_page_bucket(key, load_more_failed))
  admin.view(model, ctx) |> element.to_string
}

pub fn admin_page_idle_keeps_sentinel_test() {
  render_admin_page(False)
  |> string.contains("clarinet-sentinel")
  |> should.be_true
}

pub fn admin_page_failed_more_hides_sentinel_test() {
  let html = render_admin_page(True)
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}
