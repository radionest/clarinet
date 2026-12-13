// Unit tests for utils/records_query.
import cache/bucket.{
  IdAsc, ModalityDesc, PatientAsc, RecordTypeDesc, StatusAsc, StudyDateAsc,
  StudyDateDesc, UserDesc,
}
import gleam/dict
import gleam/option.{None, Some}
import gleeunit/should
import utils/record_filters
import utils/records_query

// --- from_filters: maps user filter dict to RecordsQuery ---

pub fn from_filters_empty_test() {
  let q = records_query.from_filters(dict.new())
  q.patient_id |> should.equal(None)
  q.study_uid |> should.equal(None)
  q.series_uid |> should.equal(None)
  q.role_name |> should.equal(None)
  q.level |> should.equal(None)
  q.record_type_name |> should.equal(None)
  q.record_status |> should.equal(None)
  q.user_id |> should.equal(None)
  q.wo_user |> should.equal(None)
  // Defaults to IdAsc to match `default_sort_col = "id"` in the list pages,
  // so the column the UI arrows-up matches the order the backend returns.
  q.sort |> should.equal(IdAsc)
}

pub fn from_filters_status_test() {
  let q =
    records_query.from_filters(dict.from_list([#("status", "failed")]))
  q.record_status |> should.equal(Some("failed"))
}

pub fn from_filters_record_type_test() {
  let q =
    records_query.from_filters(dict.from_list([#("record_type", "biopsy")]))
  q.record_type_name |> should.equal(Some("biopsy"))
}

pub fn from_filters_patient_test() {
  let q = records_query.from_filters(dict.from_list([#("patient", "PAT42")]))
  q.patient_id |> should.equal(Some("PAT42"))
}

pub fn from_filters_role_and_level_test() {
  let q =
    records_query.from_filters(
      dict.from_list([#("role", "radiologist"), #("level", "STUDY")]),
    )
  q.role_name |> should.equal(Some("radiologist"))
  q.level |> should.equal(Some("STUDY"))
}

pub fn from_filters_study_value_test() {
  let q =
    records_query.from_filters(
      dict.from_list([#("study_series", "study:1.2.3")]),
    )
  q.study_uid |> should.equal(Some("1.2.3"))
  q.series_uid |> should.equal(None)
}

pub fn from_filters_series_value_test() {
  let q =
    records_query.from_filters(
      dict.from_list([#("study_series", "series:1.2.3.4")]),
    )
  q.study_uid |> should.equal(None)
  q.series_uid |> should.equal(Some("1.2.3.4"))
}

pub fn from_filters_invalid_study_series_value_is_ignored_test() {
  let q =
    records_query.from_filters(dict.from_list([#("study_series", "1.2.3.4")]))
  q.study_uid |> should.equal(None)
  q.series_uid |> should.equal(None)
}

pub fn from_filters_user_uuid_test() {
  // An explicit user id pins wo_user=Some(False) so the backend's
  // include_unassigned widening can't mix free records into the result.
  let q =
    records_query.from_filters(dict.from_list([#("user", "uid-xyz")]))
  q.user_id |> should.equal(Some("uid-xyz"))
  q.wo_user |> should.equal(Some(False))
}

pub fn from_filters_user_unassigned_test() {
  // "__unassigned__" must translate to wo_user=Some(True), user_id=None.
  let q =
    records_query.from_filters(
      dict.from_list([#("user", record_filters.unassigned_user_value)]),
    )
  q.user_id |> should.equal(None)
  q.wo_user |> should.equal(Some(True))
}

pub fn from_filters_combined_test() {
  let filters =
    dict.from_list([
      #("status", "pending"),
      #("record_type", "biopsy"),
      #("patient", "PAT1"),
    ])
  let q = records_query.from_filters(filters)
  q.record_status |> should.equal(Some("pending"))
  q.record_type_name |> should.equal(Some("biopsy"))
  q.patient_id |> should.equal(Some("PAT1"))
}

// --- parse_sort_from_filters: filter dict → SortOrder ---

pub fn parse_sort_missing_defaults_to_id_asc_test() {
  records_query.parse_sort_from_filters(dict.new())
  |> should.equal(IdAsc)
}

pub fn parse_sort_patient_asc_test() {
  let filters =
    dict.from_list([#("sort", "patient"), #("sort_dir", "asc")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(PatientAsc)
}

pub fn parse_sort_status_asc_default_dir_test() {
  // No sort_dir defaults to ascending.
  let filters = dict.from_list([#("sort", "status")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(StatusAsc)
}

pub fn parse_sort_record_type_desc_test() {
  let filters =
    dict.from_list([#("sort", "record_type"), #("sort_dir", "desc")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(RecordTypeDesc)
}

pub fn parse_sort_user_desc_test() {
  let filters = dict.from_list([#("sort", "user"), #("sort_dir", "desc")])
  records_query.parse_sort_from_filters(filters) |> should.equal(UserDesc)
}

pub fn parse_sort_modality_desc_test() {
  let filters =
    dict.from_list([#("sort", "modality"), #("sort_dir", "desc")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(ModalityDesc)
}

pub fn parse_sort_study_date_asc_test() {
  let filters = dict.from_list([#("sort", "study_date")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(StudyDateAsc)
}

pub fn parse_sort_study_date_desc_test() {
  let filters =
    dict.from_list([#("sort", "study_date"), #("sort_dir", "desc")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(StudyDateDesc)
}

pub fn parse_sort_unknown_column_falls_back_test() {
  let filters = dict.from_list([#("sort", "made_up_column")])
  records_query.parse_sort_from_filters(filters)
  |> should.equal(IdAsc)
}

// --- with_user_scope: layers user filter on a query ---

pub fn with_user_scope_overrides_user_id_test() {
  let scoped =
    records_query.with_user_scope(bucket.default_query(), "user-42")
  scoped.user_id |> should.equal(Some("user-42"))
  scoped.wo_user |> should.equal(None)
}

pub fn with_user_scope_clears_wo_user_test() {
  // Scope reset leaves wo_user unconstrained (None), not Some(False) —
  // regular users must keep seeing unassigned records in the default view.
  let q = bucket.RecordsQuery(..bucket.default_query(), wo_user: Some(True))
  let scoped = records_query.with_user_scope(q, "user-42")
  scoped.wo_user |> should.equal(None)
  scoped.user_id |> should.equal(Some("user-42"))
}

// --- scope_for_user: non-admin scope vs explicit user filter ---

pub fn scope_for_user_own_id_passes_through_test() {
  // "Assigned to me" quick action: the strict filter from from_filters
  // (wo_user: Some(False)) must survive scoping.
  let filters = dict.from_list([#("status", "pending"), #("user", "me-1")])
  let q = records_query.from_filters(filters)
  let scoped = records_query.scope_for_user(q, filters, "me-1")
  scoped.user_id |> should.equal(Some("me-1"))
  scoped.wo_user |> should.equal(Some(False))
}

pub fn scope_for_user_unassigned_attaches_caller_test() {
  // Free-tasks view: the caller's id rides along with wo_user=Some(True)
  // so the backend's unique-per-user violation filter (which requires
  // user_id) hides free records the caller can't actually claim.
  let filters =
    dict.from_list([#("user", record_filters.unassigned_user_value)])
  let q = records_query.from_filters(filters)
  let scoped = records_query.scope_for_user(q, filters, "me-1")
  scoped.user_id |> should.equal(Some("me-1"))
  scoped.wo_user |> should.equal(Some(True))
}

pub fn scope_for_user_foreign_id_is_clobbered_test() {
  // A non-admin must not browse another user's records via a crafted URL —
  // any foreign id falls back to the caller's own scope.
  let filters = dict.from_list([#("user", "someone-else")])
  let q = records_query.from_filters(filters)
  let scoped = records_query.scope_for_user(q, filters, "me-1")
  scoped.user_id |> should.equal(Some("me-1"))
  scoped.wo_user |> should.equal(None)
}

pub fn scope_for_user_no_filter_applies_own_scope_test() {
  let filters = dict.new()
  let q = records_query.from_filters(filters)
  let scoped = records_query.scope_for_user(q, filters, "me-1")
  scoped.user_id |> should.equal(Some("me-1"))
  scoped.wo_user |> should.equal(None)
}
