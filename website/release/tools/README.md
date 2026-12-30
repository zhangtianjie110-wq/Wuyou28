# 打包和演练脚本

- `build_r104.py`、`build_r105.py`、`build_r106.py`、`build_r107.py`、`build_r108.py`、`build_r109.py`、`build_r110.py`、`build_r111.py`：每版的打包脚本，新版照最近一个改。
- `subset_fonts.py`：按网页实际用到的字裁剪中文字体（完整字体在 `release/fonts/`）。

下面几个是 R101 用过的，路径按 Linux 沙箱写的：

- `build_payload.py`：从仓库的 `website/webapp`、`website/app`（不含测试）加上 4 个大数据文件生成 payload 和 `source-manifest.json`。
- `assets.py`：用 TestClient 取一遍公开静态资源，生成 `release.json` 里的 `http_assets`（对 R99 包复算结果逐个一致）。
- `release.py`：生成 `release.json`（`supported_*` 指向 R99）。
- `maint_server.py` + `maint_shot.js`：维护时段演练，服务器时钟固定在北京时间 19:05，截图 `/web/`。

## 重复安装

R109 起，线上已经是本包的版本时再运行 `update.ps1`，会提示「已经是最新版本」并正常退出（退出码 0），什么都不动。判断在 `engine_release.py` 的 `installed`，`tests/test_engine_e2e.py` 里有对应的测试。

## 更新被打断

`engine_release.py` 的 `interrupted` 只读检查上次没做完的更新，`interrupted-stop`、`-restore`、`-verify` 退回更新前的程序；`update.ps1` 开头和出错时都会用。演练在最近一版的 `tests/test_interrupted.py`（真实进程，要 PowerShell 7）：

```bash
# 在一个放了 payload、webapp/tests 和包里 tests/*.py 的临时目录里
BASE_PACKAGE=<上一版的包> NEW_PACKAGE=<新包> PWSH=<pwsh 路径> python -m pytest -q test_interrupted.py
```

从 R109 起，`engine_release.py`、`update.ps1`、`rollback.ps1` 和测试直接在当版的 `release/r1xx/` 里改，打包脚本只填校验值；下一版从最近一版复制。

## 清理旧文件

`cleanup_r109.ps1`：R109 装好以后在 VPS 上单独运行，不加参数只列清单，加 `-Delete` 才删。只删 `release-packages`、`release-backups`、`versions` 第一层里不再用的，留着退回要用的；数据目录和数据库里的旧统计不碰。
