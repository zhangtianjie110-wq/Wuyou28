# 打包和演练脚本

- `build_r104.py`、`build_r105.py`、`build_r106.py`、`build_r107.py`、`build_r108.py`：每版的打包脚本，新版照最近一个改。
- `subset_fonts.py`：按网页实际用到的字裁剪中文字体（完整字体在 `release/fonts/`）。

下面几个是 R101 用过的，路径按 Linux 沙箱写的：

- `build_payload.py`：从仓库的 `website/webapp`、`website/app`（不含测试）加上 4 个大数据文件生成 payload 和 `source-manifest.json`。
- `assets.py`：用 TestClient 取一遍公开静态资源，生成 `release.json` 里的 `http_assets`（对 R99 包复算结果逐个一致）。
- `release.py`：生成 `release.json`（`supported_*` 指向 R99）。
- `maint_server.py` + `maint_shot.js`：维护时段演练，服务器时钟固定在北京时间 19:05，截图 `/web/`。

## 下一个包要加的判断

线上已经是同一版本时又运行一次 `update.ps1`，现在会停在 `prepare` 并报 `Unsupported website source`（不会改动任何东西，但看着像失败）。R109 起：`prepare` 之前先比对线上的 manifest，等于本包自己的就提示「已经是最新版本，不用再装」，正常退出（退出码 0），并在 `tests/test_engine_e2e.py` 里加一条重复安装的测试。
