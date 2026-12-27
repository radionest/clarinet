// Study detail page — self-contained MVU module
import api/info.{type ViewerInfo}
import api/models.{type Record, type Series, type Study}
import cache
import cache/bucket
import api/studies
import api/types.{type ApiError, AuthError}
import clarinet_frontend/i18n.{type Key}
import components/entity_link
import components/load_more
import components/status_badge
import gleam/dict
import gleam/int
import gleam/javascript/promise
import gleam/list
import gleam/option.{type Option, None, Some}
import lustre/attribute
import lustre/effect.{type Effect}
import lustre/element.{type Element}
import lustre/element/html
import lustre/event
import router
import shared.{type OutMsg, type Shared}
import utils/load_status.{type LoadStatus}
import utils/permissions
import utils/viewer

// --- Model ---

pub type Model {
  Model(study_uid: String, load_status: LoadStatus)
}

// --- Msg ---

pub type Msg {
  StudyLoaded(Result(Study, ApiError))
  Delete
  DeleteResult(Result(Nil, ApiError))
  RequestDelete
  RetryLoad
  OpenAddRecord
  LoadMore
}

// --- Init ---

pub fn init(
  study_uid: String,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  let model = Model(study_uid: study_uid, load_status: load_status.Loading)
  #(model, load_study_effect(study_uid), [
    shared.FetchBucket(bucket.Records(bucket.query_with_study(study_uid))),
  ])
}

fn load_study_effect(study_uid: String) -> Effect(Msg) {
  use dispatch <- effect.from
  studies.get_study(study_uid)
  |> promise.tap(fn(result) { dispatch(StudyLoaded(result)) })
  Nil
}

// --- Update ---

pub fn update(
  model: Model,
  msg: Msg,
  shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case msg {
    StudyLoaded(Ok(study)) -> #(
      Model(..model, load_status: load_status.Loaded),
      effect.none(),
      [shared.CacheStudy(study)],
    )

    StudyLoaded(Error(err)) -> #(
      Model(..model, load_status: load_status.Failed("Failed to load study")),
      effect.none(),
      handle_error(err, "Failed to load study"),
    )

    RetryLoad -> #(
      Model(..model, load_status: load_status.Loading),
      load_study_effect(model.study_uid),
      [],
    )

    Delete -> {
      let eff = {
        use dispatch <- effect.from
        studies.delete_study(model.study_uid)
        |> promise.tap(fn(result) { dispatch(DeleteResult(result)) })
        Nil
      }
      #(model, eff, [shared.SetLoading(True)])
    }

    DeleteResult(Ok(_)) -> #(model, effect.none(), [
      shared.SetLoading(False),
      shared.ReloadStudies,
      shared.ShowSuccess("Study deleted successfully"),
      shared.Navigate(router.Studies(dict.new())),
    ])

    DeleteResult(Error(err)) -> #(
      model,
      effect.none(),
      handle_error(err, "Failed to delete study"),
    )

    RequestDelete -> #(model, effect.none(), [
      shared.OpenDeleteConfirm("study", model.study_uid),
    ])

    LoadMore -> #(model, effect.none(), [
      shared.FetchMoreBucket(bucket.Records(bucket.query_with_study(model.study_uid))),
    ])

    OpenAddRecord ->
      case dict.get(shared.cache.studies, model.study_uid) {
        Ok(s) -> #(model, effect.none(), [
          shared.OpenCreateRecordModal(
            shared.StudyArgs(
              patient_id: s.patient_id,
              study_uid: model.study_uid,
            ),
          ),
        ])
        Error(_) -> #(model, effect.none(), [
          shared.ShowError("Study not loaded yet"),
        ])
      }
  }
}

// --- Helpers ---

fn handle_error(err: ApiError, fallback_msg: String) -> List(OutMsg) {
  case err {
    AuthError(_) -> [shared.Logout]
    // SetLoading(False) is needed because the Delete flow toggles the
    // global spinner via SetLoading(True); without it, a failed delete
    // would leave the overlay stuck on the page.
    _ -> [shared.SetLoading(False), shared.ShowError(fallback_msg)]
  }
}

// --- View ---

pub fn view(model: Model, shared: Shared) -> Element(Msg) {
  load_status.render(
    model.load_status,
    fn() { loading_view(model.study_uid) },
    fn() {
      case dict.get(shared.cache.studies, model.study_uid) {
        Ok(study) -> render_detail(shared, study)
        Error(_) -> loading_view(model.study_uid)
      }
    },
    fn(msg) { error_view(msg) },
  )
}

fn render_detail(shared: Shared, study: Study) -> Element(Msg) {
  let records_key = bucket.Records(bucket.query_with_study(study.study_uid))
  let study_records =
    cache.bucket_items(shared.cache, records_key)
    |> list.sort(fn(a, b) {
      int.compare(option.unwrap(a.id, 0), option.unwrap(b.id, 0))
    })
  let records_status = cache.bucket_status(shared.cache, records_key)
  let records_has_more = cache.bucket_has_more(shared.cache, records_key)

  let is_admin = case shared.user {
    Some(u) -> permissions.is_admin_user(u)
    None -> False
  }
  html.div([attribute.class("container")], [
    html.div([attribute.class("page-header")], [
      html.h1([], [html.text(entity_link.study_title(study))]),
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
    study_info_card(shared, study),
    series_section(shared.viewers, study.series),
    records_section(
      study_records,
      records_status,
      records_has_more,
      shared.translate,
    ),
    html.div([attribute.class("page-actions")], [
      html.button(
        [
          attribute.class("btn btn-danger"),
          event.on_click(RequestDelete),
        ],
        [html.text("Delete Study")],
      ),
    ]),
  ])
}

fn study_info_card(shared: Shared, study: Study) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Study Information")]),
    html.dl([attribute.class("record-metadata")], [
      html.dt([], [html.text("Study UID:")]),
      html.dd([], [html.text(study.study_uid)]),
      html.dt([], [html.text("Anonymous UID:")]),
      html.dd([], [html.text(option.unwrap(study.anon_uid, "-"))]),
      html.dt([], [html.text("Patient:")]),
      html.dd([], [
        entity_link.patient(study.patient_id),
        case option.then(study.patient, fn(p) { p.name }) {
          Some(name) -> html.text(" — " <> name)
          None -> element.none()
        },
      ]),
      // The per-patient anon_id is stable across the patient's studies, so
      // per-study anonymization hides it (as the record page does).
      case
        shared.anon_per_study,
        option.then(study.patient, fn(p) { p.anon_id })
      {
        False, Some(anon_id) ->
          element.fragment([
            html.dt([], [html.text("Patient anon ID:")]),
            html.dd([], [html.text(anon_id)]),
          ])
        _, _ -> element.none()
      },
    ]),
    html.div([attribute.class("card-actions")], [
      viewer.viewer_buttons(
        shared.viewers,
        Some(study.study_uid),
        None,
        "btn btn-primary",
      ),
    ]),
  ])
}

fn series_section(
  viewers: List(ViewerInfo),
  series: Option(List(Series)),
) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Series")]),
    case series {
      None | Some([]) ->
        html.p([attribute.class("text-muted")], [
          html.text("No series found for this study."),
        ])
      Some(series_list) ->
        html.div([attribute.class("table-responsive")], [
          html.table([attribute.class("table")], [
            html.thead([], [
              html.tr([], [
                html.th([], [html.text("Series UID")]),
                html.th([], [html.text("Description")]),
                html.th([], [html.text("Number")]),
                html.th([], [html.text("Anon UID")]),
                // The column holds only viewer buttons — none configured,
                // no column.
                case viewers {
                  [] -> element.none()
                  _ -> html.th([], [html.text("Actions")])
                },
              ]),
            ]),
            html.tbody(
              [],
              list.map(series_list, fn(s) { series_row(viewers, s) }),
            ),
          ]),
        ])
    },
  ])
}

fn series_row(viewers: List(ViewerInfo), s: Series) -> Element(Msg) {
  html.tr([], [
    html.td([], [entity_link.series(s.series_uid)]),
    html.td([], [html.text(option.unwrap(s.series_description, "-"))]),
    html.td([], [html.text(int.to_string(s.series_number))]),
    html.td([], [html.text(option.unwrap(s.anon_uid, "-"))]),
    case viewers {
      [] -> element.none()
      _ ->
        html.td([], [
          viewer.viewer_buttons(
            viewers,
            Some(s.study_uid),
            Some(s.series_uid),
            "btn btn-sm btn-outline",
          ),
        ])
    },
  ])
}

fn records_section(
  records: List(Record),
  status: bucket.BucketStatus,
  has_more: Bool,
  translate: fn(Key) -> String,
) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Records")]),
    case records {
      [] ->
        html.p([attribute.class("text-muted")], [
          html.text("No records found for this study."),
        ])
      _ -> {
        let loading = case status {
          bucket.LoadingMore(_) -> True
          _ -> False
        }
        element.fragment([
          html.div([attribute.class("table-responsive")], [
            html.table([attribute.class("table")], [
              html.thead([], [
                html.tr([], [
                  html.th([], [html.text("ID")]),
                  html.th([], [html.text("Type")]),
                  html.th([], [html.text("Status")]),
                ]),
              ]),
              html.tbody([], list.map(records, record_row(_, translate))),
            ]),
          ]),
          load_more.control(
            loading,
            has_more,
            list.length(records),
            False,
            LoadMore,
            translate,
          ),
        ])
      }
    },
  ])
}

fn record_row(record: Record, translate: fn(Key) -> String) -> Element(Msg) {
  let type_label = case record.record_type {
    Some(rt) -> option.unwrap(rt.label, rt.name)
    None -> record.record_type_name
  }

  html.tr([], [
    html.td([], [entity_link.record(option.unwrap(record.id, 0))]),
    html.td([], [html.text(type_label)]),
    html.td([], [status_badge.render(record.status, translate)]),
  ])
}

fn loading_view(study_uid: String) -> Element(Msg) {
  html.div([attribute.class("loading-container")], [
    html.div([attribute.class("spinner")], []),
    html.p([], [html.text("Loading study " <> study_uid <> "...")]),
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
