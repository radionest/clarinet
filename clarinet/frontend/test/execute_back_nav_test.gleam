// Unit tests for back-navigation on the record execute page: NavigateBack,
// DeleteResult, CompleteRecordResult and FormSubmitSuccess follow
// shared.previous_route when set and, on direct URL entry, fall back to the
// admin-gated Records list for admins / Home for non-admins; the auto-return
// after a completing submit keeps only admins on the page. Effects are not
// executed — only the returned OutMsg list is asserted (same approach as
// unassign_user_test).
import api/models
import api/types
import cache
import clarinet_frontend/i18n
import gleam/dict
import gleam/option.{type Option, None, Some}
import gleam/string
import gleeunit/should
import lustre/element
import pages/records/execute
import router
import shared
import utils/load_status

// Default fixture user is an admin: the record-execute page is auth-gated, so
// a logged-out user never reaches it, and the direct-entry "Back" fallback is
// admin-aware — only admins fall back to the admin-gated Records list, while
// non-admins fall back to Home (see `back_target` in execute.gleam, #401).
fn make_admin_user() -> models.User {
  models.User(
    id: "admin",
    email: "admin@example.com",
    is_active: True,
    is_superuser: True,
    is_verified: True,
    role_names: [],
    capabilities: [],
  )
}

fn make_non_admin_user() -> models.User {
  models.User(..make_admin_user(), id: "u1", is_superuser: False)
}

fn make_shared(previous_route: Option(router.Route)) -> shared.Shared {
  make_shared_with_cache(previous_route, cache.init())
}

fn make_shared_with_cache(
  previous_route: Option(router.Route),
  c: cache.Model,
) -> shared.Shared {
  make_shared_for_user(Some(make_admin_user()), previous_route, c)
}

fn make_shared_for_user(
  user: Option(models.User),
  previous_route: Option(router.Route),
  c: cache.Model,
) -> shared.Shared {
  shared.Shared(
    user: user,
    route: router.RecordDetail("42"),
    previous_route: previous_route,
    project_name: "",
    project_title: "",
    project_description: "",
    cache: c,
    viewers: [],
    anon_per_study: False,
    dicomweb_backend: "builtin",
    registration_enabled: False,
    translate: fn(_) { "" },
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

fn make_execute_model(record_id: String) -> execute.Model {
  let #(model, _eff, _out) = execute.init(record_id, make_shared(None))
  model
}

// --- NavigateBack ---

pub fn navigate_back_uses_previous_route_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.NavigateBack,
      make_shared(Some(router.PatientDetail("p1"))),
    )
  out |> should.equal([shared.Navigate(router.PatientDetail("p1"))])
}

pub fn navigate_back_falls_back_to_records_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.NavigateBack,
      make_shared(None),
    )
  out |> should.equal([shared.Navigate(router.Records(dict.new()))])
}

pub fn navigate_back_non_admin_falls_back_to_home_test() {
  // The Records list is admin-gated, so a non-admin entering by direct URL
  // falls back to Home instead (mirror of the admin case above).
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.NavigateBack,
      make_shared_for_user(Some(make_non_admin_user()), None, cache.init()),
    )
  out |> should.equal([shared.Navigate(router.Home)])
}

pub fn navigate_back_logged_out_falls_back_to_home_test() {
  // Defensive: a logged-out user shouldn't reach this auth-gated page, but
  // `back_target`'s `None` user branch still falls back to Home rather than
  // the admin-gated Records list.
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.NavigateBack,
      make_shared_for_user(None, None, cache.init()),
    )
  out |> should.equal([shared.Navigate(router.Home)])
}

// --- CompleteRecordResult ---

pub fn complete_ok_navigates_to_previous_route_test() {
  let record = make_record()
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.CompleteRecordResult(Ok(record)),
      make_shared(Some(router.PatientDetail("p1"))),
    )
  // No ReloadRecord when leaving: the response is already cached.
  out
  |> should.equal([
    shared.SetLoading(False),
    shared.CacheRecord(record),
    shared.ShowSuccess("Record completed successfully"),
    shared.Navigate(router.PatientDetail("p1")),
  ])
}

pub fn complete_ok_without_previous_route_stays_test() {
  let record = make_record()
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.CompleteRecordResult(Ok(record)),
      make_shared(None),
    )
  out
  |> should.equal([
    shared.SetLoading(False),
    shared.CacheRecord(record),
    shared.ShowSuccess("Record completed successfully"),
    shared.ReloadRecord("42"),
  ])
}

pub fn complete_ok_non_admin_without_previous_route_goes_home_test() {
  // A non-admin's next task waits on the dashboard, so a record without a
  // form returns there even when no origin is known.
  let record = make_record()
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.CompleteRecordResult(Ok(record)),
      make_shared_for_user(Some(make_non_admin_user()), None, cache.init()),
    )
  out
  |> should.equal([
    shared.SetLoading(False),
    shared.CacheRecord(record),
    shared.ShowSuccess("Record completed successfully"),
    shared.Navigate(router.Home),
  ])
}

// --- FormSubmitSuccess ---

pub fn form_submit_success_navigates_to_previous_route_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      make_shared(Some(router.StudyDetail("1.2.3"))),
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
    shared.Navigate(router.StudyDetail("1.2.3")),
  ])
}

pub fn form_submit_success_without_previous_route_stays_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      make_shared(None),
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
  ])
}

pub fn form_submit_on_finished_record_stays_test() {
  // Cached record is already Finished → the submit was an edit-window
  // PATCH, not a completing POST: no auto-return even with previous_route.
  let finished = models.Record(..make_record(), status: types.Finished)
  let shared_ctx =
    make_shared_with_cache(
      Some(router.PatientDetail("p1")),
      cache.put_record(cache.init(), finished),
    )
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      shared_ctx,
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
  ])
}

pub fn form_submit_success_non_admin_returns_to_dashboard_test() {
  // The take-a-task loop: dashboard → record → answer → dashboard.
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      make_shared_for_user(
        Some(make_non_admin_user()),
        Some(router.Home),
        cache.init(),
      ),
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
    shared.Navigate(router.Home),
  ])
}

pub fn form_submit_success_non_admin_without_previous_route_goes_home_test() {
  // Page refresh or direct URL: no origin is known, yet a non-admin's next
  // task waits on the dashboard.
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      make_shared_for_user(Some(make_non_admin_user()), None, cache.init()),
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
    shared.Navigate(router.Home),
  ])
}

pub fn form_submit_on_finished_record_non_admin_stays_test() {
  // The edit-window PATCH guard holds for non-admins too: re-answering a
  // finished record is not taking the next task.
  let finished = models.Record(..make_record(), status: types.Finished)
  let shared_ctx =
    make_shared_for_user(
      Some(make_non_admin_user()),
      None,
      cache.put_record(cache.init(), finished),
    )
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.FormSubmitSuccess,
      shared_ctx,
    )
  out
  |> should.equal([
    shared.ShowSuccess("Record data submitted successfully"),
    shared.ReloadRecord("42"),
  ])
}

// --- DeleteResult ---

pub fn delete_ok_navigates_to_previous_route_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.DeleteResult(Ok(Nil)),
      make_shared(Some(router.PatientDetail("p1"))),
    )
  out
  |> should.equal([
    shared.SetLoading(False),
    shared.InvalidateAllRecordBuckets,
    shared.ShowSuccess("Record deleted successfully"),
    shared.Navigate(router.PatientDetail("p1")),
  ])
}

pub fn delete_ok_without_previous_falls_back_to_records_test() {
  let #(_model, _eff, out) =
    execute.update(
      make_execute_model("42"),
      execute.DeleteResult(Ok(Nil)),
      make_shared(None),
    )
  out
  |> should.equal([
    shared.SetLoading(False),
    shared.InvalidateAllRecordBuckets,
    shared.ShowSuccess("Record deleted successfully"),
    shared.Navigate(router.Records(dict.new())),
  ])
}

// --- Back button label ---

fn render_back_button_html(previous_route: Option(router.Route)) -> String {
  render_back_button_html_for_user(previous_route, Some(make_admin_user()))
}

/// The page's HTML with the Back button as seen by `user` (`None` = logged
/// out); the default helper above renders as an admin.
fn render_back_button_html_for_user(
  previous_route: Option(router.Route),
  user: Option(models.User),
) -> String {
  let shared_ctx =
    shared.Shared(
      ..make_shared_for_user(
        user,
        previous_route,
        cache.put_record(cache.init(), make_record()),
      ),
      translate: i18n.translate(i18n.En, _),
    )
  let model =
    execute.Model(
      ..make_execute_model("42"),
      record_load_status: load_status.Loaded,
    )
  element.to_string(execute.view(model, shared_ctx))
}

pub fn back_button_label_names_patient_target_test() {
  render_back_button_html(Some(router.PatientDetail("p1")))
  |> string.contains("Back to Patient")
  |> should.be_true
}

pub fn back_button_label_names_series_target_test() {
  render_back_button_html(Some(router.SeriesDetail("1.2.3.4")))
  |> string.contains("Back to Series")
  |> should.be_true
}

pub fn back_button_label_names_study_target_test() {
  render_back_button_html(Some(router.StudyDetail("1.2.3")))
  |> string.contains("Back to Study")
  |> should.be_true
}

pub fn back_button_label_falls_back_to_records_test() {
  render_back_button_html(None)
  |> string.contains("Back to Records")
  |> should.be_true
}

pub fn back_button_label_generic_for_other_routes_test() {
  let html = render_back_button_html(Some(router.Home))
  html |> string.contains("Back to") |> should.be_false
  html |> string.contains(">Back<") |> should.be_true
}

pub fn back_button_label_generic_for_non_admin_direct_entry_test() {
  // Direct entry (no origin): the Records list is admin-gated, so a
  // non-admin's Back leads to the dashboard and keeps the generic label.
  let html =
    render_back_button_html_for_user(None, Some(make_non_admin_user()))
  html |> string.contains("Back to Records") |> should.be_false
  html |> string.contains(">Back<") |> should.be_true
  // Guards against a vacuous pass: the admin-only "Add Record" button is
  // absent, so the page really rendered for a non-admin.
  html |> string.contains("Add Record") |> should.be_false
}

pub fn back_button_label_generic_for_logged_out_direct_entry_test() {
  // Defensive, mirroring `navigate_back_logged_out_falls_back_to_home_test`:
  // the page is auth-gated, but the `None` user branch of `back_target`
  // leads to Home, so the label must not promise the Records list.
  let html = render_back_button_html_for_user(None, None)
  html |> string.contains("Back to Records") |> should.be_false
  html |> string.contains(">Back<") |> should.be_true
  html |> string.contains("Add Record") |> should.be_false
}
