import gleam/dynamic/decode
import gleam/int
import lustre/attribute
import lustre/element.{type Element}
import lustre/event

@external(javascript, "./load_more_sentinel.ffi.mjs", "register")
pub fn register() -> Nil

pub fn element(loaded: Int, on_visible: msg) -> Element(msg) {
  element.element(
    "clarinet-sentinel",
    [
      attribute.attribute("data-loaded", int.to_string(loaded)),
      event.on("clarinet-sentinel-visible", decode.success(on_visible)),
    ],
    [],
  )
}
