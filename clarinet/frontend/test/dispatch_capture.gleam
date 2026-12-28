import gleam/list

@external(javascript, "./dispatch_capture.ffi.mjs", "reset")
pub fn reset() -> Nil

@external(javascript, "./dispatch_capture.ffi.mjs", "count")
fn count() -> Int

@external(javascript, "./dispatch_capture.ffi.mjs", "at")
fn at(_index: Int) -> a

@external(javascript, "./dispatch_capture.ffi.mjs", "push")
pub fn push(_msg: a) -> Nil

fn collect(index: Int, remaining: Int, acc: List(a)) -> List(a) {
  case remaining <= 0 {
    True -> acc
    False -> collect(index + 1, remaining - 1, [at(index), ..acc])
  }
}

pub fn take_all() -> List(a) {
  let items = collect(0, count(), []) |> list.reverse
  reset()
  items
}
