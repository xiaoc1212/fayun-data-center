# 发运操作台

安得、恒安、康佳 / 新飞（第一阶段只读）发运数据的查询、按车汇总、防误发核对、企业微信群推送和本地 Excel 归档。

以同事的 v3.79（2026-12-25，恒安模块 h1.18）脱敏包为业务基线。已有用例覆盖的业务口径由 `tests/test_baseline.py` 与 `tests/golden/v3.79.json` 逐字对照，并完成了 SQLite 安全账本、五大防误发修复、7 账号统一独立 Edge 登录、仓库简称外置数据表、跨电脑数据分离与迁移工具等工程重构。

## 现在是测试模式

默认不连接企业微信、不发任何消息、不运行定时推送、不自动拉起守护，也不会自动刷新登录。页面上的开关和 `config.json` 都不能解除。

只有启动前设置环境变量 `CONSOLE_LIVE=1` 才是正式模式。**同一时间只能有一台电脑负责正式发送**。在正式切换接管前，请先执行「导入同事历史」或「切换初始化」，否则新电脑会把已经发过的车再发一遍。

## 日常操作

1. 选择日期和联网范围。安得可选青佳、智链，恒安可选山东、上虞、芜湖，敏思达可选康佳、新飞。切换范围会展示已有结果，点「联网查询」才会更新所选账号或基地。安得默认查「在途」，展开可更改状态、服务平台、车牌和批量单号。
2. 同一日期范围内保留其他账号或基地。安得还需保持其余联网条件一致。成功返回零辆会清空该来源，失败时保留并锁定旧车次。各来源的更新时间分别显示。
3. 在「本地筛选」中按仓库、平台原始物流状态、车牌、电话、司机、客户、地址或单号查找。可一次粘贴多个单号，命中任一项即可。敏思达可查运输单和运单，装车情况按装车记录和数量判断。安得、恒安的群发记录来自本机账本，在途和已发送是两件事。
4. 安得、恒安查询后默认勾选可发的新车。可单选、全选本页或全选筛选结果。「导出 Excel」优先导出勾选的整车，取消选择后可导出全部筛选结果。手动导出不标记已发送。安得、恒安导出汇总和明细，康佳／新飞导出一张汇总表。
5. 点车牌可编辑消息，点「群发预览」按目标群核对 Markdown，留意芜湖清水同司机合并带出的其他单据。安得未齐套车辆需点击车牌单独选择提前发，并在预览再次确认。恒安仍需实际发车并满足发送时段。康佳／新飞只查数和导出。测试模式只能预览。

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

- `tests/test_baseline.py`：把同一套虚构订单喂给安得与恒安，逐字对照 `tests/golden/v3.79.json` 的群消息、去重记录、Excel 和 106 条仓库简称，确保业务口径零回退。
- `tests/test_konka.py`：康佳 / 新飞双账号隔离、归日、装车量、缺数据报错与防登错账号测试。
- `tests/test_scoped_workspace.py` 覆盖单基地查询、空结果、跨日期、任务隔离、失败保留、导出范围及发送前复核。
- `tests/test_annto_workspace.py` 覆盖安得账号隔离、同车分趟、失败恢复、人工提前发送核对及佛山归档数据保留。
- `tests/test_safety.py`：测试模式发送总闸 + 仓库隐私/密钥/硬编码扫描。
- `tests/test_workbench_safety.py`：SQLite 账本截断/二进制损坏自锁与备份恢复、副账号智链掉线改发「本轮数据不完整」、恒安空回执独立判定、发送超时「结果不明」自动停发、企微手机端防吞换行、切换初始化、自定义仓库规则、越界路径拦截。
- `tests/test_migration.py`：`CONSOLE_DATA_DIR` 数据目录分离、同事旧 `.cache` 导入验收、迁移包零密钥校验。

## 架构分层与目录文件

| 分层 | 文件 | 说明 |
|---|---|---|
| **平台接入层** | `annto_client.py`、`hengan_accounts.py`、`hengan_console.py`、`konka_accounts.py`、`konka_console.py`、`query_scope.py` | 7 账号统一使用各自独立的 Edge 目录（`profiles/`）登录保活，只调官方网页接口，互不串号 |
| **业务规则层** | `warehouse_rules.json`、`warehouse_rules.py`、`format_utils.py` | 106 条内置仓库简称外置为可编辑 JSON（支持热重载 + SQLite 自定义优先规则）与通用格式化 |
| **安全账本与迁移层** | `ledger_db.py`、`ledger_migration.py` | SQLite WAL 单文件账本、滚动备份、损坏自锁停发与一键恢复、超时「结果不明」追踪、跨机迁移 |
| **导出与企微层** | `excel_exporter.py`、`manual_export.py`、`wecom_bot.py`、`wecom_commands.py` | 手动按车导出与发送后自动归档、企微长连接/Webhook 发送（带手机端防吞换行硬保护）、口令解析 |
| **Web 与契约层** | `server.py`、`workbench_api.py`、`docs/API_CONTRACT.md` | HTTP 主服务与 `/api/v2/*` 聚合接口（替换前端 UI 样式直接对照 `docs/API_CONTRACT.md` 接入） |
| **前端与运维层** | `index.html`、`static/`、`legacy.html`、`runtime_env.py`、`guardian*.py`、`*.bat` | 操作台页面、旧版对照页、开机自启与一键环境安装脚本 |

## 不入库的内容

`config.json`（企业微信密钥）、`cookies*.json`、`accounts.json`、`konka_accounts.json`、`profiles/`（浏览器登录态）、`.cache/`（SQLite 账本、备份与日志）、`导出/`、`.venv/`。已全部写入 `.gitignore`。
