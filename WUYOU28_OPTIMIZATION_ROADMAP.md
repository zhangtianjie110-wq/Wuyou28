# WUYOU28 Optimization Roadmap

本路线图来自只读审计，当前不执行任何优化。

## A. MUST_FIX_BEFORE_LAB2

1. `AUD-001`：RuntimeManager/VIP100 recovery 保存并明确管理启动的 publisher 子进程，关闭时可安全停止或明确交给独立 supervisor。
2. `AUD-002`：StrategyAutoPage 增加关闭时 cancel/quit/wait，主窗口关闭路径覆盖所有页面 worker。
3. `AUD-003`：Runtime recovery thread 增加可取消/可等待生命周期。
4. `AUD-009`：历史页改为分页/后台读取，避免同步加载 500000 条。
5. Lab 2 runner 增加 `DATA_READY`、snapshot signature、no-lookahead 入口契约。

## B. FIX_WITH_LAB2

- `AUD-006`：DataCenter 将 prediction JSON/strategy 结果的全量扫描改为有界或增量读取。
- `AUD-008`：统一实验数据库 writer 策略和 busy timeout，并记录锁等待。
- `AUD-007`：部署层明确 GUI 与 headless YU28 writer 只能一个 owner；只有实测冲突后才引入队列。

## C. POST_STABLE_OPTIMIZATION

- formal DB issue 排序与历史读取的索引/分页基准测试。
- HomePage 将 `health/latest/snapshot/recent` 的重复读取合并为一次一致快照。
- 数据库迁移从首屏前同步路径移出，但必须保留迁移互斥和回滚。
- 日志、update_temp、rollback backup、实验结果增加基于大小/时间的 retention 设计；当前没有足够运行数据确定阈值。

## D. KEEP_NO_CHANGE

- `YU28Controller` 的真实输入、gap 校验和冲突拒绝。
- RawInputWriter 的服务锁、状态校验和退避恢复。
- VIP100_LOCAL_V2 的 100 算法、HASH_OK、FROZEN_VERIFIED、生产 publisher。
- 历史数据 v0.7 修复、Gateway read-only facade、现有 event-driven new_draw 刷新。
- Auto-Updater 事务替换、SHA256、备份、启动观察和回滚。
- DEV 隔离、`--dev`、`run_dev.bat`、单实例。

## E. DELETE_OR_MERGE

本轮没有 CONFIRMED 的“可直接删除”模块。旧兼容页面/适配器仍被导航、测试或历史调用引用，暂 KEEP；删除前必须做调用图和安装版回归。

## F. DO_NOT_DO

- 不修改 VIP100 算法、HASH、FROZEN、YU28/raw_inputs 生产链或数据库 schema。
- 不为理论上的架构美观新增 DataCoordinator、第二套缓存、第二套 writer 或第二套实验引擎。
- 不重复运行已完成的 Updater/DEV 测试，不重新打包、部署、push 或 release。
