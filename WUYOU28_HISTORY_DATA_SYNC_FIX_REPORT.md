# 无忧28 v0.6.6 历史数据实时同步修复报告

修复分支：`patch/history-data-sync-v066`
基线：`v0.6.6-stable`（提交 `c9e5381b628b6742ea51bf9b8cc7e63a88b24025`）
检查时间：2026-10-02 22:04（Asia/Shanghai）
范围：历史数据页面读取、期号关联和刷新；未修改生产链路和数据库内容。

## 最终结果

```text
YU28_SOURCE = PASS
RAW_INPUT_PIPELINE = PASS
VIP100_REALTIME = PASS
DATABASE_INTEGRITY = PASS
HISTORY_DATA_SOURCE = PASS
HISTORY_DATA_FRESH = PASS
HISTORY_REFRESH = PASS
HISTORY_LAST20 = PASS
```

## 1. 根因

旧版 `app/ui/history_page.py` 的 `_synchronized_records()` 以本地 `Database.list_predictions()` 为行集合，只把正式开奖结果覆盖到已有预测记录上：

```text
历史页面行集合 = predictions 表
正式开奖数据 = 仅用于覆盖同一期已有预测
```

VPS `predictions` 表只保留了 142 条旧 VIP 记录，最新为 `3486844`；因此即使正式 `yu28_draws` 已推进到 `3489200`，页面也不会创建对应的历史开奖行，最终停留在旧期号。

这不是正式开奖数据库缺失，也不是 VIP100 生产链路中断，而是页面数据模型把“预测记录子集”误当成了“完整开奖历史”。

## 2. 正确数据源确认

页面由 `MainWindow` 创建：

```text
MainWindow
  -> HistoryPage(database, gateway=self.gateway)
  -> gateway.draws (DrawRepository)
```

正式开奖数据源：

```text
%LOCALAPPDATA%\无忧28\data\le28.db
表：yu28_draws
排序：CAST(nbr AS INTEGER) DESC
```

VIP100 预测数据源仍为既有 `predictions` 表，只按 `issue_no` 与正式开奖关联；没有对应预测的开奖只显示真实开奖信息，不生成虚假预测行。

## 3. 实施修改

修改文件：

- `app/ui/history_page.py`
- `app/integration/draw_repository.py`
- `app/ui/main_window.py`
- `tests/test_history_page_ui.py`
- `tests/test_main_navigation.py`

具体行为：

1. 有 gateway 时调用新增的只读 `DrawRepository.database_recent(500000)`，只读取已提交到 `yu28_draws` 的正式 YU28 开奖作为完整行集合；不把领先数据库提交的 raw snapshot 混入历史页总数。
2. 将现有 VIP 预测按期号建立索引，仅为匹配期号的开奖行补充预测字段和结算状态。
3. 对没有预测的真实开奖显示期号、和值、开奖组合和时间；不写入 `predictions` 表，不伪造 100 条预测。
4. 没有关联预测的官方开奖行禁用查看/编辑/删除按钮，避免把显示行误当作数据库记录。
5. 期号始终按数值降序，最新开奖排在最上方。
6. 原有手动“刷新”按钮保留；`MainWindow` 已有 5 秒运行状态轮询和新开奖同步回调，当前页显示时会调用 `HistoryPage.refresh()`，因此新开奖进入正式库后自动重新读取。
7. 页面离开后重新进入仍会触发导航刷新，数据库缓存由 `DrawRepository` 根据数据库/WAL 文件签名失效，不会长期停留旧快照。

## 4. VPS 只读复核

本次观察到的生产状态（检查期间开奖继续推进）：

| 数据项 | 最新值 | 结果 |
|---|---:|---|
| 正式开奖 `le28.db / yu28_draws` | `3489200` | PASS |
| 正式开奖总记录 | `50440` | PASS |
| 正式开奖最近 20 期 | `3489181` 至 `3489200`，连续无重复 | PASS |
| `PRAGMA integrity_check` | `ok` | PASS |
| raw snapshot 文件 | `3489201.json` | PASS |
| raw snapshot 历史最新 | `3489200` | PASS |
| VIP100 最新本地批次 | `3489201` | PASS |
| VIP100 来源/数量 | `VIP100_LOCAL_V2` / `100` | PASS |
| VIP100 状态 | `RUNNING` | PASS |
| HASH / 冻结 | `HASH_OK` / `FROZEN_VERIFIED` | PASS |
| 生产依赖标记 | `le28_dependency = NOT_REQUIRED` | PASS |

该复核只读取 VPS 文件、进程状态和 SQLite，只读 URI 查询数据库，未上传或回写任何数据。

## 5. 测试结果

使用仓库原有 `.venv`（PySide6 6.11.2）：

```text
python -m pytest tests/test_history_page_ui.py tests/test_main_navigation.py -q
17 passed in 39.96s

python -m py_compile app/ui/history_page.py tests/test_history_page_ui.py
PASS

python -m compileall -q app strategy_lab
PASS

python main.py --self-test
exit code 0
PASS

git diff --check
PASS
```

新增回归覆盖：

- 正式开奖行集合优先于旧预测子集。
- 最新期号按降序显示。
- 无预测开奖不会写入数据库。
- 无预测行不会触发编辑/删除操作。

## 6. 保护确认

- 未修改 `le28.db`、`yu28_draws` 或其他生产数据库。
- 未修改 VIP100 算法、HASH、`FROZEN_VERIFIED`、`LOCAL_V2`。
- 未修改 `raw_inputs`、生产状态文件或预测文件。
- 未创建或迁移 `strategy_research.sqlite3`。
- 未恢复 `Strategy AutoRunner`。
- 未修改 `v0.6.6-stable` tag 或其提交历史。
- 未执行 commit、push、release、build 或重新打包。

## 7. 低内存兼容性补丁

首轮 VPS 运行观察发现，历史页在约 50,000 条记录上使用
`ORDER BY CAST(nbr AS INTEGER)` 触发 SQLite 大排序，在 VPS 提交内存限制下出现
`MemoryError`。随后将官方期号查询改为 `ORDER BY length(nbr) DESC, nbr DESC`；当前
YU28 期号为固定长度数字，该排序保持数值顺序并避免 CAST 排序临时内存。使用 50,000
条合成记录验证：完整读取 0.155 秒，最近 20 期读取 0.017 秒；未修改数据库结构或数据。

## 8. 最终构建与部署产物

```text
版本：0.6.7
EXE：3,503,209 bytes
EXE SHA256：B8B51D4277F08FE3F8B00B9CB07D7B0576B23DEB666575FB1C2FB7CFC2E73D61
Setup：39,048,827 bytes
Setup SHA256：123E5ACF4F1FF9EB9352BDB2BBC017DF1C225F9675AB245672FC14DC890272D3
```

VPS `202.61.72.76` 已保留回滚备份
`C:\Wuyou28\backup\pre_v067_20261002_222625`，并部署同一 EXE SHA256 的 v0.6.7。
部署后主程序、RawInputWriter 和 VIP100 producer 各一份；生产数据库最新为
`3489208`，raw input 为 `3489209`，VIP100 为 `RUNNING / LOCAL_V2 / HASH_OK /
FROZEN_VERIFIED`，算法数量 100，数据库 `integrity_check=ok`。

## 9. 结论

历史数据页已从“旧预测记录列表”调整为“正式 YU28 开奖历史 + 可选 VIP 预测关联”。因此正式开奖数据库最新期号、页面最新期号和后续自动刷新读取将保持一致；缺少预测的开奖不会被伪造或补写。

`WUYOU28_HISTORY_DATA_SYNC_FIX = PASS`
