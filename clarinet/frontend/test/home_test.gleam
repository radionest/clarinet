// Unit tests for the non-admin "take a task" picker on the home page. The
// picked pool type lives in localStorage, so it survives the claim → answer
// → back loop that remounts the page — unless the pool no longer offers the
// type. Storage effects are performed against an in-memory localStorage
// (storage_mock); HTTP effects are never run.
import api/models
import cache
import clarinet_frontend/i18n
import gleam/dict
import gleam/dynamic
import gleam/list
import gleam/option.{None, Some}
import gleam/string
import gleeunit/should
import lustre/effect.{type Effect}
import lustre/element
import pages/home
import router
import shared
import storage_mock

fn make_user() -> models.User {
  models.User(
    id: "u1",
    email: "u@example.com",
    is_active: True,
    is_superuser: False,
    is_verified: True,
    role_names: [],
    capabilities: [],
  )
}

fn make_shared() -> shared.Shared {
  shared.Shared(
    user: Some(make_user()),
    route: router.Home,
    previous_route: None,
    project_name: "",
    project_title: "",
    project_description: "",
    cache: cache.init(),
    viewers: [],
    anon_per_study: False,
    dicomweb_backend: "builtin",
    registration_enabled: False,
    translate: i18n.translate(i18n.En, _),
    locale: i18n.En,
  )
}

/// A fresh mount of the home page, as after claim → answer → back.
fn mount() -> home.Model {
  let #(model, _eff, _out) = home.init(make_shared())
  model
}

/// Pick a type in the dropdown and let the page save it.
fn pick(model: home.Model, name: String) -> home.Model {
  let #(model, eff, _out) =
    home.update(model, home.PoolTypeSelected(name), make_shared())
  perform(eff)
  model
}

/// The available-types request resolves with `type -> claimable count`.
fn pool_loaded(model: home.Model, counts: List(#(String, Int))) -> home.Model {
  let #(model, _eff, _out) =
    home.update(
      model,
      home.AvailableTypesLoaded(Ok(dict.from_list(counts))),
      make_shared(),
    )
  model
}

fn render(model: home.Model) -> String {
  element.to_string(home.view(model, make_shared()))
}

/// Whether the `<option>` that renders `label` carries `selected`. Attribute
/// order is the renderer's business, so the option is located by its label.
fn option_is_selected(html: String, label: String) -> Bool {
  let found =
    html
    |> string.split("<option")
    |> list.drop(1)
    |> list.find_map(fn(chunk) {
      case string.split_once(chunk, ">") {
        Ok(#(attrs, rest)) ->
          case string.starts_with(rest, label <> "</option>") {
            True -> Ok(string.contains(attrs, "selected"))
            False -> Error(Nil)
          }
        Error(_) -> Error(Nil)
      }
    })
  let assert Ok(selected) = found
  selected
}

/// Run an effect's synchronous actions the way the Lustre runtime does.
///
/// `effect.perform` is Lustre-internal and its parameter list can change in
/// any minor release (5.7.0 added `subscribe` and `unsubscribe`), which is
/// why `gleam.toml` holds lustre below 5.9. The stubs follow that list:
/// dispatch, emit, select, root, provide, subscribe, unsubscribe.
fn perform(eff: Effect(a)) -> Nil {
  // Only dispatch is used by the effects under test.
  effect.perform(
    eff,
    fn(_) { Nil },
    fn(_, _) { Nil },
    fn(_) { Nil },
    fn() { dynamic.string("") },
    fn(_, _) { Nil },
    fn(_, _) { Nil },
    fn(_) { Nil },
  )
}

// --- Restored across remounts ---

pub fn nothing_is_picked_without_a_stored_type_test() {
  storage_mock.install()
  mount().selected_type |> should.equal("")
}

pub fn picked_type_survives_remount_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount().selected_type |> should.equal("ct_seg")
}

pub fn picked_placeholder_clears_the_stored_type_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let _ = pick(mount(), "")
  mount().selected_type |> should.equal("")
}

// --- Reconciled against the loaded pool ---

pub fn offered_type_stays_selected_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount()
  |> pool_loaded([#("ct_seg", 2), #("mr_seg", 1)])
  |> fn(m) { m.selected_type }
  |> should.equal("ct_seg")
}

pub fn drained_type_is_deselected_test() {
  // The last ct_seg record was answered, so the pool no longer offers it.
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  mount()
  |> pool_loaded([#("ct_seg", 0), #("mr_seg", 1)])
  |> fn(m) { m.selected_type }
  |> should.equal("")
}

// --- Rendered state ---

const enabled_take_task_button = "<button class=\"btn btn-primary\" type=\"button\">Take a task</button>"

const disabled_take_task_button = "<button class=\"btn btn-primary\" disabled type=\"button\">Take a task</button>"

pub fn restored_type_is_rendered_selected_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let html = mount() |> pool_loaded([#("ct_seg", 2), #("mr_seg", 1)]) |> render
  option_is_selected(html, "ct_seg (2)") |> should.be_true
  option_is_selected(html, "Select task type") |> should.be_false
  option_is_selected(html, "mr_seg (1)") |> should.be_false
  // The next task is one click away: the claim button stays enabled.
  html |> string.contains(enabled_take_task_button) |> should.be_true
}

pub fn drained_type_leaves_the_button_disabled_test() {
  storage_mock.install()
  let _ = pick(mount(), "ct_seg")
  let html = mount() |> pool_loaded([#("ct_seg", 0), #("mr_seg", 1)]) |> render
  html |> string.contains(disabled_take_task_button) |> should.be_true
}
