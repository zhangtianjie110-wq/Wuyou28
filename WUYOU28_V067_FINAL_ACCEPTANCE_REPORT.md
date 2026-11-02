# 无忧28 v0.6.7 History Data Sync 最终验收报告

验收日期：2026-10-02（Asia/Shanghai）
分支：`patch/history-data-sync-v066`
基线：`v0.6.6-stable`（未修改）

## 最终结论

```text
SOURCE_TEST = PASS
HISTORY_DATA = PASS
EXE_BUILD = PASS
SETUP_BUILD = PASS
LOCAL_INSTALL = PASS
VPS_DEPLOY = PASS
VPS_HISTORY = PASS
VIP100_REALTIME = PASS
DATABASE = PASS
V067_FINAL = PASS
```

## 源码与历史页

- 历史页的官方行集合为 `le28.db -> yu28_draws`，不再以旧 `predictions` 子集作为主集合。
- VIP100 预测只按 `issue_no` 关联；没有预测的期只显示真实开奖，不写入预测表。
- 期号按数值倒序，刷新和离开后重新进入都会重新读取正式数据库。
- 相关测试：`21 passed`（历史页、导航、绘图库性能）。
- `py_compile`、`compileall`、`main.py --self-test`、`git diff --check`：PASS。

低内存 VPS 兼容性验证：50,000 条合成开奖读取耗时 0.155 秒，最近 20 期读取耗时 0.017 秒；查询使用固定长度期号的文本索引顺序，避免 `CAST` 全表排序产生 `MemoryError`。

## 构建产物

| 产物 | 版本 | 大小 | SHA256 |
|---|---:|---:|---|
| `无忧28.exe` | 0.6.7 | 3,503,209 bytes | `B8B51D4277F08FE3F8B00B9CB07D7B0576B23DEB666575FB1C2FB7CFC2E73D61` |
| `无忧28_Setup.exe` | 0.6.7 | 39,048,827 bytes | `123E5ACF4F1FF9EB9352BDB2BBC017DF1C225F9675AB245672FC14DC890272D3` |

EXE 自检和 NSIS 构建：PASS。Setup 内嵌 EXE SHA256 与正式 EXE 一致。

## 本机安装验证

使用新 Setup 完成静默安装，安装目录 EXE 版本为 0.6.7，单实例检查为 PASS；启动、退出和数据读取检查通过。已清理测试窗口进程，未留下 GUI 残留。

## VPS 部署与实时链路

VPS：`202.61.72.76`。部署前回滚备份：
`C:\Wuyou28\backup\pre_v067_20261002_222625`，旧 v0.6.6 app/config 已保留，`data` 和 `vip100` 未覆盖。

部署后只运行一份主程序、一份 RawInputWriter 和一份 VIP100 producer。只读状态如下：

| 项目 | 结果 |
|---|---|
| `le28.db` integrity | `ok` |
| `yu28_draws` 记录数 | 50,448 |
| 最新正式开奖 | 3,489,208 |
| 最近 20 期 | 连续、无重复 |
| 最新 raw input | 3,489,209 |
| VIP100 最新预测 | 3,489,209，100 条 |
| VIP100 状态 | `RUNNING / LOCAL_V2 / HASH_OK / FROZEN_VERIFIED` |

部署后日志未再出现历史读取 `MemoryError`；旧日志中的三次 MemoryError 均发生在首轮构建（22:36），对应的低内存排序问题已修复。`strategy_research.sqlite3` 仍按生产约束缺失，属于实验室专用数据库，不影响正式开奖、历史页或 VIP100 链路；本次没有创建或迁移它。

## 保护确认

- 未修改 `v0.6.6-stable` tag 或其提交。
- 未修改开奖数据库、数据库结构、`raw_inputs`、VIP100 算法、HASH 或 `FROZEN_VERIFIED`。
- 未恢复 Strategy AutoRunner，未伪造历史/预测数据。

`WUYOU28_V067_FINAL_ACCEPTANCE = PASS`
