# 无忧28 UI Design System

Status: design specification only. This document does not authorize UI implementation or business changes.

## Product Direction

无忧28 is a Windows desktop data analysis and strategy research tool. The interface should feel calm, precise, and dependable during repeated analytical work. The visual language is white, quiet, editorial, and data-first: a restrained macOS/iOS influence adapted to a dense desktop workflow.

Primary principles:

- White is the canvas. Use `#FFFFFF` for the main application surface.
- Information hierarchy comes from spacing, typography, and rules, not decoration.
- One blue accent organizes navigation and actions; green is reserved for confirmed healthy states.
- A panel frames a genuinely separate tool or repeated data group. Do not nest panels.
- Keep the existing functionality and labels understandable; this document changes presentation only.

## Recommended Style

**Quiet editorial desktop**: generous whitespace, left navigation, compact top context bar, strong page titles, short supporting descriptions, and tables that prioritize scanning. Use soft blue for selection and interaction, neutral gray for structure, and almost no ornamental color.

Avoid dashboard mosaics. Each page should have one primary task and no more than two supporting regions in the first viewport.

## Color System

| Token | Hex | Use |
|---|---|---|
| `surface.canvas` | `#FFFFFF` | Main window and page background |
| `surface.subtle` | `#F8FAFC` | Quiet table stripes, input fill, secondary region |
| `surface.selected` | `#EEF6FF` | Selected navigation row, selected table row |
| `surface.hover` | `#F5F9FD` | Hover background |
| `ink.primary` | `#172033` | Page titles, key values |
| `ink.secondary` | `#526176` | Body labels and navigation |
| `ink.muted` | `#7D8799` | Metadata, timestamps, helper text |
| `line.default` | `#E3E8EF` | Panel and table borders |
| `line.strong` | `#CBD5E1` | Focused separators and table header rule |
| `accent.blue` | `#1769C2` | Primary action, active navigation, links |
| `accent.blueSoft` | `#E8F3FF` | Soft accent background |
| `status.success` | `#16834B` | Healthy/complete only |
| `status.successSoft` | `#EAF8F1` | Healthy badge background |
| `status.error` | `#B42318` | Actionable error only |
| `status.errorSoft` | `#FFF1F0` | Error background |

Do not use purple-pink gradients, neon accents, black dashboards, decorative color blocks, or a rainbow of metric colors. Red is not a performance color; it is reserved for an error that needs attention.

## Typography

Font stack: `Microsoft YaHei`, `微软雅黑`, `Segoe UI`, sans-serif.

| Level | Size / weight | Use |
|---|---|---|
| Display | 24px / 700 | Home title only |
| Page title | 22px / 700 | Every page title |
| Section title | 16px / 700 | Major content region |
| Control label | 13px / 600 | Form and table labels |
| Body | 14px / 400 | Standard text and table content |
| Body strong | 14px / 600 | Emphasis and active labels |
| Key number | 28px / 700 | One or two important page metrics |
| Table number | 14px / 600 | Aligned analytical values |
| Meta | 12px / 400 | Source, time, version, helper text |

Use sentence case. Keep letter spacing at `0`. Never scale type with viewport width. Numbers should use tabular figures where the toolkit supports it.

## Spacing System

Use a 4px base unit: `4, 8, 12, 16, 20, 24, 32, 40, 48`.

- Window content inset: 32px horizontal, 24px vertical.
- Navigation inset: 16px.
- Page title to subtitle: 6px.
- Header to first region: 24px.
- Form row gap: 12px.
- Section gap: 32px.
- Table cell padding: 10px horizontal, 9px vertical.
- Minimum interactive target: 36px high; preferred target: 40px.

Whitespace is functional. If a region feels crowded, increase spacing before reducing type size.

## Radius, Border, Shadow

- Small controls: `4px` radius.
- Inputs, buttons, tables: `6px` radius.
- Framed tool panels: `8px` maximum.
- Avoid pill shapes except compact status badges.
- Default border: `1px solid #E3E8EF`.
- Strong divider: `1px solid #CBD5E1`.
- Default shadow: `0 1px 3px rgba(23, 32, 51, 0.06)`.
- Modal shadow: `0 12px 32px rgba(23, 32, 51, 0.14)`.

Most sections should be unframed layouts. Use a card only for a repeated item, modal, or genuinely bounded tool surface. Never put cards inside cards.

## Icon Style

Use one 16px or 18px monochrome icon set. Prefer familiar line icons with 1.5px stroke. Use icon plus text for navigation and unfamiliar commands; use icon-only controls only when the symbol is conventional and has a tooltip. Do not use colored icon tiles or decorative emoji.

## Navigation Style

- Left rail width: 216-232px, fixed on desktop.
- Background: `#FFFFFF`, with one right border.
- Brand row: product name and a small neutral mark; no large logo block.
- Five primary entries, in this order: 首页, 历史数据, 策略实验室, 实验历史, 设置.
- Entry height: 38-40px; left inset 12px.
- Hover: `surface.hover`.
- Selected: `surface.selected`, blue text, 2px blue leading rule.
- Do not show unused menus, collection controls, or legacy capture entry points.

The top bar should contain the current page title, optional source/version metadata, and at most one contextual action. Avoid a second navigation layer unless the page has real subviews.

## Card and Panel Rules

Use panels for:

- A single analytical workspace such as Strategy Lab parameters.
- A table with a clear title and one related action.
- A modal or a repeated experiment record.

Panels must have one title row, optional metadata, and a clear content start. No decorative gradients, floating blobs, or stacked shadows. Do not use a card for every metric; use a quiet horizontal metric row when values are related.

## Table Rules

- Header: `surface.subtle`, 13px semibold, left aligned by default.
- Body: white; optional alternating row `#FBFCFE` only for long tables.
- Numeric columns right aligned; issue numbers use tabular figures.
- No vertical gridlines by default. Use a bottom rule per row.
- Row height: 38-42px.
- Selected row: `surface.selected` with preserved text contrast.
- Empty state: one sentence plus the next useful action; never a blank table.
- Long text truncates with tooltip; do not make columns resize unpredictably.

## Chart Rules

Charts are explanatory, not decorative.

- White plotting area, no gradient fills.
- Grid lines: `#EEF2F6`, one-pixel and sparse.
- Primary series: `#1769C2`; comparison series: `#8A99AB`.
- Use a single green series only for a confirmed healthy/positive state.
- Label axes and date/issue ranges directly. Avoid legends when direct labels fit.
- Prefer line, bar, and small-multiple charts. Avoid 3D, gauges, donut charts, and overloaded annotations.

## Button Rules

- Primary: blue fill, white text, 6px radius, one clear verb.
- Secondary: white or `surface.subtle`, neutral text, 1px border.
- Tertiary: text button in blue, used for low-emphasis navigation.
- Destructive: neutral until confirmation; red only in the confirmation action.
- Icon placement: leading icon plus text for commands; familiar icon-only actions need tooltip.
- Do not use multiple equally prominent primary buttons in one region.
- Disabled controls must retain readable text and explain the reason nearby.

## Form Rules

- Every input has a visible label; placeholder is not a label.
- Keep related controls in one horizontal row only when labels remain clear.
- Fixed analytical standards, such as validation ratios, are read-only labels rather than editable fields.
- Use segmented controls for modes, selects for bounded choices, and date/issue inputs for ranges.
- Show validation inline below the field; preserve the entered value.
- Form actions sit at the end of the form with primary action on the right.

## Hover, Focus, Selected

- Hover: change surface only; do not move layout or increase shadow dramatically.
- Keyboard focus: 2px `#1769C2` outline with 2px offset; never rely on color alone.
- Selected navigation/table item: soft blue surface plus text/rule change.
- Pressed: slightly darker blue surface, no scale animation.
- Loading: preserve dimensions and show a small inline progress indicator; never replace the whole page with a spinner.
- Transition duration: 120-180ms for color/opacity only.

## Accessibility

- Body text contrast target: WCAG AA, at least 4.5:1.
- Key text and controls must remain legible at 125% and 150% Windows scaling.
- Every interactive control must be keyboard reachable with a visible focus ring.
- Never communicate status by color alone; include text such as `正常`, `待检查`, or `失败`.
- Tables need meaningful headers and predictable tab order.
- Preserve Chinese text readability; do not compress line height below 1.35.
- Error messages state what happened and the next safe action.

## Anti-patterns

- Dark or near-black application canvas.
- Purple/pink AI gradients or large hero graphics.
- Glassmorphism, translucent stacked cards, or ornamental blur.
- Metric cards for every number.
- Giant title blocks that push useful data below the fold.
- Rainbow status colors or green used for ordinary navigation.
- Dense forms with unlabeled controls.
- Auto-ranking language such as “最佳”, “保证”, or “必胜”.
- Legacy collection/OCR/UIA controls in the strategy product navigation.

## Page Layout Guidance

### 首页

Use a single page header, a compact status strip, and two columns below. The first viewport should show VIP100_HISTORY `5000期`, `Strategy` mode, data health, and recent experiment records. Use one restrained metric row rather than a dashboard grid. The recent experiment table is the primary content; quick actions are secondary text/icon buttons.

### 历史数据

Lead with source, update time, count, and integrity in one horizontal summary row. Below it, show the historical table with filters aligned above the table. Keep data health as text and a small status marker; do not add collection controls.

### 策略实验室

Use three vertical zones: parameter/workflow strip, result summary, and result table. The parameter strip contains source, range, experiment type, and fixed validation standard. The result region shows objective metrics and validation status. Experiment history actions remain in a compact secondary row. Do not add a new business operation.

### 实验历史

Use a full-width table of saved experiments with issue range, sample count, hit rate, reproducibility state, and created time. Selecting a row opens a detail view or modal. Comparison accepts 2-5 selected rows and presents objective columns without ranking or recommendation language.

### 设置

Use a narrow settings index on the left and one uncluttered form pane on the right. Group settings by application, data source, and display. Keep advanced or diagnostic values collapsed. Save/cancel actions are local to the pane; never mix deployment actions into ordinary display settings.

## Implementation Boundary

This is a design contract only. It does not authorize edits to existing Python UI files, database schemas, Strategy Lab algorithms, deployment scripts, or version metadata. Any implementation must preserve existing functionality and be reviewed separately.
