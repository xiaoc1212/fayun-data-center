# 发运操作台 · 前后端接口契约（供 UI 样式开发直连）

> **说明**：所有后端核心逻辑、SQLite 安全账本、五大防误发保护、7 账号独立 Edge 登录、可编辑仓库简称规则、跨机迁移均已实现并通过自动化测试。替换前端样式（仅改 `index.html` 与 `static/`）时，直接调用本契约接口即可，无需修改后端业务代码。

## 通用约定

- **监听地址**：`http://127.0.0.1:8765`（可用 `CONSOLE_PORT` 修改）
- **POST 安全请求头**：所有 `POST` 请求必须带上请求头 `X-Requested-With: dispatch-console` 与 `Content-Type: application/json;charset=UTF-8`，否则返回 `403`。
- **测试模式总闸**：默认 `testMode: true`，任何真实发送均会被 `wecom_bot.py` 在网络前拦截；仅当启动环境变量 `CONSOLE_LIVE=1` 时解除。
- **账本损坏自锁**：当 `ledger.corrupt === true` 时，所有发送与核对接口均返回 `409`（`ledgerCorrupt: true`），前端需展示顶部红字停发横幅并引导调用 `/api/v2/ledger/restore`。

---

## 一、十屏工作台聚合接口（`/api/v2/*`，由 `workbench_api.py` 提供）

| 方法与路径 | 用途 | 核心入参 / 出参说明 |
| :--- | :--- | :--- |
| `GET /api/v2/overview` | 待处理总览、需核对、账本状态、7 账号健康汇总、后台更新提醒 | 返回 `{ok, testMode, version, ledger, accounts[7], accountSummary, wecom, counts{ready,review,waiting,sent}, items[], platformMeta, uncertainAttempts[]}`。每条 `item` 自带 `bucket`、`statusTag`、`canSend`、`defaultChecked`、`isResend`、`isHeld`、`isRepost`、`isUncertain`、`targetGroup`、`messageText`、`explain[{title,detail}]` |
| `POST /api/v2/send-preview` | **发送前核对（必经步骤）** | 入参：`{items: [{platform:"annto"\|"hengan", key}], customMessages: {"annto::<key>": "手改文案"}}`。自动剔除 `konka`；按目标企微群分组返回 `{groups[{groupName, chatId, routeWarn, cards[]}], summary{totalMessages, groupCount, resendCount, heldCount, uncertainCount, skippedKonka}}` |
| `POST /api/v2/send-confirm` | 执行核对后的发送（群发或单聊发个人） | 入参：`{items: [{platform, keys[], primaryKey, text}], personal: bool, personalTarget: string}`。发送成功自动落盘本轮 Excel 与 SQLite 账本；超时自动标 `uncertain` |
| `GET /api/v2/accounts` | 获取 7 账号统一状态（不含任何令牌/密码） | 返回 `{ok, accounts[7]}`：含 `name`（自定义备注优先）、`defaultName`、`remark`、`loginUser`（实际登录用户名/主体）、`loginAccount`、`duplicateOf`（同平台串登告警）、`detail` |
| `POST /api/v2/accounts/login` | 弹出对应账号独立 Edge 登录窗 | 入参：`{platform: "annto"\|"hengan"\|"konka", key, fresh?: bool}`。`fresh: true` 先清当前槽位浏览器缓存再开窗；若登录用户名与同平台其他槽位重复会自动拦截并保留窗口。前端轮询 `GET /api/v2/accounts` 读取 `loginState` / `loginMessage` |
| `POST /api/v2/accounts/rename` | 修改账号自定义备注名（如某某基地） | 入参：`{platform, key, remark}`（留空恢复默认名），持久化到 SQLite 账本，不影响底层账号 key 与路由 |
| `POST /api/v2/accounts/check` | 跨平台并行、同平台串行检测单个或全部 7 账号 | 入参：`{jobId?}`（全部 7 个）或 `{platform, key, jobId?}`（单个），支持按需 SSE 逐行回传最新账号状态 |
| `GET /api/v2/progress` | 查询当前运行中/最近任务进度快照（F5 刷新恢复用） | 查询参数：`?jobId=...` 或 `?scope=annto\|hengan\|konka\|accounts\|send` |
| `GET /api/v2/progress/stream` | **按需 SSE 实时流式进度接口** | `Content-Type: text/event-stream`，推送每步日志/百分比/耗时；任务完成后自动关闭连接 |
| `POST /api/v2/progress/cancel` | 随时安全中止正在运行的查询/检测任务 | 入参：`{jobId?, scope?}`，最快 0.15 秒内响应中止，已拉取缓存不丢失 |
| `POST /api/v2/clear-view` | 清空当前页面展示的查询结果缓存 | 入参：`{platforms: ["annto"\|"hengan"\|"konka"]}`，只清展示缓存，绝不删发送记录、Excel 与登录态 |
| `GET /api/v2/ledger/status` | 查询 SQLite 账本健康与备份列表 | 返回 `{ok, ledger: {corrupt, reason, dbPath, backups[], counts}}` |
| `POST /api/v2/ledger/backup` | 手动创建一份 SQLite 备份 | 返回最新 `ledger` 状态 |
| `POST /api/v2/ledger/restore` | **账本损坏后一键从备份恢复** | 入参：`{backup?: "文件名"}`（留空用最新 `.bak`），恢复 SQLite 并重建 JSON 镜像 |
| `POST /api/v2/ledger/baseline-init` | **切换初始化（只标已发，绝不发群）** | 入参：`{platforms: ["annto", "hengan"]}`，返回 `{markedAnnto, markedHengan, message}` |
| `POST /api/v2/ledger/resolve-uncertain` | 人工处置发送超时「结果不明」车辆 | 入参：`{action: "mark_sent"\|"allow_retry", platform, key, attemptId?}` |
| `POST /api/v2/ledger/export-bundle` | 打包跨电脑账本迁移 zip（不含密钥/Cookie） | 返回 `{ok, path, files[], size, message}` |
| `POST /api/v2/ledger/import-history` | 导入同事旧 `.cache` 目录或迁移 zip | 入参：`{sourcePath, dryRun?: bool}`，先传 `dryRun: true` 预检再正式导入 |
| `GET /api/v2/records` | 记录与 Excel 屏数据源 | 返回 `{exportDirs, exports[], attempts[]}` |
| `POST /api/v2/open-path` | 一键打开本机 Excel 文件或导出目录 | 入参：`{path, dirOnly?: bool}`（仅允许打开项目与导出目录内路径，越界返回 `403`） |
| `GET /api/v2/rules` | 获取自定义仓库简称规则表与内置统计 | 返回 `{custom[], builtinCounts{wuhu,hub,ac,bingxi}, builtinSample[]}` |
| `POST /api/v2/rules/preview` | 新增/编辑仓库规则前，预览会影响当前哪些车 | 入参：`{name, city, scope, any_kw, all_kw, recv_kw}`，返回 `{affectedCount, affected[]}` |
| `POST /api/v2/rules/save` | 保存自定义仓库简称规则（立即可用） | 入参同上（编辑传 `id`） |
| `POST /api/v2/rules/delete` | 删除自定义规则 | 入参：`{id}` |
| `POST /api/v2/rules/reload` | 热重载外部 `warehouse_rules.json` | 返回各表规则条数 |
| `POST /api/v2/sync-bg-state` | 把后台定时推送结果同步到手动展示视图 | 返回最新 `overview` |

---

## 二、分平台明细查询与配置接口（保留完全兼容）

- **安得**：
  - `GET /api/state`（返回最新安得明细，含每行的 `_accountId` / `_accountName`、`_ocrPlate`、`_held`、`_repost`、`_sendUncertain`、`dataComplete`、`accountErrors`）
  - `GET /api/meta`（已积累的服务平台列表）
  - `POST /api/export`（查询安得：`{start, end, includePending, sendToWecom: false, dispatchStatus[], siteCodes[], vehicleCards}`）
  - `GET /api/config` / `POST /api/config`（企微 BotID/Secret/Webhook、分群路由支持 `annto/hengan/konka`、定时推送、导出目录、`excludeSites`/`excelOnlySites`）
  - `POST /api/command`（企微口令模拟测试：`{text}`）
- **恒安**：
  - `GET /api/hengan/state`（返回 `summaryRows`、`compositionRows`、`customerRows`、`errors`、`stats`）
  - `POST /api/hengan/query`（`{start, end, bases: ["shandong","shangyu","wuhu"], force: true}`）
  - `POST /api/hengan/config`（恒安 14:00/22:00 定时配置）
- **康佳 / 新飞（第一阶段只读）**：
  - `GET /api/konka/state`（返回 `rows[]`、`results[]`、`complete`、`accounts[]`，每行带 `_account: "konka"|"xinfei"`、`_stage: "departed"|"confirm"`、`_note`）
  - `POST /api/konka/query`（`{start, end, accounts: ["konka","xinfei"]}`）
- **旧版对照页**：`GET /legacy`（备份自 v3.79 原页面）
