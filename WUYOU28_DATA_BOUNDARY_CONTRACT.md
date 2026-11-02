# WUYOU28 Data Boundary Contract

## Purpose

The contract makes partial real-time data explicit without fabricating rows or
blocking basic draw display on downstream services.

## States

| State | Meaning | Allowed behavior |
| --- | --- | --- |
| `DATA_WAITING` | The official draw has not arrived. | Show waiting state; do not create raw input or prediction data. |
| `DATA_INCOMPLETE` | The draw exists, but raw input or the 100-row VIP100 batch is missing/mismatched. | Show the available draw; defer downstream analysis/settlement. |
| `DATA_READY` | Draw, raw input, and VIP100 batch all identify the same issue. | Downstream experiment/validation may consume the issue. |
| `DATA_ERROR` | A source identifies a different issue than the requested issue. | Surface an error and require source reconciliation. |

The implementation is read-only: `app.data_boundary.issue_readiness()` and
`is_issue_ready()` inspect supplied source records and never write a database,
raw input, prediction, or status file.

## Minimum flags

Every result includes `DRAW_READY`, `RAW_READY`, and `VIP100_READY`. A draw UI
may render when `DRAW_READY` is true; experiment and verification paths must
require the complete `DATA_READY` state.

## Ownership

YU28 formal database writes are protected by the existing
`yu28_producer.lock`, shared by GUI polling and the headless producer. This
contract does not create a second ingestion path.
