# WUYOU28_FULL_UI_AUDIT_REPORT

审计日期：2026-10-01

## 页面审计结果

| 页面 | 问题 | 严重程度 | 修复 | 测试结果 |
| --- | --- | --- | --- | --- |
| 首页 | 未发现布局、字体、按钮、数据加载或滚动异常 | 无 | 无需修改 | PASS |
| 冷热图 | 未发现颜色、数字溢出、范围和刷新异常 | 无 | 无需修改 | PASS |
| 走势图 | 结构化 smoke 检测曾将密集表格误判为 blank；实际截图包含完整统计表、开奖矩阵和滚动条 | 低（检测误报） | 未改统计逻辑；以实际 Qt 截图和专项测试复核 | PASS |
| 遗漏图 | 上方统计区、下方历史矩阵及独立滚动正常 | 无 | 无需修改 | PASS |
| 实验室 | 已封版 UI 保持不变；开始/停止、进度、样本、触发次数、结果和详情检查通过 | 无 | 禁止修改，未修改 | PASS |
| 历史数据 | 顶部统计、搜索、筛选、状态标签、分页和操作间距正常 | 无 | 无需修改 | PASS |
| 实验历史 | 真实 RUN、状态、时间、范围、样本、策略数量、详情和导出入口正常 | 无 | 无需修改 | PASS |
| 设置 | 单页布局、真实状态、持久化和无标签页结构正常 | 无 | 无需修改 | PASS |

## 窗口尺寸复核

已复核 `1180×720`、`1440×900`、`1920×1040` 三种尺寸的既有 Qt 截图：页面可见、无重叠、无裁切候选；走势图截图实际非空，包含表头、统计数据、开奖数据和滚动条。

截图目录：

`C:\Users\Administrator\.codex\visualizations\2026\09\28\01a0e5f3-02d6-78b1-a4e6-fd4decb81c9c\overnight_smoke`

## 数据一致性与核心保护

- 真实期号、时间、开奖号码、和值和大小单双跨首页、冷热图、走势图、遗漏图、历史数据一致
- 真实预测在首页、实验室、实验历史之间保持现有生产来源
- `VIP100_ALGORITHMS = 100`
- `VIP100_LOCAL_V2 = UNCHANGED`
- `HASH_STATUS = HASH_OK`
- `DATABASE_INTEGRITY = PASS`
- 本轮未修改算法、预测逻辑、数据库结构、生产模式或 HASH

## 测试结果

- 页面专项测试：`30 passed`
- 首次运行额外 8 个错误均为 Windows 临时目录权限错误；改用项目隔离 `--basetemp` 后全部通过
- `py_compile = PASS`
- `compileall = PASS`
- `main.py --self-test = PASS`
- `git diff --check = PASS`

## 最终状态

```text
HOME_UI = PASS
HEAT_UI = PASS
TREND_UI = PASS
OMISSION_UI = PASS
LAB_UI = PASS
HISTORY_UI = PASS
EXPERIMENT_HISTORY_UI = PASS
SETTINGS_UI = PASS
FINAL_UI_AUDIT = PASS
```

本轮没有必要的小修复，因此未修改页面源码。
