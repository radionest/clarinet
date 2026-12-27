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
  retry_only: Bool,
  on_load_more: msg,
  translate: fn(Key) -> String,
) -> Element(msg) {
  case loading, has_more, retry_only {
    True, _, _ ->
      html.div([attribute.class("loading-indicator")], [
        html.text(translate(i18n.LblLoading)),
      ])
    False, True, True ->
      load_more_button(on_load_more, translate(i18n.HomeLoadMore))
    False, True, False ->
      element.fragment([
        load_more_sentinel.element(loaded, on_load_more),
        load_more_button(on_load_more, translate(i18n.HomeLoadMore)),
      ])
    False, False, _ -> element.none()
  }
}

fn load_more_button(on_load_more: msg, label: String) -> Element(msg) {
  html.button(
    [
      attribute.type_("button"),
      attribute.class("btn"),
      event.on_click(on_load_more),
    ],
    [html.text(label)],
  )
}
