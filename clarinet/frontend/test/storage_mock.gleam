// In-memory `globalThis.localStorage` for gleeunit — off-DOM, plinth's
// storage FFI reports no storage otherwise. Each call starts empty.
@external(javascript, "./storage_mock.ffi.mjs", "install")
pub fn install() -> Nil
