# WUYOU28 Database Access Audit

审计模式：只读静态分析。没有执行迁移、写入或 journal mode 修改。

## 数据库清单

| 数据库/路径来源 | 读者 | 写者 | 当前边界 |
|---|---|---|---|
| formal `DEFAULT_DB_PATH` / `le28.db` | `Database`、`DataHealthChecker`、`DrawRepository`、History/UI | `YU28Controller.sync_latest_draws`、用户预测/历史操作、可选 headless `yu28_producer` | 正式开奖与预测主库；`DrawRepository` 使用 read-only URI |
| `strategy_research.sqlite3` | StrategyResearch 及 v2 repositories、VIP100 settlement、DataCenter | 外部 StrategyResearchEngine | 生产读取面为 read-only；不应由 GUI 初始化 |
| `strategy_lab.db` | `StrategyLabStorage`、实验历史 UI | 策略实验 worker、auto runner、实验保存操作 | 与 formal DB 分离；多 worker 可能同时使用 |
| `vip100_history.sqlite3` / replay DB | `Vip100HistoryDataSource`、reconstructed repository | replay/import 工具（不在生产主链） | 只读生产适配层 |
| 测试临时 SQLite | tests | tests | 不进入生产路径 |

## 连接与查询

- `Database.connect()` 使用上下文管理器，`commit/rollback/finally close` 完整，timeout 15 秒。
- `readonly_sqlite()` 使用 URI `mode=ro`、`PRAGMA query_only=ON`，并在 finally 关闭连接。
- StrategyLabStorage 的 `_connect()` 使用上下文管理器关闭连接，但没有显式 busy timeout 或 WAL 设置。
- formal `Database.initialize()` 执行 `PRAGMA journal_mode = WAL`；这是现有实现，不是本次修改。
- 已见索引：`predictions(issue_no/source_type/status)`、integrity issue 索引、主键/唯一约束。`yu28_draws.nbr` 是文本主键，但多处按 `CAST(nbr AS INTEGER)` 或 `length(nbr), nbr` 排序，可能无法完全利用主键排序。

## 访问风险

1. `AUD-007`：GUI `YU28Controller` 与可选 headless `run_headless_producer` 都能写 formal `le28.db`，没有共同的跨进程 writer lock；是否同时运行取决于部署配置，因此为 HIGH/条件性风险。
2. `AUD-008`：StrategyLabStorage、v2 audit store 由 worker/页面共享数据库连接边界，默认 SQLite timeout 及写队列策略未统一；当前没有生产锁错误证据。
3. `AUD-009`：HistoryPage 同步读取全部 prediction 行并请求最多 500000 条正式开奖，进入页面时可能阻塞 UI，规模越大越明显。
4. `AUD-006`：DataCenter snapshot 每次缓存失效会读取最多 10000 条 draw、遍历全部 prediction JSON，并加载最多 5000 条 strategy 结果；这是后台任务中的性能负担，不是数据正确性错误。

## 明确结论

- `WAL_NEEDED = YES`：formal DB 同时存在后台开奖写入、UI 写操作和多个只读观察者，WAL 有明确并发读写理由；不建议在本审计中改 journal mode。
- `SINGLE_WRITER_QUEUE_NEEDED = UNCERTAIN`：GUI 单进程内已有 `YU28Controller.busy`，但 headless 与 GUI 的并发关系未经部署运行证据确认。先采集锁等待/SQLITE_BUSY 日志，再决定是否加队列。
- 没有证据证明存在长事务或连接未关闭。
- 没有证据证明需要迁移 schema；禁止在本阶段修改 schema。
