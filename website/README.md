# 无忧28 网站服务器（wuyoujnd28.com）

这个目录是线上网站服务器的源码，基线是 **R99**（2026-12-20 部署的 `wuyou28-web-app-login-20261220-r99`）。
在这之前，网站代码只靠更新包压缩包传递，没有进过仓库。

## 目录

| 路径 | 内容 | 来源 |
|---|---|---|
| `webapp/` | 网站服务器（FastAPI）和网页静态文件 | R99 更新包 `payload/webapp` |
| `app/` | 服务器用到的 7 个共享模块（雨28 接口、加密存储等）。部署后和 `webapp/` 并排放在 `C:\Wuyou28Web`，**不是**仓库根目录那个桌面版 `app/` | R99 更新包 `payload/app` |
| `webapp/tests/` | 网站测试 | 本机开发目录 `website/webapp/tests`（2026-12-16 快照），加上 R96～R99 更新包新增的测试 |
| `release/r99/` | R99 更新包的部署、回滚脚本和部署说明（不含 payload） | R99 更新包 |

本机快照里有几项没上线的本地改动（`ios_push.py`、`ios_history.py`、`free_draws.py`、`record_visibility.py`、`execution_retry.py`、`execution_state.py` 及其测试），R99 线上没有这些文件，所以没放进来。

## 没进仓库的文件

- 密钥、`.env`、数据库、用户数据、日志、备份：一律不提交，见 `.gitignore`。
- 4 个大体积数据资产（共约 47MB）随更新包分发，不进仓库。从更新包或服务器上拷到对应位置即可运行：
  - `webapp/combination_model.json`（22MB）
  - `webapp/simulation-history-v1/times.bin`（14MB）
  - `webapp/simulation-history-v1/triples.bin`（7MB）
  - `webapp/combination_assets/history.js`（4.3MB）

`webapp/source-manifest.json` 和 `release/r99/release.json` 里的哈希是按完整更新包算的，包含这 4 个文件。

## 跑测试

```bash
cd website
pip install -r webapp/requirements.txt pytest
python -m pytest -q webapp/tests/test_app_favorites.py webapp/tests/test_public_draws.py webapp/tests/test_draw_failover.py
```

原有测试套件里有一些项目在 R95 起就一直失败（测试和版本不匹配、需要 Windows 中文字体等），和 R96～R99 的改动无关。
