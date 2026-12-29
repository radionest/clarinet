## MODIFIED Requirements

### Requirement: Tally, summary, and exit codes
`ScriptCtx` SHALL provide a tally with named counters and a failure list. After the body returns, the frame SHALL write its run epilogue to stderr: a blank separator line, the summary of counters and recorded failures, and — in dry-run mode — a rerun-with-`--commit` hint; with `--commit` the hint SHALL NOT be printed. The frame SHALL exit with code 1 if any failures were recorded, else 0. Exceptions escaping the body MUST NOT be swallowed by the frame and SHALL produce a non-zero exit.

#### Scenario: Clean run exits zero
- **WHEN** the body records counters but no failures
- **THEN** stderr ends with a summary of the counters and the process exits 0

#### Scenario: Recorded failures exit one
- **WHEN** the body records at least one failure in `ctx.tally`
- **THEN** the summary on stderr lists the failures and the process exits 1

#### Scenario: Dry-run hint
- **WHEN** a dry-run invocation completes
- **THEN** the summary on stderr includes a hint to rerun with `--commit`, and a `--commit` invocation of the same script does not print that hint

#### Scenario: Uncaught exception propagates
- **WHEN** the body raises an unhandled exception
- **THEN** the process exits non-zero and the exception is visible (not silently converted to a clean summary)

### Requirement: Uniform dry-run lines
`ctx.would(msg)` SHALL write a uniformly prefixed dry-run line (`[dry-run] would …`) to stderr and MUST NOT write to stdout.

#### Scenario: Would line format
- **WHEN** the body calls `ctx.would("invalidate record 7")`
- **THEN** stderr contains a single line combining the uniform dry-run prefix and the message
- **AND** stdout is unchanged

### Requirement: Confirmation gate honoring --yes
`ctx.confirm(msg)` SHALL return True without prompting when `--yes` was passed; SHALL prompt interactively on a TTY otherwise; and SHALL refuse (return False) without blocking when stdin is not a TTY and `--yes` was not passed. The refusal notice SHALL be written to stderr, never to stdout.

#### Scenario: --yes skips the prompt
- **WHEN** the script runs with `--yes` and the body calls `ctx.confirm("proceed?")`
- **THEN** it returns True with no prompt written

#### Scenario: Non-interactive without --yes refuses
- **WHEN** stdin is not a TTY, `--yes` was not passed, and the body calls `ctx.confirm("proceed?")`
- **THEN** it returns False without hanging on input
- **AND** the refusal notice appears on stderr, not on stdout
