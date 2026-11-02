# 无忧28 Build 3870DD908C6FD4D5179D5F11 维护执行包

本执行包只协调既有 Runtime 安装器和外部引擎 Manifest 校验器，不包含停机命令，不修改算法、数据库、队列或生产数据。

## 安全模型

- 不带子命令时仅显示帮助，不执行操作。
- `preflight` 和 `acceptance` 只读。
- `backup`、`maintain`、`rollback`、`start` 分别要求不同的完整确认口令。
- `backup`、`maintain`、`rollback` 先验证有效管理员令牌；`maintain`、`rollback` 与 `start` 使用同一独占操作门禁。
- 任一 GUI、Launcher、LOCAL_V2、VIP100 run-loop 或 run-once 存在时，所有写模式都拒绝执行。
- 队列中 `PROCESSING` 不为零时，所有写模式都拒绝执行。
- 工具不调用 `Stop-Process`、`taskkill`、`kill` 或任何等价命令。
- 所有输入先验证固定 SHA256；未知目标哈希不会被覆盖。
- 候选 Runtime Manifest、258 项 Runtime 与外部引擎 Manifest/29 项文件必须逐项绑定到固定外层候选包。
- `maintain` 在首个正式写入前检查全部持久回滚锁，损坏或未解决的锁均拒绝执行。
- 失败 Runtime、候选 Runtime、备份和维护日志均保留，不自动删除。
- Launcher 启动时仅在子进程环境中把 `WUYOU28_UPDATE_URL` 置空，不修改用户或机器环境变量。

## 维护顺序

以下命令仅供已授权维护窗口使用，本轮不得执行写模式。

```powershell
python -B maintenance\wuyou28_3870_maintenance.py preflight
```

等待生产循环完成一次状态原子更新，确认无 run-once 后，从 GUI 正常退出。不得使用旧 `deployment\stop.ps1`。待所有生产进程退出后再次运行 `preflight`，结果必须为 `PASS`。

```powershell
python -B maintenance\wuyou28_3870_maintenance.py backup `
  --confirm-backup 3870DD908C6FD4D5179D5F11:BACKUP
```

记录输出的唯一 `backup_dir`，随后执行：

```powershell
python -B maintenance\wuyou28_3870_maintenance.py maintain `
  --backup-dir <准确的备份目录> `
  --confirm-maintenance 3870DD908C6FD4D5179D5F11:APPLY

python -B maintenance\wuyou28_3870_maintenance.py start `
  --backup-dir <准确的备份目录> `
  --confirm-start 3870DD908C6FD4D5179D5F11:START

python -B maintenance\wuyou28_3870_maintenance.py acceptance `
  --backup-dir <准确的备份目录>
```

`maintain` 只安装文件和更新指针，不启动应用。`start` 必须核验对应备份目录、维护日志及持久回滚锁后才会启动 Launcher 一次；不要另行启动 LOCAL_V2 或 VIP100，它们由 GUI 管理。

新版完整备份为 schema 2，除原34项外还必须包含维护前真实存在的 `current.json.bak`，共35项。旧的34项备份
`w28-20261022_153047-a55a00d3` 保留为历史证据，但不能用于新版 `maintain`。必须另行授权并生成一个新的唯一完整备份；不得修改旧备份。
安装器的指针事务副本使用 `current.json.transaction.bak`，不会覆盖历史 `current.json.bak`。

## 回滚

正常关闭 GUI 并确认全部相关进程退出后：

```powershell
python -B maintenance\wuyou28_3870_maintenance.py rollback `
  --backup-dir <准确的备份目录> `
  --confirm-rollback 3870DD908C6FD4D5179D5F11:ROLLBACK
```

回滚恢复本次时间戳备份中的 Launcher、29 项外部引擎文件、D4E 指针和原 `.runtime_payload`，随后执行全量哈希复核。未解决的回滚失败会持久锁定启动；只有同一备份完成完整恢复和全量复核后才会记录安全解锁。不会删除失败候选 Runtime。随后应重新完成受保护的维护流程，不得绕过锁定直接启动。

## 验收边界

`acceptance` 只验证：候选指针、外部脚本哈希、进程数量与父子关系、冻结算法哈希、100 算法状态、队列总量不倒退及 `PROCESSING=0`。它始终把真实开奖周期标为 `NOT_TESTED`，真实周期只能在部署后实际观察。
