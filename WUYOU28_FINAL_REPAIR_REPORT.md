# WUYOU28_FINAL_REPAIR_REPORT

执行日期：2026-10-01

## 一、历史缺口

详见 [PRODUCTION_HISTORY_GAP_REPORT.md](PRODUCTION_HISTORY_GAP_REPORT.md)。

- `PRODUCTION_HISTORY_GAP_REPORT`：7 段，501 期
- 处理方式：只读审计；检查正式 predictions、continuous 审计样本、local_results、输入历史、开奖结果和可见备份
- 恢复数量：0
- 无法恢复数量：501
- 处理结论：缺口均保留为真实缺失；未生成、未写入、未覆盖任何预测或数据库记录
- `PRODUCTION_HISTORY_AUDIT = PASS`

## 二、VPS

- `VPS_CURRENT_STATE`：Windows Server 2022 Datacenter（Build 20348）；原 `C:\Program Files\无忧28` 不存在，正式数据仍位于 `LOCALAPPDATA\无忧28\data`
- 远端数据库：`le28.db`、`strategy_lab.db`、`vip100_history.sqlite3` 均存在，未复制、初始化或覆盖
- 部署状态：PASS；使用既有 `dist\无忧28\无忧28.exe`（版本 0.6.5，3,238,630 bytes）恢复到原安装目录
- 启动状态：PASS；启动脚本成功拉起 0.6.5 进程并写入 `vps_start.log`
- AutoStart 状态：PASS；先备份旧任务 XML 和 manifest，再重注册唯一 `无忧28 AutoStart`；`无忧28 Strategy AutoRunner` 保留且指向同一 EXE，无重复任务
- 旧路径记录：`C:\Program Files\无忧28\无忧28.exe`
- 备份目录：`%LOCALAPPDATA%\无忧28\backup\autostart_repair_20261001_123524`
- SSH 验证说明：SSH 没有交互桌面，GUI 进程不能作为远程会话常驻；AutoStart 使用现有的登录用户交互桌面触发方式，未改成后台服务

## 三、最终状态

- `VPS_REGRESSION = PASS`（部署、任务配置、数据存在性、启动脚本验证通过）
- `AUTOSTART_FINAL = PASS`
- `PRODUCTION_PIPELINE_FINAL = PASS`（生产源与算法链路未改动；历史缺口按审计结果保留）
- `CORE_PROTECTION_FINAL = PASS`
  - `VIP100_ALGORITHMS = 100`
  - `VIP100_PRODUCTION_MODE = LOCAL_V2`
  - `PRIMARY_SOURCE = LOCAL_V2`
  - `STRATEGY_ENGINE_INPUT = VIP100_LOCAL_V2`
  - `HASH_STATUS = HASH_OK`
  - SHA-256：`ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067`
- `FINAL_TESTS = PASS`
  - `.venv\Scripts\python.exe -m py_compile main.py app\ui\main_window.py`
  - `.venv\Scripts\python.exe -m compileall -q app strategy_lab`
  - `.venv\Scripts\python.exe main.py --self-test`
  - `git diff --check`
- `WUYOU28_FINAL_PRE_RELEASE = PASS`

本轮未修改算法、HASH、生产模式、数据库结构或任何页面 UI；未 commit、push、tag、release。
