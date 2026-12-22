# 网站运行与维护

## 健康检查

- `/healthz`：服务器还活着就返回 200。
- `/readyz`：业务正常返回 200，有问题或刚启动时返回 503。不要因为它返回 503 就自动重启，开奖源没更新时重启没有用。
- `/api/admin/health`：管理员登录后看每一项的详情和最近 50 次状态变化。
- `/api/admin/performance`：最近 300 个请求的耗时。

每 30 秒检查一次，超过 90 秒没有新结果也算异常。检查的内容：

| 名称 | 什么时候算异常 |
|---|---|
| `synchronization` | 开奖缓存超过 180 秒没更新，或最新一期超过 10 分钟（维护时段除外） |
| `sync_worker` | 采集线程停了 |
| `draw_history` | 数据库里缺期，或同一期有两个结果 |
| `public_history` | 网页和 App 下载的历史没跟上最新一期（允许晚一期） |
| `backup` | 最近一次备份失败，或备份线程停了 |
| `databases` | 数据库打不开 |
| `settlements` | 旧订单里有超过 15 分钟没结算或状态不明的。只提醒，不改数据 |
| `disk` | 剩余空间低于 2 GB 或总容量的 5% |

`deploy/watch_site.ps1` 可以在 VPS 上每分钟检查一次，网站打不开或开奖不更新时发 Telegram 消息，安装方法写在文件开头。

## 缺期

开奖缺期时会自动重试补齐，网页和 App 的历史停在缺期之前，补上后自动接着走，不会跳过缺的期数。

## 备份

启动后自动运行，每 24 小时一份，保留最近 14 份，在数据目录的 `backups/daily/snapshot-*`。每份包含主库、各用户库和校验清单。

- 想多存一份到别的磁盘：设置环境变量 `WUYOU28_WEB_BACKUP_MIRROR`，位置要在数据目录之外，运行网站的账号要有权限。
- 立即备份：`.venv-web/Scripts/python.exe -m webapp.backups --root <数据目录>`
- 检查一份备份：`.venv-web/Scripts/python.exe -m webapp.backups --verify <备份目录>`

备份里有密码的加密值和登录状态，要当私密文件保存。凭据管理器里的雨28 密钥不在备份里。

恢复：先停网站，把现在的数据目录另存一份；校验备份后，按原来的相对路径拷进一个**空的**数据目录，再启动。

## 日志

`logs/website.log`，每个 2 MB，保留 5 个旧的。慢请求和失败请求在 `diagnostics/performance.jsonl`。启动前就失败的看 `server.stderr.log`。

## 环境变量

| 名称 | 作用 |
|---|---|
| `WUYOU28_WEB_ORIGIN` | 网站地址，例如 `https://wuyoujnd28.com` |
| `WUYOU28_WEB_HOME` | 数据目录 |
| `WUYOU28_WEB_BACKUP_MIRROR` | 第二份备份的位置 |
| `WUYOU28_PUBLIC_REGISTRATION` | 开放公开注册；默认只能用邀请码注册 |
| `WUYOU28_DRAW_SOURCE` | 开奖来源 |
| `WUYOU28_HISTORY_FALLBACK` | 缺期时是否用备用来源补 |
| `WUYOU28_FULL_HISTORY_DB` | 只读的历史归档 |

## 更新和回滚

用更新包里的 `update.ps1`，会先等正在执行的操作结束，再换源码、启动、核对版本，失败自动退回。回滚只换源码，**不会**用旧数据库覆盖现在的数据。

## 停用的后台统计（R106）

以前的条件统计从 R106 起不再运行，留下的数据还在，网站不再读写：数据库里的 `combination_history` 等统计表，和数据目录里的 `condition-history-stats-*.json`。确认不需要退回 R105 以后再单独清理。
