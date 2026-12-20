import gleam/int
import gleam/list
import gleam/set

pub const page_size = 100

pub const max_page = 1000

pub fn refresh_limit(loaded: Int) -> Int {
  int.clamp(loaded, page_size, max_page)
}

/// Request size for a refresh of `limit` rows: one probe row more, except at
/// `max_page`, where the server-side `limit <= max_page` validation would
/// reject the request. At the cap `split_probe` sees no probe row, so callers
/// treat a full page as having more.
pub fn probe_limit(limit: Int) -> Int {
  int.min(limit + 1, max_page)
}

pub fn split_probe(rows: List(a), limit: Int) -> #(List(a), Bool) {
  let #(page, rest) = list.split(rows, limit)
  case rest {
    [] -> #(page, False)
    _ -> #(page, True)
  }
}

pub fn append_new(
  existing: List(a),
  incoming: List(a),
  key: fn(a) -> k,
) -> List(a) {
  let seen = existing |> list.map(key) |> set.from_list
  let #(new_rows, _) =
    list.fold(incoming, #([], seen), fn(acc, row) {
      let #(rows_acc, seen) = acc
      let row_key = key(row)
      case set.contains(seen, row_key) {
        True -> acc
        False -> #([row, ..rows_acc], set.insert(seen, row_key))
      }
    })
  list.append(existing, list.reverse(new_rows))
}
