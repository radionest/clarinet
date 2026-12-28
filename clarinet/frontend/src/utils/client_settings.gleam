// Typed wrapper over utils/storage.gleam for per-client Clarinet settings.
// Values survive browser close (storage.Local backend) but never sync between
// browsers — that's intentional: the Slicer storage path depends on how the
// client OS sees the share, so a single user on Windows and Linux machines
// keeps two different values, one per device.

import config
import gleam/bit_array
import gleam/dict
import gleam/option.{type Option, None, Some}
import gleam/result
import gleam/string
import lustre/effect.{type Effect}
import utils/cookie
import utils/storage

/// localStorage key (without the per-project storage prefix) under which these
/// per-device settings live. Exposed so the logout flow can preserve it
/// while clearing the rest of the namespace.
pub const settings_key = "client_settings"

const storage_path_field = "storage_path_client"

/// Storage-path cookie name. localStorage stays the source for the settings
/// input; the cookie is the transport for requests the frontend's HTTP client
/// does not build (formosh form-submits drop custom headers). Read by
/// `get_client_storage_path` (header-first, cookie-fallback). Root deployments
/// keep this legacy name; a deployment at a sub-path derives a hex-suffixed
/// name via `cookie_name_for` so sibling apps on one host never share one
/// Path-distinguished cookie.
const legacy_cookie_name = "clarinet_storage_path_client"

/// 1 year — the path is device-bound and rarely changes.
const cookie_max_age_seconds = 31_536_000

/// Per-client settings persisted in this browser's localStorage.
pub type ClientSettings {
  ClientSettings(storage_path_client: Option(String))
}

pub fn default() -> ClientSettings {
  ClientSettings(storage_path_client: None)
}

/// Cookie name for a deployment at `base_path` (`config.base_path()` form:
/// `""` for root, else a path with a leading `/`). Mirrors the Python
/// `storage_cookie_name_for_base_path` byte-for-byte: root keeps
/// `clarinet_storage_path_client`, a sub-path appends `_` plus the lowercase
/// hex of the path's UTF-8 bytes, so every deployment reads and writes its own
/// cookie instead of same-name Path-scoped duplicates that the server cannot
/// tell apart.
pub fn cookie_name_for(base_path: String) -> String {
  case base_path {
    "" -> legacy_cookie_name
    _ -> {
      let hex =
        base_path
        |> bit_array.from_string
        |> bit_array.base16_encode
        |> string.lowercase
      legacy_cookie_name <> "_" <> hex
    }
  }
}

/// Read settings from localStorage, falling back to this deployment's scoped
/// cookie (`cookie_name_for(config.base_path())`) when the key is missing —
/// after storage keys became per-project the cookie still holds this
/// project's value, and without the fallback `/settings` would show a blank
/// field (a blank Save would then delete the cookie). Returns `default()`
/// when neither has a value, so callers never need a Result.
pub fn load_sync() -> ClientSettings {
  let data = storage.load_dict_sync(storage.Local, settings_key)
  ClientSettings(
    storage_path_client: dict.get(data, storage_path_field)
      |> result.lazy_unwrap(fn() {
        cookie.get_cookie(cookie_name_for(config.base_path()))
      })
      |> non_empty,
  )
}

/// Persist settings to localStorage **and** mirror the storage path into this
/// deployment's storage-path cookie (`cookie_name_for(config.base_path())`,
/// so it rides on formosh form-submits that strip custom headers).
/// Fire-and-forget effect.
///
/// When all fields are `None`, removes the localStorage key entirely instead of
/// writing `{}` — avoids a "settings exist but are empty" sentinel that
/// complicates future migrations and gives a false signal to consumers checking
/// `load_sync()` against `default()` — and expires the cookie. The cookie is
/// scoped to `config.base_path()` so it attaches to this app's `…/api/…` calls
/// and stays out of sibling apps deployed under other sub-paths. A sub-path
/// save also expires the stale legacy cookie at that same scope — never on
/// root, where the legacy name IS the name (a same-name set+delete pair must
/// not share one batch).
pub fn save(settings: ClientSettings) -> Effect(msg) {
  let base = config.base_path()
  let cookie_path = base <> "/"
  let name = cookie_name_for(base)
  let legacy_cleanup = case name != legacy_cookie_name {
    True -> [cookie.delete_cookie(legacy_cookie_name, cookie_path)]
    False -> []
  }
  case settings.storage_path_client {
    Some(p) ->
      effect.batch([
        storage.save_dict(
          storage.Local,
          settings_key,
          dict.from_list([#(storage_path_field, p)]),
        ),
        cookie.set_cookie(name, p, cookie_path, cookie_max_age_seconds),
        ..legacy_cleanup
      ])
    None ->
      effect.batch([
        storage.remove(storage.Local, settings_key),
        cookie.delete_cookie(name, cookie_path),
        ..legacy_cleanup
      ])
  }
}

/// Startup self-heal: re-mirror the storage path from this deployment's
/// path-scoped localStorage into the scoped cookie, so a value saved before
/// the cookie name became deployment-specific still rides on formosh
/// form-submits without a manual Settings re-save. On a sub-path the value
/// comes ONLY from localStorage — reading a cookie here could copy a foreign
/// root `Path=/` cookie into this deployment's scoped cookie. When nothing is
/// stored, the scoped and the stale legacy cookie are expired at this
/// deployment's own `Path` scope instead. Root is not migrated at all: its
/// legacy name and `Path=/` scope are unchanged. Fire-and-forget effect.
pub fn sync_cookie_from_local_storage() -> Effect(msg) {
  let base = config.base_path()
  let name = cookie_name_for(base)
  case name == legacy_cookie_name {
    True -> effect.none()
    False -> {
      let cookie_path = base <> "/"
      let local_path = case
        storage.load_dict_sync(storage.Local, settings_key)
        |> dict.get(storage_path_field)
      {
        Ok(p) -> non_empty(p)
        Error(_) -> None
      }
      case local_path {
        Some(p) ->
          effect.batch([
            cookie.set_cookie(name, p, cookie_path, cookie_max_age_seconds),
            cookie.delete_cookie(legacy_cookie_name, cookie_path),
          ])
        None ->
          effect.batch([
            cookie.delete_cookie(name, cookie_path),
            cookie.delete_cookie(legacy_cookie_name, cookie_path),
          ])
      }
    }
  }
}

/// Build `ClientSettings` carrying only `storage_path_client`. Whitespace is
/// trimmed; an empty input clears the field (so a blank value falls back to
/// the server-side `settings.storage_path_client` legacy default).
///
/// No `settings` parameter: `ClientSettings` currently holds a single field,
/// and ignoring an "existing" value would silently zero out any future
/// additions. When more per-device settings appear, switch this to an
/// updater that uses record-update syntax (`ClientSettings(..settings, ...)`).
pub fn with_storage_path(path: String) -> ClientSettings {
  ClientSettings(storage_path_client: non_empty(string.trim(path)))
}

fn non_empty(value: String) -> Option(String) {
  case value {
    "" -> None
    v -> Some(v)
  }
}
