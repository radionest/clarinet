import clarinet_frontend/i18n
import components/load_more
import gleam/string
import gleeunit/should
import lustre/element

fn render_control(
  loading: Bool,
  has_more: Bool,
  loaded: Int,
  retry_only: Bool,
) -> String {
  let translate = i18n.translate(i18n.En, _)
  load_more.control(loading, has_more, loaded, retry_only, Nil, translate)
  |> element.to_string
}

pub fn loading_shows_a_spinner_and_no_sentinel_test() {
  let html = render_control(True, True, 100, False)
  html |> string.contains("loading-indicator") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn has_more_renders_sentinel_and_button_test() {
  let html = render_control(False, True, 200, False)
  html
  |> string.contains("<clarinet-sentinel data-loaded=\"200\">")
  |> should.be_true
  html |> string.contains("<button") |> should.be_true
  html |> string.contains(">Load more</button>") |> should.be_true
}

pub fn exhausted_list_renders_nothing_test() {
  render_control(False, False, 150, False) |> should.equal("")
}

pub fn failed_load_more_renders_button_without_sentinel_test() {
  let html = render_control(False, True, 100, True)
  html |> string.contains("<button") |> should.be_true
  html |> string.contains(">Load more</button>") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn retry_only_still_shows_loading_spinner_test() {
  let html = render_control(True, True, 100, True)
  html |> string.contains("loading-indicator") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}
