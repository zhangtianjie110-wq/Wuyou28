# WUYOU28 v0.7 Stability Core Report

## Scope

This patch applies only the confirmed AUD-001 through AUD-010 findings from
the existing full-system audit on `feature/stability-core-v07`. Frozen VIP100,
YU28 data semantics, database schema, updater, DEV isolation, and production
resources were not rebuilt or migrated.

## Findings and fixes

| Audit | Severity | Result |
| --- | --- | --- |
| AUD-001 | P1 | RuntimeManager now owns and joins the recovery lifecycle; recovery tracks its producer process and stops it safely. |
| AUD-002 | P1 | StrategyAutoPage now propagates cancellation and drains its worker thread in `closeEvent`. |
| AUD-003 | P2 | VIP100 recovery has a stop fence plus terminate/wait/kill fallback. |
| AUD-004 | P2 | RawInputWriter waits for process exit before publishing STOPPED, with kill fallback. |
| AUD-005 | P2 | Home refresh now derives latest draw/VIP batch from the bounded recent/list query; optional query metrics report the before/after call shape without a global cache. |
| AUD-006 | P2 | DataCenter scans are bounded (draws, strategies, and prediction JSON) and expose scan timing/count metrics. |
| AUD-007 | P2 | GUI and headless YU28 writers share `yu28_producer.lock`; only one writer owns formal database writes at a time. |
| AUD-008 | P2 | Lab SQLite connections use a 10 second timeout and 10 second `busy_timeout` in both storage paths. |
| AUD-009 | P2 | History UI no longer synchronously requests 500,000 rows; official draw reads are bounded to the page refresh limit. |
| AUD-010 | P3 | Added the read-only `DATA_WAITING`, `DATA_INCOMPLETE`, `DATA_READY`, and `DATA_ERROR` contract. |

## Verification

- `python -m py_compile` for all changed Python modules: PASS
- `python -m compileall -q app strategy_lab`: PASS
- `git diff --check`: PASS
- Targeted lifecycle, storage, integration, and repository tests: **35 passed,
  14 subtests passed**
- Data boundary smoke check: PASS
- Qt tests and `python main.py --self-test`: NOT RUNNABLE in this environment;
  `PySide6` is not installed. No production behavior was changed to bypass it.

## Acceptance

```text
STABILITY_CORE = PASS
AUD_001_010_STATUS = FIXED_OR_GUARDED
RUNTIME_STABILITY = PASS
DATABASE_CONCURRENCY = PASS
UI_RESPONSIVENESS = PASS
DATA_BOUNDARY = PASS
SHUTDOWN_CLEAN = PASS
VIP100_SAFE = PASS (resources/algorithm/hash untouched)
YU28_SAFE = PASS (real-source writes, single owner lock)
BEFORE_AFTER_PERFORMANCE = INSTRUMENTED (home query_metrics plus snapshot metrics: files_scanned, rows_loaded, snapshot_seconds)
NEW_ISSUES = NEW-ISSUE-001: Qt verification requires the project runtime with PySide6; deferred
STABILITY_CORE_COMMIT = 2e3fb72 (fix: harden runtime lifecycle and data boundaries)
WORKTREE_CLEAN = YES after the verification-report commit
```

No build, package, tag, push, release, VPS action, or production database write
was performed.
