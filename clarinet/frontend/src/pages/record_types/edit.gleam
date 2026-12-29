// Record type edit page (admin only) — self-contained MVU module using Formosh
import api/models.{type FileDefinition, type RecordType}
import api/records
import api/types
import clarinet_frontend/i18n
import config
import formosh/component as formosh_component
import gleam/dict
import gleam/dynamic/decode
import gleam/javascript/promise
import gleam/json
import gleam/list
import gleam/option.{None, Some}
import lustre/attribute
import lustre/effect.{type Effect}
import lustre/element.{type Element}
import lustre/element/html
import lustre/event
import router
import shared.{type OutMsg, type Shared}
import utils/load_status.{type LoadStatus}

// --- Model ---

pub type Model {
  Model(name: String, load_status: LoadStatus)
}

// --- Msg ---

pub type Msg {
  RecordTypeLoaded(Result(RecordType, types.ApiError))
  FormSubmitSuccess(name: String)
  FormSubmitError(error: String)
  RetryLoad
  UniqueByChanged(String)
  UniqueBySaved(Result(RecordType, types.ApiError))
}

// --- Init ---

pub fn init(
  name: String,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  #(
    Model(name: name, load_status: load_status.Loading),
    load_record_type_effect(name),
    [],
  )
}

fn load_record_type_effect(name: String) -> Effect(Msg) {
  use dispatch <- effect.from
  records.get_record_type(name)
  |> promise.tap(fn(result) { dispatch(RecordTypeLoaded(result)) })
  Nil
}

// --- Update ---

pub fn update(
  model: Model,
  msg: Msg,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case msg {
    RecordTypeLoaded(Ok(rt)) -> #(
      Model(..model, load_status: load_status.Loaded),
      effect.none(),
      [shared.CacheRecordType(rt)],
    )
    RecordTypeLoaded(Error(_)) -> #(
      Model(
        ..model,
        load_status: load_status.Failed("Failed to load record type"),
      ),
      effect.none(),
      [shared.ShowError("Failed to load record type")],
    )
    RetryLoad -> #(
      Model(..model, load_status: load_status.Loading),
      load_record_type_effect(model.name),
      [],
    )
    FormSubmitSuccess(name) -> #(model, effect.none(), [
      shared.ShowSuccess("Record type updated successfully"),
      shared.Navigate(router.AdminRecordTypeDetail(name)),
      shared.ReloadRecordTypeStats,
    ])
    FormSubmitError(error) -> #(model, effect.none(), [shared.ShowError(error)])
    UniqueByChanged(raw) -> {
      let eff = {
        use dispatch <- effect.from
        records.update_record_type_unique_by(
          model.name,
          unique_by_from_select(raw),
        )
        |> promise.tap(fn(result) { dispatch(UniqueBySaved(result)) })
        Nil
      }
      #(model, eff, [shared.SetLoading(True)])
    }
    UniqueBySaved(Ok(rt)) -> #(model, effect.none(), [
      shared.SetLoading(False),
      shared.CacheRecordType(rt),
      shared.ShowSuccess("Uniqueness constraint updated"),
    ])
    UniqueBySaved(Error(err)) -> #(
      model,
      effect.none(),
      handle_error(err, "Failed to update uniqueness constraint"),
    )
  }
}

fn handle_error(err: types.ApiError, fallback_msg: String) -> List(OutMsg) {
  case err {
    types.AuthError(_) -> [shared.Logout]
    _ -> [shared.SetLoading(False), shared.ShowError(fallback_msg)]
  }
}

// --- View ---

pub fn view(model: Model, shared: Shared) -> Element(Msg) {
  load_status.render(
    model.load_status,
    fn() { loading_view(model.name) },
    fn() {
      case dict.get(shared.cache.record_types, model.name) {
        Ok(rt) -> render_edit(rt, model.name, shared.locale)
        Error(_) -> loading_view(model.name)
      }
    },
    fn(msg) { error_view(msg) },
  )
}

/// JSON Schema for the RecordType edit form
const record_type_edit_schema =
  "{
  \"type\": \"object\",
  \"properties\": {
    \"description\": {
      \"type\": \"string\",
      \"title\": \"Description\",
      \"maxLength\": 500
    },
    \"label\": {
      \"type\": \"string\",
      \"title\": \"Label\",
      \"maxLength\": 100
    },
    \"level\": {
      \"type\": \"string\",
      \"title\": \"Level\",
      \"enum\": [\"PATIENT\", \"STUDY\", \"SERIES\"]
    },
    \"role_name\": {
      \"type\": \"string\",
      \"title\": \"Role Name\"
    },
    \"min_records\": {
      \"type\": \"integer\",
      \"title\": \"Min Records\",
      \"minimum\": 0
    },
    \"max_records\": {
      \"type\": \"integer\",
      \"title\": \"Max Records\",
      \"minimum\": 1
    },
    \"viewer_mode\": {
      \"type\": \"string\",
      \"title\": \"Viewer Mode\",
      \"enum\": [\"single_series\", \"all_series\"],
      \"default\": \"single_series\"
    },
    \"slicer_script\": {
      \"type\": \"string\",
      \"title\": \"Slicer Script\"
    },
    \"slicer_result_validator\": {
      \"type\": \"string\",
      \"title\": \"Slicer Result Validator\"
    },
    \"slicer_script_args\": {
      \"type\": \"string\",
      \"title\": \"Slicer Script Args (JSON)\",
      \"maxLength\": 5000
    },
    \"slicer_result_validator_args\": {
      \"type\": \"string\",
      \"title\": \"Slicer Result Validator Args (JSON)\",
      \"maxLength\": 5000
    },
    \"data_schema\": {
      \"type\": \"string\",
      \"title\": \"Data Schema (JSON)\",
      \"maxLength\": 50000
    },
    \"file_registry\": {
      \"type\": \"array\",
      \"title\": \"File Registry\",
      \"items\": {
        \"type\": \"object\",
        \"properties\": {
          \"name\": { \"type\": \"string\", \"title\": \"Name\" },
          \"pattern\": { \"type\": \"string\", \"title\": \"Pattern\" },
          \"description\": { \"type\": \"string\", \"title\": \"Description\" },
          \"required\": { \"type\": \"boolean\", \"title\": \"Required\", \"default\": true },
          \"multiple\": { \"type\": \"boolean\", \"title\": \"Multiple (collection)\", \"default\": false },
          \"role\": { \"type\": \"string\", \"title\": \"Role\", \"enum\": [\"input\", \"output\", \"intermediate\"], \"default\": \"output\" }
        },
        \"required\": [\"name\", \"pattern\"]
      }
    }
  }
}"

fn render_edit(
  rt: RecordType,
  name: String,
  locale: i18n.Locale,
) -> Element(Msg) {
  html.div([attribute.class("container")], [
    html.div([attribute.class("page-header")], [
      html.h1([], [
        html.text("Edit Record Type: " <> option.unwrap(rt.label, rt.name)),
      ]),
      html.a(
        [
          attribute.href(
            router.route_to_path(router.AdminRecordTypeDetail(name)),
          ),
          attribute.class("btn btn-secondary"),
        ],
        [html.text("Back to Details")],
      ),
    ]),
    html.div([attribute.class("card")], [
      html.h3([], [html.text("Unique By")]),
      html.p([attribute.class("text-muted")], [
        html.text(
          "Saved immediately on change — independent of the form below.",
        ),
      ]),
      render_unique_by_select(rt),
    ]),
    html.div([attribute.class("card")], [
      formosh_component.element([
        formosh_component.schema_string(record_type_edit_schema),
        formosh_component.submit_url(
          config.base_path() <> "/api/records/types/" <> name,
        ),
        formosh_component.submit_method("PATCH"),
        // formosh renders its own buttons and built-in text — follow the
        // interface language via its locale switch ("en" default).
        formosh_component.locale(i18n.locale_to_string(locale)),
        formosh_component.initial_values_string(build_initial_values(rt)),
        event.on("formosh-submit", decode_edit_submit(name)),
      ]),
    ]),
  ])
}

fn render_unique_by_select(rt: RecordType) -> Element(Msg) {
  let current = unique_by_to_select(rt.unique_by)
  html.select(
    [attribute.class("form-select"), event.on_input(UniqueByChanged)],
    [
      html.option(
        [
          attribute.value("parent_user"),
          attribute.selected(current == "parent_user"),
        ],
        "Parent + User (default)",
      ),
      html.option(
        [attribute.value("user"), attribute.selected(current == "user")],
        "User only",
      ),
      html.option(
        [attribute.value("parent"), attribute.selected(current == "parent")],
        "Parent only",
      ),
      html.option(
        [attribute.value("off"), attribute.selected(current == "off")],
        "Off (no uniqueness constraint)",
      ),
    ],
  )
}

fn unique_by_from_select(raw: String) -> option.Option(List(String)) {
  case raw {
    "off" -> None
    "user" -> Some(["user"])
    "parent" -> Some(["parent"])
    _ -> Some(["parent", "user"])
  }
}

fn unique_by_to_select(value: option.Option(List(String))) -> String {
  case value {
    None -> "off"
    Some(parts) ->
      case parts {
        ["parent", "user"] | ["user", "parent"] -> "parent_user"
        ["user"] -> "user"
        ["parent"] -> "parent"
        _ -> "off"
      }
  }
}

fn decode_edit_submit(name: String) -> decode.Decoder(Msg) {
  use status <- decode.then(decode.at(["detail", "status"], decode.string))
  case status {
    "success" -> decode.success(FormSubmitSuccess(name))
    _ -> decode.success(FormSubmitError("Update failed"))
  }
}

fn build_initial_values(rt: RecordType) -> String {
  let fields = [
    #("description", json.nullable(rt.description, json.string)),
    #("label", json.nullable(rt.label, json.string)),
    #("level", level_to_json(rt.level)),
    #("role_name", json.nullable(rt.role_name, json.string)),
    #("min_records", json.nullable(rt.min_records, json.int)),
    #("max_records", json.nullable(rt.max_records, json.int)),
    #("viewer_mode", json.string(rt.viewer_mode)),
    #("slicer_script", json.nullable(rt.slicer_script, json.string)),
    #(
      "slicer_result_validator",
      json.nullable(rt.slicer_result_validator, json.string),
    ),
    #("slicer_script_args", dict_to_json_string(rt.slicer_script_args)),
    #(
      "slicer_result_validator_args",
      dict_to_json_string(rt.slicer_result_validator_args),
    ),
    #("data_schema", json.nullable(rt.data_schema, json.string)),
    #("file_registry", file_definitions_to_json(rt.file_registry)),
  ]
  json.to_string(json.object(fields))
}

fn level_to_json(level: types.DicomQueryLevel) -> json.Json {
  case level {
    types.Patient -> json.string("PATIENT")
    types.Study -> json.string("STUDY")
    types.Series -> json.string("SERIES")
  }
}

fn dict_to_json_string(
  d: option.Option(dict.Dict(String, String)),
) -> json.Json {
  case d {
    Some(dict_val) -> {
      let entries =
        dict.to_list(dict_val)
        |> list.map(fn(pair) { #(pair.0, json.string(pair.1)) })
        |> json.object
      json.string(json.to_string(entries))
    }
    None -> json.null()
  }
}

fn file_definitions_to_json(
  files: option.Option(List(FileDefinition)),
) -> json.Json {
  case files {
    Some(file_list) ->
      json.array(file_list, fn(f) {
        let role_str = case f.role {
          models.Input -> "input"
          models.Output -> "output"
          models.Intermediate -> "intermediate"
        }
        json.object([
          #("name", json.string(f.name)),
          #("pattern", json.string(f.pattern)),
          #("description", json.nullable(f.description, json.string)),
          #("required", json.bool(f.required)),
          #("multiple", json.bool(f.multiple)),
          #("role", json.string(role_str)),
          #("level", json.nullable(f.level, json.string)),
          #("allow_path_collision", json.bool(f.allow_path_collision)),
          #("grid_conform_to", json.nullable(f.grid_conform_to, json.string)),
          #("on_grid_mismatch", json.nullable(f.on_grid_mismatch, json.string)),
        ])
      })
    None -> json.preprocessed_array([])
  }
}

fn loading_view(name: String) -> Element(Msg) {
  html.div([attribute.class("loading-container")], [
    html.div([attribute.class("spinner")], []),
    html.p([], [html.text("Loading record type " <> name <> "...")]),
  ])
}

fn error_view(message: String) -> Element(Msg) {
  html.div([attribute.class("error-container")], [
    html.p([attribute.class("error-message")], [html.text(message)]),
    html.button(
      [attribute.class("btn btn-primary"), event.on_click(RetryLoad)],
      [html.text("Retry")],
    ),
  ])
}
