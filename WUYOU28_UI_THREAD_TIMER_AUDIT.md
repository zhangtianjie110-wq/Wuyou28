# WUYOU28 UI Thread / Timer Audit

审计模式：ANALYZE ONLY。以下是源码静态 inventory；没有运行大规模 UI 套件。

## QTimer 清单

| 文件/类 | Timer | 间隔 | 用途 | 判断 |
|---|---|---:|---|---|
| `app/yu28_controller.py` / `YU28Controller` | `timer` | 30s 默认 | YU28 polling | KEEP；唯一生产轮询 |
| `app/countdown_service.py` / `CountdownService` | `_timer` | 1s | 倒计时显示 | KEEP；纯时间计算 |
| `app/ui/main_window.py` / `MainWindow` | `_runtime_status_timer` | 5s | 状态卡读取/变化触发页面同步 | KEEP；不是生产采集 |
| `app/ui/main_window.py` | `_page_refresh_timer` | 80ms single-shot | 合并快速导航刷新 | KEEP |
| `app/ui/history_page.py` | `search_timer` | 250ms single-shot | 搜索防抖 | KEEP |
| `strategy_lab/page.py` | `_run_timer` | 1s | 实验运行时间显示 | KEEP；停止逻辑存在 |
| `main.py`、Home/DataCenter/Omission/Trend/History/VIP 页面 | 多个 0/50/350/2500ms single-shot | 一次性 | 首屏、布局、刷新调度 | KEEP；不是长期 timer |

没有发现两个相同 30s 生产轮询，也没有证据支持删除或合并现有 timer。`EVENT_DRIVEN_CANDIDATE` 仅适用于未来将状态卡改为事件通知，不是当前必须项。

## Worker / Thread 清单

- `YU28Controller`、HomePage、DataCenterPage、OmissionPage、MainWindow startup、Updater 使用 `QThreadPool/QRunnable`；任务完成/失败均有 signal，页面大多用 `_ACTIVE_*_TASKS` 保持引用。
- `StrategyExperimentPage` 为扫描/搜索/v2/v2.1 创建 `QThread`，完成/取消/失败连接 quit，关闭时 cancel + quit + wait。
- `StrategyAutoPage` 为 auto runner 创建 `QThread`，正常完成有 finished 清理，但没有 `closeEvent`；关闭主窗口时若仍运行，存在 `QThread` 未收尾风险（`AUD-002`）。
- `RawInputWriterManager` 有 watchdog `threading.Thread`，停止时最多 join 2 秒；`AUD-004` 涉及其 owned child 的 terminate 未 wait。
- `RuntimeManager` 的 VIP100 recovery thread 是 daemon，stop 不 join（`AUD-003`）。

## Signal / Slot

- lazy page 的构造受 `_page is None` 保护，未发现每次导航重复 connect 的直接证据。
- worker signal 在每次新 worker 创建时连接，结束后 worker/thread 清理；关闭回调通常捕获 `RuntimeError`。
- 没有确认 signal 风暴或跨线程直接操作 QWidget；worker 结果通过 Qt signal 回到 UI。
- 仍缺少统一的“主窗口关闭时收集全部页面 worker”机制，属于生命周期测试缺口，不应在本阶段自动重构。

## UI 阻塞点

- `Database()` 初始化及 `_migrate_validation_rules()` 在首屏显示前同步执行，迁移会读取并逐行更新 predictions；大库时可能延迟首屏。
- `HistoryPage.refresh()` 同步读取全部 predictions 和最多 500000 条 official draws，再做 Python join/render；这是确认的 UI 线程性能风险（`AUD-009`）。
- Home/DataCenter/Omission 的主要大查询已放入 QRunnable；Updater 检查也在 QThreadPool，启动网络不会阻塞首屏。

## 结论

`TIMER_DUPLICATION = NOT_CONFIRMED`
`WORKER_DUPLICATION = NOT_CONFIRMED`
`SIGNAL_DUPLICATION = NOT_CONFIRMED`
`UI_BLOCKING = CONFIRMED_FOR_LARGE_DATASET`
`STARTUP_NON_BLOCKING = VERIFIED_FROM_EXISTING_EVIDENCE`
