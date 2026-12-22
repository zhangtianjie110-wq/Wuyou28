# R103 顶部菜单 + 向日葵头像（在 R102 基础上）

只改网页前端，页面布局不变。数据库、执行契约文件、App 接口都没动。

## 改了什么

- 左侧图标栏换成顶部「悬浮胶囊」菜单：左上角头像（点进「我的」），中间首页 / 遗漏 / 条件 / 分析，右上角铃铛（点进「消息」，有新消息时带红点）。顶栏和内容同宽 1000，居中。
- 头像换成向日葵图片（`/web/avatar.jpg`），所有账号默认都用这张。

## 改动文件

`changed_from_r102`：`webapp/web/desktop.css`、`webapp/web/desktop.js`、`webapp/web_client.py`（允许提供 jpg 图片）；`added_from_r102`：`webapp/web/avatar.jpg`。

## 本地验证

- `tests/test_engine_e2e.py`：真实进程 R102 → R103 升级再回滚，数据逐行不变。通过。
- 仓库全部测试 569 通过（剩下 3 个失败、1 个报错要用到 Windows 上的旧发布目录，和之前一样）；浏览器验收通过。
