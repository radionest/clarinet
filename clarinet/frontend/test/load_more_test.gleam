import clarinet_frontend/i18n
import components/load_more
import gleam/string
import gleeunit/should
import lustre/element

fn render_control(loading: Bool, has_more: Bool, loaded: Int) -> String {
  load_more.control(
    loading,
    has_more,
    loaded,
    Nil,
    i18n.translate(i18n.En, _),
  )
  |> element.to_string
}

pub fn loading_shows_a_spinner_and_no_sentinel_test() {
  let html = render_control(True, True, 100)
  html |> string.contains("loading-indicator") |> should.be_true
  html |> string.contains("clarinet-sentinel") |> should.be_false
}

pub fn has_more_renders_sentinel_and_button_test() {
  let html = render_control(False, True, 200)
  html
  |> string.contains("<clarinet-sentinel data-loaded=\"200\">")
  |> should.be_true
  html |> string.contains("<button") |> should.be_true
  html |> string.contains(">Load more</button>") |> should.be_true
}

pub fn exhausted_list_renders_nothing_test() {
  render_control(False, False, 150) |> should.equal("")
}
