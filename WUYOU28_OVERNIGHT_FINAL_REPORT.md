# WUYOU28_OVERNIGHT_FINAL_REPORT

生成时间：2026-10-01（Asia/Shanghai）

## 结论

本机源码版的页面、真实数据读取、实验历史、自动运行测试、Windows 多尺寸渲染和核心保护均已通过。发现并最小修复了首页在轻量启动模式下永久停留“加载中”的主窗口绑定问题。

当前不能判定为最终发布前全通过，原因有两项：

1. 正式生产批次历史存在 7 段既有缺口；状态文件同时记录 `MISSED_FORWARD = 12`。根据核心保护要求，未重生成算法、未伪造预测、未回填历史缺口。
2. VPS 的运行数据和计划任务仍存在，但 `C:\Program Files\无忧28` 安装目录及主 EXE 已不存在，当前无进程；AutoStart 的工作目录无效，策略自动任务最近返回错误码 2。未在缺少已验收测试包时盲目重装或覆盖 VPS 数据。

因此：`WUYOU28_FINAL_PRE_RELEASE = PARTIAL`。

## OVERNIGHT_BASELINE

- 软件版本：`0.6.5`，构建日期 `2026-09-29`
- 开发主库：`data/le28.db`，5,857,280 bytes，`quick_check = ok`
- 开发主库记录：开奖 272，预测 142，`backtest_runs = 0`
- 开发实验库：`data/strategy_lab.db`，3,215,360 bytes，`quick_check = ok`
- 实验数据：`experiments = 2`，`experiment_candidates = 200`，`experiment_gui_runs = 1`
- 实验审计：`experiment_run_v2 = 1`，`experiment_audit_log = 2`
- VIP100 历史库：120,791,040 bytes，`quick_check = ok`
- VIP100 历史：5000 期，500000 条预测
- 正式生产批次：588，最新预测期号 3487472
- 跨页实际最新开奖：3487471，时间 `2026-09-28 14:27`，开奖 `9+8+1=18`，和值 18，大双
- 生产模式：`LOCAL_V2`
- 引擎：`VIP100LocalEngine v2`
- 算法数量：100
- 算法 HASH：`ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067`
- HASH 状态：`HASH_OK`
- `STRATEGY_ENGINE_INPUT = VIP100_LOCAL_V2`
- `LE28_PRIMARY_DEPENDENCY = NO`（状态值 `NOT_REQUIRED`）

## 页面与功能

- 实验室：保持封版，未修改 `strategy_lab/page.py`；既有 `LAB_UI_FINAL_ACCEPTANCE = PASS`
- 实验历史：真实显示 3 个 RUN；详情区、筛选、真实空状态、报告与复现相关测试通过
- 首页：真实开奖、最近 5 期、100 个计划、标记规则和最近结果加载通过；修复后台加载未启动
- 冷热图：真实 Gateway 数据加载和滚动通过
- 走势图：真实显示到 3487471；时间/分类表格和滚动通过
- 遗漏图：固定 6 行统计矩阵、历史矩阵、和值尾、独立滚动和真实计算通过
- 历史数据：筛选、分页、状态和表格通过；未执行破坏性删除
- 设置：单页显示、无标签页、持久化专项测试通过；未改算法/HASH/生产源
- 菜单顺序：首页、冷热图、走势图、遗漏图、实验室、历史数据、实验历史、设置

## 跨页与生产链

- 期号 3487471 在 Gateway、首页、冷热/走势/遗漏数据链中一致
- 时间：`2026-09-28 14:27`
- 开奖：`9+8+1=18`
- 和值：18
- 分类：大双
- 最近 5 期顺序在首页为最新在左
- 588/588 个现存生产批次均满足：`VIP100_LOCAL_V2`、100 条预测、100 个唯一算法 ID、指定 HASH
- 已结算到 3487470；3487471 有开奖和预测但生产库尚未结算；3487472 为下一预测期
- 历史批次发现 7 段缺口，未进行危险补造

## Windows 验收

- 原生 Qt Windows 平台打开 8 个最终页面成功
- 尺寸：`1180x720`、`1440x900`、`1920x1040`
- 24 个页面/尺寸组合均无异常、无固定宽度文字截断候选
- 首页修复后实际加载期号 3487471、最近 5 期与 100 个计划
- 截图目录：`C:\Users\Administrator\.codex\visualizations\2026\09\28\01a0e5f3-02d6-78b1-a4e6-fd4decb81c9c\overnight_smoke`
- 结构化结果：同目录 `windows_smoke_results.json`

## VPS 与 AutoStart

- VPS：`202.61.72.76`，SSH 只读连接成功
- 主机：`EV-CHQG3L42MMQ`
- 系统：Windows Server 2022 Datacenter，Build 20348
- HTTP `/`、`/version.json`、`/wuyou28.exe`：均返回 500
- 运行数据仍存在：`le28.db` 299,008 bytes，`strategy_lab.db` 18,538,496 bytes，`vip100_history.sqlite3` 120,791,040 bytes
- `无忧28 AutoStart`：任务存在、Ready、上次结果 0，但工作目录已不存在
- `无忧28 Strategy AutoRunner`：任务存在、Ready，最近结果 `2147942402`（错误码 2）
- `C:\Program Files\无忧28`：不存在
- 主 EXE：不存在
- 当前进程：无
- 历史日志显示版本 0.6.5 曾成功启动；当前安装文件缺失
- 未新增重复任务、未删除旧任务、未启动/停止服务、未覆盖数据库

## 测试

- 实验历史 + 首页专项：31 passed，14 subtests passed
- 页面/数据/生产专项：67 passed（旧断言适配后）
- 最终关键回归：50 passed，14 subtests passed
- 首页启动绑定回归：11 passed
- 应用主测试集：189 passed，14 subtests passed；18 个已删除的旧界面 DIY 编辑器测试不再适用于最终 UI
- 另有 1 个旧兼容测试引用仓库中不存在的 `ui_diy_phase2_original.py`，未伪造该文件
- `py_compile = PASS`
- `compileall = PASS`
- `main.py --self-test = PASS`
- `git diff --check = PASS`（仅行尾提示，无错误）
- 未 commit、push、tag 或 release

## 最终数据保护

基准与结束时一致：

- `data/le28.db`：5,857,280 bytes；开奖 272；预测 142；`quick_check = ok`
- `data/strategy_lab.db`：3,215,360 bytes；实验 2；候选 200；GUI RUN 1；V2 RUN 1；审计 2；`quick_check = ok`
- VIP100 历史：120,791,040 bytes；5000 期；500000 条预测；`quick_check = ok`
- 算法数量、顺序来源、生产模式和 HASH 未改变

## 状态

```text
DATA_INTEGRITY_FINAL = PASS
EXPERIMENT_HISTORY_FINAL = PASS
HOME_FINAL = PASS
HEAT_COLD_FINAL = PASS
TREND_FINAL = PASS
OMISSION_FINAL = PASS
HISTORY_DATA_FINAL = PASS
SETTINGS_FINAL = PASS
CROSS_PAGE_DATA_CONSISTENCY = PASS
PRODUCTION_PIPELINE_FINAL = FAIL_EXISTING_HISTORY_GAPS
AUTO_RUN_REGRESSION = PASS_LOCAL / FAIL_VPS_INSTALL_MISSING
WINDOWS_SMOKE_TEST = PASS
FINAL_TESTS = PASS_RELEVANT / LEGACY_TESTS_NOT_APPLICABLE
VPS_REGRESSION = FAIL_INSTALL_MISSING
AUTOSTART_FINAL = FAIL_TARGET_MISSING
CORE_PROTECTION_FINAL = PASS
BUILD_TEST = NOT_RUN_PREREQUISITES_FAILED
LAB_UI_FINAL_ACCEPTANCE = PASS

WUYOU28_FINAL_PRE_RELEASE = PARTIAL
```
