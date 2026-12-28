import api/models.{type Record}
import gleam/option.{type Option, None, Some}

pub const ttl_ms: Int = 60_000

/// Server-side sort order for /records/find. Mirrors backend
/// `clarinet.utils.pagination.SortOrder`. The frontend builds this from
/// user-driven column clicks; the server actually performs the ordering
/// and keyset pagination, so it is part of the bucket key.
pub type SortOrder {
  ChangedAtDesc
  IdAsc
  IdDesc
  RecordTypeAsc
  RecordTypeDesc
  StatusAsc
  StatusDesc
  PatientAsc
  PatientDesc
  UserAsc
  UserDesc
  ModalityAsc
  ModalityDesc
  StudyDateAsc
  StudyDateDesc
}

/// Parameters for a /records/find query. Each distinct combination is a
/// distinct bucket key (and therefore a distinct cache entry, like a
/// TanStack Query `queryKey`).
pub type RecordsQuery {
  RecordsQuery(
    patient_id: Option(String),
    study_uid: Option(String),
    series_uid: Option(String),
    record_type_name: Option(String),
    role_name: Option(String),
    level: Option(String),
    record_status: Option(String),
    user_id: Option(String),
    // Tri-state assigned-user constraint, mirrors backend `wo_user`:
    // Some(True) — unassigned records only; user_id may still be attached
    // so the backend can apply caller-specific exclusions (unique_by
    // violations require user_id);
    // Some(False) — assigned only, pins an explicit user filter so the
    // backend's include_unassigned widening for regular users does not
    // mix free records into "assigned to X";
    // None — no constraint (default scope: the server decides, which for
    // regular users means own + unassigned).
    wo_user: Option(Bool),
    sort: SortOrder,
  )
}

pub type BucketKey {
  Records(query: RecordsQuery)
}

pub type BucketStatus {
  Cold
  Loading
  Live(loaded_at_ms: Int)
  Stale(loaded_at_ms: Int)
  Failed(err: String)
  LoadingMore(loaded_at_ms: Int)
}

pub type Bucket {
  Bucket(
    key: BucketKey,
    status: BucketStatus,
    items: List(Record),
    next_cursor: Option(String),
    total: Option(Int),
    loading_more: Bool,
    load_more_failed: Bool,
    refreshing: Bool,
    gen: Int,
  )
}

pub fn new(key: BucketKey) -> Bucket {
  Bucket(
    key: key,
    status: Cold,
    items: [],
    next_cursor: None,
    total: None,
    loading_more: False,
    load_more_failed: False,
    refreshing: False,
    gen: 0,
  )
}

pub fn is_fresh(status: BucketStatus, now_ms: Int) -> Bool {
  case status {
    Live(loaded_at) | LoadingMore(loaded_at) -> now_ms - loaded_at < ttl_ms
    _ -> False
  }
}

pub fn can_request_more(bucket: Bucket) -> Bool {
  case bucket.status {
    LoadingMore(_) | Loading -> False
    _ ->
      !bucket.loading_more
      && !bucket.refreshing
      && option.is_some(bucket.next_cursor)
  }
}

pub fn mark_stale(bucket: Bucket) -> Bucket {
  case bucket.status {
    Live(at) -> Bucket(..bucket, status: Stale(at))
    LoadingMore(at) -> Bucket(..bucket, status: Stale(at))
    _ -> bucket
  }
}

pub fn default_query() -> RecordsQuery {
  RecordsQuery(
    patient_id: None,
    study_uid: None,
    series_uid: None,
    record_type_name: None,
    role_name: None,
    level: None,
    record_status: None,
    user_id: None,
    wo_user: None,
    sort: ChangedAtDesc,
  )
}

pub fn query_with_patient(patient_id: String) -> RecordsQuery {
  RecordsQuery(..default_query(), patient_id: Some(patient_id))
}

pub fn query_with_study(study_uid: String) -> RecordsQuery {
  RecordsQuery(..default_query(), study_uid: Some(study_uid))
}

pub fn query_with_record_type(name: String) -> RecordsQuery {
  RecordsQuery(..default_query(), record_type_name: Some(name))
}

pub fn sort_to_backend_string(sort: SortOrder) -> String {
  case sort {
    ChangedAtDesc -> "changed_at_desc"
    IdAsc -> "id_asc"
    IdDesc -> "id_desc"
    RecordTypeAsc -> "record_type_asc"
    RecordTypeDesc -> "record_type_desc"
    StatusAsc -> "status_asc"
    StatusDesc -> "status_desc"
    PatientAsc -> "patient_asc"
    PatientDesc -> "patient_desc"
    UserAsc -> "user_asc"
    UserDesc -> "user_desc"
    ModalityAsc -> "modality_asc"
    ModalityDesc -> "modality_desc"
    StudyDateAsc -> "study_date_asc"
    StudyDateDesc -> "study_date_desc"
  }
}

/// Stable string representation of a bucket key. Used as the dict key in
/// `cache.Model.record_buckets`, so the encoding must be deterministic for
/// a given `RecordsQuery` value — same filters produce the same topic.
pub fn key_to_topic(key: BucketKey) -> String {
  let Records(q) = key
  // user_id and wo_user serialize independently, exactly mirroring the
  // request payload built by `cache.append_user_filter` — one logical
  // query == one cache entry.
  let parts = [
    "records",
    "sort=" <> sort_to_backend_string(q.sort),
    optional_part("patient", q.patient_id),
    optional_part("study", q.study_uid),
    optional_part("series", q.series_uid),
    optional_part("type", q.record_type_name),
    optional_part("role", q.role_name),
    optional_part("level", q.level),
    optional_part("status", q.record_status),
    optional_part("user", q.user_id),
    case q.wo_user {
      Some(True) -> "wo_user=1"
      Some(False) -> "wo_user=0"
      None -> ""
    },
  ]
  join_non_empty(parts, "|")
}

fn optional_part(label: String, value: Option(String)) -> String {
  case value {
    Some(v) -> label <> "=" <> v
    None -> ""
  }
}

fn join_non_empty(parts: List(String), sep: String) -> String {
  case parts {
    [] -> ""
    [first, ..rest] -> do_join(rest, first, sep)
  }
}

fn do_join(parts: List(String), acc: String, sep: String) -> String {
  case parts {
    [] -> acc
    [p, ..rest] ->
      case p {
        "" -> do_join(rest, acc, sep)
        _ -> do_join(rest, acc <> sep <> p, sep)
      }
  }
}
