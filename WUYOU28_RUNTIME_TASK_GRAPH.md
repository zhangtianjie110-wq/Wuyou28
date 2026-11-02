# WUYOU28 Runtime Task Graph

审计模式：ANALYZE ONLY。基于 `v0.7` 与本地提交 `b752bc36ecf2a0fc8d9b047861109754b9f126b1` 的源码静态检查；未启动生产服务、未连接 VPS、未修改数据库。

## 真实启动链

```text
main.py
  -> prepare_runtime / configure_logging
  -> QApplication
  -> SingleInstance.acquire()
  -> Database()
  -> MainWindow()
       -> YU28Controller(timer=30s)
       -> RuntimeManager
       -> IntegrationGateway(read-only facades)
       -> HomePage / lazy pages / UI timers
  -> show main window
  -> 350ms: RuntimeManager.start()
       -> YU28Controller.start()
            -> QTimer -> QThreadPool QRunnable -> YU28 API
            -> sync_latest_draws -> formal le28.db
            -> new_draw signal -> MainWindow page refresh
       -> RawInputWriterManager.start()
            -> existing VIP100LocalEngine CLI process
            -> service.lock / service_status.json watchdog
       -> daemon thread -> Vip100AutoRecovery.recover()
            -> validate 100 algorithms, HASH_OK, FROZEN_VERIFIED
            -> start existing vip100_production_v2.py when needed
  -> 2500ms (frozen only): non-blocking UpdateManager check
```

## Ownership map

| 模块 | 启动 | 停止 | 读取 | 写入 | 恢复/异常责任 |
|---|---|---|---|---|---|
| `RuntimeManager` | GUI 启动后一次 | `MainWindow.closeEvent` | 状态由子组件提供 | 不直接写 DB | 编排 YU28、raw writer、VIP100 recovery |
| `YU28Controller` | `RuntimeManager` | `stop()` 停 timer | YU28 API、正式 DB tail | formal `le28.db` | 轮询失败下次继续，gap 由 `sync_latest_draws` bounded repair |
| `RawInputWriterManager` | Runtime start | stop watchdog/owned child | engine config/status/lock | 通过既有 CLI 写 raw_inputs | 单实例 lock + 退避 watchdog |
| `Vip100AutoRecovery` | Runtime daemon thread | 当前无对应 stop | production/state/hash/lifecycle/draw | 启动既有 publisher；不生成预测 | 校验资源和 publisher lock |
| Repositories/Gateway | UI 页面读取 | 对象销毁 | DB、JSON、状态文件 | 只读 facade | 不负责生产恢复 |
| UI 页面 | 导航时 lazy create | Qt 父对象销毁 | Gateway/Database | 少数用户操作写入 | 页面级 worker 自己收尾 |
| UpdateManager | frozen 启动或设置页 | helper/应用退出 | manifest/EXE | update temp、backup、EXE replacement | PowerShell startup check + rollback |

## 关闭链

`MainWindow.closeEvent` 停止页面刷新 timer、runtime status timer，并调用 `RuntimeManager.stop()`。该方法停止 YU28 timer 和 raw writer，但没有等待 VIP100 recovery thread，也没有保存/停止 recovery 启动的 VIP100 子进程；详见 `AUD-001`、`AUD-003`。后台 QRunnable 使用 `RuntimeError` 防止关闭后的 Qt 回调，但多数任务没有显式取消。

## 职责结论

- YU28、raw writer、VIP100 publisher 的生产职责没有重复实现，均应 KEEP。
- RuntimeManager 是合理的编排边界，但没有完整拥有它启动的 VIP100 子进程生命周期。
- 不建议现在新增 `DataCoordinator`；现有 `new_draw` 和页面刷新机制足够，只有出现实测重复刷新后再处理。
