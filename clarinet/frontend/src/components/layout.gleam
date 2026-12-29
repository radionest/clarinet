// Main layout component with navbar and content area
import clarinet_frontend/i18n
import gleam/dict
import gleam/dynamic/decode
import gleam/option.{None, Some}
import lustre/attribute
import lustre/element.{type Element}
import lustre/element/html
import lustre/event
import router
import store.{type Model, type Msg}
import utils/permissions

// Main layout view
pub fn view(model: Model, content: Element(Msg)) -> Element(Msg) {
  html.div([attribute.class("app-layout")], [
    skip_link(model),
    navbar(model),
    notifications(model),
    html.main(
      [
        attribute.id("main-content"),
        attribute.tabindex(-1),
        attribute.class("main-content"),
      ],
      [content],
    ),
    footer(model),
  ])
}

// Skip link: first focusable element of the page, visually hidden until
// focused (see .skip-link in public/css/base/layout.css). stop_propagation
// keeps the click from reaching modem's document listener, which ignores
// defaultPrevented and would pushState to <base href>#main-content (Home).
fn skip_link(model: Model) -> Element(Msg) {
  html.a(
    [
      attribute.class("skip-link"),
      attribute.href("#main-content"),
      event.advanced(
        "click",
        decode.success(event.handler(
          store.SkipToMainContent,
          prevent_default: True,
          stop_propagation: True,
        )),
      ),
    ],
    [html.text(i18n.translate(model.locale, i18n.SkipToContent))],
  )
}

// Navigation bar
fn navbar(model: Model) -> Element(Msg) {
  let t = i18n.translate(model.locale, _)
  html.nav([attribute.class("navbar")], [
    html.div([attribute.class("navbar-brand")], [
      html.a([attribute.href(router.route_to_path(router.Home))], [
        html.text(model.project_name),
      ]),
    ]),
    html.div([attribute.class("navbar-menu")], [
      case is_admin(model) {
        True ->
          element.fragment([
            html.form(
              [
                attribute.class("navbar-search"),
                event.on_submit(fn(_) { store.GlobalSearchSubmit }),
              ],
              [
                html.input([
                  attribute.class("navbar-search-input"),
                  attribute.type_("search"),
                  attribute.placeholder(t(i18n.NavSearchPlaceholder)),
                  attribute.value(model.global_search),
                  event.on_input(store.GlobalSearchInput),
                ]),
                html.button(
                  [
                    attribute.class("navbar-search-btn"),
                    attribute.type_("submit"),
                  ],
                  [html.text(t(i18n.BtnSearch))],
                ),
              ],
            ),
            nav_link(
              route: router.Records(dict.new()),
              text: t(i18n.NavRecords),
              current_route: model.route,
            ),
            nav_link(
              route: router.Studies(dict.new()),
              text: t(i18n.NavStudies),
              current_route: model.route,
            ),
            nav_link(
              route: router.Patients(dict.new()),
              text: t(i18n.NavPatients),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminRecordTypes(dict.new()),
              text: t(i18n.NavRecordTypes),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminReports,
              text: t(i18n.NavReports),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminQuartoReports,
              text: t(i18n.NavQuartoReports),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminWorkflow,
              text: t(i18n.NavWorkflow),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminActivity,
              text: t(i18n.NavActivity),
              current_route: model.route,
            ),
            nav_link(
              route: router.AdminDashboard(dict.new()),
              text: t(i18n.NavAdmin),
              current_route: model.route,
            ),
          ])
        False ->
          case reports_only(model) {
            True ->
              element.fragment([
                nav_link(
                  route: router.AdminReports,
                  text: t(i18n.NavReports),
                  current_route: model.route,
                ),
                nav_link(
                  route: router.AdminQuartoReports,
                  text: t(i18n.NavQuartoReports),
                  current_route: model.route,
                ),
              ])
            False -> html.text("")
          }
      },
      locale_switcher(model),
      user_menu(model),
    ]),
  ])
}

// Navigation link
fn nav_link(
  route route: router.Route,
  text text: String,
  current_route current_route: router.Route,
) -> Element(Msg) {
  let is_active = router.is_same_section(route, current_route)
  let classes = case is_active {
    True -> "navbar-item active"
    False -> "navbar-item"
  }

  html.a(
    [
      attribute.href(router.route_to_path(route)),
      attribute.class(classes),
    ],
    [html.text(text)],
  )
}

// User menu
fn user_menu(model: Model) -> Element(Msg) {
  case model.user {
    Some(user) -> {
      html.div([attribute.class("navbar-user")], [
        html.a(
          [
            attribute.href(router.route_to_path(router.Settings)),
            attribute.class("username"),
            attribute.title("Settings"),
          ],
          [html.text(user.email)],
        ),
        html.button(
          [
            attribute.class("btn-logout"),
            event.on_click(store.Logout),
          ],
          [html.text(i18n.translate(model.locale, i18n.BtnLogout))],
        ),
      ])
    }
    None -> html.text("")
  }
}

// Notification area for errors and success messages. aria-live="polite"
// announces new toasts to screen readers; errors escalate to role="alert".
fn notifications(model: Model) -> Element(Msg) {
  let t = i18n.translate(model.locale, _)
  let close_label = t(i18n.BtnClose)
  html.div(
    [
      attribute.class("notifications"),
      attribute.aria_live("polite"),
    ],
    [
      option.map(model.error, error_notification(close_label, _))
        |> option.unwrap(html.text("")),
      option.map(model.success_message, success_notification(close_label, _))
        |> option.unwrap(html.text("")),
    ],
  )
}

// Error notification
fn error_notification(close_label: String, message: String) -> Element(Msg) {
  html.div(
    [
      attribute.class("notification notification-error"),
      attribute.role("alert"),
    ],
    [
      html.span([], [html.text(message)]),
      html.button(
        [
          attribute.class("notification-close"),
          attribute.aria_label(close_label),
          event.on_click(store.ClearError),
        ],
        [html.text("×")],
      ),
    ],
  )
}

// Success notification
fn success_notification(close_label: String, message: String) -> Element(Msg) {
  html.div([attribute.class("notification notification-success")], [
    html.span([], [html.text(message)]),
    html.button(
      [
        attribute.class("notification-close"),
        attribute.aria_label(close_label),
        event.on_click(store.ClearSuccessMessage),
      ],
      [html.text("×")],
    ),
  ])
}

// Footer
fn footer(model: Model) -> Element(Msg) {
  html.footer([attribute.class("app-footer")], [
    html.div([attribute.class("container")], [
      html.p([], [
        html.text(i18n.translate(
          model.locale,
          i18n.FooterCopyright(model.project_title, model.project_description),
        )),
      ]),
    ]),
  ])
}

// Locale switcher button
fn locale_switcher(model: Model) -> Element(Msg) {
  html.button(
    [
      attribute.class("btn-locale"),
      event.on_click(store.SetLocale(i18n.next_locale(model.locale))),
    ],
    [html.text(i18n.locale_label(model.locale))],
  )
}

// Check if user is admin (superuser or 'admin' role)
fn is_admin(model: Model) -> Bool {
  case model.user {
    Some(user) -> permissions.is_admin_user(user)
    None -> False
  }
}

// Show the reports nav to a non-admin user who holds the reports capability.
fn reports_only(model: Model) -> Bool {
  case model.user {
    Some(user) -> permissions.is_reports_only(user)
    None -> False
  }
}
