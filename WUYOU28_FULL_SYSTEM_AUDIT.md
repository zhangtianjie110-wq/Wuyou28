# WUYOU28 Full System Audit

**模式：ANALYZE ONLY**
**基线：** `v0.7` / `81c1ab19895b21e3759ccbc0bff109ff60791ecc`
**Updater 本地提交：** `b752bc36ecf2a0fc8d9b047861109754b9f126b1`
**时间：** 2026-10-02
**保护：** 未修改生产代码、算法、HASH、FROZEN、YU28、raw_inputs、SQLite schema/data；未连接 VPS。

## 冻结模块结论

| 模块 | STATUS | 证据/结论 |
|---|---|---|
| YU28 稳定逻辑 | KEEP | 真实 API、bounded gap repair、冲突拒绝，已有测试 |
| RawInputWriter | KEEP / FIX-LIFECYCLE | 生产锁和退避有效；停止等待是审计问题 |
| VIP100_LOCAL_V2 | KEEP | publisher 仍是预测权威；100/HASH/FROZEN 校验不改 |
| History v0.7 | KEEP | 既有同步修复冻结，不重复改 |
| Auto-Updater | KEEP / ALREADY_SOLVED | 现有报告和 10 个 updater tests 已 PASS |
| DEV preview | KEEP / ALREADY_SOLVED | 隔离与禁用生产服务已有证据 |
| Gateway/Repositories | KEEP | 只读边界清晰；性能项另列 |
| Lab | DEFER | 可复用，但需生命周期和数据边界契约 |

## 问题分级

### AUD-001 — VIP100 publisher 子进程没有完整关闭归属

- `PRIORITY=P1`, `CONFIDENCE=CONFIRMED`, `BENEFIT=HIGH`, `RISK=MEDIUM`, `EFFORT=M`
- 文件/位置：`app/vip100_auto_recovery.py:179-203`；`app/runtime_manager.py:80-85`
- 触发：Runtime 启动了新 publisher，随后主窗口关闭。
- 证据：`_start_loop()` 只返回 pid，未保存 process；`RuntimeManager.stop()` 没有 recovery stop。
- 影响：关闭 GUI 后可能留下 VIP100 producer；下一次启动依赖 lock/state 判断，形成残留进程/停机语义不一致。
- 建议：仅修复生命周期 ownership，保存句柄并设计 stop/独立 supervisor 交接；绝不修改算法或生产数据。
- 测试/回滚：模拟 Popen process，关闭窗口断言 terminate/wait；回滚为恢复当前 RuntimeManager 逻辑。

### AUD-002 — StrategyAutoPage 关闭时没有停止 QThread

- `PRIORITY=P1`, `CONFIDENCE=CONFIRMED`, `BENEFIT=HIGH`, `RISK=MEDIUM`, `EFFORT=S`
- 文件/位置：`strategy_lab/auto_page.py:111-127`；主窗口关闭仅调用 `RuntimeManager.stop()`。
- 触发：策略自动运行期间退出软件。
- 证据：页面有 `_finished()`，但没有 `closeEvent`; worker runner 可能继续运行。
- 影响：QThread 残留、关闭延迟或 Qt “thread destroyed while running”风险。
- 建议：增加 cancel/quit/wait 的页面关闭契约，并加入针对性测试；不改实验算法。

### AUD-003 — VIP100 recovery daemon thread 不可取消/不等待

- `PRIORITY=P2`, `CONFIDENCE=CONFIRMED`, `BENEFIT=MEDIUM`, `RISK=MEDIUM`, `EFFORT=S`
- 文件/位置：`app/runtime_manager.py:64-70,80-85`
- 证据：线程为 daemon，stop 没有 join 或 stop event。
- 影响：关闭期间仍可能读资源或启动 publisher。
- 建议：增加短生命周期 cancel/join；保持恢复校验不变。

### AUD-004 — Raw writer terminate 后立即写 STOPPED

- `PRIORITY=P2`, `CONFIDENCE=CONFIRMED`, `BENEFIT=MEDIUM`, `RISK=MEDIUM`, `EFFORT=S`
- 文件/位置：`app/raw_input_writer.py:334-351`
- 证据：调用 `terminate()` 后没有 `wait()`/poll 确认，随后写入 `pid=None, STOPPED`。
- 影响：短时间内状态文件可能显示已停而子进程仍存在；重启窗口可能遇到锁竞争。
- 建议：停止时等待并记录超时；保持单实例锁。

### AUD-005 — 首页首次快照存在重复读取

- `PRIORITY=P2`, `CONFIDENCE=CONFIRMED`, `BENEFIT=MEDIUM`, `RISK=LOW`, `EFFORT=S`
- 文件/位置：`app/ui/home_page.py:471-488`
- 证据：同一个后台任务连续调用 `health()`、`draws.latest()`、`data_center.snapshot()`、`draws.recent()`、strategy status/list。
- 影响：同一时刻重复 SQLite/JSON 查询和重复排序；不是数据错误。
- 建议：未来用已有 snapshot 结果复用，保持 Gateway 边界，不新增 Manager。

### AUD-006 — DataCenter snapshot 的全量文件/结果扫描

- `PRIORITY=P2`, `CONFIDENCE=CONFIRMED`, `BENEFIT=MEDIUM`, `RISK=LOW`, `EFFORT=M`
- 文件/位置：`app/integration/data_center_repository.py:253-285` 与 `_prediction_documents()`。
- 证据：每次缓存失效读取 `draws.recent(10000)`、strategy list 5000，并遍历 predictions 目录全部 JSON。
- 影响：数据规模增长后后台刷新 CPU/磁盘开销增加；当前有 1 秒 snapshot cache。
- 建议：增量 signature/有界最近窗口，先测量再改。

### AUD-007 — formal DB 存在条件性双 writer 路径

- `PRIORITY=P2`, `CONFIDENCE=HIGH`, `BENEFIT=HIGH`, `RISK=HIGH`, `EFFORT=L`
- 文件/位置：`app/yu28_controller.py` 与 `app/yu28_producer.py:run_headless_producer`。
- 触发：GUI Runtime 与 headless producer 同时指向同一 `le28.db`。
- 证据：两者都调用 `sync_latest_draws`/`Database`，共同 lock 只在 headless producer；GUI 不持有该 lock。
- 影响：并发写入、重复 API 读取或 SQLITE_BUSY 风险。未有部署现场同时运行证据，因此不是当前确认故障。
- 建议：先在部署清单明确唯一 owner，并采集锁等待；不要立即新增写队列。

### AUD-008 — StrategyLab SQLite writer 边界未统一

- `PRIORITY=P2`, `CONFIDENCE=HIGH`, `BENEFIT=MEDIUM`, `RISK=MEDIUM`, `EFFORT=M`
- 文件/位置：`strategy_lab/storage.py:32-36`、v2 audit store。
- 证据：多个实验 worker/storage 操作共享文件，`sqlite3.connect` 没有统一 busy timeout/WAL/单 writer 策略。
- 影响：并发扫描、实验历史刷新时可能等待或锁错误；目前没有错误日志证据。
- 建议：Lab 2 前用 targeted contention test 决定 timeout/queue，不修改当前 schema。

### AUD-009 — 历史页同步装载大范围数据

- `PRIORITY=P2`, `CONFIDENCE=CONFIRMED`, `BENEFIT=HIGH`, `RISK=MEDIUM`, `EFFORT=M`
- 文件/位置：`app/ui/history_page.py:460-505`。
- 证据：在 UI `refresh()` 中读取全部 predictions，并请求 `database_recent(500000)` 后 Python join。
- 影响：大数据量下页面切换/刷新卡顿；当前正确性逻辑不应改动。
- 建议：后续分页或后台 snapshot，保留“正式开奖为权威行集”的既有修复。

### AUD-010 — 统一 DATA_READY 闸门尚未形成

- `PRIORITY=P3`, `CONFIDENCE=MEDIUM`, `BENEFIT=HIGH`, `RISK=MEDIUM`, `EFFORT=L`
- 文件/位置：`DataCenterRepository` 有 integrity checks，但趋势/遗漏/实验页面直接读取各自 source。
- 影响：未来 Lab 2 在 draw/raw/VIP 不齐时需要统一等待语义；当前正式历史页不应伪造数据。
- 建议：作为 Lab 2 输入契约设计，暂不新增 DataCoordinator。

## 统计

`P0_COUNT = 0`
`P1_COUNT = 2`
`P2_COUNT = 7`
`P3_COUNT = 1`
`CONFIRMED_ISSUES = AUD-001, AUD-002, AUD-003, AUD-004, AUD-005, AUD-006, AUD-009`

## 最终问题回答

1. 最大真实问题：生产子进程和 GUI 关闭生命周期不完整（AUD-001/AUD-002）。
2. 最大性能浪费：首页重复快照读取叠加 DataCenter 全量 JSON/结果扫描；大数据时历史页同步全量读取。
3. 最大稳定性风险：关闭期间 worker/producer 残留与下一次启动锁竞争。
4. 重复 Timer：没有确认的重复生产 Timer；现有 timer 用途不同。
5. 重复 Worker：没有确认重复创建；有关闭收尾缺口。
6. 重复 Signal：没有确认重复 connect 或 signal storm。
7. SQLite 写冲突：GUI/headless formal writer 是条件性风险；Lab writer 也需 contention test。
8. WAL：formal DB `YES`，因后台写入与只读观察者并发；Lab DB `UNCERTAIN`。
9. 单写队列：`UNCERTAIN`，先测量锁等待和部署 owner。
10. UI 阻塞：确认大数据历史页；启动迁移也可能阻塞，见 UI 报告。
11. 同一期重复处理：现有 busy/cache/new_draw 防护下未确认重复写入；页面可能重复读取但非重复写入。
12. DataCoordinator：当前不需要，KEEP 现有机制。
13. DATA_READY 闸门：Lab 2 需要，当前版本 DEFER。
14. RuntimeManager：编排职责合理，但应补齐 producer ownership/stop。
15. Manager 过多：没有足够证据合并；KEEP。
16. 应删除代码：没有可安全确认删除项；兼容页面先 KEEP。
17. Updater 冲突：未发现与 Runtime/single-instance/startup 的真实冲突；KEEP。
18. DEV 隔离：已有报告与离屏检查 PASS。
19. Lab 2：`CONDITIONAL`，复用基础具备，但先修生命周期和数据契约。
20. 只允许修改 5 项：VIP100 process ownership、StrategyAuto close、recovery join/cancel、History 后台分页、Lab2 DATA_READY/no-lookahead 契约。

## 最终状态

`AUTO_UPDATER_FINAL_COMMIT = b752bc36ecf2a0fc8d9b047861109754b9f126b1`
`AUDIT_STATUS = COMPLETE`
`KEEP_NO_CHANGE = YU28, raw_inputs, VIP100_LOCAL_V2, HASH/FROZEN, History v0.7, Updater, DEV`

本报告完成后停止，不自行开始优化。
