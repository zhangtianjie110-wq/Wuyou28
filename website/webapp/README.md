# 网站服务器和电脑版网页

## 有哪些功能

- 首页：最新开奖、倒计时、开奖动画、今天到前天的开奖历史。
- 遗漏：和值、尾数的当前遗漏。
- 条件：二串、三串、尾数、收藏，可以排序；前三种可以筛选，共用一份筛选。「出现占比」可以只看每个条件最近 N 次出现（「最近出现」），只选次数时自动带上最低占比。
- 分析：一到三串或尾数的遗漏走势、出现记录。
- 消息：收藏的号码开出时提醒，存在账号上，和 App 是同一份。
- 我的：昵称、改密码；管理员还有邀请码和用户管理。

百分比和倍数全站统一：遗漏（或间隔）÷ 赔率。

网页的统计都在浏览器里算：登录后下载一份全部历史的和值（约 2.6 MB），存在浏览器里，以后只取新的开奖。服务器只负责采集开奖、账号、收藏和筛选的同步。

## 网页文件（webapp/web/）

没有打包工具，浏览器直接按 `index.html` 里的顺序加载，后面的文件可以用前面文件里的东西。

| 文件 | 内容 |
|---|---|
| `conditions.js` | 5870 个条件编号，和 App 一致 |
| `core.js` | 数据：下载历史、统计、倒计时、登录、收藏、筛选同步 |
| `base.js` | 公共部分：状态 `S`、弹窗、翻页、加载和出错画面、`patch` |
| `home.js` `lists.js` `filter.js` `chart.js` `ana.js` `auth.js` `account.js` `msg.js` `me.js` | 各页面和弹窗：首页、遗漏和条件、筛选、走势图、分析、登录、注册和用户管理、消息、我的 |
| `app.js` | 菜单、换页、点击、键盘、数据更新、新版本提示、启动 |
| `desktop.css` | 样式 |
| `noto-ui-*.woff2` | 裁剪过的中文字体 |

写页面时要知道的几条：

- 每个页面是一个返回 HTML 的函数，数据变了就调用 `render(true)`。同一页重画时 `patch` 只改不一样的地方。
- 全站只有一处监听点击。元素上写 `data-名字="值"`，在对应文件里登记 `CLICK.名字 = 值 => {…}`；按钮一般写 `data-act="名字"`，登记 `ACT.名字`。
- 刷新后留在原处：标签、首号、页码、滚动位置在离开页面时存进 `sessionStorage`（`app.js` 的 `pagehide`），`base.js` 的 `BACK` 读回来。
- 条件页开奖时鼠标在列表上，`HOLD` 让卡片先不换位置，只更新数字，移开再排（`lists.js`）。
- 键帽有底边厚度，字要在「正面加底边」里居中：`.key` 已经处理，带汉字的加 `cn`。
- 加了新的汉字要重新裁剪字体：`python website/release/tools/subset_fonts.py`。漏了的话 `test_web_client.py` 会报错。
- 文件地址带内容指纹，改了内容浏览器会自动取新的；开着的页面会提示「有新版本」。

## 服务器文件

| 文件 | 内容 |
|---|---|
| `server.py` | 所有接口；`web_client.py` 负责网页文件 |
| `service.py` `public_draws.py` `history_fallback.py` | 采集开奖、补缺期 |
| `next_draw_history.py` `public_history.py` | 全部历史的内存索引，网页和 App 下载的历史从这里来 |
| `store.py` `accounts.py` | 数据库、账号 |
| `app_sync.py` `web_sync.py` `mobile.py` | 收藏、筛选的账号同步 |
| `app_messages.py` | 收藏开奖消息：有人来取时按收藏和开奖历史算出来，存在账号自己的数据库里 |
| `login_sessions.py` | 记住的登录自动续期：30 天没用才失效，从登录算起最长 180 天 |
| `backups.py` `operations.py` `performance.py` | 每日备份、健康检查、请求耗时 |
| `independent_control.py` `independent_supervisor.py` `simulation_worker.py` | 启动和更新用的进程管理 |

**不能改的文件**：`independent_control.py` 里 `CONTRACT_FILES` 列出的 26 个。更新包要求它们和线上逐字节一致，改了装不上。其中有些只为读旧数据保留。

自动模拟、条件中心旧页面、Telegram 小程序、USDT 支付、会员显示都已经下线；旧记录留在数据库里，没有删除。

## 本地运行

Python 3.11 以上，在 `website/` 目录执行，先按 [上一级说明](../README.md) 拷好 3 个大数据文件：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File webapp/deploy/setup_local.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File webapp/deploy/start_local.ps1
```

默认地址 `127.0.0.1:8787`，数据在 `%LOCALAPPDATA%\Wuyou28Web`，可以用 `WUYOU28_WEB_HOME` 换位置。

## 测试

```bash
cd website
pip install -r webapp/requirements-dev.txt
python -m pytest -q webapp/tests
python -m webapp.tests.browser_web_desktop       # 逐页打开，登录、退出、邀请码、用户管理
python -m webapp.tests.browser_draw_animation    # 开奖动画
```

浏览器测试在 Windows 上用 Edge；别的系统用 `W28_CHROMIUM` 指定 Chromium 的路径。`test_sum_only.py` 里有一条要用以前的发布文件，本地没有时会失败。
