// Pure cookie-name contract of utils/client_settings.gleam. The formula
// mirrors Python's `storage_cookie_name_for_base_path` byte-for-byte, so the
// pinned literals below ARE the cross-language contract (never computed via
// the helper under test). `document.cookie` writes (save / startup-sync
// effects) are not unit-testable off-DOM; they are covered by
// `make frontend-check` (types/wiring) and the operator browser smoke.

import gleam/string
import gleeunit/should
import utils/client_settings

// Control: passes on the stub and the implementation alike — root keeps the
// legacy cookie name on both sides of the Python/Gleam contract.
pub fn cookie_name_for_root_keeps_legacy_test() {
  client_settings.cookie_name_for("")
  |> should.equal("clarinet_storage_path_client")
}

pub fn cookie_name_for_matches_pinned_hex_vectors_test() {
  client_settings.cookie_name_for("/sub")
  |> should.equal("clarinet_storage_path_client_2f737562")
  client_settings.cookie_name_for("/liver")
  |> should.equal("clarinet_storage_path_client_2f6c69766572")
  client_settings.cookie_name_for("/nir/lung-ct.v2")
  |> should.equal("clarinet_storage_path_client_2f6e69722f6c756e672d63742e7632")
  client_settings.cookie_name_for("/a-b")
  |> should.equal("clarinet_storage_path_client_2f612d62")
  client_settings.cookie_name_for("/a_b")
  |> should.equal("clarinet_storage_path_client_2f615f62")
}

pub fn cookie_name_for_uses_lowercase_hex_test() {
  // `base16_encode` yields uppercase hex; the Python contract mandates
  // lowercase, so a mixed-case path must map to the lowercase literal and the
  // result must already equal its own lowercase form.
  let sub = client_settings.cookie_name_for("/Sub")
  sub |> should.equal("clarinet_storage_path_client_2f537562")
  string.lowercase(sub) |> should.equal(sub)
  let liver = client_settings.cookie_name_for("/Liver")
  liver |> should.equal("clarinet_storage_path_client_2f4c69766572")
  string.lowercase(liver) |> should.equal(liver)
}

pub fn cookie_name_for_is_injective_test() {
  // Distinct base paths must never collide on one cookie name (`-` vs `_`,
  // nested vs flat paths, sub-path vs root).
  client_settings.cookie_name_for("/a-b")
  |> should.not_equal(client_settings.cookie_name_for("/a_b"))
  client_settings.cookie_name_for("/a/b")
  |> should.not_equal(client_settings.cookie_name_for("/a_b"))
  client_settings.cookie_name_for("/sub")
  |> should.not_equal(client_settings.cookie_name_for(""))
}
