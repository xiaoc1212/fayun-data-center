# 发运操作台 · 前后端接口契约（供 UI 样式开发直连）

> **说明**：所有后端核心逻辑、SQLite 安全账本、五大防误发保护、7 账号独立 Edge 登录、可编辑仓库简称规则、跨机迁移均已实现并通过自动化测试。替换前端样式（仅改 `index.html` 与 `static/`）时，直接调用本契约接口即可，无需修改后端业务代码。

## 通用约定

- **监听地址**：`http://127.0.0.1:8765`（可用 `CONSOLE_PORT` 修改）
- **POST 安全请求头**：所有 `POST` 请求必须带上请求头 `X-Requested-With: dispatch-console` 与 `Content-Type: application/json;charset=UTF-8`，否则返回 `403`。
- **测试模式总闸**：默认 `testMode: true`，任何真实发送均会被 `wecom_bot.py` 在网络前拦截；仅当启动环境变量 `CONSOLE_LIVE=1` 时解除。
- **账本损坏自锁**：当 `ledger.corrupt === true` 时，所有发送与核对接口均返回 `409`（`ledgerCorrupt: true`），前端需展示顶部红字停发横幅并引导调用 `/api/v2/ledger/restore`。

---

## 一、工作台聚合接口（`/api/v2/*`，由 `workbench_api.py` 提供）

| 方法与路径 | 用途 | 核心入参 / 出参说明 |
| :--- | :--- | :--- |
| `GET /api/v2/overview` | 车辆及群发记录总览、需核对、账本状态、7 账号健康汇总、后台更新提醒 | 返回 `{ok, testMode, version, ledger, accounts[7], accountSummary, wecom, counts{ready,review,waiting,sent}, items[], platformMeta, uncertainAttempts[], units{annto[],hengan[],konka[]}, now}`。安得、恒安页面用 `units`，字段见第三节。每条 `item` 自带 `bucket`、`statusTag`、`canSend`、`defaultChecked`、`isResend`、`isHeld`、`isRepost`、`isUncertain`、`targetGroup`、`messageText`、`explain[{title,detail}]` |
| `GET /api/v2/annto-state` | 读取安得手动查询快照 | 优先使用手动查询，缺失时回退到最近结果，排除仅供自动归档的车辆。另返回 `supportsWorkspace`、`narrow`（按条件取的旧数据，不能预览）、`excelOnlyCount`、`pendingRows`（未发车单） |
| `GET /api/v2/policy` | 业务规则清单（只读） | 返回 `{ok, rules[{id,page,title,short,scope,why,tests[],params,card}], anntoAccounts[], driverSites[], excelOnlySites[]}`，参数取自程序常量和配置 |
| `POST /api/v2/driver-plate` | 校准清水司机的固定车牌，立即生效 | 传 `{site, driver, plate}`，写入 `driver_plate_fix.json`。中心、司机不在当前数据里或车牌格式不对时拒绝 |
| `POST /api/v2/export-selected` | 仅导出选定整车 | 传 `{platform, keys, revision}`，或安得 `{platform:"annto", scope:"excelOnly", revision}` 单独导出只进 Excel 的中心。可包含未发车单的键。返回 `{ok, path, fileName, count}`。前端在未勾选时传全部本地筛选结果的键。拒绝空集合、版本失效、找不到的车次及查询失败的旧数据。 |
| `POST /api/v2/send-preview` | **发送前核对（必经步骤）** | 入参：`{revision, items: [{platform:"annto"\|"hengan", key}], customMessages: {"annto::<key>": "手改文案"}}`。工作台单平台核对，拒绝失效快照和缺失车辆，康佳／新飞不支持发送；按目标企微群分组返回 `{groups[{groupName, chatId, routeWarn, cards[]}], summary{totalMessages, groupCount, resendCount, heldCount, uncertainCount, skippedKonka}}` 安得卡片的 `heldKeys` 列出合并后仍被扣留的车次键，`isUnverified` 表示装齐没有核实。芜湖清水一车里既有发过、又有没发过的 CP 时 `isResend` 为真；全车都发过、只因改车牌补发的为假。安得数据是按条件取的（`narrow`）时返回 `409` |
| `POST /api/v2/send-confirm` | 执行核对后的发送（群发或单聊发个人） | 入参：`{revision, ack, items: [{platform, keys[], primaryKey, text, chatId, isResend, earlyKeys[]}], personal: bool, personalTarget: string}`。测试模式返回 `403`。复核查询版本、车辆分组、扣留和结果不明状态，群发校验目标群及重发确认。安得人工提前发送须逐车选择并回传与当前 `heldKeys` 一致的 `earlyKeys` 和 `ack: true`。恒安不接受提前发送，结果不明的车仍禁止发送。发送归档沿用平台原规则，超时标 `uncertain`。 |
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
| `POST /api/v2/ledger/baseline-init` | **首次接管（只标已发，绝不发群）** | 入参：`{platforms: ["annto", "hengan"]}`，返回 `{markedAnnto, markedHengan, message}` |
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

## 二、分平台明细查询与配置接口

- 前端使用快照的 `revision` 做版本校验。旧快照回退到 `exportedAt` 或 `queriedAt`。该版本号用于识别查询内容更新，不能证明预览已经完成。
- 三个平台按所选来源请求。同一起止日期内（安得还要求 `paramExtra` 和 `includePending` 相同），只替换成功来源的行，成功返回空列表也会替换。失败来源保留旧行并标记 `_stale`，未查来源保留原更新时间。跨日期不混合，换日期后全部失败则保留上次快照。
- 查询后的 `GET /api/v2/annto-state`、`GET /api/hengan/state` 与 `GET /api/konka/state` 返回合并结果，含 `scopeResults`（各来源的 key、ok、updatedAt）、`coverageComplete`（全部来源是否成功覆盖）、`refreshedCount`（本次更新车次数）。安得和恒安查询直接返回合并快照。康佳／新飞查询响应只含本次请求结果，需重新读取 state。

- **安得**：
  - `GET /api/state`（返回最新安得明细，含每行的 `_accountId` / `_accountName`、`_ocrPlate`、`_held`、`_repost`、`_sendUncertain`、`dataComplete`、`accountErrors`）
  - `GET /api/meta`（已积累的服务平台列表）
  - `POST /api/export` 查询安得，工作台传 `{workspace: true, start, end, accounts, force, jobId}`，取全部状态的单据；`workspace` 与 `dispatchStatus`、`siteCodes`、`vehicleCards` 同传会被拒绝。旧版页面仍可传 `{start, end, accounts, includePending, sendToWecom: false, dispatchStatus[], siteCodes[], vehicleCards}`。账号列表用 `["main"]`、`["zhilian"]` 或 `[]`（全部启用账号）。省略 accounts 保留旧版路径。分账号查询也限制 CP 明细、齐套回查和司机历史。
  - `GET /api/v2/annto-state` 返回 `supportsAccountQuery: true` 表示后端支持分账号查询。页面拿到的快照不含仅入 Excel 的行。单账号查询成功可以预览该账号车辆，覆盖不全时禁止切换初始化。原车次含多账号单据或跨账号出现重复 CP 时，需全账号重新查询。
  - `GET /api/config` / `POST /api/config`（企微 BotID/Secret/Webhook、分群路由支持 `annto/hengan/konka`、定时推送、导出目录、`excludeSites`/`excelOnlySites`）
  - `POST /api/command`（企微口令模拟测试：`{text}`）
- **恒安**：
  - `GET /api/hengan/state`（返回 `summaryRows`、`compositionRows`、`customerRows`、`errors`、`stats`）
  - `POST /api/hengan/query`（`{start, end, bases: ["shandong","shangyu","wuhu"], force: true}`）
  - `POST /api/hengan/config`（恒安定时配置：`dailyPush.times` 必须正好两个，最晚 `23:54`，否则拒绝。`GET` 的 `config.dailyPush` 带 `latest` 和 `timesWarning`）
- **敏思达（康佳 / 新飞，只读）**：
  - `GET /api/konka/state`（返回 `rows[]`、`results[]`、`complete`、`accounts[]`。`rows` 仍是一个账号一张配载单；合好的车和待发计划在 `overview.units.konka`）
  - `POST /api/konka/confirm`（`{key, departed: true|false}`，只有新飞的车人工确认或撤销发车。只记在本机，不写敏思达；状态对不上返回 `409`）
  - `POST /api/konka/query`（`{start, end, accounts: ["konka","xinfei"]}`）
- **旧版对照页**：`GET /legacy`（备份自 v3.79 原页面）

---

## 三、`overview.units`：一行一条消息

普通中心一趟一个，芜湖清水一个司机一个，恒安一趟一个；敏思达发运记录一车一个，待发计划一个区县一个。前端只展示，不自己推断能不能发。

| 字段 | 含义 |
| :--- | :--- |
| `id`、`keys[]`、`pendingKeys[]` | 勾选用的编号；预览、发送、导出要传的车次键；未发车单的键（只能导出） |
| `page`、`kind` | `normal` / `qingshui` / `hengan` / `plan` / `records`；`car` / `pending` / `truck` / `trip` / `mixed`（康佳新飞同车）/ `plan` |
| `code`、`label`、`reason` | 结论代码、显示文字、原因。代码有 `ready`、`repost`、`held`、`unverified`、`mixed`、`uncertain`、`sent`、`pending`，`stale`（上次获取失败的旧数据）、`corrupt`（发送记录异常），恒安另有 `before14`、`departure`、`wait22`、`expired`；敏思达有 `departed`、`departure`、`confirm`、`unmatched`、`pending`、`stale` |
| `canSend`、`canExport`、`defaultChecked` | 能不能发、能不能导出、获取后是否默认勾选 |
| `ack` | 进预览前要人工确认的类型：`early`（未齐套或未核实）、`resend`（重发或含旧单）、空 |
| `plate`、`plateSource`、`transitPlate`、`fixedPlate` | 写进群消息的车牌、车牌依据、在途车牌、固定车牌。车牌依据：清水是 `拍照识别` / `固定车牌` / `近30天常用` / `最大一单`，普通中心是 `拍照识别` 或 `平台登记` |
| `readyCount`、`totalCount`、`pendingList[]` | 已发车几张、共几张、差哪几张 |
| `amount` | 恒安、敏思达的数量依据：`全部实装` / `部分实装` / `暂用开单` |
| `lines[]` | 每张单：`cp`、`status`、`ready`、`time`、`qty`、`volume`、`counted`（是否计入合计）、`sentAt` 等 |
| `checks[]` | 逐条判定：`rule`（对应规则清单的 id）、`state`（`ok` / `no` / `warn`）、`title`、`detail` |
| `plateDiff`、`driverDiff`、`suspect`、`manualDeparted` | 敏思达：两个账号填的车牌不同、司机不同、疑似同车但没有自动合并、人工确认过发车 |
| `manual`、`refetch`、`partial` | 恒安：为什么要人工发；过了 14:00 要重新获取；只走了一部分 |
