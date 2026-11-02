# 历史数据 Override

## Purpose

Make source coverage and historical records easy to verify without presenting the page as a collection console.

## Layout

- Header with title, source name, and last read time.
- Summary row with period count, prediction rows, algorithm count, and integrity state.
- Filter row for issue range and status.
- Full-width historical table below.

Use a 32px page inset and 24px between summary and table. Filters remain above the table, with reset as a tertiary action.

## Table

Issue number is the first column. Keep actual result, source, algorithm count, and read status visible. Numeric columns are right aligned. Preserve stable row height and a clear empty/error state.

Do not show manual capture, OCR, UIA, collector, or realtime replenishment actions.
