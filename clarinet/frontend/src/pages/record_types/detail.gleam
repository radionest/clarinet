// Record type detail page (admin only) — self-contained MVU module
import api/models.{type Record, type RecordTypeStats}
import cache
import cache/bucket
import clarinet_frontend/i18n.{type Key}
import components/entity_link
import components/load_more
import components/status_badge
import gleam/dict
import gleam/int
import gleam/list
import gleam/option.{None, Some}
import lustre/attribute
import lustre/effect.{type Effect}
import lustre/element.{type Element}
import lustre/element/html
import router
import shared.{type OutMsg, type Shared}

// --- Model ---

pub type Model {
  Model(name: String)
}

// --- Msg ---

pub type Msg {
  NoOp
  LoadMore
}

// --- Init ---

pub fn init(
  name: String,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  #(Model(name: name), effect.none(), [
    shared.ReloadRecordTypeStats,
    shared.FetchBucket(bucket.Records(bucket.query_with_record_type(name))),
  ])
}

// --- Update ---

pub fn update(
  model: Model,
  msg: Msg,
  _shared: Shared,
) -> #(Model, Effect(Msg), List(OutMsg)) {
  case msg {
    NoOp -> #(model, effect.none(), [])
    LoadMore -> #(model, effect.none(), [
      shared.FetchMoreBucket(bucket.Records(bucket.query_with_record_type(model.name))),
    ])
  }
}

// --- View ---

pub fn view(model: Model, shared: Shared) -> Element(Msg) {
  case find_stats(shared, model.name) {
    Some(stat) -> render_detail(shared, stat)
    None -> loading_view(model.name)
  }
}

fn find_stats(shared: Shared, name: String) -> option.Option(RecordTypeStats) {
  case shared.cache.record_type_stats {
    Some(stats) ->
      list.find(stats, fn(s) { s.name == name }) |> option.from_result
    None -> None
  }
}

fn render_detail(shared: Shared, stat: RecordTypeStats) -> Element(Msg) {
  let records_key = bucket.Records(bucket.query_with_record_type(stat.name))
  let type_records =
    cache.bucket_items(shared.cache, records_key)
    |> list.sort(fn(a, b) {
      int.compare(option.unwrap(a.id, 0), option.unwrap(b.id, 0))
    })
  let records_status = cache.bucket_status(shared.cache, records_key)
  let records_has_more = cache.bucket_has_more(shared.cache, records_key)

  html.div([attribute.class("container")], [
    html.div([attribute.class("page-header")], [
      html.h1([], [
        html.text("Record Type: " <> option.unwrap(stat.label, stat.name)),
      ]),
      html.a(
        [
          attribute.href(
            router.route_to_path(router.AdminRecordTypes(dict.new())),
          ),
          attribute.class("btn btn-secondary"),
        ],
        [html.text("Back to Record Types")],
      ),
      html.a(
        [
          attribute.href(
            router.route_to_path(router.AdminRecordTypeEdit(stat.name)),
          ),
          attribute.class("btn btn-primary"),
        ],
        [html.text("Edit")],
      ),
    ]),
    info_card(stat),
    stats_cards(stat),
    records_section(
      type_records,
      records_status,
      records_has_more,
      shared.translate,
    ),
  ])
}

fn info_card(stat: RecordTypeStats) -> Element(Msg) {
  html.div([attribute.class("card")], [
    html.h3([], [html.text("Record Type Information")]),
    html.dl([attribute.class("record-metadata")], [
      html.dt([], [html.text("Name:")]),
      html.dd([], [html.text(stat.name)]),
      html.dt([], [html.text("Label:")]),
      html.dd([], [html.text(option.unwrap(stat.label, "-"))]),
      html.dt([], [html.text("Description:")]),
      html.dd([], [html.text(option.unwrap(stat.description, "-"))]),
      html.dt([], [html.text("Level:")]),
      html.dd([], [html.text(stat.level)]),
      html.dt([], [html.text("Role:")]),
      html.dd([], [html.text(option.unwrap(stat.role_name, "-"))]),
      html.dt([], [html.text("Min Records:")]),
      html.dd([], [
        html.text(case stat.min_records {
          Some(n) -> int.to_string(n)
          None -> "-"
        }),
      ]),
      html.dt([], [html.text("Max Records:")]),
      html.dd([], [
        html.text(case stat.max_records {
          Some(n) -> int.to_string(n)
          None -> "-"
        }),
      ]),
    ]),
  ])
}

fn stats_cards(stat: RecordTypeStats) -> Element(Msg) {
  let counts = stat.records_by_status
  html.div([attribute.class("stats-grid")], [
    stat_card("Total Records", int.to_string(stat.total_records)),
    stat_card("Unique Users", int.to_string(stat.unique_users)),
    stat_card("Preparing", int.to_string(counts.preparing)),
    stat_card("Blocked", int.to_string(counts.blocked)),
    stat_card("Pending", int.to_string(counts.pending)),
    stat_card("In Work", int.to_string(counts.inwork)),
    stat_card("Finished", int.to_string(counts.finished)),
    stat_card("Failed", int.to_string(counts.failed)),
    stat_card("Paused", int.to_string(counts.pause)),
  ])
}

fn stat_card(label: String, value: String) -> Element(Msg) {
  html.div([attribute.class("card stat-card")], [
    html.div([attribute.class("stat-value")], [html.text(value)]),
    html.div([attribute.class("stat-label")], [html.text(label)]),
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
          html.text("No records found for this type."),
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
                  html.th([], [html.text("Patient")]),
                  html.th([], [html.text("Status")]),
                  html.th([], [html.text("User")]),
                  html.th([], [html.text("Actions")]),
                ]),
              ]),
              html.tbody([], list.map(records, record_row(_, translate))),
            ]),
          ]),
          load_more.control(
            loading,
            has_more,
            list.length(records),
            LoadMore,
            translate,
          ),
        ])
      }
    },
  ])
}

fn record_row(record: Record, translate: fn(Key) -> String) -> Element(Msg) {
  let record_id = option.unwrap(record.id, 0)
  let record_id_str = int.to_string(record_id)

  html.tr([], [
    html.td([], [entity_link.record(record_id)]),
    html.td([], [entity_link.patient(record.patient_id)]),
    html.td([], [status_badge.render(record.status, translate)]),
    html.td([], [html.text(option.unwrap(record.user_id, "-"))]),
    html.td([], [
      html.a(
        [
          attribute.href(
            router.route_to_path(router.RecordDetail(record_id_str)),
          ),
          attribute.class("btn btn-sm btn-outline"),
        ],
        [html.text("View")],
      ),
    ]),
  ])
}

fn loading_view(name: String) -> Element(Msg) {
  html.div([attribute.class("loading-container")], [
    html.div([attribute.class("spinner")], []),
    html.p([], [html.text("Loading record type " <> name <> "...")]),
  ])
}
