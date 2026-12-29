---
applies_to:
  - "clarinet/api/auth_config.py"
  - "clarinet/api/routers/auth.py"
  - "clarinet/utils/session.py"
  - "clarinet/services/session_cleanup.py"
---

# Authentication and Sessions

## Session Management

Session-based auth (fastapi-users, `AccessToken`, bcrypt password hashing). Subcommands of `uv run clarinet session`:
`stats`, `cleanup [--days N]`, `cleanup-once`, `list-user UID`, `revoke-user UID`,
`cleanup-all` (asks for confirmation). Helpers live in `clarinet/utils/session.py`;
the long-running cleanup loop is `SessionCleanupService` in `clarinet/services/session_cleanup.py`.

The session cookie is scoped to `Path=root_url` (`ScopedCookieTransport` in
`api/auth_config.py`) so apps under different sub-paths of one host keep separate
sessions. Login and logout also expire a legacy `Path=/` cookie: Starlette keeps the
last duplicate cookie and browsers send the broadest path last, so a leftover one
would shadow the scoped cookie. A root deploy (`root_url=""`) co-hosted with
sub-path apps still sets `Path=/` and collides — it needs its own `cookie_name`.

### Auth caching

`DatabaseStrategy.read_token` and the `X-Internal-Token` path check the DB on
every request; there is no user cache to evict. The one cache is
`current_dicomweb_user` (`api/dependencies.py`) on `/dicom-web`: a session cookie
that passed the role check is reused for `session_cache_ttl_seconds` (`0`
disables), keyed by `(token, client IP)` so a hit cannot bypass
`session_ip_check`, and never evicted — a revoked, deactivated, de-roled, expired
or idle-timed-out session keeps image access for up to that long. Never add eviction calls to it;
that is the design. `read_token` writes `last_accessed` at most every
`min(60 s, max(idle_timeout − session_cache_ttl_seconds, 0) / 2)` (60 s with the
idle timeout off), as a Core `UPDATE` — the TTL comes out of the idle budget
because a `/dicom-web` cache hit skips `read_token` (#680). Change how the TTL
behaves and that formula together. A TTL at or above
the idle timeout still times out an image-only session.

The cache holds only cookie-resolved users — never the `X-Internal-Token`
admin — and never a 401/403 verdict. Any auth or verdict cache must key on
every input of the checks a hit skips (expiry, IP, idle, role) or accept the
gap in writing.

### Failed-auth throttling

`api/auth_config.py` counts failed logins per account **as seen from one client
IP** (lowercased email + IP — an email-only lock would let any peer who knows an
address keep its owner out of the web UI, and only an API restart clears the
in-process counters) and per
client IP in a fixed window that opens at the first failure and lasts
`login_lockout_minutes` (`0` disables); past `login_max_failures_per_account` /
`login_max_failures_per_ip` the login endpoint answers **429** until it closes.
Attempts are counted before the password check and taken back on success, so
a parallel burst cannot outrun the limit.
A wrong `X-Internal-Token` spends the same per-IP budget, and a locked IP has
the header ignored — the token is derived from `admin_password`, so it would
otherwise be an unthrottled password oracle. Loopback is exempt on the token
path only (in-process RecordFlow + co-located workers). Counters are in-memory:
per-process, cleared by an API restart. Per-IP limiting trusts
`request.client.host`, i.e. uvicorn's proxy-header handling — behind a proxy
on another host set `FORWARDED_ALLOW_IPS` **to that proxy's IP**, or every user
shares the proxy's IP. Never `*`: uvicorn then takes the leftmost
`X-Forwarded-For` entry, which the client controls — a fresh value per request
voids the per-IP budget, and `127.0.0.1` claims the loopback exemption.
Tests: the autouse `_reset_auth_throttle` fixture clears the counters.
