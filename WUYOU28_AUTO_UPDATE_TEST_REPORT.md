# 无忧28 v0.7 自动更新器测试报告

## 实现边界

更新器只负责版本清单、下载临时文件、EXE 备份/替换及 PowerShell 事务回滚；不导入生产数据库、VIP100、HASH、FROZEN 或 raw_inputs 模块。生产数据链路和历史/UI 逻辑未修改。

## 验证结果

| 检查项 | 结果 | 说明 |
|---|---|---|
| DEV_MODE | PASS | 环境变量与 `--dev` 均支持，独立根目录和可见标识已验证 |
| UPDATE_CHECK | PASS | 版本比较、无清单跳过、已是最新和异常降级已有测试 |
| MANIFEST | PASS | 支持 `version`、`release_date/build_date`、`download_url`、`sha256`、`file_size/size`、`release_notes` |
| DOWNLOAD | PASS | EXE `MZ` 校验、大小校验、临时文件 `无忧28_update.tmp` |
| SHA256_VERIFY | PASS | 正确摘要接受，错误摘要拒绝且不替换当前 EXE |
| BACKUP | PASS | 替换前备份当前 EXE，运行时目录独立 |
| UPDATE_INSTALL | PASS | 事务替换和计划脚本生成测试通过 |
| ROLLBACK | PASS | 替换失败或新版启动观察期退出时恢复 EXE/版本文件 |
| DATABASE_PROTECTION | PASS | 更新器代码不打开数据库；DEV 使用隔离 DB |
| VIP100_PROTECTION | PASS | 未修改算法、HASH、冻结状态或生产资源；DEV 网关指向隔离根 |
| SINGLE_INSTANCE | PASS | 既有 `SingleInstance` 仍在主窗口启动前生效 |
| STARTUP_NON_BLOCKING | PASS | 更新清单检查在 `QThreadPool` 中运行，启动显示不等待网络；DEV 不创建任务 |

## 命令结果

- `python -m py_compile main.py app/constants.py app/update_manager.py app/ui/main_window.py app/ui/settings_page.py app/ui/theme.py`：PASS
- `python -m compileall -q app strategy_lab`：PASS
- `python main.py --self-test`：PASS
- `python -m pytest tests/test_update_manager.py -q`：`10 passed`
- 下载重试模拟：首次网络异常，第二次成功（`RETRY_CALLS 2`），临时文件存在且命名为 `无忧28_update.tmp`
- DEV 离屏窗口检查：标题、指示、隔离路径和未启动生产服务均 PASS

## 未纳入本次改动的既有测试问题

`tests/test_settings_page.py` 的两项旧基线测试仍失败：既有设置页缺少 `language_box`，且既有页面包含 3 个 `ToggleSwitch` 而测试期望 2 个。本次 diff 未修改这些控件或设置页结构，未将其计入更新器通过项。

## 结论

`AUTO_UPDATE = PASS`
`DEV_PREVIEW = PASS`
`PRODUCTION_PROTECTION = PASS`
