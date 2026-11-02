# WUYOU28 Lab 2 Readiness Audit

本报告只评估复用边界，不开发 Lab 2、不改变实验逻辑或数据库。

## 现有能力映射

| Lab 2 概念 | 当前实现 | 判断 |
|---|---|---|
| Feature Engine | `app/stats.py`、history analytics、实验条件模块 | REUSE / KEEP |
| Condition Generator | `strategy_lab/conditions.py`、scanner | REUSE；先补生命周期测试 |
| Condition Fingerprint | condition params/signature 与 v2 audit signature | REUSE；统一规范可留 Lab 2 |
| Backtest Engine | `strategy_lab/backtest.py`、v2/v2.1 runners | REUSE；禁止另造一套 |
| Observation / Simulation | tracking、simulation 页面与 storage | KEEP / REUSE |
| Experiment History | `strategy_lab/storage.py`、history page、v2 audit | REUSE；注意 SQLite 写边界 |
| Next Prediction | 当前 forward/prediction history 适配层 | DEFER，需明确 no-lookahead 契约 |
| No-Lookahead | train/validation/walk-forward 参数存在，跨链路闸门不统一 | MUST_FIX_BEFORE_LAB2 设计项，不在本轮修改 |

## 样本规模评估

`50/100/200/500/1000` 样本范围在当前 UI/runner 结构上可复用。真正的约束不是样本下拉框，而是：扫描 worker 生命周期、结果写入与页面关闭、读取范围的显式快照，以及防止未来预测使用到验证期之后的数据。

## 门槛

- `DATA_READY`：当前 DataCenter 有完整性检查和 issue gap 统计，但趋势、遗漏、实验页面各自读取，缺少统一 gate。建议 Lab 2 将 gate 作为输入契约，而非新增后台 Manager。
- `NO_LOOKAHEAD`：必须在 runner 入口验证 train/validation/forward 边界，并把数据快照签名写入实验记录。
- `SINGLE_WRITER`：Lab 2 写入前应确定单 worker 或显式写队列；先记录 SQLITE_BUSY/锁等待证据。
- `CANCEL_AND_CLOSE`：所有 QThread 页面必须有 close/cancel/wait；当前 auto runner 缺口对应 `AUD-002`。

## 结论

`LAB2_READY = CONDITIONAL`。算法、VIP100、YU28 和历史同步模块应 KEEP；先处理 P1 生命周期风险和 Lab 2 的数据边界契约，再进入新功能设计。不要为“架构整洁”新增 DataCoordinator 或第二套实验存储。
