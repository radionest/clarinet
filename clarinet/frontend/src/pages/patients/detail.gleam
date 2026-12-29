// Patient detail page — self-contained MVU module
import api/dicom
import api/models.{
  type PacsSeriesResult, type PacsStudyWithSeries, type Patient, type Record,
  type Series, type Study,
}
import api/patients
import api/types.{type ApiError, AuthError}
import cache
import cache/bucket
import clarinet_frontend/i18n
import components/activity_feed
import components/entity_link
import components/records_list
import components/status_badge
import gleam/dict.{type Dict}
import gleam/int
import gleam/javascript/promise
import gleam/list
import gleam/option.{type Option, None, Some}
import gleam/string
import lustre/attribute
import lustre/effect.{type Effect}
import lustre/element.{type Element}
import lustre/element/html
import lustre/event
import router
import shared.{type OutMsg, type Shared}
import utils/load_status.{type LoadStatus}
import utils/permissions
import utils/record_filters
import utils/records_query
import utils/table_sort

// --- Model ---

pub type Model {
  Model(
    patient_id: String,
    patient_load_status: LoadStatus,
    pacs_studies: List(PacsStudyWithSeries),
    pacs_loading: Bool,
    pacs_importing: Option(String),
    active_filters: Dict(String, String),
    activity: activity_feed.Model,
  )
}

// --- Msg ---

pub type Msg {
  // Load
  PatientLoaded(Result(Patient, ApiError))
  RetryLoad
  // Patient actions
  Anonymize
  AnonymizeResult(Result(Patient, ApiError))
  Delete
  DeleteResult(Result(Nil, ApiError))
  // PACS operations
  SearchPacs
  PacsLoaded(Result(List(PacsStudyWithSeries), ApiError))
  ImportPacs(study_uid: String)
  PacsImported(Result(Study, ApiError))
  ClearPacs
  // Records filter / sort
  AddFilter(key: String, value: String)
  RemoveFilter(key: String)
  ClearFilters
  ColumnHeaderClicked(column: String)
  LoadMore(key: bucket.BucketKey)
  // Navigation
  RequestDelete
  OpenAddRecord
  // Activity section
  ActivityMsg(activity_feed.Msg)
}

// --- Init ---

pub fn init(
  patient_id: String,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  let #(activity, activity_eff, _activity_out) =
    activity_feed.init(activity_feed.PatientSource(patient_id))
  let model =
    Model(
      patient_id: patient_id,
      patient_load_status: load_status.Loading,
      pacs_studies: [],
      pacs_loading: False,
      pacs_importing: None,
      active_filters: dict.new(),
      activity: activity,
    )
  #(
    model,
    effect.batch([
      load_patient_effect(patient_id),
      effect.map(activity_eff, ActivityMsg),
    ]),
    [
      shared.FetchBucket(bucket_key_for(model.active_filters, patient_id)),
      shared.ReloadFilterOptions,
      shared.ReloadRecordTypes,
    ],
  )
}

/// Bucket key for the patient's records list. Reuses the server-side
/// filter/sort machinery (`records_query.from_filters`) but pins the query
/// to this patient so the list stays scoped while gaining sorting.
fn bucket_key_for(
  filters: Dict(String, String),
  patient_id: String,
) -> bucket.BucketKey {
  bucket.Records(records_query.with_patient_scope(
    records_query.from_filters(filters),
    patient_id,
  ))
}

fn load_patient_effect(patient_id: String) -> Effect(Msg) {
  use dispatch <- effect.from
  patients.get_patient(patient_id)
  |> promise.tap(fn(result) { dispatch(PatientLoaded(result)) })
  Nil
}

// --- Update ---

pub fn update(
  model: Model,
  msg: Msg,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case msg {
    PatientLoaded(Ok(patient)) -> #(
      Model(..model, patient_load_status: load_status.Loaded),
      effect.none(),
      [shared.CachePatient(patient)],
    )

    PatientLoaded(Error(err)) -> #(
      Model(
        ..model,
        patient_load_status: load_status.Failed("Failed to load patient"),
      ),
      effect.none(),
      handle_error(err, "Failed to load patient"),
    )

    RetryLoad -> #(
      Model(..model, patient_load_status: load_status.Loading),
      load_patient_effect(model.patient_id),
      [],
    )

    Anonymize -> {
      let eff = {
        use dispatch <- effect.from
        patients.anonymize_patient(model.patient_id)
        |> promise.tap(fn(result) { dispatch(AnonymizeResult(result)) })
        Nil
      }
      #(model, eff, [shared.SetLoading(True)])
    }

    AnonymizeResult(Ok(patient)) -> #(model, effect.none(), [
      shared.SetLoading(False),
      shared.CachePatient(patient),
      shared.ShowSuccess("Patient anonymized successfully"),
    ])

    AnonymizeResult(Error(err)) -> #(
      model,
      effect.none(),
      handle_error(err, "Failed to anonymize patient"),
    )

    Delete -> {
      let eff = {
        use dispatch <- effect.from
        patients.delete_patient(model.patient_id)
        |> promise.tap(fn(result) { dispatch(DeleteResult(result)) })
        Nil
      }
      #(model, eff, [shared.SetLoading(True)])
    }

    DeleteResult(Ok(_)) -> #(model, effect.none(), [
      shared.SetLoading(False),
      shared.ReloadPatients,
      shared.ShowSuccess("Patient deleted successfully"),
      shared.Navigate(router.Patients(dict.new())),
    ])

    DeleteResult(Error(err)) -> #(
      model,
      effect.none(),
      handle_error(err, "Failed to delete patient"),
    )

    SearchPacs -> {
      let eff = {
        use dispatch <- effect.from
        dicom.search_patient_studies(model.patient_id)
        |> promise.tap(fn(result) { dispatch(PacsLoaded(result)) })
        Nil
      }
      #(Model(..model, pacs_loading: True), eff, [])
    }

    PacsLoaded(Ok(studies)) -> #(
      Model(..model, pacs_studies: studies, pacs_loading: False),
      effect.none(),
      [],
    )

    PacsLoaded(Error(err)) -> #(
      Model(..model, pacs_loading: False),
      effect.none(),
      handle_error(err, "Failed to search PACS"),
    )

    ImportPacs(study_uid) -> {
      let eff = {
        use dispatch <- effect.from
        dicom.import_study(study_uid, model.patient_id)
        |> promise.tap(fn(result) { dispatch(PacsImported(result)) })
        Nil
      }
      #(Model(..model, pacs_importing: Some(study_uid)), eff, [])
    }

    PacsImported(Ok(study)) -> {
      let updated_pacs =
        list.map(model.pacs_studies, fn(ps) {
          case ps.study.study_instance_uid == study.study_uid {
            True -> models.PacsStudyWithSeries(..ps, already_exists: True)
            False -> ps
          }
        })
      #(
        Model(..model, pacs_importing: None, pacs_studies: updated_pacs),
        effect.none(),
        [
          shared.CacheStudy(study),
          shared.ShowSuccess("Study imported from PACS successfully"),
          shared.ReloadPatient(model.patient_id),
        ],
      )
    }

    PacsImported(Error(err)) -> #(
      Model(..model, pacs_importing: None),
      effect.none(),
      handle_error(err, "Failed to import study from PACS"),
    )

    ClearPacs -> #(
      Model(
        ..model,
        pacs_studies: [],
        pacs_loading: False,
        pacs_importing: None,
      ),
      effect.none(),
      [],
    )

    // Filters/sort are kept in-memory only (effect.none()): the
    // PatientDetail route carries no filters param, so there is no URL or
    // localStorage round-trip here — by design, unlike the /records and
    // admin list pages. Each mutation just re-fetches the scoped bucket.
    AddFilter(key, value) -> {
      let filters = dict.insert(model.active_filters, key, value)
      #(Model(..model, active_filters: filters), effect.none(), [
        shared.FetchBucket(bucket_key_for(filters, model.patient_id)),
      ])
    }

    RemoveFilter(key) -> {
      let filters = dict.delete(model.active_filters, key)
      #(Model(..model, active_filters: filters), effect.none(), [
        shared.FetchBucket(bucket_key_for(filters, model.patient_id)),
      ])
    }

    ClearFilters -> {
      // Preserve sort selection (matches /records and admin UX).
      let filters = record_filters.clear_user_filters(model.active_filters)
      #(Model(..model, active_filters: filters), effect.none(), [
        shared.FetchBucket(bucket_key_for(filters, model.patient_id)),
      ])
    }

    ColumnHeaderClicked(col) -> {
      let #(cur_col, cur_dir) =
        table_sort.read_sort(
          model.active_filters,
          records_list.default_sort_col,
        )
      let #(new_col, new_dir) = table_sort.next_sort(cur_col, cur_dir, col)
      let filters =
        table_sort.write_sort(
          model.active_filters,
          new_col,
          new_dir,
          records_list.default_sort_col,
        )
      #(Model(..model, active_filters: filters), effect.none(), [
        shared.FetchBucket(bucket_key_for(filters, model.patient_id)),
      ])
    }

    LoadMore(key) -> #(model, effect.none(), [shared.FetchMoreBucket(key)])

    RequestDelete -> #(model, effect.none(), [
      shared.OpenDeleteConfirm("patient", model.patient_id),
    ])

    OpenAddRecord -> #(model, effect.none(), [
      shared.OpenCreateRecordModal(shared.PatientArgs(model.patient_id)),
    ])

    ActivityMsg(sub_msg) -> {
      let #(activity, eff, out) = activity_feed.update(model.activity, sub_msg)
      #(
        Model(..model, activity: activity),
        effect.map(eff, ActivityMsg),
        shared.activity_out(out),
      )
    }
  }
}

// --- Helpers ---

fn handle_error(err: ApiError, fallback_msg: String) -> List(OutMsg) {
  case err {
    AuthError(_) -> [shared.Logout]
    _ -> [shared.SetLoading(False), shared.ShowError(fallback_msg)]
  }
}

// --- View ---

pub fn view(model: Model, shared: Shared) -> Element(Msg) {
  load_status.render(
    model.patient_load_status,
    fn() { loading_view(model.patient_id) },
    fn() {
      case dict.get(shared.cache.patients, model.patient_id) {
        Ok(patient) -> render_detail(model, shared, patient)
        Error(_) -> loading_view(model.patient_id)
      }
    },
    fn(msg) { error_view(msg) },
  )
}

fn render_detail(
  model: Model,
  shared: Shared,
  patient: Patient,
) -> Element(Msg) {
  // Keyed by model.patient_id (the URL param) — the same value every
  // FetchBucket in `update` writes with, so reads and writes never diverge.
  let records_key = bucket_key_for(model.active_filters, model.patient_id)
  let records = cache.bucket_items(shared.cache, records_key)
  let records_status = cache.bucket_status(shared.cache, records_key)

  let is_admin = case shared.user {
    Some(u) -> permissions.is_admin_user(u)
    None -> False
  }
  html.div([attribute.class("container")], [
    html.div([attribute.class("page-header")], [
      html.h1([], [html.text("Patient: " <> patient.id)]),
      html.div([], [
        case is_admin {
          True ->
            html.button(
              [
                attribute.class("btn btn-primary"),
                event.on_click(OpenAddRecord),
              ],
              [html.text("Add Record")],
            )
          False -> element.none()
        },
      ]),
    ]),
    patient_info_card(patient),
    studies_section(model, patient.studies),
    records_section(model, records, records_status, shared, patient.studies),
    html.div([attribute.class("page-actions")], [
      html.button(
        [
          attribute.class("btn btn-danger"),
          event.on_click(RequestDelete),
        ],
        [html.text("Delete Patient")],
      ),
    ]),
    activity_section(model, shared),
  ])
}

// Collapsed by default: the view never sets `open`, so a user's expand
// survives re-renders. Data still loads on init, so expanding is instant.
fn activity_section(model: Model, shared: Shared) -> Element(Msg) {
  html.details([attribute.class("card")], [
    html.summary([], [
      html.h3([], [html.text(shared.translate(i18n.NavActivity))]),
    ]),
    element.map(
      activity_feed.view(model.activity, shared.translate, [], []),
      ActivityMsg,
    ),
  ])
}

fn patient_info_card(patient: Patient) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Patient Information")]),
    html.dl([attribute.class("record-metadata")], [
      html.dt([], [html.text("Name:")]),
      html.dd([], [html.text(option.unwrap(patient.name, "-"))]),
      html.dt([], [html.text("Anonymous ID:")]),
      html.dd([], [html.text(option.unwrap(patient.anon_id, "-"))]),
      html.dt([], [html.text("Anonymous Name:")]),
      html.dd([], [html.text(option.unwrap(patient.anon_name, "-"))]),
    ]),
    anonymize_button(patient),
  ])
}

fn anonymize_button(patient: Patient) -> Element(Msg) {
  case patient.anon_name {
    None ->
      html.div([attribute.class("card-actions")], [
        html.button(
          [
            attribute.class("btn btn-primary"),
            event.on_click(Anonymize),
          ],
          [html.text("Anonymize Patient")],
        ),
      ])
    Some(_) -> element.none()
  }
}

/// The patient's studies plus the PACS search that adds more of them.
fn studies_section(model: Model, studies: Option(List(Study))) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.div([attribute.class("card-header")], [
      html.h3([], [html.text("Studies")]),
      pacs_buttons(model),
    ]),
    case studies {
      None | Some([]) ->
        html.p([attribute.class("text-muted")], [
          html.text("No studies found for this patient."),
        ])
      Some(study_list) ->
        html.div([attribute.class("table-responsive")], [
          html.table([attribute.class("table")], [
            html.thead([], [
              html.tr([], [
                html.th([], [html.text("Date")]),
                html.th([], [html.text("Modalities")]),
                html.th([], [html.text("Description")]),
                html.th([], [html.text("Series")]),
                html.th([], [html.text("Anonymized")]),
              ]),
            ]),
            html.tbody([], list.map(study_list, study_row)),
          ]),
        ])
    },
    pacs_results(model),
  ])
}

fn study_row(study: Study) -> Element(Msg) {
  let description = option.unwrap(study.study_description, "-")
  let #(modalities, series_count) = case study.series {
    Some(series_list) -> {
      let mods =
        series_list
        |> list.filter_map(fn(s) { option.to_result(s.modality, Nil) })
        |> list.unique
      let mods_str = case mods {
        [] -> "-"
        _ -> string.join(mods, "/")
      }
      #(mods_str, int.to_string(list.length(series_list)))
    }
    None -> #("-", "0")
  }

  html.tr([], [
    html.td([], [entity_link.study_labeled(study.study_uid, study.date)]),
    html.td([], [html.text(modalities)]),
    html.td([], [html.text(description)]),
    html.td([], [html.text(series_count)]),
    html.td([], [
      case study.anon_uid {
        Some(_) ->
          html.span([attribute.class("badge badge-success")], [
            html.text("Yes"),
          ])
        None ->
          html.span([attribute.class("badge badge-muted")], [
            html.text("No"),
          ])
      },
    ]),
  ])
}

fn records_section(
  model: Model,
  records: List(Record),
  status: bucket.BucketStatus,
  shared: Shared,
  studies: Option(List(Study)),
) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Records")]),
    records_list.view(
      records,
      status,
      model.active_filters,
      shared,
      records_config(model, shared, studies),
    ),
  ])
}

/// Shared-widget config for a patient's records. Scoped to one patient, so
/// the patient columns and patient/user filters are hidden; rows drill into
/// the record detail via the id link, so there is no actions column.
fn records_config(
  model: Model,
  shared: Shared,
  studies: Option(List(Study)),
) -> records_list.Config(Msg) {
  let key = bucket_key_for(model.active_filters, model.patient_id)
  records_list.Config(
    // Type filter hidden: filter_options is RBAC-scoped *globally*, so it
    // would list record types this patient has none of. With server-side
    // filtering there's no patient-scoped source for the dropdown.
    show_type_filter: False,
    show_patient_filter: False,
    show_user_filter: False,
    additional_filters: [
      records_list.FilterDefinition(
        key: "role",
        name: "filter-role",
        options: record_filters.role_options(
          role_values(shared),
          shared.translate,
        ),
      ),
      records_list.FilterDefinition(
        key: "level",
        name: "filter-level",
        options: record_filters.level_options(shared.translate),
      ),
      records_list.FilterDefinition(
        key: "study_series",
        name: "filter-study-series",
        options: study_series_options(studies, shared.translate),
      ),
    ],
    show_patient_columns: False,
    show_study_series: True,
    show_modality: False,
    empty_message: "No records found for this patient.",
    has_more: cache.bucket_has_more(shared.cache, key),
    loading_more: cache.bucket_loading_more(shared.cache, key),
    load_more_retry_only: cache.bucket_more_failed(shared.cache, key),
    on_add_filter: AddFilter,
    on_remove_filter: RemoveFilter,
    on_clear_filters: ClearFilters,
    on_column_click: ColumnHeaderClicked,
    on_load_more: LoadMore(key),
    status_cell: fn(record) {
      status_badge.render(record.status, shared.translate)
    },
    user_cell: None,
    actions_cell: None,
  )
}

fn role_values(shared: Shared) -> List(String) {
  dict.values(shared.cache.record_types)
  |> list.filter_map(fn(record_type) {
    option.to_result(record_type.role_name, Nil)
  })
}

fn study_series_options(
  studies: Option(List(Study)),
  translate: fn(i18n.Key) -> String,
) -> List(#(String, String)) {
  let entries =
    option.unwrap(studies, [])
    |> list.flat_map(fn(study) {
      let study_label = case study.study_description {
        Some(description) -> study.date <> " " <> description
        None -> study.date
      }
      let series_options =
        option.unwrap(study.series, [])
        |> list.map(fn(series) {
          #(
            "series:" <> series.series_uid,
            study_label <> " / " <> series_label(series),
          )
        })
      [#("study:" <> study.study_uid, study_label), ..series_options]
    })
  [#("", translate(i18n.FilterAllStudiesSeries)), ..entries]
}

fn series_label(series: Series) -> String {
  let label = case series.modality, series.series_description {
    Some(modality), Some(description) -> modality <> " - " <> description
    Some(modality), None -> modality
    None, Some(description) -> description
    None, None -> "-"
  }
  case series.instance_count {
    Some(count) -> label <> " (" <> int.to_string(count) <> " img)"
    None -> label
  }
}

fn pacs_buttons(model: Model) -> Element(Msg) {
  html.div([attribute.class("card-header-actions")], [
    html.button(
      [
        attribute.class("btn btn-sm btn-outline"),
        attribute.disabled(model.pacs_loading),
        event.on_click(SearchPacs),
      ],
      [
        case model.pacs_loading {
          True -> html.text("Searching...")
          False -> html.text("Search PACS")
        },
      ],
    ),
    case model.pacs_studies {
      [] -> element.none()
      _ ->
        html.button(
          [
            attribute.class("btn btn-sm btn-secondary"),
            event.on_click(ClearPacs),
          ],
          [html.text("Clear Results")],
        )
    },
  ])
}

fn pacs_results(model: Model) -> Element(Msg) {
  case model.pacs_loading, model.pacs_studies {
    True, _ ->
      html.div([attribute.class("loading-container")], [
        html.div([attribute.class("spinner")], []),
        html.p([], [html.text("Searching PACS...")]),
      ])
    False, [] -> element.none()
    False, pacs_studies ->
      html.div([attribute.class("pacs-results")], [
        html.h4([], [html.text("Found in PACS")]),
        pacs_results_table(model, pacs_studies),
      ])
  }
}

fn pacs_results_table(
  model: Model,
  pacs_studies: List(PacsStudyWithSeries),
) -> Element(Msg) {
  html.div([attribute.class("table-responsive")], [
    html.table([attribute.class("table")], [
      html.thead([], [
        html.tr([], [
          html.th([], [html.text("Study Date")]),
          html.th([], [html.text("Modalities")]),
          html.th([], [html.text("Description")]),
          html.th([], [html.text("Series")]),
          html.th([], [html.text("Actions")]),
        ]),
      ]),
      html.tbody(
        [],
        list.flat_map(pacs_studies, fn(ps) { pacs_study_rows(model, ps) }),
      ),
    ]),
  ])
}

fn pacs_study_rows(
  model: Model,
  ps: PacsStudyWithSeries,
) -> List(Element(Msg)) {
  let study_date = format_dicom_date(ps.study.study_date)
  let modalities = option.unwrap(ps.study.modalities_in_study, "-")
  let description = option.unwrap(ps.study.study_description, "-")
  let series_count = list.length(ps.series)
  let is_importing = model.pacs_importing == Some(ps.study.study_instance_uid)

  let study_row =
    html.tr([], [
      html.td([], [html.text(study_date)]),
      html.td([], [html.text(modalities)]),
      html.td([], [html.text(description)]),
      html.td([], [html.text(int.to_string(series_count) <> " series")]),
      html.td([], [
        case ps.already_exists {
          True ->
            html.span([attribute.class("badge badge-muted")], [
              html.text("Already added"),
            ])
          False ->
            case is_importing {
              True ->
                html.span([attribute.class("badge badge-info")], [
                  html.text("Importing..."),
                ])
              False ->
                html.button(
                  [
                    attribute.class("btn btn-sm btn-primary"),
                    event.on_click(ImportPacs(ps.study.study_instance_uid)),
                  ],
                  [html.text("Add")],
                )
            }
        },
      ]),
    ])

  case ps.series {
    [] -> [study_row]
    series -> {
      let series_details_row =
        html.tr([attribute.class("pacs-series-details-row")], [
          html.td([attribute.attribute("colspan", "5")], [
            element.element(
              "details",
              [attribute.class("pacs-series-details")],
              [
                element.element("summary", [], [
                  html.text("Show series"),
                ]),
                html.table([attribute.class("series-table")], [
                  html.tbody([], list.map(series, fn(s) { pacs_series_row(s) })),
                ]),
              ],
            ),
          ]),
        ])
      [study_row, series_details_row]
    }
  }
}

fn pacs_series_row(s: PacsSeriesResult) -> Element(Msg) {
  let description = option.unwrap(s.series_description, "No description")
  let modality = option.unwrap(s.modality, "-")
  let image_count = case s.number_of_series_related_instances {
    Some(n) -> int.to_string(n) <> " images"
    None -> "-"
  }

  html.tr([attribute.class("series-detail-row")], [
    html.td([], [html.text(modality)]),
    html.td([], [html.text(description)]),
    html.td([], [html.text(image_count)]),
  ])
}

fn format_dicom_date(date: Option(String)) -> String {
  case date {
    None -> "-"
    Some(d) ->
      case string.length(d) {
        8 -> {
          let year = string.slice(d, 0, 4)
          let month = string.slice(d, 4, 2)
          let day = string.slice(d, 6, 2)
          year <> "-" <> month <> "-" <> day
        }
        _ -> d
      }
  }
}

fn loading_view(patient_id: String) -> Element(Msg) {
  html.div([attribute.class("loading-container")], [
    html.div([attribute.class("spinner")], []),
    html.p([], [html.text("Loading patient " <> patient_id <> "...")]),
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
