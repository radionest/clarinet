// Skip link to main content: DOM placement, target attributes, i18n labels,
// and the invariant that activating it never runs a route transition (which
// modem would trigger for a plain <a href="#main-content"> under <base href>).
import clarinet_frontend/i18n
import components/layout
import gleam/dict
import gleam/option.{Some}
import gleam/string
import gleeunit/should
import lustre/element
import lustre/element/html
import main
import router
import store

pub fn skip_link_precedes_navbar_test() {
  let model =
    store.init()
    |> store.set_route(router.Records(dict.new()))
  let rendered =
    layout.view(model, html.p([], [html.text("Page body")]))
    |> element.to_string

  let assert Ok(#(before_nav, after_nav)) = string.split_once(rendered, "<nav")
  before_nav |> string.contains("class=\"skip-link\"") |> should.be_true
  before_nav |> string.contains("href=\"#main-content\"") |> should.be_true
  after_nav |> string.contains("class=\"skip-link\"") |> should.be_false
}

pub fn main_target_is_focusable_programmatically_test() {
  let rendered =
    layout.view(store.init(), html.p([], [html.text("Page body")]))
    |> element.to_string

  let assert Ok(#(_, after_main)) = string.split_once(rendered, "<main")
  let assert Ok(#(open_tag, _)) = string.split_once(after_main, ">")
  open_tag |> string.contains("id=\"main-content\"") |> should.be_true
  open_tag |> string.contains("tabindex=\"-1\"") |> should.be_true
}

pub fn skip_link_label_is_localized_test() {
  let en =
    layout.view(store.init(), html.text("body"))
    |> element.to_string
  en |> string.contains(">Skip to content</a>") |> should.be_true

  let ru =
    layout.view(store.Model(..store.init(), locale: i18n.Ru), html.text("body"))
    |> element.to_string
  ru |> string.contains(">К содержимому</a>") |> should.be_true
}

pub fn skip_activation_leaves_route_and_page_state_untouched_test() {
  let model =
    store.init()
    |> store.set_route(router.RecordDetail("42"))
  let model =
    store.Model(
      ..model,
      previous_route: Some(router.Records(dict.new())),
      checking_session: False,
      modal_open: True,
      success_message: Some("Saved"),
    )

  let #(new_model, _) = main.update(model, store.SkipToMainContent)
  new_model |> should.equal(model)
}
