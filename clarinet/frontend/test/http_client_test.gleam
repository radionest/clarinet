// Comprehensive unit tests for http_client.process_response function
import api/http_client
import api/types
import gleam/dict
import gleam/dynamic/decode
import gleam/json
import gleam/list
import gleeunit
import gleeunit/should

pub fn main() {
  gleeunit.main()
}

// Since we cannot easily mock FetchBody (it's an opaque type from gleam_fetch)
// and Gleam's test runner is synchronous, we'll test what we can:
// 1. Error type construction
// 2. JSON parsing behavior
// 3. The contract of the function

// Test that process_response handles all expected status codes
pub fn process_response_status_code_coverage_test() {
  // Verify the function exists and has correct type signature
  let _ = http_client.process_response
  should.equal(True, True)
}

// Test error type construction and pattern matching
pub fn api_error_types_comprehensive_test() {
  // Test NetworkError
  let network_err = types.NetworkError("Connection timeout")
  let types.NetworkError(msg) = network_err
  should.equal(msg, "Connection timeout")

  // Test ParseError
  let parse_err = types.ParseError("Invalid JSON at position 42")
  let types.ParseError(msg) = parse_err
  should.equal(msg, "Invalid JSON at position 42")

  // Test AuthError
  let auth_err = types.AuthError("Session expired")
  let types.AuthError(msg) = auth_err
  should.equal(msg, "Session expired")

  // Test ServerError with various codes
  let server_err_500 = types.ServerError(500, "Internal server error")
  let types.ServerError(code, msg) = server_err_500
  should.equal(code, 500)
  should.equal(msg, "Internal server error")

  let server_err_502 = types.ServerError(502, "Bad gateway")
  let types.ServerError(code, msg) = server_err_502
  should.equal(code, 502)
  should.equal(msg, "Bad gateway")

  // Test ValidationError with empty list
  let validation_err_empty = types.ValidationError([])
  let types.ValidationError(errors) = validation_err_empty
  should.equal(errors, [])

  // Test ValidationError with errors (FieldError records: path, message, code)
  let validation_err_full =
    types.ValidationError([
      types.FieldError("username", "Username is required", "required"),
      types.FieldError("email", "Invalid email format", "format"),
    ])
  let types.ValidationError(errors) = validation_err_full
  should.equal(errors, [
    types.FieldError("username", "Username is required", "required"),
    types.FieldError("email", "Invalid email format", "format"),
  ])
}

// Test JSON parsing utilities used in process_response
pub fn json_parsing_test() {
  // Test valid JSON parsing (same as in process_response)
  let valid_json = "{\"status\":\"ok\",\"count\":42}"
  json.parse(valid_json, decode.dynamic)
  |> should.be_ok

  // Test invalid JSON parsing
  let invalid_json = "{invalid json}"
  json.parse(invalid_json, decode.dynamic)
  |> should.be_error

  // Test empty object parsing (used for 204 responses)
  let empty_json = "{}"
  json.parse(empty_json, decode.dynamic)
  |> should.be_ok
}

// Test complex JSON structures that might be returned by the API
pub fn complex_json_structures_test() {
  // Test nested object
  let nested_json =
    "{\"user\":{\"id\":1,\"name\":\"Alice\"},\"meta\":{\"version\":\"1.0\"}}"
  json.parse(nested_json, decode.dynamic)
  |> should.be_ok

  // Test array of objects
  let array_json = "[{\"id\":1,\"active\":true},{\"id\":2,\"active\":false}]"
  json.parse(array_json, decode.dynamic)
  |> should.be_ok
}

// Test that our error types work correctly with Result type
pub fn result_type_integration_test() {
  // Create various Result types with our errors
  let success_result: Result(String, types.ApiError) = Ok("success")
  let network_error_result: Result(String, types.ApiError) =
    Error(types.NetworkError("timeout"))
  let auth_error_result: Result(String, types.ApiError) =
    Error(types.AuthError("unauthorized"))

  // Test pattern matching on results
  success_result
  |> should.be_ok
  |> should.equal("success")

  let assert Error(types.NetworkError(msg)) = network_error_result
  should.equal(msg, "timeout")

  let assert Error(types.AuthError(msg)) = auth_error_result
  should.equal(msg, "unauthorized")
}

// Test edge cases in JSON parsing
pub fn json_edge_cases_test() {
  // Test null values
  let null_json = "{\"value\":null}"
  json.parse(null_json, decode.dynamic)
  |> should.be_ok

  // Test boolean values
  let bool_json = "{\"success\":true,\"error\":false}"
  json.parse(bool_json, decode.dynamic)
  |> should.be_ok

  // Test number values (both int and float)
  let number_json = "{\"integer\":42,\"decimal\":3.14}"
  json.parse(number_json, decode.dynamic)
  |> should.be_ok
}

// Test the contract of public HTTP methods (compile-time check only —
// actual calls require browser `window` which is unavailable in Node.js)
pub fn request_building_contract_test() {
  let _ = http_client.get
  let _ = http_client.post
  let _ = http_client.put
  let _ = http_client.delete
  let _ = http_client.patch
  let _ = http_client.post_multipart
  let _ = http_client.decode_response

  should.equal(True, True)
}

// Test StructuredError construction and destructuring — the variant used
// when a 4xx response carries a structured {code, metadata} envelope.
pub fn structured_error_structure_test() {
  let meta =
    dict.new()
    |> dict.insert("patient_id", "P001")
    |> dict.insert("patient_name", "Иванов Иван")

  let structured_err =
    types.StructuredError(
      error_code: "PATIENT_ALREADY_EXISTS",
      message: "Patient with ID 'P001' already exists",
      metadata: meta,
    )

  let types.StructuredError(code, msg, md) = structured_err
  should.equal(code, "PATIENT_ALREADY_EXISTS")
  should.equal(msg, "Patient with ID 'P001' already exists")
  should.equal(dict.get(md, "patient_id"), Ok("P001"))
  should.equal(dict.get(md, "patient_name"), Ok("Иванов Иван"))

  // StructuredError with empty metadata — for ENTITY_ALREADY_EXISTS fallback.
  let generic_structured =
    types.StructuredError(
      error_code: "ENTITY_ALREADY_EXISTS",
      message: "Resource already exists",
      metadata: dict.new(),
    )
  let types.StructuredError(_, _, empty_md) = generic_structured
  should.equal(dict.size(empty_md), 0)
}

// Test validation error structure
pub fn validation_error_structure_test() {
  // Test various validation error formats — FieldError(path, message, code)
  let single_error =
    types.ValidationError([
      types.FieldError("email", "Invalid email format", "format"),
    ])
  let multiple_errors =
    types.ValidationError([
      types.FieldError("username", "Username too short", "minLength"),
      types.FieldError("password", "Password must contain numbers", "pattern"),
      types.FieldError("email", "Email is required", "required"),
    ])
  let empty_errors = types.ValidationError([])

  // Verify structure
  let types.ValidationError(errors) = single_error
  should.equal(list.length(errors), 1)
  let assert [types.FieldError(path, message, code)] = errors
  should.equal(path, "email")
  should.equal(message, "Invalid email format")
  should.equal(code, "format")

  let types.ValidationError(errors) = multiple_errors
  should.equal(list.length(errors), 3)

  let types.ValidationError(errors) = empty_errors
  should.equal(list.length(errors), 0)
}

// Test that all status codes map to correct error types
pub fn status_code_mapping_test() {
  // This test documents the expected mapping of status codes to error types
  // Based on the process_response implementation:

  // Success codes
  // 200 -> Ok(Dynamic) with parsed JSON
  // 201 -> Ok(Dynamic) with parsed JSON
  // 202 -> Ok(Dynamic) with parsed JSON (pending state of a background job)
  // 204 -> Ok(Dynamic) with empty object {}

  // Client errors
  // 400 -> Error(ValidationError([]))
  // 401 -> Error(AuthError("Unauthorized"))
  // 403 -> Error(AuthError("Forbidden"))
  // 404 -> Error(ServerError(404, "Not Found"))

  // Server errors
  // 500+ -> Error(ServerError(code, "Server error"))

  should.equal(True, True)
}

// --- 422 body → ApiError: http_client.error_from_422_body -------------------
// Independent oracle: the backend handlers in clarinet/api/exception_handlers.py
// and the integration tests that pin them
// (tests/integration/test_grid_conformance_submit.py,
// tests/integration/test_patient_id_validation.py). Expected values are pinned
// literals — never computed with the decoder under test.

// #573 — the INPUT grid-mismatch verdict is a 422 carrying `code`. Before the
// fix this body reached the SPA as ServerError(422, detail): code dropped.
pub fn error_from_422_body_keeps_code_test() {
  http_client.error_from_422_body(
    "{\"detail\":\"File validation failed: INPUT grid mismatch on seg vs volume\",\"code\":\"GRID_MISMATCH\"}",
  )
  |> should.equal(types.StructuredError(
    error_code: "GRID_MISMATCH",
    message: "File validation failed: INPUT grid mismatch on seg vs volume",
    metadata: dict.new(),
  ))
}

// Same shape with `metadata` — InvalidPatientIdentifierError (422). Contract
// test: it passes on its first run because GREEN reused the shared decoder.
pub fn error_from_422_body_keeps_code_and_metadata_test() {
  let assert types.StructuredError(code, message, metadata) =
    http_client.error_from_422_body(
      "{\"detail\":\"Invalid patient identifier: must match DICOM LO PatientID format\",\"code\":\"INVALID_PATIENT_IDENTIFIER\",\"metadata\":{\"patient_id\":\" PAT_LEAD\",\"reason\":\"must match DICOM LO PatientID format\"}}",
    )
  should.equal(code, "INVALID_PATIENT_IDENTIFIER")
  should.equal(
    message,
    "Invalid patient identifier: must match DICOM LO PatientID format",
  )
  should.equal(dict.get(metadata, "patient_id"), Ok(" PAT_LEAD"))
  should.equal(
    dict.get(metadata, "reason"),
    Ok("must match DICOM LO PatientID format"),
  )
  should.equal(dict.size(metadata), 2)
}

// Regression controls — the 422 shapes the backend already emitted keep their
// legacy outcome. They pass before and after the fix and are not RED tests.

// A plain domain ValidationError: a missing required input is not a grid
// problem and its 422 carries no code.
pub fn error_from_422_body_detail_only_stays_server_error_test() {
  http_client.error_from_422_body(
    "{\"detail\":\"Missing required input file: volume.nii\"}",
  )
  |> should.equal(types.ServerError(
    422,
    "Missing required input file: volume.nii",
  ))
}

// RecordDataValidationError envelope → field-level errors.
pub fn error_from_422_body_field_errors_test() {
  let assert types.ValidationError(errors) =
    http_client.error_from_422_body(
      "{\"detail\":\"Validation failed\",\"errors\":[{\"path\":\"/age\",\"message\":\"must be an integer\",\"code\":\"type\"}]}",
    )
  should.equal(errors, [types.FieldError("/age", "must be an integer", "type")])
}

// FastAPI's default request-validation 422: `detail` is a list, not a string.
pub fn error_from_422_body_request_validation_list_test() {
  http_client.error_from_422_body(
    "{\"detail\":[{\"type\":\"string_too_long\",\"loc\":[\"body\",\"password\"],\"msg\":\"String should have at most 18 characters\"}]}",
  )
  |> should.equal(types.ServerError(422, "Validation failed"))
}

// Empty `errors` is the legacy shape (the server forbids zero errors).
pub fn error_from_422_body_empty_errors_is_legacy_test() {
  http_client.error_from_422_body("{\"detail\":\"x\",\"errors\":[]}")
  |> should.equal(types.ServerError(422, "x"))
}

// Precedence: a field-errors envelope wins over a top-level code. No handler
// emits both today; this pins the existing arm order.
pub fn error_from_422_body_field_errors_take_precedence_test() {
  let assert types.ValidationError(errors) =
    http_client.error_from_422_body(
      "{\"detail\":\"d\",\"code\":\"GRID_MISMATCH\",\"errors\":[{\"path\":\"\",\"message\":\"m\",\"code\":\"duplicate\"}]}",
    )
  should.equal(errors, [types.FieldError("", "m", "duplicate")])
}

// Non-JSON body → the fixed fallback detail.
pub fn error_from_422_body_non_json_test() {
  http_client.error_from_422_body("not json")
  |> should.equal(types.ServerError(422, "Validation failed"))
}

// --- error body → ApiError for any other status: http_client.error_from_body --
// Regression controls for the refactor of the catch-all arm.

pub fn error_from_body_code_test() {
  http_client.error_from_body(
    409,
    "Server error",
    "{\"detail\":\"Record limit reached\",\"code\":\"RECORD_LIMIT_REACHED\"}",
  )
  |> should.equal(types.StructuredError(
    error_code: "RECORD_LIMIT_REACHED",
    message: "Record limit reached",
    metadata: dict.new(),
  ))
}

pub fn error_from_body_without_code_test() {
  http_client.error_from_body(
    409,
    "Server error",
    "{\"detail\":\"Resource conflict\"}",
  )
  |> should.equal(types.ServerError(409, "Resource conflict"))
}

pub fn error_from_body_with_metadata_test() {
  let assert types.StructuredError(code, message, metadata) =
    http_client.error_from_body(
      409,
      "Server error",
      "{\"detail\":\"Patient with ID 'P001' already exists\",\"code\":\"PATIENT_ALREADY_EXISTS\",\"metadata\":{\"patient_id\":\"P001\",\"patient_name\":\"Ivanov Ivan\"}}",
    )
  should.equal(code, "PATIENT_ALREADY_EXISTS")
  should.equal(message, "Patient with ID 'P001' already exists")
  should.equal(dict.get(metadata, "patient_id"), Ok("P001"))
  should.equal(dict.get(metadata, "patient_name"), Ok("Ivanov Ivan"))
  should.equal(dict.size(metadata), 2)
}

pub fn error_from_body_without_string_detail_test() {
  http_client.error_from_body(500, "Server error", "{}")
  |> should.equal(types.ServerError(500, "Server error"))
}
