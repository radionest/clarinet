---
applies_to:
  - "clarinet/services/recordflow/**"
---

# RecordFlow — Workflow Automation

Deep reference: [RecordFlow workflow engine](./recordflow.md).

Event-driven workflow engine that creates/updates/invalidates records on status changes or data updates. Behaviour and triggers: [RecordFlow workflow engine](./recordflow.md).

## Core Concepts

- **FlowRecord**
- **FlowFileRecord** (`flow_file.py`)
- **FlowCondition**
- **FlowAction** (`flow_action.py`)
- **RecordFlowEngine**
- **FlowResult** (`flow_result.py`) — lazy evaluation of data-field comparisons
- **Field** (`F.field_name`)

## DSL Syntax

Workflows are defined in `*_flow.py` files:

```python
from clarinet.services.recordflow import record, flow, series, file  # flow is an alias for record

record('first-check')
    .on_status('finished')
    .if_(record('first-check').data.verdict != record('second-review').data.verdict)
    .add_record('comparison-adjudication', parent_record_id=42, context_info='Verdict disagreement')

# Invalidate dependent records when parent data is updated
record('master-model')
    .on_data_update()
    .invalidate_records('child-analysis', 'derived-report', mode='hard')

# Auto-create record when a new series is imported
series().on_created().add_record('series-markup')

# Invalidate records when a project-level file changes
file(master_model).on_update().invalidate_all_records('create-master-projection')
```

## Action Models (`flow_action.py`)

Actions are Pydantic models (not dicts). Each has a `type` Literal field:
- `CreateRecordAction(record_type_name, series_uid?, user_id?, parent_record_id?, inherit_user?, context_info?)`
- `UpdateRecordAction(record_name, status?)`
- `CallFunctionAction(function, args, kwargs)` — needs `arbitrary_types_allowed`
- `InvalidateRecordsAction(record_type_names, mode, callback?)` — needs `arbitrary_types_allowed`
- `PipelineAction(pipeline_name, extra_payload?)` — dispatches to pipeline task queue
- `FlowAction` — union type of all five

## Key Methods

Full DSL API reference: `clarinet/docs/recordflow-dsl.md` (read when editing recordflow/ or *_flow.py files).

Core: `record()`, `file()`, `series()`/`study()`/`patient()` — factory functions.
Triggers: `.on_status()`, `.on_finished()`, `.on_data_update()`, `.on_created()`.
Conditions: `.if_()`, `.if_record(F.x == val)`, `.match(F.field).case(val).default()`.
Actions: `.add_record()`, `.create_record()`, `.update_record()`, `.invalidate_records()`, `.pipeline()`, `.do_task()`, `.call()`.

## Triggers

The trigger table and registry routing: [Triggers](./recordflow.md#triggers).

## Evaluation context shape

[Evaluation context](./recordflow.md#evaluation-context).

`_SELF` is always the single-element list holding the trigger record.

## Invalidation

Scopes, modes and cycle semantics: [Invalidation](./recordflow.md#invalidation).

Optional `callback(record, source_record, client)` for per-project custom behavior.

## User Inheritance & Parent Record

The two axes: [Two inheritance axes](./recordflow.md#two-inheritance-axes).

```python
# Explicit parent link: user inheritance happens at the API level only if
# child_type has RecordType.inherit_user_from_parent=True
record("parent_type").on_finished().add_record("child_type", parent_record_id=42)

# User inheritance from the triggering record, without parent link
record("trigger").on_finished().add_record("unlinked_output", inherit_user=True)
```

## Engine Setup

```python
from clarinet.services.recordflow import (
    RecordFlowEngine,
    discover_and_load_flows,
    load_flows_from_file,
)
from pathlib import Path

engine = RecordFlowEngine(client)
# discover_and_load_flows accepts directories OR individual files:
discover_and_load_flows(engine, [Path("flows/")])
# or load a single file directly:
# load_flows_from_file(Path('flows/ct_flow.py'))  # clears RECORD_REGISTRY/ENTITY_REGISTRY/FILE_REGISTRY first

await engine.handle_record_status_change(record, old_status)
await engine.handle_record_data_update(record)  # For data update triggers
await engine.handle_entity_created("series", patient_id, study_uid, series_uid)
await engine.handle_file_update("master_model", patient_id)  # For file change triggers
```

**Loader implementation**: [Loading and visualisation](./recordflow.md#loading-and-visualisation), [Custom code loading from `plan/`](./config-package.md#custom-code-loading-from-plan). `recordflow_paths` must live inside `config_tasks_path`.

## API Integration

Service-layer dispatch: [How triggers get dispatched](./recordflow.md#how-triggers-get-dispatched).

## Configuration

Set in `clarinet/settings.py`:
- `recordflow_enabled` (bool, default False) — enable engine
- `recordflow_paths` (list[str], default []) — directories with `*_flow.py` files
