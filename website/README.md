# 无忧28 网站（wuyoujnd28.com）

线上网站的全部源码：服务器和电脑版网页。手机用 App，不走网页。

| 路径 | 内容 |
|---|---|
| `webapp/` | 服务器（FastAPI）。说明见 [webapp/README.md](webapp/README.md)，运行维护见 [webapp/OPERATIONS.md](webapp/OPERATIONS.md) |
| `webapp/web/` | 电脑版网页 |
| `webapp/tests/` | 测试 |
| `app/` | 服务器用到的共享模块（雨28 接口、加密存储等）。部署后和 `webapp/` 并排放在 `C:\Wuyou28Web`，**不是**仓库根目录那个桌面版 `app/` |
| `release/r1xx/` | 每个更新包的部署、回滚脚本和说明（不含网站文件本身） |
| `release/tools/` | 打包脚本、字体裁剪脚本 |
| `release/fonts/` | 完整的中文字体，只用来裁剪，不发布 |

## 没进仓库的文件

- 密钥、`.env`、数据库、用户数据、日志、备份：一律不提交，见 `.gitignore`。
- 3 个大数据文件（共约 43 MB）只在更新包里，从更新包拷到对应位置就能在本地运行：
  - `webapp/combination_model.json`
  - `webapp/simulation-history-v1/times.bin`
  - `webapp/simulation-history-v1/triples.bin`
- `webapp/source-manifest.json`：打包时按实际文件生成。

## 打包和部署

打包脚本用上一版的更新包加上仓库里的源码生成新包，每版一个，例如：

```bash
python website/release/tools/build_r106.py <解压后的 R105 包> <解压后的 R104 包> <输出目录>
```

部署在 VPS 上执行更新包里的 `update.ps1`，命令在每版的部署说明里。出错会自动退回，数据库不会被覆盖。
