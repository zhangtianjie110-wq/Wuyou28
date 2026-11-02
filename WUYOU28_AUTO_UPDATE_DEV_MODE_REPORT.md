# 无忧28 v0.7 自动更新器与开发预览验收报告

## 范围

- 工作分支：`feature/auto-updater`
- 基准版本：`v0.7`（`81c1ab19895b21e3759ccbc0bff109ff60791ecc`）
- 历史稳定标签未修改：`v0.6.6-stable`
- 本次未构建、未打包、未推送、未发布，也未连接 VPS。

## DEV 模式

`WUYOU28_APP_MODE=DEV` 或 `python main.py --dev` 会启用开发快速预览。运行根目录默认是 `%TEMP%\Wuyou28-DEV`，也可用 `WUYOU28_DEV_HOME` 指定。数据库、配置、日志、备份、导出和策略目录均位于该根目录，正式 `%LOCALAPPDATA%\无忧28\data` 不会被读写。

DEV 窗口标题为“无忧28 DEV 开发预览”，侧栏显示“DEV · 隔离预览”，并在状态栏标明生产服务已隔离。DEV 不启动 `RuntimeManager`、YU28 轮询、raw input writer 或 VIP100 生产循环，也不会创建正式更新检查任务。集成只读网关同样指向 DEV 根目录，避免误读正式开奖、raw_inputs、VIP100 或实验室数据库。

快速入口：`run_dev.bat`。该入口只设置 DEV 环境变量并启动 `main.py --dev`。

## 状态

| 检查项 | 结果 |
|---|---|
| DEV_MODE | PASS |
| DEV 数据/日志/配置隔离 | PASS |
| DEV 标题与可见指示 | PASS |
| 生产服务未启动 | PASS |
| DEV 正式更新检查禁用 | PASS |
| 正式数据库/VIP100 未触碰 | PASS |

## 证据

离屏 UI 检查输出确认：`DEV_FLAG=True`、标题为 `无忧28 DEV 开发预览`、指示为 `DEV · 隔离预览`、运行服务未启动，`APP_HOME` 位于临时 DEV 根目录。`py_compile`、`compileall`、`main.py --self-test` 均通过。
