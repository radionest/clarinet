## ADDED Requirements

### Requirement: The request session ends with the path operation function

The framework SHALL declare the per-request `AsyncSession` dependency exactly once, with
`scope="function"`, and every framework-provided dependency and route SHALL consume it through that
single declaration. The session SHALL be committed and closed after the path operation function
returns and before the response is sent, so that no response transmission — including
`StreamingResponse` and Server-Sent Events — and no background task keeps a pooled connection
checked out on behalf of the request.

#### Scenario: An open event stream holds no pooled connection

- **WHEN** a client has an open `GET /api/events` stream and has received its first frame
- **THEN** the engine pool reports no connection checked out for that request
- **AND** a second request that needs a session completes while the stream stays open

#### Scenario: A commit failure at the end of a request is reported

- **WHEN** committing the request session after the path operation function fails
- **THEN** the client receives an error response instead of the success response of the handler

#### Scenario: Background tasks run after the session is closed

- **WHEN** a route schedules a background task and returns
- **THEN** the request session is closed before the background task runs
- **AND** a background task succeeds as long as it uses only state loaded before the handler returned
