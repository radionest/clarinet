// Cache module — self-contained MVU for global entity caches
import api/admin
import api/models.{
  type Patient, type Record, type RecordFilterOptions, type RecordType,
  type RecordTypeStats, type Series, type Study, type User,
}
import api/patients
import api/record_page.{type RecordPage}
import api/records
import api/series as series_api
import api/studies
import api/sse_events
import api/types.{type ApiError}
import api/users
import cache/bucket.{type Bucket, type BucketKey, type BucketStatus}
import cache/bucket_lru
import gleam/dict.{type Dict}
import gleam/int
import gleam/javascript/promise.{type Promise}
import gleam/json
import gleam/list
import gleam/option.{type Option, None, Some}
import lustre/effect.{type Effect}
import plinth/javascript/global
import utils/list_paging
import utils/time

// --- Model ---

pub type Model {
  Model(
    studies: Dict(String, Study),
    series: Dict(String, Series),
    records: Dict(String, Record),
    record_types: Dict(String, RecordType),
    patients: Dict(String, Patient),
    users: Dict(String, User),
    record_type_stats: Option(List(RecordTypeStats)),
    record_buckets: Dict(String, Bucket),
    // Distinct values for filter dropdowns on /records and /admin.
    // None = not yet loaded; cleared via InvalidateFilterOptions when
    // records are mutated.
    filter_options: Option(RecordFilterOptions),
    // True while a 750ms SSE refetch debounce is scheduled (dedup only;
    // the timer is never cancelled, so its id need not be stored).
    sse_debounce: Bool,
  )
}

// --- Msg ---

pub type Msg {
  // Bulk loads
  LoadStudies
  StudiesLoaded(Result(List(Study), ApiError))
  LoadRecords(is_admin: Bool)
  RecordsLoaded(Result(List(Record), ApiError))
  LoadUsers
  UsersLoaded(Result(List(User), ApiError))
  LoadPatients
  PatientsLoaded(Result(List(Patient), ApiError))
  LoadRecordTypes
  RecordTypesLoaded(Result(List(RecordType), ApiError))
  LoadRecordTypeStats
  RecordTypeStatsLoaded(Result(List(RecordTypeStats), ApiError))

  // Single-entity loads
  LoadRecordDetail(id: String, current_user: Option(User))
  RecordDetailLoaded(
    current_user: Option(User),
    result: Result(Record, ApiError),
  )
  LoadPatientDetail(id: String)
  PatientDetailLoaded(Result(Patient, ApiError))
  LoadSeriesDetail(uid: String)
  SeriesDetailLoaded(Result(Series, ApiError))

  // Auto-assign follow-up (result of OutMsg.AutoAssign)
  AutoAssignResult(Result(Record, ApiError))

  // Bucket-based pagination
  FetchBucketMsg(key: BucketKey)
  FetchMoreMsg(key: BucketKey)
  BucketLoaded(
    key: BucketKey,
    gen: Int,
    result: Result(RecordPage, ApiError),
  )
  BucketMoreLoaded(
    key: BucketKey,
    gen: Int,
    result: Result(RecordPage, ApiError),
  )
  InvalidateBucketMsg(key: BucketKey)
  InvalidateAllRecordBucketsMsg

  // Filter dropdown options (RBAC-scoped distinct values from backend)
  LoadFilterOptions
  FilterOptionsLoaded(Result(RecordFilterOptions, ApiError))
  InvalidateFilterOptions

  // SSE event-driven invalidation
  SseEntityEvent(event: sse_events.EntityEvent)
  SseRecordRefetched(id: String, result: Result(Record, ApiError))
  RefetchStaleBuckets
}

// --- OutMsg ---

pub type OutMsg {
  /// Route through main.handle_api_error (session expiry, logging, etc.)
  ApiFailure(err: ApiError, fallback_msg: String)
  /// Toggle store.Model.loading (global flag still lives in store)
  Loading(Bool)
  /// Auto-assign a pending/inwork record to the current user
  AutoAssign(record_id: Int, user_id: String)
}

// --- Init ---

pub fn init() -> Model {
  Model(
    studies: dict.new(),
    series: dict.new(),
    records: dict.new(),
    record_types: dict.new(),
    patients: dict.new(),
    users: dict.new(),
    record_type_stats: None,
    record_buckets: dict.new(),
    filter_options: None,
    sse_debounce: False,
  )
}

// --- Update ---

pub fn update(model: Model, msg: Msg) -> #(Model, Effect(Msg), List(OutMsg)) {
  case msg {
    // --- Studies ---
    LoadStudies -> #(model, load_effect(studies.get_studies, StudiesLoaded), [
      Loading(True),
    ])

    StudiesLoaded(Ok(list_)) -> {
      // Rebuild from server snapshot so deleted entities disappear.
      let studies =
        list.fold(list_, dict.new(), fn(acc, s) {
          dict.insert(acc, s.study_uid, s)
        })
      #(Model(..model, studies: studies), effect.none(), [Loading(False)])
    }

    StudiesLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load studies"),
    ])

    // --- Records (legacy, kept for compatibility) ---
    LoadRecords(_is_admin) -> #(model, effect.none(), [])

    RecordsLoaded(_) -> #(model, effect.none(), [])

    // --- Users ---
    LoadUsers -> #(model, load_effect(users.get_users, UsersLoaded), [
      Loading(True),
    ])

    UsersLoaded(Ok(list_)) -> {
      let users =
        list.fold(list_, dict.new(), fn(acc, u) { dict.insert(acc, u.id, u) })
      #(Model(..model, users: users), effect.none(), [Loading(False)])
    }

    UsersLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load users"),
    ])

    // --- Patients ---
    LoadPatients -> #(model, load_effect(patients.get_patients, PatientsLoaded), [
      Loading(True),
    ])

    PatientsLoaded(Ok(list_)) -> {
      let patients =
        list.fold(list_, dict.new(), fn(acc, p) {
          dict.insert(acc, p.id, p)
        })
      #(Model(..model, patients: patients), effect.none(), [Loading(False)])
    }

    PatientsLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load patients"),
    ])

    // --- Record Types ---
    LoadRecordTypes -> #(
      model,
      load_effect(records.get_record_types, RecordTypesLoaded),
      [Loading(True)],
    )

    RecordTypesLoaded(Ok(list_)) -> {
      let record_types =
        list.fold(list_, dict.new(), fn(acc, rt) {
          dict.insert(acc, rt.name, rt)
        })
      #(Model(..model, record_types: record_types), effect.none(), [
        Loading(False),
      ])
    }

    RecordTypesLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load record types"),
    ])

    // --- Record Type Stats ---
    LoadRecordTypeStats -> #(
      model,
      load_effect(admin.get_record_type_stats, RecordTypeStatsLoaded),
      [Loading(True)],
    )

    RecordTypeStatsLoaded(Ok(stats)) -> #(
      Model(..model, record_type_stats: Some(stats)),
      effect.none(),
      [Loading(False)],
    )

    RecordTypeStatsLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load record type statistics"),
    ])

    // --- Record Detail (with auto-assign) ---
    LoadRecordDetail(id, current_user) -> {
      let eff = {
        use dispatch <- effect.from
        records.get_record(id)
        |> promise.tap(fn(result) {
          dispatch(RecordDetailLoaded(current_user, result))
        })
        Nil
      }
      #(model, eff, [Loading(True)])
    }

    RecordDetailLoaded(current_user, Ok(record)) -> {
      let new_model = put_record(model, record)
      // Auto-assign unassigned Pending/InWork records to the current user
      let out_msgs = case record.user_id, record.status, current_user {
        None, types.Pending, Some(models.User(id: uid, ..))
        | None, types.InWork, Some(models.User(id: uid, ..))
        ->
          case record.id {
            Some(rid) -> [Loading(False), AutoAssign(rid, uid)]
            None -> [Loading(False)]
          }
        _, _, _ -> [Loading(False)]
      }
      #(new_model, effect.none(), out_msgs)
    }

    RecordDetailLoaded(_, Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load record"),
    ])

    // --- Patient Detail ---
    LoadPatientDetail(id) -> {
      let eff = {
        use dispatch <- effect.from
        patients.get_patient(id)
        |> promise.tap(fn(result) { dispatch(PatientDetailLoaded(result)) })
        Nil
      }
      #(model, eff, [Loading(True)])
    }

    PatientDetailLoaded(Ok(patient)) -> #(
      put_patient(model, patient),
      effect.none(),
      [Loading(False)],
    )

    PatientDetailLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load patient"),
    ])

    // --- Series Detail ---
    LoadSeriesDetail(uid) -> {
      let eff = {
        use dispatch <- effect.from
        series_api.get_series(uid)
        |> promise.tap(fn(result) { dispatch(SeriesDetailLoaded(result)) })
        Nil
      }
      #(model, eff, [Loading(True)])
    }

    SeriesDetailLoaded(Ok(series_)) -> #(
      put_series(model, series_),
      effect.none(),
      [Loading(False)],
    )

    SeriesDetailLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load series"),
    ])

    // --- Auto-assign follow-up ---
    AutoAssignResult(Ok(record)) -> #(
      put_record(model, record),
      effect.none(),
      [],
    )

    // Silently ignore failed auto-assign — admin can still work without it
    AutoAssignResult(Error(_)) -> #(model, effect.none(), [])

    // --- Record Buckets ---
    FetchBucketMsg(key) -> {
      let topic = bucket.key_to_topic(key)
      let now = now_ms()
      let is_fresh = case dict.get(model.record_buckets, topic) {
        Ok(b) -> bucket.is_fresh(b.status, now)
        Error(_) -> False
      }
      case is_fresh {
        True -> #(model, effect.none(), [])
        False -> {
          // Preserve existing items for stale-while-revalidate
          let #(b, limit) = case dict.get(model.record_buckets, topic) {
            Ok(existing) -> #(
              bucket.Bucket(
                ..existing,
                status: bucket.Loading,
                loading_more: False,
                load_more_failed: False,
                refreshing: True,
                gen: existing.gen + 1,
              ),
              list_paging.refresh_limit(list.length(existing.items)),
            )
            Error(_) -> #(
              bucket.Bucket(
                key: key,
                status: bucket.Loading,
                items: [],
                next_cursor: None,
                total: None,
                loading_more: False,
                load_more_failed: False,
                refreshing: True,
                gen: 0,
              ),
              list_paging.page_size,
            )
          }
          let new_buckets = bucket_lru.insert_bounded(model.record_buckets, topic, b)
          #(
            Model(..model, record_buckets: new_buckets),
            fetch_bucket_effect(key, b.gen, None, limit),
            [],
          )
        }
      }
    }

    FetchMoreMsg(key) -> {
      let topic = bucket.key_to_topic(key)
      case dict.get(model.record_buckets, topic) {
        Ok(b) ->
          case bucket.can_request_more(b) {
            False -> #(model, effect.none(), [])
            True -> {
              let updated =
                bucket.Bucket(
                  ..b,
                  status: bucket.LoadingMore(now_ms()),
                  loading_more: True,
                  load_more_failed: False,
                )
              // Key already exists (FetchMoreMsg fires from an Ok bucket),
              // so insert can't grow the dict — plain insert is enough.
              let new_buckets =
                dict.insert(model.record_buckets, topic, updated)
              #(
                Model(..model, record_buckets: new_buckets),
                fetch_bucket_more_effect(key, b.gen, b.next_cursor),
                [],
              )
            }
          }
        Error(_) -> #(model, effect.none(), [])
      }
    }

    BucketLoaded(key, gen, result) -> {
      let topic = bucket.key_to_topic(key)
      case dict.get(model.record_buckets, topic) {
        Ok(b) ->
          case b.gen == gen {
            False -> #(model, effect.none(), [])
            True ->
              case result {
                Ok(page) -> {
                  let b =
                    bucket.Bucket(
                      ..b,
                      status: bucket.Live(now_ms()),
                      items: page.items,
                      next_cursor: page.next_cursor,
                      total: page.total,
                      loading_more: False,
                      load_more_failed: False,
                      refreshing: False,
                    )
                  let new_buckets =
                    bucket_lru.insert_bounded(model.record_buckets, topic, b)
                  // Also upsert items into secondary records dict
                  let new_records = upsert_records_dict(model.records, page.items)
                  #(
                    Model(
                      ..model,
                      record_buckets: new_buckets,
                      records: new_records,
                    ),
                    effect.none(),
                    [],
                  )
                }

                Error(err) -> {
                  // Preserve existing items on failure (stale-while-revalidate)
                  let updated =
                    bucket.Bucket(
                      ..b,
                      status: bucket.Failed(api_error_msg(err)),
                      loading_more: False,
                      load_more_failed: False,
                      refreshing: False,
                    )
                  let new_buckets =
                    bucket_lru.insert_bounded(model.record_buckets, topic, updated)
                  #(
                    Model(..model, record_buckets: new_buckets),
                    effect.none(),
                    [ApiFailure(err, "Failed to load records")],
                  )
                }
              }
          }
        Error(_) -> #(model, effect.none(), [])
      }
    }

    BucketMoreLoaded(key, gen, result) -> {
      let topic = bucket.key_to_topic(key)
      case dict.get(model.record_buckets, topic) {
        Ok(b) ->
          case b.gen == gen {
            False -> #(model, effect.none(), [])
            True -> {
              // Keep a pending Stale marker so RefetchStaleBuckets still runs.
              let next_status = case b.status {
                bucket.Stale(_) -> b.status
                _ -> bucket.Live(now_ms())
              }
              case result {
                Ok(page) -> {
                  let updated =
                    bucket.Bucket(
                      ..b,
                      status: next_status,
                      items: list_paging.append_new(
                        b.items,
                        page.items,
                        fn(r) { r.id },
                      ),
                      next_cursor: page.next_cursor,
                      total: b.total,
                      loading_more: False,
                      load_more_failed: False,
                    )
                  // Existing key — plain insert keeps the dict size unchanged.
                  let new_buckets =
                    dict.insert(model.record_buckets, topic, updated)
                  let new_records = upsert_records_dict(model.records, page.items)
                  #(
                    Model(
                      ..model,
                      record_buckets: new_buckets,
                      records: new_records,
                    ),
                    effect.none(),
                    [],
                  )
                }

                Error(err) -> {
                  // Revert next-page loading, keep existing items and cursor.
                  let updated =
                    bucket.Bucket(
                      ..b,
                      status: next_status,
                      loading_more: False,
                      load_more_failed: True,
                    )
                  let new_buckets =
                    dict.insert(model.record_buckets, topic, updated)
                  #(
                    Model(..model, record_buckets: new_buckets),
                    effect.none(),
                    [ApiFailure(err, "Failed to load more records")],
                  )
                }
              }
            }
          }
        Error(_) -> #(model, effect.none(), [])
      }
    }

    InvalidateBucketMsg(key) -> {
      let topic = bucket.key_to_topic(key)
      case dict.get(model.record_buckets, topic) {
        Ok(b) -> {
          // Status-only update on an existing key — no eviction needed.
          let new_buckets =
            dict.insert(model.record_buckets, topic, bucket.mark_stale(b))
          #(Model(..model, record_buckets: new_buckets), effect.none(), [])
        }
        Error(_) -> #(model, effect.none(), [])
      }
    }

    InvalidateAllRecordBucketsMsg -> {
      let new_buckets =
        dict.map_values(model.record_buckets, fn(_k, b) {
          bucket.mark_stale(b)
        })
      #(Model(..model, record_buckets: new_buckets), effect.none(), [])
    }

    // --- Filter Options ---
    // No-op when the slot is already populated — pages re-emit
    // ReloadFilterOptions on every mount; without this guard navigating
    // between /records and /admin would refetch the RBAC-scoped distinct
    // values for nothing.
    LoadFilterOptions -> {
      case model.filter_options {
        Some(_) -> #(model, effect.none(), [])
        None -> #(
          model,
          load_effect(records.get_filter_options, FilterOptionsLoaded),
          [Loading(True)],
        )
      }
    }

    FilterOptionsLoaded(Ok(options)) -> #(
      Model(..model, filter_options: Some(options)),
      effect.none(),
      [Loading(False)],
    )

    FilterOptionsLoaded(Error(err)) -> #(model, effect.none(), [
      ApiFailure(err, "Failed to load filter options"),
    ])

    // Invalidate + immediate reload: after a record mutation the dropdowns
    // would otherwise collapse to empty until the next page init.
    InvalidateFilterOptions -> #(
      Model(..model, filter_options: None),
      load_effect(records.get_filter_options, FilterOptionsLoaded),
      [],
    )

    // --- SSE event-driven invalidation ---
    SseEntityEvent(event) -> handle_sse_entity(model, event)

    SseRecordRefetched(_id, Ok(record)) -> {
      let model = put_record(model, record)
      #(upsert_record_in_buckets(model, record), effect.none(), [])
    }

    // 403/404 on refetch (lost visibility or deleted) — drop it everywhere.
    SseRecordRefetched(id, Error(_)) -> #(
      Model(
        ..model,
        records: dict.delete(model.records, id),
        record_buckets: remove_record_from_buckets(model.record_buckets, id),
      ),
      effect.none(),
      [],
    )

    RefetchStaleBuckets -> {
      let now = now_ms()
      let #(new_buckets, refetch_effs) =
        dict.fold(model.record_buckets, #(dict.new(), []), fn(acc, topic, b) {
          let #(buckets_acc, effs_acc) = acc
          case b.status {
            bucket.Stale(loaded_at) ->
              case now - loaded_at > 600_000 {
                // Older than 10 min: drop from the LRU instead of refetching.
                True -> #(buckets_acc, effs_acc)
                // Silent refetch (no Loading status) — stale-while-revalidate.
                False -> {
                  let next_gen = b.gen + 1
                  let updated =
                    bucket.Bucket(
                      ..b,
                      refreshing: True,
                      loading_more: False,
                      load_more_failed: False,
                      gen: next_gen,
                    )
                  #(dict.insert(buckets_acc, topic, updated), [
                    fetch_bucket_effect(
                      b.key,
                      next_gen,
                      None,
                      list_paging.refresh_limit(list.length(b.items)),
                    ),
                    ..effs_acc
                  ])
                }
              }
            _ -> #(dict.insert(buckets_acc, topic, b), effs_acc)
          }
        })
      // Only refresh slots that are actually loaded — avoids redundant fetches
      // and, after logout (cache reset to None), a stray 401 from a debounce
      // timer that fires post-logout.
      let filter_eff = case model.filter_options {
        Some(_) -> [dispatch_self(InvalidateFilterOptions)]
        None -> []
      }
      let stats_eff = case model.record_type_stats {
        Some(_) -> [dispatch_self(LoadRecordTypeStats)]
        None -> []
      }
      #(
        Model(..model, record_buckets: new_buckets, sse_debounce: False),
        effect.batch(list.flatten([refetch_effs, filter_eff, stats_eff])),
        [],
      )
    }
  }
}

// --- Cache mutators (called from main.apply_out_msgs on CacheX OutMsg) ---

pub fn put_study(model: Model, study: Study) -> Model {
  Model(..model, studies: dict.insert(model.studies, study.study_uid, study))
}

pub fn put_series(model: Model, s: Series) -> Model {
  Model(..model, series: dict.insert(model.series, s.series_uid, s))
}

pub fn put_record(model: Model, record: Record) -> Model {
  case record.id {
    Some(id) ->
      Model(
        ..model,
        records: dict.insert(model.records, int.to_string(id), record),
      )
    None -> model
  }
}

pub fn put_record_type(model: Model, rt: RecordType) -> Model {
  Model(..model, record_types: dict.insert(model.record_types, rt.name, rt))
}

pub fn put_patient(model: Model, patient: Patient) -> Model {
  Model(..model, patients: dict.insert(model.patients, patient.id, patient))
}

// --- Bucket helpers (public) ---

pub fn bucket_items(model: Model, key: BucketKey) -> List(Record) {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> b.items
    Error(_) -> []
  }
}

pub fn bucket_has_more(model: Model, key: BucketKey) -> Bool {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> option.is_some(b.next_cursor)
    Error(_) -> False
  }
}

pub fn bucket_total(model: Model, key: BucketKey) -> Option(Int) {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> b.total
    Error(_) -> None
  }
}

pub fn bucket_status(model: Model, key: BucketKey) -> BucketStatus {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> b.status
    Error(_) -> bucket.Cold
  }
}

pub fn bucket_loading_more(model: Model, key: BucketKey) -> Bool {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> b.loading_more
    Error(_) -> False
  }
}

pub fn bucket_more_failed(model: Model, key: BucketKey) -> Bool {
  let topic = bucket.key_to_topic(key)
  case dict.get(model.record_buckets, topic) {
    Ok(b) -> b.load_more_failed
    Error(_) -> False
  }
}

/// Resolve a user's email from the loaded users cache: the email when the id
/// is known, an ellipsis while the cache is still loading (empty), or the raw
/// id as a last-resort fallback for an id missing from a populated cache.
pub fn user_email(model: Model, uid: String) -> String {
  case dict.get(model.users, uid) {
    Ok(user) -> user.email
    Error(_) ->
      case dict.is_empty(model.users) {
        True -> "…"
        False -> uid
      }
  }
}

pub fn upsert_record_in_buckets(model: Model, record: Record) -> Model {
  let new_buckets =
    dict.map_values(model.record_buckets, fn(_k, b) {
      let new_items =
        list.map(b.items, fn(r) {
          case r.id == record.id {
            True -> record
            False -> r
          }
        })
      bucket.Bucket(..b, items: new_items)
    })
  Model(..model, record_buckets: new_buckets)
}

// --- SSE event handlers ---

fn handle_sse_entity(
  model: Model,
  event: sse_events.EntityEvent,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case event.entity {
    "record" -> handle_record_event(model, event)

    "patient" ->
      case event.action {
        sse_events.Deleted -> #(
          Model(..model, patients: dict.delete(model.patients, event.id)),
          effect.none(),
          [],
        )
        _ ->
          case dict.has_key(model.patients, event.id) {
            True -> #(model, dispatch_self(LoadPatientDetail(event.id)), [])
            False -> #(model, effect.none(), [])
          }
      }

    "study" ->
      case event.action {
        sse_events.Deleted -> #(
          Model(..model, studies: dict.delete(model.studies, event.id)),
          effect.none(),
          [],
        )
        _ ->
          case dict.is_empty(model.studies) {
            False -> #(model, dispatch_self(LoadStudies), [])
            True -> #(model, effect.none(), [])
          }
      }

    "series" ->
      case event.action {
        sse_events.Deleted -> #(
          Model(..model, series: dict.delete(model.series, event.id)),
          effect.none(),
          [],
        )
        _ ->
          case dict.has_key(model.series, event.id) {
            True -> #(model, dispatch_self(LoadSeriesDetail(event.id)), [])
            False -> #(model, effect.none(), [])
          }
      }

    "record_type" -> {
      let base = case event.action {
        sse_events.Deleted ->
          Model(
            ..model,
            record_types: dict.delete(model.record_types, event.id),
          )
        _ -> model
      }
      let should_reload =
        event.action != sse_events.Deleted && !dict.is_empty(model.record_types)
      let reload_eff = case should_reload {
        True -> dispatch_self(LoadRecordTypes)
        False -> effect.none()
      }
      // New/changed types can shift filter options and bucket contents.
      let #(marked, debounce_eff) = mark_buckets_and_debounce(base)
      #(
        marked,
        effect.batch([
          reload_eff,
          dispatch_self(InvalidateFilterOptions),
          debounce_eff,
        ]),
        [],
      )
    }

    "user" ->
      case dict.is_empty(model.users) {
        False -> #(model, dispatch_self(LoadUsers), [])
        True -> #(model, effect.none(), [])
      }

    _ -> #(model, effect.none(), [])
  }
}

fn handle_record_event(
  model: Model,
  event: sse_events.EntityEvent,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case event.action {
    sse_events.Deleted -> {
      let pruned =
        Model(
          ..model,
          records: dict.delete(model.records, event.id),
          record_buckets: remove_record_from_buckets(
            model.record_buckets,
            event.id,
          ),
        )
      let #(marked, debounce_eff) = mark_buckets_and_debounce(pruned)
      #(marked, debounce_eff, [])
    }
    _ -> {
      // Refetch only records we already hold. LoadRecordDetail is avoided —
      // it carries auto-assign side effects.
      let refetch = case dict.has_key(model.records, event.id) {
        True -> refetch_record_effect(event.id)
        False -> effect.none()
      }
      let #(marked, debounce_eff) = mark_buckets_and_debounce(model)
      #(marked, effect.batch([refetch, debounce_eff]), [])
    }
  }
}

fn mark_buckets_and_debounce(model: Model) -> #(Model, Effect(Msg)) {
  let new_buckets =
    dict.map_values(model.record_buckets, fn(_k, b) { bucket.mark_stale(b) })
  case model.sse_debounce {
    True -> #(Model(..model, record_buckets: new_buckets), effect.none())
    False -> #(
      Model(..model, record_buckets: new_buckets, sse_debounce: True),
      debounce_effect(),
    )
  }
}

fn debounce_effect() -> Effect(Msg) {
  use dispatch <- effect.from
  let _ = global.set_timeout(750, fn() { dispatch(RefetchStaleBuckets) })
  Nil
}

fn dispatch_self(msg: Msg) -> Effect(Msg) {
  use dispatch <- effect.from
  dispatch(msg)
}

fn refetch_record_effect(id: String) -> Effect(Msg) {
  use dispatch <- effect.from
  records.get_record(id)
  |> promise.tap(fn(result) { dispatch(SseRecordRefetched(id, result)) })
  Nil
}

fn remove_record_from_buckets(
  buckets: Dict(String, Bucket),
  id: String,
) -> Dict(String, Bucket) {
  dict.map_values(buckets, fn(_k, b) {
    let items =
      list.filter(b.items, fn(r) {
        case r.id {
          Some(rid) -> int.to_string(rid) != id
          None -> True
        }
      })
    bucket.Bucket(..b, items: items)
  })
}

// --- Private helpers ---

// Each (filters × sort) combination is a separate entry in
// `Model.record_buckets`. The 60 s TTL gates re-fetches on revisit;
// `cache/bucket_lru.insert_bounded` (cap `bucket_lru.max_record_buckets`)
// caps high-cardinality bursts when a user rapidly cycles sortable
// headers under a heavy filter set.
fn bucket_key_to_filter(key: BucketKey) -> List(#(String, json.Json)) {
  case key {
    bucket.Records(q) -> {
      let base = [
        #("sort", json.string(bucket.sort_to_backend_string(q.sort))),
      ]
      base
      |> append_optional("patient_id", q.patient_id)
      |> append_optional("study_uid", q.study_uid)
      |> append_optional("series_uid", q.series_uid)
      |> append_optional("record_type_name", q.record_type_name)
      |> append_optional("role_name", q.role_name)
      |> append_optional("level", q.level)
      |> append_optional("record_status", q.record_status)
      |> append_user_filter(q.user_id, q.wo_user)
    }
  }
}

fn append_optional(
  acc: List(#(String, json.Json)),
  key: String,
  value: Option(String),
) -> List(#(String, json.Json)) {
  case value {
    Some(v) -> [#(key, json.string(v)), ..acc]
    None -> acc
  }
}

fn append_user_filter(
  acc: List(#(String, json.Json)),
  user_id: Option(String),
  wo_user: Option(Bool),
) -> List(#(String, json.Json)) {
  case wo_user, user_id {
    Some(flag), Some(uid) -> [
      #("user_id", json.string(uid)),
      #("wo_user", json.bool(flag)),
      ..acc
    ]
    Some(flag), None -> [#("wo_user", json.bool(flag)), ..acc]
    None, Some(uid) -> [#("user_id", json.string(uid)), ..acc]
    None, None -> acc
  }
}

fn fetch_bucket_effect(
  key: BucketKey,
  gen: Int,
  cursor: Option(String),
  limit: Int,
) -> Effect(Msg) {
  let filter = bucket_key_to_filter(key)
  let filter = case cursor {
    None -> list.append(filter, [#("include_total", json.bool(True))])
    Some(_) -> filter
  }
  use dispatch <- effect.from
  records.find_records(filter, cursor, limit)
  |> promise.tap(fn(result) { dispatch(BucketLoaded(key, gen, result)) })
  Nil
}

fn fetch_bucket_more_effect(
  key: BucketKey,
  gen: Int,
  cursor: Option(String),
) -> Effect(Msg) {
  let filter = bucket_key_to_filter(key)
  use dispatch <- effect.from
  records.find_records(filter, cursor, list_paging.page_size)
  |> promise.tap(fn(result) { dispatch(BucketMoreLoaded(key, gen, result)) })
  Nil
}

fn upsert_records_dict(
  records_dict: Dict(String, Record),
  items: List(Record),
) -> Dict(String, Record) {
  list.fold(items, records_dict, fn(acc, r) {
    case r.id {
      Some(id) -> dict.insert(acc, int.to_string(id), r)
      None -> acc
    }
  })
}

fn api_error_msg(err: ApiError) -> String {
  case err {
    types.NetworkError(msg) -> msg
    types.ParseError(msg) -> msg
    types.AuthError(msg) -> msg
    types.ServerError(_, msg) -> msg
    types.StructuredError(_, msg, _) -> msg
    types.ValidationError(_) -> "Validation error"
  }
}

fn now_ms() -> Int {
  time.now_ms()
}

fn load_effect(
  api_call: fn() -> Promise(Result(a, ApiError)),
  on_result: fn(Result(a, ApiError)) -> Msg,
) -> Effect(Msg) {
  use dispatch <- effect.from
  api_call() |> promise.tap(fn(r) { dispatch(on_result(r)) })
  Nil
}
