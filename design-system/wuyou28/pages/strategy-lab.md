# 策略实验室 Override

## Purpose

Support repeatable research while keeping parameters, results, and saved history visibly separate.

## Layout

1. Header: title, one-sentence purpose, and current source metadata.
2. Workflow strip: data source, issue range, experiment type, search limit, and fixed validation standard.
3. Action row: one primary `开始实验`; secondary `保存实验` or `重新运行` only when applicable.
4. Result summary: sample count, trigger count, hits, misses, hit rate, and validation state.
5. Result table: objective period-by-period records.
6. Secondary history row: detail, compare, CSV, Excel, and reproduce actions.

Keep the current v1/v2/v2.1 controls and behavior. This override is presentation-only.

## Visual Rules

- Fixed validation ratios are read-only metadata: `训练 70% / 验证 20% / 测试 10%`.
- Use blue for selected experiment mode and green only for a completed healthy run.
- Use neutral `PASS`, `WATCH`, `FAIL`, and `INSUFFICIENT_DATA` labels; never use recommendation language.
- Long results belong in a table, not a wall of cards.
