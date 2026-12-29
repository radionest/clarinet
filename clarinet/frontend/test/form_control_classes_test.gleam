// Issue #839: raw form controls carry their element-specific class. The
// fail-reason textarea uses `form-textarea` (min-height + vertical-only
// resize) and the status-override select uses `form-select`; the search input
// keeps `form-input`. Views are rendered to HTML with element.to_string, so
// the tests pin the rendered class attribute — computed CSS is checked in a
// browser, not here.
import api/models
import api/types
import api/workflow_models.{StatusTrigger, WorkflowGraph}
import cache
import clarinet_frontend/i18n
import gleam/dict
import gleam/option.{None, Some}
import gleam/string
import gleeunit/should
import lustre/element
import main
import pages/records/execute
import pages/search as search_page
import router
import shared
import store
import utils/load_status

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

fn make_shared() -> shared.Shared {
  shared.Shared(
    user: Some(make_admin()),
    route: router.RecordDetail("42"),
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

/// The opening tag of the first `tag` rendered after `anchor`, attributes
/// included — independent of attribute order and of any copy around it.
fn open_tag_after(html: String, anchor: String, tag: String) -> String {
  let assert Ok(#(_before_anchor, after_anchor)) =
    string.split_once(html, anchor)
  let assert Ok(#(_before_tag, from_tag)) = string.split_once(after_anchor, tag)
  let assert Ok(#(open_tag, _)) = string.split_once(from_tag, ">")
  open_tag
}

/// The app with the "Mark as Failed" prompt open, rendered to HTML.
fn fail_modal_html() -> String {
  let model =
    store.Model(
      ..store.init(),
      user: Some(make_admin()),
      checking_session: False,
      route: router.Records(dict.new()),
      modal_open: True,
      modal_content: store.FailRecordPrompt("42"),
    )
  main.view(model) |> element.to_string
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

/// The record page as seen by an admin, trigger picker open on a status
/// trigger — the state in which the status-override dropdown renders.
fn picker_html() -> String {
  let ctx =
    shared.Shared(
      ..make_shared(),
      cache: cache.put_record(cache.init(), make_record()),
    )
  let #(initial, _eff, _out) = execute.init("42", ctx)
  execute.view(
    execute.Model(
      ..initial,
      record_load_status: load_status.Loaded,
      workflow_load_status: load_status.Loaded,
      workflow_graph: Some(WorkflowGraph(
        nodes: [],
        edges: [],
        width: 100.0,
        height: 100.0,
      )),
      trigger_picker: execute.PickerOpen("record_type:p", StatusTrigger, None),
    ),
    ctx,
  )
  |> element.to_string
}

// --- Fail prompt: the reason textarea carries form-textarea ---

pub fn fail_prompt_textarea_uses_form_textarea_class_test() {
  let open_tag = open_tag_after(fail_modal_html(), "modal-title", "<textarea")
  open_tag |> string.contains("class=\"form-textarea\"") |> should.be_true
  open_tag |> string.contains("form-input") |> should.be_false
}

// --- Status override: the dropdown carries form-select ---

pub fn status_override_select_uses_form_select_class_test() {
  // Anchored on the picker's own container, not on "the first <select>" of
  // the page, so the assertion names this dropdown structurally even if an
  // earlier <select> is ever rendered above it.
  let open_tag =
    open_tag_after(picker_html(), "workflow-trigger-picker", "<select")
  open_tag |> string.contains("class=\"form-select\"") |> should.be_true
  open_tag |> string.contains("form-input") |> should.be_false
}

// --- Regression controls: behaviour the change must preserve. They pass
// before the fix and are not part of RED. ---

pub fn search_input_keeps_form_input_class_test() {
  let html =
    search_page.view(
      search_page.Model(query: "", results: None, loading: False),
      make_shared(),
    )
    |> element.to_string
  let open_tag = open_tag_after(html, "search-form", "<input")
  open_tag |> string.contains("class=\"form-input\"") |> should.be_true
}

pub fn fail_prompt_textarea_keeps_three_rows_test() {
  let open_tag = open_tag_after(fail_modal_html(), "modal-title", "<textarea")
  open_tag |> string.contains("rows=\"3\"") |> should.be_true
}
