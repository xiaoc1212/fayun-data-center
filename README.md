# 发运操作台

安得、恒安、敏思达（康佳 / 新飞，只读）发运数据的查询、按车汇总、防误发核对、企业微信群推送和本地 Excel 归档。

以同事的 v3.79（2026-12-25，恒安模块 h1.18）脱敏包为业务基线。已有用例覆盖的业务口径由 `tests/test_baseline.py` 与 `tests/golden/v3.79.json` 逐字对照，并完成了 SQLite 安全账本、五大防误发修复、7 账号统一独立 Edge 登录、仓库简称外置数据表、跨电脑数据分离与迁移工具等工程重构。

## 现在是测试模式

默认不连接企业微信、不发任何消息、不运行定时推送、不自动拉起守护，也不会自动刷新登录。页面上的开关和 `config.json` 都不能解除。

只有启动前设置环境变量 `CONSOLE_LIVE=1` 才是正式模式。**同一时间只能有一台电脑负责正式发送**。在正式切换接管前，请先执行「导入同事历史」或「首次接管」，否则新电脑会把已经发过的车再发一遍。

## 日常操作

1. **① 获取数据**：选日期，勾要更新的账号或基地，点蓝色按钮。安得默认近 3 天，只按账号和日期取全部单据，不能按状态联网取数，否则整车会缺单。没勾的账号或基地保留上次结果；获取失败时旧车次保留但锁定。
2. **安得分两页**：普通中心一行一趟；芜湖清水一行一个司机，下面挂 CP。取一次数两页一起更新，勾选共用。佛山只进 Excel，在规则区单独导出。
3. **② 筛选查看**：固定三行，只改显示，不联网，也不影响齐套判断。每个筛选项在表格里都能看到同样的字。搜索框可一次粘贴多个单号。改筛选不会清空勾选；被筛掉的车不会导出或发送，绿色栏可一键取消。
4. **③ 使用**：获取后默认勾选可发的新车。「导出 Excel」导出勾选的车，没勾时导出当前筛选结果，不会标记已发送。「群发预览」把两个分页勾的车一起按群核对。
5. **点一行看详情**：右侧显示群消息和逐条判定，↑ ↓ 切换，Esc 关闭。窗口 1840 以上默认带出第一辆；再窄先显示完整表格，点一行才打开。表格里过长的地址用省略号，完整地址在这里看。未齐套、齐套未核实、新旧单混装的车，要在这里人工确认才能进预览，预览时再确认一次。清水的固定车牌也在这里改。
6. **恒安**：14:00 前一律等待，之后有实际发车时间才能发，22:00 补查一次。固定一天推两次，第二次之后才发车的，页面提示要人工发。
7. **敏思达分两页**：待发计划把康佳、新飞还没排车的货按区县放一行，可导出排车表；发运记录把两个账号同车的货合成一车，按康佳单的装车完成时间算发车。只有新飞的车点开详情人工确认。两页分开勾选和导出，目前只能预览，不能发群。
8. 完整规则在左侧「业务规则」，内容来自程序实际配置。测试模式只能预览。

## 跨电脑安装与运行

1. 安装 Python 3.10 或以上，双击 `安装依赖.bat`（自动建 `.venv`、安装 `requirements.txt` 并跑安全自检）；
2. 双击 `启动操作台.bat`，页面地址 http://127.0.0.1:8765 （旧版对照页 http://127.0.0.1:8765/legacy ），关闭黑色窗口即停止。

| 设置 | 默认 | 用环境变量改 |
|---|---|---|
| 数据目录（与程序分离） | 程序根目录 | `CONSOLE_DATA_DIR`（设置后 `.cache/`、`profiles/`、`config.json`、`cookies*.json`、`accounts.json`、`导出/` 全部独立存放，升级覆盖程序不丢数据） |
| 依赖目录 | `.venv` / 系统 Python / `pylibs\` | `CONSOLE_PYLIBS` |
| Excel 目录 | `<数据目录>\导出\`，恒安在 `导出\恒安\` | `CONSOLE_EXPORT_DIR`，或 `config.json` 的 `localExportDir` |
| 端口 | 8765 | `CONSOLE_PORT` |

### 跨电脑迁移与导入同事旧发送历史
- **打包迁移包**：双击 `打包迁移包.bat` 或运行 `python ledger_migration.py export`（仅打包发送账本、司机固定车号和仓库简称规则，**绝不含密码、Cookie、Token 或企微密钥**）。
- **导入同事旧 `.cache` 或迁移包**：
  ```
  python ledger_migration.py import <同事.cache目录或迁移zip> --dry-run
  python ledger_migration.py import <同事.cache目录或迁移zip>
  ```
  导入前自动给本机账本做备份，采用无损合并写入 SQLite 与镜像 JSON；导入后已发过的车直接保持「已发送」。

## 测试

```
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试自带配置（`tests/sandbox.py`），不读写本机的 `config.json`、`.cache` 和登录信息。想看页面可以运行 `python tests/demo_server.py`，用虚构数据在 8766 端口打开。

- `tests/test_baseline.py`：把同一套虚构订单喂给安得与恒安，逐字对照 `tests/golden/v3.79.json` 的群消息、去重记录、Excel 和 106 条仓库简称，确保业务口径零回退。
- `tests/test_konka.py`：康佳 / 新飞双账号隔离、归日、装车量、缺数据报错与防登错账号测试。
- `tests/test_konka_board.py`：同车合并（省字写错、司机不同、疑似同车、两趟）、取消行、实装数量、待发计划和排车导出。
- `tests/test_scoped_workspace.py` 覆盖单基地查询、空结果、跨日期、任务隔离、失败保留、导出范围及发送前复核。
- `tests/test_annto_workspace.py` 覆盖安得账号隔离、同车分趟、失败恢复、人工提前发送核对及佛山归档数据保留。
- `tests/test_annto_login.py`：安得登录过期或失效时报「需登录」，不当成没有单。
- `tests/test_mixed_orders.py`：芜湖清水发过的 CP 混进新单先拦下，改车牌补发不受影响。
- `tests/test_real_check.py`：真实数据核对工具不登录、不写主目录、比对结论正确。
- `tests/test_full_fetch.py`、`tests/test_verdicts.py`：取全单据、装齐回查失败先扣住、每辆车能不能发、恒安时间门槛。
- `tests/test_policy_catalog.py`：页面上的规则说明与程序参数一致，每条规则都有测试守着。
- `tests/test_view_model.py`：前端筛选和勾选计算（需要 node，没有时跳过）。
- `tests/test_safety.py`：测试模式发送总闸 + 仓库隐私/密钥/硬编码扫描。
- `tests/test_workbench_safety.py`：SQLite 账本截断/二进制损坏自锁与备份恢复、副账号智链掉线改发「本轮数据不完整」、恒安空回执独立判定、发送超时「结果不明」自动停发、企微手机端防吞换行、首次接管、自定义仓库规则、越界路径拦截。
- `tests/test_page_layout.py`：用本机 Edge 或 Chrome 无界面打开三张主表，在 1366、1440、1920、2560 下检查列顺序一致、没有截断和横向滚动、筛选用词与表格一致、没有旧叫法（没有浏览器时跳过）。单独运行并截图：`python tests/page_check.py --shots 目录`。
- `tests/test_migration.py`：`CONSOLE_DATA_DIR` 数据目录分离、同事旧 `.cache` 导入验收、迁移包零密钥校验。

## 架构分层与目录文件

| 分层 | 文件 | 说明 |
|---|---|---|
| **平台接入层** | `annto_client.py`、`hengan_accounts.py`、`hengan_console.py`、`konka_accounts.py`、`konka_console.py`、`konka_units.py`、`query_scope.py` | 7 账号统一使用各自独立的 Edge 目录（`profiles/`）登录保活，只调官方网页接口，互不串号 |
| **业务规则层** | `policy_catalog.py`、`verdicts.py`、`warehouse_rules.json`、`warehouse_rules.py`、`format_utils.py` | 规则清单、逐车判定；106 条内置仓库简称外置为可编辑 JSON（支持热重载 + SQLite 自定义优先规则）与通用格式化 |
| **安全账本与迁移层** | `ledger_db.py`、`ledger_migration.py` | SQLite WAL 单文件账本、滚动备份、损坏自锁停发与一键恢复、超时「结果不明」追踪、跨机迁移 |
| **导出与企微层** | `excel_exporter.py`、`manual_export.py`、`wecom_bot.py`、`wecom_commands.py` | 手动按车导出与发送后自动归档、企微长连接/Webhook 发送（带手机端防吞换行硬保护）、口令解析 |
| **Web 与契约层** | `server.py`、`workbench_api.py`、`docs/API_CONTRACT.md` | HTTP 主服务与 `/api/v2/*` 聚合接口（替换前端 UI 样式直接对照 `docs/API_CONTRACT.md` 接入） |
| **前端与运维层** | `index.html`、`static/`（`view_model.js` 计算、`board.js` 骨架、`page_*.js` 各页、`workbench.js` 其余）、`legacy.html`、`runtime_env.py`、`guardian*.py`、`*.bat` | 操作台页面、旧版对照页、开机自启与一键环境安装脚本 |

项目全局总结、演进心路与交接指南见 `docs/交接报告.md`；本轮界面与规则重构明细见 `docs/交接报告_claude.md`。用真实数据和 v3.79 逐车比对：双击 `真实数据核对.bat`，说明在交接报告第 11 节。

## 不入库的内容

`config.json`（企业微信密钥）、`cookies*.json`、`accounts.json`、`konka_accounts.json`、`profiles/`（浏览器登录态）、`.cache/`（SQLite 账本、备份与日志）、`导出/`、`.venv/`。已全部写入 `.gitignore`。
