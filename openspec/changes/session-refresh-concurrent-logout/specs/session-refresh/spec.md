## ADDED Requirements

### Requirement: Session refresh survives a concurrent deletion

`POST /api/auth/session/refresh` SHALL write `expires_at` and `last_accessed`
as a criteria-based `UPDATE` keyed on the session token, not as an ORM flush
of the row it selected. When the row is deleted between the endpoint's
`SELECT` and that write — logout, revoke or session-limit eviction — the
endpoint SHALL answer `401` like an unknown session instead of surfacing a
database error.

#### Scenario: A live session is extended

- **WHEN** the endpoint receives the cookie of an existing session of the caller
- **THEN** the row's `expires_at` moves to the refreshed value the response carries
- **AND** the row's `last_accessed` is updated

#### Scenario: The session row is deleted mid-request

- **WHEN** another transaction deletes the row between the endpoint's `SELECT` and its expiry write
- **THEN** the endpoint answers `401`
- **AND** the request does not fail with a database error
