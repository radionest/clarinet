import cache
import clarinet_frontend/i18n
import gleam/dict
import gleam/list
import gleam/option.{None}
import gleeunit/should
import pages/admin/quarto_reports
import router
import shared
import utils/load_status

fn make_shared() -> shared.Shared {
  shared.Shared(
    user: None,
    route: router.AdminQuartoReports,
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

fn running_model() -> quarto_reports.Model {
  let entry =
    quarto_reports.RenderEntry(
      name: "report",
      format: "docx",
      render_id: "render-1",
      status: "running",
      error: None,
    )
  quarto_reports.Model(
    reports: [],
    load_status: load_status.Loaded,
    renders: dict.from_list([#("report|docx", entry)]),
    polling: True,
    poll_timer: None,
  )
}

pub fn client_does_not_time_out_running_render_after_200_polls_test() {
  let model =
    list.repeat(Nil, 201)
    |> list.fold(running_model(), fn(model, _) {
      let #(next, _, _) =
        quarto_reports.update(model, quarto_reports.PollTick, make_shared())
      next
    })

  let assert Ok(entry) = dict.get(model.renders, "report|docx")
  should.equal(entry.status, "running")
  should.equal(entry.error, None)
}
