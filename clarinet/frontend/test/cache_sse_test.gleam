import api/models
import api/record_page
import api/sse_events
import api/types
import cache
import cache/bucket
import gleam/dict
import gleam/list
import gleam/option.{None, Some}
import gleeunit/should
import utils/time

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

fn with_bucket(
  model: cache.Model,
  key: bucket.BucketKey,
  status: bucket.BucketStatus,
  items: List(models.Record),
  total: option.Option(Int),
) -> cache.Model {
  with_bucket_cursor(model, key, status, items, None, total)
}

fn with_bucket_cursor(
  model: cache.Model,
  key: bucket.BucketKey,
  status: bucket.BucketStatus,
  items: List(models.Record),
  next_cursor: option.Option(String),
  total: option.Option(Int),
) -> cache.Model {
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: status,
      items: items,
      next_cursor: next_cursor,
      total: total,
    )
  put_bucket_entry(model, b)
}

fn put_bucket_entry(
  model: cache.Model,
  b: bucket.Bucket,
) -> cache.Model {
  cache.Model(
    ..model,
    record_buckets: dict.insert(
      model.record_buckets,
      bucket.key_to_topic(b.key),
      b,
    ),
  )
}

fn bucket_entry(model: cache.Model, key: bucket.BucketKey) -> bucket.Bucket {
  let assert Ok(b) = dict.get(model.record_buckets, bucket.key_to_topic(key))
  b
}

fn record_ids(
  model: cache.Model,
  key: bucket.BucketKey,
) -> List(option.Option(Int)) {
  cache.bucket_items(model, key)
  |> list.map(fn(r) { r.id })
}

fn entity(entity: String, action: sse_events.Action, id: String) -> cache.Msg {
  cache.SseEntityEvent(sse_events.EntityEvent(
    entity: entity,
    action: action,
    id: id,
    record_type_name: None,
    user_id: None,
  ))
}

pub fn record_deleted_removes_from_cache_and_buckets_test() {
  let rec = make_record(42)
  let key = bucket.Records(bucket.query_with_patient("P001"))
  let model =
    cache.init()
    |> cache.put_record(rec)
    |> with_bucket(key, bucket.Live(0), [rec], None)

  let #(new_model, _eff, _out) =
    cache.update(model, entity("record", sse_events.Deleted, "42"))

  dict.has_key(new_model.records, "42") |> should.equal(False)
  cache.bucket_items(new_model, key) |> should.equal([])
}

pub fn record_update_marks_only_live_buckets_stale_test() {
  let live_key = bucket.Records(bucket.query_with_patient("PL"))
  let failed_key = bucket.Records(bucket.query_with_patient("PF"))
  let model =
    cache.init()
    |> with_bucket(live_key, bucket.Live(0), [], None)
    |> with_bucket(failed_key, bucket.Failed("boom"), [], None)

  let #(new_model, _eff, _out) =
    cache.update(model, entity("record", sse_events.Updated, "999"))

  cache.bucket_status(new_model, live_key) |> should.equal(bucket.Stale(0))
  cache.bucket_status(new_model, failed_key)
  |> should.equal(bucket.Failed("boom"))
  new_model.sse_debounce |> should.equal(True)
}

pub fn record_refetched_error_drops_record_test() {
  let model = cache.put_record(cache.init(), make_record(7))
  let #(new_model, _eff, _out) =
    cache.update(
      model,
      cache.SseRecordRefetched("7", Error(types.AuthError("gone"))),
    )
  dict.has_key(new_model.records, "7") |> should.equal(False)
}

pub fn fetch_more_is_ignored_while_a_page_is_in_flight_test() {
  let key = bucket.Records(bucket.default_query())
  let items = [make_record(1), make_record(2)]
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.LoadingMore(7),
      items: items,
      next_cursor: Some("c"),
      loading_more: True,
    )
  let model = cache.init()
  let model =
    cache.Model(
      ..model,
      record_buckets: dict.insert(
        model.record_buckets,
        bucket.key_to_topic(key),
        b,
      ),
    )

  let #(new_model, _eff, _out) = cache.update(model, cache.FetchMoreMsg(key))

  cache.bucket_status(new_model, key) |> should.equal(bucket.LoadingMore(7))
  cache.bucket_items(new_model, key) |> should.equal(items)
}

pub fn bucket_total_follows_the_first_page_test() {
  let key = bucket.Records(bucket.default_query())
  let first_items = [make_record(1), make_record(2), make_record(3)]
  let #(fetching, _e0, _o0) =
    cache.update(cache.init(), cache.FetchBucketMsg(key))
  let gen = bucket_entry(fetching, key).gen
  let #(loaded_model, _eff, _out) =
    cache.update(
      fetching,
      cache.BucketLoaded(
        key,
        gen,
        Ok(record_page.RecordPage(
          items: first_items,
          next_cursor: Some("c"),
          total: Some(250),
        )),
      ),
    )

  cache.bucket_total(loaded_model, key) |> should.equal(Some(250))

  let #(more_model, _eff, _out) =
    cache.update(
      loaded_model,
      cache.BucketMoreLoaded(
        key,
        gen,
        Ok(record_page.RecordPage(
          items: [make_record(4), make_record(5), make_record(6)],
          next_cursor: None,
          total: None,
        )),
      ),
    )

  cache.bucket_items(more_model, key) |> list.length() |> should.equal(6)
  cache.bucket_total(more_model, key) |> should.equal(Some(250))
}

pub fn loading_more_survives_mark_stale_and_blocks_second_fetch_more_test() {
  let key = bucket.Records(bucket.default_query())
  let items = [make_record(1), make_record(2)]
  let model =
    cache.init()
    |> with_bucket_cursor(key, bucket.Live(0), items, Some("c1"), Some(10))

  let #(fetching, _eff1, _out1) = cache.update(model, cache.FetchMoreMsg(key))
  let assert bucket.LoadingMore(_) = cache.bucket_status(fetching, key)

  let #(stale_model, _eff2, _out2) =
    cache.update(fetching, cache.InvalidateBucketMsg(key))
  let assert bucket.Stale(_) = cache.bucket_status(stale_model, key)
  bucket_entry(stale_model, key).loading_more |> should.equal(True)
  bucket.can_request_more(bucket_entry(stale_model, key)) |> should.equal(False)

  let #(second_fetch, _eff3, _out3) =
    cache.update(stale_model, cache.FetchMoreMsg(key))
  second_fetch |> should.equal(stale_model)
}

pub fn bucket_more_loaded_dedups_overlapping_ids_test() {
  let key = bucket.Records(bucket.default_query())
  let items = [make_record(1), make_record(2)]
  let model =
    cache.init()
    |> with_bucket_cursor(key, bucket.Live(0), items, Some("c1"), Some(10))

  let #(loaded, _eff, _out) =
    cache.update(
      model,
      cache.BucketMoreLoaded(
        key,
        bucket_entry(model, key).gen,
        Ok(record_page.RecordPage(
          items: [
            make_record(2),
            make_record(3),
            make_record(3),
            make_record(1),
          ],
          next_cursor: Some("c2"),
          total: None,
        )),
      ),
    )

  record_ids(loaded, key) |> should.equal([Some(1), Some(2), Some(3)])
  bucket_entry(loaded, key).next_cursor |> should.equal(Some("c2"))
  cache.bucket_total(loaded, key) |> should.equal(Some(10))
  let assert bucket.Live(_) = cache.bucket_status(loaded, key)
}

pub fn bucket_loading_more_tracks_next_page_across_stale_test() {
  let key = bucket.Records(bucket.default_query())
  let base = cache.init()
  cache.bucket_loading_more(base, key) |> should.equal(False)

  let seeded =
    base
    |> with_bucket_cursor(
      key,
      bucket.Live(0),
      [make_record(1)],
      Some("c1"),
      None,
    )
  cache.bucket_loading_more(seeded, key) |> should.equal(False)

  let #(fetching, _e1, _o1) = cache.update(seeded, cache.FetchMoreMsg(key))
  cache.bucket_loading_more(fetching, key) |> should.equal(True)

  let #(stale_fetching, _e2, _o2) =
    cache.update(fetching, cache.InvalidateBucketMsg(key))
  cache.bucket_loading_more(stale_fetching, key) |> should.equal(True)

  let #(done, _e3, _o3) =
    cache.update(
      stale_fetching,
      cache.BucketMoreLoaded(
        key,
        bucket_entry(stale_fetching, key).gen,
        Ok(record_page.RecordPage(
          items: [make_record(2)],
          next_cursor: None,
          total: None,
        )),
      ),
    )
  cache.bucket_loading_more(done, key) |> should.equal(False)
}

pub fn fetch_bucket_msg_bumps_gen_and_resets_loading_more_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(key, bucket.Live(0), [make_record(1)], Some("c1"), None)
  let #(fetching_more, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  let #(marked_stale, _e2, _o2) =
    cache.update(fetching_more, cache.InvalidateBucketMsg(key))
  let assert bucket.Stale(_) = cache.bucket_status(marked_stale, key)
  cache.bucket_loading_more(marked_stale, key) |> should.equal(True)

  let #(refetching, _e3, _o3) =
    cache.update(marked_stale, cache.FetchBucketMsg(key))
  let b = bucket_entry(refetching, key)
  b.gen |> should.equal(1)
  b.refreshing |> should.equal(True)
  b.loading_more |> should.equal(False)
  cache.bucket_status(refetching, key) |> should.equal(bucket.Loading)
}

pub fn refetch_stale_buckets_orphans_in_flight_page_response_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(
      key,
      bucket.Live(time.now_ms()),
      [make_record(1)],
      Some("c1"),
      Some(10),
    )
  let #(fetching_more, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  let #(marked_stale, _e2, _o2) =
    cache.update(fetching_more, cache.InvalidateBucketMsg(key))
  let #(refetching, _e3, _o3) =
    cache.update(marked_stale, cache.RefetchStaleBuckets)
  let b = bucket_entry(refetching, key)
  b.gen |> should.equal(1)
  b.loading_more |> should.equal(False)
  b.refreshing |> should.equal(True)

  let #(after_late, _e4, out4) =
    cache.update(
      refetching,
      cache.BucketMoreLoaded(
        key,
        0,
        Ok(record_page.RecordPage(
          items: [make_record(99)],
          next_cursor: Some("old-c"),
          total: None,
        )),
      ),
    )
  after_late |> should.equal(refetching)
  out4 |> should.equal([])
}

pub fn refetch_stale_buckets_bumps_gen_sets_refreshing_and_keeps_stale_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(
      key,
      bucket.Stale(time.now_ms()),
      [make_record(1)],
      Some("c1"),
      Some(5),
    )
  let seeded = cache.Model(..model, sse_debounce: True)
  let #(after, _e, _o) = cache.update(seeded, cache.RefetchStaleBuckets)
  let b = bucket_entry(after, key)

  let is_stale = case b.status {
    bucket.Stale(_) -> True
    _ -> False
  }
  is_stale |> should.be_true
  b.refreshing |> should.equal(True)
  b.gen |> should.equal(1)
  after.sse_debounce |> should.equal(False)
}

pub fn fetch_more_ignored_while_refreshing_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Stale(time.now_ms()),
      items: [make_record(1)],
      next_cursor: Some("c1"),
      refreshing: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after, _e, _o) = cache.update(model, cache.FetchMoreMsg(key))
  after |> should.equal(model)
}

pub fn late_page_keeps_stale_invalidation_and_refetches_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(
      key,
      bucket.Live(time.now_ms()),
      [make_record(1)],
      Some("c1"),
      Some(10),
    )
  let #(fetching, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  let #(stale_fetching, _e2, _o2) =
    cache.update(fetching, cache.InvalidateBucketMsg(key))

  let #(after_more, _e3, out3) =
    cache.update(
      stale_fetching,
      cache.BucketMoreLoaded(
        key,
        bucket_entry(stale_fetching, key).gen,
        Ok(record_page.RecordPage(
          items: [make_record(2)],
          next_cursor: Some("c2"),
          total: None,
        )),
      ),
    )

  let assert bucket.Stale(_) = cache.bucket_status(after_more, key)
  out3 |> should.equal([])
  record_ids(after_more, key) |> should.equal([Some(1), Some(2)])
  cache.bucket_loading_more(after_more, key) |> should.equal(False)
  cache.bucket_has_more(after_more, key) |> should.equal(True)

  let armed = cache.Model(..after_more, sse_debounce: True)
  let #(after_refetch, _e4, _o4) =
    cache.update(armed, cache.RefetchStaleBuckets)
  after_refetch.sse_debounce |> should.equal(False)
  let b = bucket_entry(after_refetch, key)
  let assert bucket.Stale(_) = b.status
  b.refreshing |> should.equal(True)
  cache.bucket_total(after_refetch, key) |> should.equal(Some(10))
}

pub fn late_page_error_keeps_stale_invalidation_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(
      key,
      bucket.Live(time.now_ms()),
      [make_record(1)],
      Some("c1"),
      Some(10),
    )
  let #(fetching, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  let #(stale_fetching, _e2, _o2) =
    cache.update(fetching, cache.InvalidateBucketMsg(key))

  let #(after_err, _e3, out3) =
    cache.update(
      stale_fetching,
      cache.BucketMoreLoaded(
        key,
        bucket_entry(stale_fetching, key).gen,
        Error(types.ServerError(500, "boom")),
      ),
    )

  let assert bucket.Stale(_) = cache.bucket_status(after_err, key)
  record_ids(after_err, key) |> should.equal([Some(1)])
  cache.bucket_loading_more(after_err, key) |> should.equal(False)
  list.length(out3) |> should.equal(1)
}

pub fn stale_generation_bucket_more_loaded_is_ignored_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Loading,
      items: [make_record(1)],
      next_cursor: Some("c1"),
      total: Some(5),
      gen: 2,
      refreshing: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after_ok, _e1, out1) =
    cache.update(
      model,
      cache.BucketMoreLoaded(
        key,
        1,
        Ok(record_page.RecordPage(
          items: [make_record(99)],
          next_cursor: Some("old-c"),
          total: None,
        )),
      ),
    )
  let #(after_err, _e2, out2) =
    cache.update(
      model,
      cache.BucketMoreLoaded(
        key,
        1,
        Error(types.ServerError(500, "stale boom")),
      ),
    )

  after_ok |> should.equal(model)
  out1 |> should.equal([])
  after_err |> should.equal(model)
  out2 |> should.equal([])
}

pub fn stale_generation_bucket_loaded_is_ignored_without_toast_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Loading,
      items: [make_record(1)],
      next_cursor: Some("c1"),
      total: Some(5),
      gen: 2,
      refreshing: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after_ok, _e1, out1) =
    cache.update(
      model,
      cache.BucketLoaded(
        key,
        1,
        Ok(record_page.RecordPage(
          items: [make_record(99)],
          next_cursor: None,
          total: Some(999),
        )),
      ),
    )
  let #(after_err, _e2, out2) =
    cache.update(
      model,
      cache.BucketLoaded(key, 1, Error(types.ServerError(500, "stale boom"))),
    )

  after_ok |> should.equal(model)
  out1 |> should.equal([])
  after_err |> should.equal(model)
  out2 |> should.equal([])
}

pub fn missing_bucket_responses_are_ignored_test() {
  let key = bucket.Records(bucket.default_query())
  let model = cache.init()
  let #(after_loaded, _e1, out1) =
    cache.update(
      model,
      cache.BucketLoaded(
        key,
        0,
        Ok(record_page.RecordPage(
          items: [make_record(1)],
          next_cursor: Some("c"),
          total: Some(1),
        )),
      ),
    )
  let #(after_more, _e2, out2) =
    cache.update(
      model,
      cache.BucketMoreLoaded(
        key,
        0,
        Error(types.ServerError(500, "boom")),
      ),
    )

  after_loaded |> should.equal(model)
  out1 |> should.equal([])
  after_more |> should.equal(model)
  out2 |> should.equal([])
}

pub fn matching_gen_bucket_loaded_clears_refreshing_and_loading_more_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Loading,
      items: [make_record(1)],
      next_cursor: Some("c1"),
      total: Some(10),
      gen: 3,
      refreshing: True,
      loading_more: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after, _e, _o) =
    cache.update(
      model,
      cache.BucketLoaded(
        key,
        3,
        Ok(record_page.RecordPage(
          items: [make_record(10)],
          next_cursor: Some("c-new"),
          total: Some(12),
        )),
      ),
    )

  record_ids(after, key) |> should.equal([Some(10)])
  let after_b = bucket_entry(after, key)
  after_b.refreshing |> should.equal(False)
  after_b.loading_more |> should.equal(False)
  after_b.next_cursor |> should.equal(Some("c-new"))
  cache.bucket_total(after, key) |> should.equal(Some(12))
}

pub fn bucket_more_loaded_error_marks_failure_keeps_cursor_and_emits_failure_test() {
  let key = bucket.Records(bucket.default_query())
  let model =
    cache.init()
    |> with_bucket_cursor(
      key,
      bucket.Live(time.now_ms()),
      [make_record(1)],
      Some("c1"),
      Some(10),
    )
  let #(fetching, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  let gen = bucket_entry(fetching, key).gen

  let #(after, _e2, out) =
    cache.update(
      fetching,
      cache.BucketMoreLoaded(
        key,
        gen,
        Error(types.ServerError(500, "boom")),
      ),
    )

  bucket_entry(after, key).load_more_failed |> should.equal(True)
  cache.bucket_loading_more(after, key) |> should.equal(False)
  record_ids(after, key) |> should.equal([Some(1)])
  bucket_entry(after, key).next_cursor |> should.equal(Some("c1"))
  cache.bucket_has_more(after, key) |> should.equal(True)
  cache.bucket_total(after, key) |> should.equal(Some(10))
  let assert bucket.Live(_) = cache.bucket_status(after, key)
  out
  |> should.equal([
    cache.ApiFailure(types.ServerError(500, "boom"), "Failed to load more records"),
  ])
}

pub fn fetch_more_retry_clears_load_more_failed_and_sets_loading_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Live(time.now_ms()),
      items: [make_record(1)],
      next_cursor: Some("c1"),
      load_more_failed: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(retrying, _e1, _o1) = cache.update(model, cache.FetchMoreMsg(key))
  bucket_entry(retrying, key).load_more_failed |> should.equal(False)
  cache.bucket_loading_more(retrying, key) |> should.equal(True)

  let gen = bucket_entry(retrying, key).gen
  let #(after_ok, _e2, _o2) =
    cache.update(
      retrying,
      cache.BucketMoreLoaded(
        key,
        gen,
        Ok(record_page.RecordPage(
          items: [make_record(2)],
          next_cursor: Some("c2"),
          total: None,
        )),
      ),
    )
  bucket_entry(after_ok, key).load_more_failed |> should.equal(False)
  cache.bucket_loading_more(after_ok, key) |> should.equal(False)
  record_ids(after_ok, key) |> should.equal([Some(1), Some(2)])
}

pub fn first_page_fetch_clears_load_more_failed_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Stale(time.now_ms()),
      items: [make_record(1)],
      next_cursor: Some("c1"),
      load_more_failed: True,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after, _e, _o) = cache.update(model, cache.FetchBucketMsg(key))
  bucket_entry(after, key).load_more_failed |> should.equal(False)
}

pub fn matching_gen_bucket_loaded_clears_load_more_failed_test() {
  let key = bucket.Records(bucket.default_query())
  let b =
    bucket.Bucket(
      ..bucket.new(key),
      status: bucket.Loading,
      items: [make_record(1)],
      next_cursor: Some("c1"),
      load_more_failed: True,
      refreshing: True,
      gen: 4,
    )
  let model = cache.init() |> put_bucket_entry(b)

  let #(after, _e, _o) =
    cache.update(
      model,
      cache.BucketLoaded(
        key,
        4,
        Ok(record_page.RecordPage(
          items: [make_record(5)],
          next_cursor: Some("c-new"),
          total: Some(5),
        )),
      ),
    )
  bucket_entry(after, key).load_more_failed |> should.equal(False)
}

pub fn bucket_more_failed_helper_tracks_flag_test() {
  let key = bucket.Records(bucket.default_query())
  cache.bucket_more_failed(cache.init(), key) |> should.equal(False)

  let idle =
    cache.init()
    |> with_bucket_cursor(key, bucket.Live(0), [make_record(1)], Some("c"), None)
  cache.bucket_more_failed(idle, key) |> should.equal(False)

  let #(fetching, _e1, _o1) = cache.update(idle, cache.FetchMoreMsg(key))
  let gen = bucket_entry(fetching, key).gen
  let #(failed, _e2, _o2) =
    cache.update(
      fetching,
      cache.BucketMoreLoaded(
        key,
        gen,
        Error(types.NetworkError("offline")),
      ),
    )
  cache.bucket_more_failed(failed, key) |> should.equal(True)

  let #(retrying, _e3, _o3) = cache.update(failed, cache.FetchMoreMsg(key))
  cache.bucket_more_failed(retrying, key) |> should.equal(False)
}
