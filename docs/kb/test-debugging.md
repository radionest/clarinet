---
applies_to:
  - "tests/**"
  - "scripts/run_tests.sh"
---

# Debugging Test Failures

Always capture output on the first run — never re-run tests just to see logs.

## Run tests

```bash
make test-fast                    # JSON report → /tmp/clarinet-test-report.json
CLARINET_LOG_DIR=/tmp make test-fast  # + app logs → /tmp/clarinet.log
make test-debug                   # both at once
```

`scripts/run_tests.sh` writes the report to `$CLARINET_TEST_REPORT` when that is
set — read that path instead of `/tmp/clarinet-test-report.json` in the recipes below.

## Analyze test failures (jq)

```bash
# Failed tests — names + error messages
jq '.tests[] | select(.outcome == "failed") | {nodeid, message: .call.longrepr}' /tmp/clarinet-test-report.json

# Just the names of failed tests
jq -r '.tests[] | select(.outcome == "failed") .nodeid' /tmp/clarinet-test-report.json

# Fixture ERRORs (outcome "error", counted in .summary.error — NOT in .summary.failed):
# the traceback sits under .setup or .teardown, not .call
jq '.tests[] | select(.outcome == "error") | {nodeid, message: (.setup.longrepr // .teardown.longrepr)}' /tmp/clarinet-test-report.json

# Test durations (slowest first)
jq '[.tests[] | {nodeid, duration}] | sort_by(-.duration) | .[:10]' /tmp/clarinet-test-report.json

# Summary
jq '.summary' /tmp/clarinet-test-report.json
```

## Analyze app logs (jq)

```bash
# App errors
jq 'select(.l == "ERROR")' /tmp/clarinet.log

# Errors with tracebacks
jq 'select(.exc != null)' /tmp/clarinet.log

# Filter by module
jq 'select(.mod | startswith("clarinet.services.pipeline"))' /tmp/clarinet.log
```

## Slicer logs

Slicer runs locally (NOT on VMs). Logs at `/tmp/Slicer-<user>/Slicer_<version>_<pid>_<date>.log`.
Error markers: `Server error`, `Traceback`, `__execResult`. Use `Read` on the tail, not serial greps.

## JSON log keys

| Key | Content |
|-----|---------|
| `t` | ISO timestamp |
| `l` | Level (INFO, ERROR, ...) |
| `mod` | Module name |
| `fn` | Function name |
| `line` | Line number |
| `msg` | Log message |
| `exc` | Traceback (only on exceptions) |
