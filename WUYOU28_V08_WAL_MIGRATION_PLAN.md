# WUYOU28 v0.8 WAL Migration Plan

This is a planning document only. No WAL mode, schema, production database, or
deployment configuration is changed by the Stability Core patch.

## Preconditions

1. Capture a verified backup and `PRAGMA integrity_check` result for every
   candidate database.
2. Measure writer/read latency and lock wait rates under a representative
   temporary copy, never against production data.
3. Confirm all readers use bounded read transactions and all writers have an
   explicit rollback path.

## Proposed sequence

1. Enable WAL only in an isolated staging copy and verify checkpoint behavior.
2. Exercise GUI history refresh, raw input ingestion, and lab writes in
   separate processes; record busy timeout and recovery outcomes.
3. Define checkpoint size/interval and a rollback procedure before any
   production decision.
4. Obtain an explicit release change approval, then apply to a new version;
   never mutate the frozen v0.6.6 or v0.7 tags in place.

## Exit criteria

- integrity check remains `ok` before and after the rehearsal;
- no writer ownership violations;
- no increase in incomplete `DATA_READY` transitions;
- bounded UI refresh latency and clean shutdown under load;
- documented rollback and backup restore rehearsal.
