# 打包和演练脚本（R101 用过的，路径按 Linux 沙箱写的）

- `build_payload.py`：从仓库的 `website/webapp`、`website/app`（不含测试）加上 4 个大数据文件生成 payload 和 `source-manifest.json`。文件清单和 `webapp/deploy/build_bundle.py` 的 `source_paths` 一致。
- `assets.py`：用 TestClient 取一遍公开静态资源，生成 `release.json` 里的 `http_assets`（对 R99 包复算结果逐个一致）。
- `release.py`：生成 `release.json`（`supported_*` 指向 R99）。
- `maint_server.py` + `maint_shot.js`：维护时段演练，服务器时钟固定在北京时间 19:05，截图 `/web/`。
