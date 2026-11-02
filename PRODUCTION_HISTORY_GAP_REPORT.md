# PRODUCTION_HISTORY_GAP_REPORT

审计时间：2026-10-01

## 结果

- 正式预测批次数：588
- 已有期号范围：3486385 - 3487472
- 缺口段数：7
- 缺失期数：501
- 可恢复真实预测：0
- 无法恢复真实预测：501

## 缺口明细

| 缺口范围 | 缺失数量 | 审计结论 | 原因 |
| --- | ---: | --- | --- |
| 3486450 - 3486472 | 23 | `MISSING_PRODUCTION_RECORD` | 仅发现 7 个 `continuous/periods` 审计文件，均为 `INVALID_SAMPLE`，0 条本地预测，缺少本地快照 |
| 3486548 - 3486897 | 350 | `MISSING_PRODUCTION_RECORD` | 未发现正式 predictions 批次、有效备份或可恢复导出 |
| 3486982 - 3487104 | 123 | `MISSING_PRODUCTION_RECORD` | 未发现正式 predictions 批次、有效备份或可恢复导出 |
| 3487425 | 1 | `MISSING_PRODUCTION_RECORD` | 未发现目标期号的正式 predictions 批次或有效备份 |
| 3487444 | 1 | `MISSING_PRODUCTION_RECORD` | 未发现目标期号的正式 predictions 批次或有效备份 |
| 3487463 | 1 | `MISSING_PRODUCTION_RECORD` | 未发现目标期号的正式 predictions 批次或有效备份 |
| 3487465 | 1 | `MISSING_PRODUCTION_RECORD` | 未发现目标期号的正式 predictions 批次或有效备份 |

不得使用输入历史、开奖结果或 `local_results`（其目标期号不同）推导或伪造缺口预测。正式生产数据库未修改。

`PRODUCTION_HISTORY_AUDIT = PASS`（审计完成；缺口按真实缺失保留）
