# 设置 Override

## Purpose

Keep application preferences understandable while separating them from deployment and data mutation operations.

## Layout

- Left settings index: 应用、数据源、显示、诊断.
- Right form pane with one section at a time.
- Bottom action row: `保存` primary, `取消` secondary.

## Rules

- Show current `Strategy` mode as read-only runtime information.
- Show VIP100_HISTORY path and fingerprint as diagnostic read-only values.
- Keep database and deployment paths visually distinct from editable display preferences.
- Advanced diagnostics are collapsed by default.
- Never place delete, migration, collector, or update-core operations in ordinary settings.
