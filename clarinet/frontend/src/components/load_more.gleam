import clarinet_frontend/i18n.{type Key}
import lustre/attribute
import lustre/element.{type Element}
import lustre/element/html
import lustre/event
import utils/load_more_sentinel

pub fn control(
  loading: Bool,
  has_more: Bool,
  loaded: Int,
  on_load_more: msg,
  translate: fn(Key) -> String,
) -> Element(msg) {
  case loading, has_more {
    True, _ ->
      html.div([attribute.class("loading-indicator")], [
        html.text(translate(i18n.LblLoading)),
      ])
    False, True ->
      element.fragment([
        load_more_sentinel.element(loaded, on_load_more),
        html.button(
          [
            attribute.type_("button"),
            attribute.class("btn"),
            event.on_click(on_load_more),
          ],
          [html.text(translate(i18n.HomeLoadMore))],
        ),
      ])
    False, False -> element.none()
  }
}
