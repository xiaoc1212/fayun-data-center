# -*- coding: utf-8 -*-
"""发运数据导出操作台 v2（常驻服务）

- 数据获取：Python 直连安得「发车单查询」接口（Cookie 鉴权，不依赖浏览器模拟点击）
- 企业微信联动：
  * 智能机器人长连接（WebSocket）：群聊 @机器人 发送口令（如「导出」=当天最新、「导出2天」=近2天内在途）触发导出，每车发一条信息（无统计合计），没有未发送过的新车时只回「无新发货信息」
  * 群机器人 Webhook：备用推送通道（同样每车一条信息；Excel 表格只存本地，不发群）
- 去重：.cache/sent_history.json 记录每车/每 CP 的已保存与已发送状态；重复导出默认只发未发送的新车，Excel 只写新增行
- 常驻运行：心跳/重连、登录凭据定时探测与刷新、每日定时推送
"""
import csv
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
import zipfile
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import runtime_env
from progress_bus import PROGRESS, JobCancelledError

runtime_env.add_libs_path()

BASE_DIR = runtime_env.BASE_DIR
DATA_DIR = runtime_env.DATA_DIR
OUTPUT_DIR = os.path.dirname(BASE_DIR)
CACHE_DIR = runtime_env.CACHE_DIR
STATE_PATH = os.path.join(CACHE_DIR, "last_state.json")
HISTORY_PATH = os.path.join(CACHE_DIR, "sent_history.json")
HISTORY_LOCK = threading.Lock()
SEND_LOCK = threading.Lock()
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(CACHE_DIR, "service.log")
INDEX_PATH = os.path.join(BASE_DIR, "index.html")
ANTO_ITEMS_PATH = os.path.join(CACHE_DIR, "anto_items.json")
# v3.66：CP 在途车牌快照（首次发群时锁定；之后上游被改回占位车牌也不再跟着变）
PLATE_SNAPSHOT_PATH = os.path.join(CACHE_DIR, "cp_plate_snapshot.json")

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from annto_client import (AnntoClient, AnntoError, refresh_cookies_via_ego, find_ego,
                          AnntoAccountPool, DEFAULT_ACCOUNT_SPECS, normalize_account_specs)
from wecom_bot import (WeComService, WeComError, WeComTimeoutError,
                       webhook_send_markdown, webhook_send_file, webhook_key)
from ledger_db import LedgerDB, LedgerCorruptError
from query_scope import annto_request, annto_selection, merge_annto

try:  # Excel 导出（需要 openpyxl，见 requirements.txt）
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    HAS_XLSX = True
except Exception:
    HAS_XLSX = False

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
VERSION = "3.79"

# 恒安业务（恒快发 TMS 三基地）：独立模块，与安得共用同一个操作台/企微机器人，互不影响
try:
    import hengan_console as HENGAN_CONSOLE
    _HENGAN_IMPORT_ERR = ""
except Exception as _hg_exc:  # 模块缺失时安得功能照常运行
    HENGAN_CONSOLE = None
    _HENGAN_IMPORT_ERR = str(_hg_exc)

# 全新十屏工作台独立接口模块（/api/v2/*）
try:
    import workbench_api as WORKBENCH_API
    _WORKBENCH_IMPORT_ERR = ""
except Exception as _wb_exc:
    WORKBENCH_API = None
    _WORKBENCH_IMPORT_ERR = str(_wb_exc)

# 敏思达（康佳 / 新飞）：同一平台的两个账号，目前只能预览和导出，不发送
try:
    import konka_console as KONKA_CONSOLE
    _KONKA_IMPORT_ERR = ""
except Exception as _kk_exc:
    KONKA_CONSOLE = None
    _KONKA_IMPORT_ERR = str(_kk_exc)
CARRIER_CODE = "HC000870"
EXPORT_DIR = os.path.join(CACHE_DIR, "exports")
META_PATH = os.path.join(CACHE_DIR, "meta.json")
CONSOLE_STATE_PATH = os.path.join(CACHE_DIR, "console_state.json")
DEFAULT_LOCAL_EXPORT_DIR = runtime_env.EXPORT_DIR

LEDGER = LedgerDB(CACHE_DIR)
if HENGAN_CONSOLE is not None and hasattr(HENGAN_CONSOLE, "set_ledger"):
    HENGAN_CONSOLE.set_ledger(LEDGER)
if KONKA_CONSOLE is not None and hasattr(KONKA_CONSOLE, "set_ledger"):
    KONKA_CONSOLE.set_ledger(LEDGER)


def _ledger_mirrors():
    mirrors = [("annto", HISTORY_PATH, "vehicles")]
    if HENGAN_CONSOLE is not None and getattr(HENGAN_CONSOLE, "HISTORY_PATH", None):
        mirrors.append(("hengan", HENGAN_CONSOLE.HISTORY_PATH, "rows"))
    if KONKA_CONSOLE is not None and getattr(KONKA_CONSOLE, "HISTORY_PATH", None):
        mirrors.append(("konka", KONKA_CONSOLE.HISTORY_PATH, "rows"))
    return mirrors


def _is_timeout_error(exc):
    if isinstance(exc, (WeComTimeoutError, TimeoutError)):
        return True
    s = str(exc or "").lower()
    return ("timeout" in s) or ("timed out" in s) or ("超时" in s)

STATUS_MAP = {"10": "待到车", "20": "待装车", "40": "在途", "50": "抵达", "60": "待签收", "100": "完成"}
STATUS_ORDER = ["待到车", "待装车", "在途", "抵达", "待签收", "完成"]
BATCH_KEY_LABELS = {
    "dispatchNoList": "发车单号",
    "taskNoList": "运输单号",
    "netDispatchNoList": "网络调车单号",
    "orderNoList": "物流订单号",
    "dispatchNoMappingList": "发货单号",
    "contractNoList": "合同编号",
    "pzOrderNoList": "配载单号",
}
TIME_PARAM_PAIRS = {
    "depart": ("bcDepartTimeStart", "bcDepartTimeEnd", "发车时间"),
    "arrive": ("arrivalTimeStart", "arrivalTimeEnd", "抵达时间"),
}
COLUMNS = ["日期", "服务平台", "车牌号", "司机名字", "电话", "台数", "体积", "毛重", "cp单号", "收货地址"]
SEND_FILE_LABELS = {"zip": "ZIP 压缩包（含汇总+明细）", "summary": "按车汇总 CSV", "detail": "按车明细 CSV"}

# 导出日期按「确认时间」筛选：以该车（该趟）最后一张 CP 单的确认/发车时间为准；
# 因订单创建时间可能早于确认时间，查询时按创建时间向前多取这么多天再本地按确认时间过滤
# v3.16：回看窗口由 30 天缩短为 7 天（30 天取数范围过大、耗时明显变长且易带出过旧单据）
CONFIRM_LOOKBACK_DAYS = 7

DEFAULT_CONFIG = {
    "port": DEFAULT_PORT,
    "localExportDir": DEFAULT_LOCAL_EXPORT_DIR,
    # 后端统一排除的服务平台（名称或编码均可）：不参与汇总、Excel、群消息，也不进入筛选项
    "excludeSites": [],
    # v3.23：只写入本地 Excel、不在操作台展示也不发群的平台（如佛山基干中心：仅供导入公司物流平台）
    "excelOnlySites": [],
    # 自动发送（定时推送、企微口令、默认勾选）时跳过的服务平台；v3.20 起清空：芜湖清水基干中心与其他基地一样默认选中、一起自动发送
    "autoSendExcludeSites": [],
    # 群消息「按司机合并、车牌取体积最大一单」规则适用的服务平台（仅影响发到企业微信群的文字，Excel/明细不变）
    "driverPlateSites": ["芜湖清水基干中心"],
    # True：Excel/TXT 只保存已有发车时间的车（待到车/待装车等未发车的不落盘，发车后自动保存）
    "excelOnlyDispatched": True,
    "wecom": {
        "botId": "",
        "secret": "",
        "webhookUrl": "",
        "defaultGroupChatId": "",
        "defaultGroupName": "",
        "lastGroupChatId": "",
        "lastGroupAt": "",
        "allowedUserIds": [],
        "sendFiles": ["zip"],
        # v3.41 分群推送：按「平台 + 服务平台关键词」把发货信息发到不同的企业微信群；
        # sites 为空或 ["*"] 表示该平台全部；isDefault=True 的规则兜底接收未被前面规则匹配的服务平台。
        # chatId 为空表示尚未绑定群（在目标群里 @机器人 发送「绑定 群名称」即可自动填入；未绑定分群的车辆暂不发送）。
        "routes": [
            {"groupName": "恒安测试", "platform": "hengan", "sites": ["*"], "chatId": "", "isDefault": False},
            {"groupName": "无锡测试", "platform": "annto", "sites": ["无锡"], "chatId": "", "isDefault": False},
            {"groupName": "芜湖合肥测试", "platform": "annto", "sites": ["芜湖", "合肥", "滁州"], "chatId": "", "isDefault": True},
            {"groupName": "武汉测试", "platform": "annto", "sites": ["武汉", "重庆"], "chatId": "", "isDefault": False},
            {"groupName": "敏思达测试", "platform": "konka", "sites": ["*"], "chatId": "", "isDefault": False},
        ],
        # 机器人收到过消息的群（chatid → 最近消息/群别名），供操作台选择绑定
        "knownGroups": {},
        # v3.54 机器人收到过消息的个人单聊会话（chatid → userid/最近消息），供操作台「发送到个人」使用
        "knownUsers": {},
    },
    # 定时推送：mode=interval 按间隔（默认每 60 分钟）推送；mode=daily 每天 time 定时推送
    # range 默认近 3 天：芜湖清水一车货可能装 2~3 天，只查一天会把同一车拆散，也会漏跨零点确认的车
    "dailyPush": {"enabled": False, "mode": "interval", "intervalMinutes": 60, "time": "08:30",
                  "range": "last3d", "includePending": True, "statusCodes": [],
                  "notifyWhenEmpty": True},
    "cookie": {"refreshEveryHours": 4, "probeEveryMinutes": 30},
    # v3.47 多账号：每个账号独立 Cookie 文件 + 负责的承运商编码（查询时逐个账号取数并合并，互不覆盖凭据）
    "accounts": [dict(x) for x in DEFAULT_ACCOUNT_SPECS],
}

START_TIME = time.time()
EXPORT_LOCK = threading.Lock()
EXPORT_CACHE_SECONDS = 60                 # 同一条件手动查询 60 秒内复用本地缓存，不再请求安得接口
_EXPORT_CACHE = {"key": None, "ts": 0.0, "state": None}
_EXPORT_CACHE_LOCK = threading.Lock()


def export_cache_get(key):
    """命中 60 秒内的同条件手动查询缓存则返回状态副本，否则 None。"""
    with _EXPORT_CACHE_LOCK:
        if _EXPORT_CACHE.get("state") is not None and _EXPORT_CACHE.get("key") == key \
                and time.time() - float(_EXPORT_CACHE.get("ts") or 0) <= EXPORT_CACHE_SECONDS:
            st = dict(_EXPORT_CACHE["state"])
            st["cached"] = True
            st["cachedAgeSec"] = round(time.time() - float(_EXPORT_CACHE.get("ts") or 0), 1)
            return st
    return None


def export_cache_put(key, state):
    payload = dict(state)
    payload.pop("wecom", None)
    with _EXPORT_CACHE_LOCK:
        _EXPORT_CACHE.update(key=key, ts=time.time(), state=payload)


def export_cache_clear():
    with _EXPORT_CACHE_LOCK:
        _EXPORT_CACHE.update(key=None, ts=0.0, state=None)
CONFIG_LOCK = threading.RLock()
COOKIE_OP_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
RUNTIME_LOCK = threading.RLock()

RUNTIME = {
    "cookieValid": None,
    "cookieMessage": "",
    "cookieCheckedAt": "",
    "cookieCheckedTs": 0,
    "cookieRefreshedAt": "",
    "cookieRefreshedTs": time.time(),
    "lastWecomResult": None,
    "lastCommand": None,
    "lastCommandAt": "",
    "lastDailyPushDate": "",
    "lastIntervalPushTs": 0.0,
    "lastPushAt": "",
    "lastPushResult": None,
    "lastAlertTs": 0,
}


class BusyError(Exception):
    pass


# ---------------- 配置 ----------------

def _deep_merge(base, patch):
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            cfg = _deep_merge(cfg, data)
        except Exception:
            pass
    else:
        save_config(cfg)
    cfg["accounts"] = normalize_account_specs(cfg.get("accounts"))
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


CONFIG = load_config()

# ---------------- 筛选项元数据（服务平台 / 分公司选项从查询结果自动积累） ----------------

META_LOCK = threading.RLock()
META = {"sites": [], "companies": []}


def _site_excluded_entry(name, code):
    """该服务平台是否属于「不在操作台展示」的配置：config.excludeSites（彻底排除：不查询不保存不发送）
    或 config.excelOnlySites（v3.23：只写入本地 Excel，不在操作台展示也不发群）。
    注意：load_meta 在 CONFIG 初始化前就会调用，这里直接读 globals 里的 CONFIG 并容错；
    load_meta() 也在 clean() 定义之前执行，不能用 clean()。"""
    cfg = globals().get("CONFIG") or {}
    ex = [str(s).strip() for s in (cfg.get("excludeSites") or []) if str(s).strip()]
    ex += [str(s).strip() for s in (cfg.get("excelOnlySites") or []) if str(s).strip()]
    if not ex:
        return False
    n, c = str(name or "").strip(), str(code or "").strip()
    return any(e == n or e == c or (n and e in n) for e in ex)


def load_meta():
    global META
    data = {"sites": [], "companies": []}
    if os.path.exists(META_PATH):
        try:
            with open(META_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            all_sites = [x for x in (raw.get("sites") or []) if x.get("code") and x.get("name")]
            data["sites"] = [x for x in all_sites
                             if not _site_excluded_entry(x.get("name"), x.get("code"))]
            pruned = len(all_sites) - len(data["sites"])
            data["companies"] = [x for x in (raw.get("companies") or []) if x.get("code") and x.get("name")]
        except Exception:
            pruned = 0
    else:
        pruned = 0
    with META_LOCK:
        META = data
    if pruned:
        save_meta()  # 把已排除平台从 meta.json 缓存里也清掉


def save_meta():
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with META_LOCK:
            data = {"sites": list(META["sites"]), "companies": list(META["companies"])}
        tmp = META_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, META_PATH)
    except Exception:
        pass


def update_meta_from_rows(raw_rows):
    """从接口返回记录中收集服务平台 / 分公司（编码+名称），供筛选下拉使用。"""
    if not raw_rows:
        return
    changed = False
    with META_LOCK:
        site_map = {x["code"]: x["name"] for x in META["sites"]}
        comp_map = {x["code"]: x["name"] for x in META["companies"]}
        for r in raw_rows:
            sc, sn = clean(r.get("siteCode")), clean(r.get("siteName"))
            if sc and sn and _site_excluded_entry(sn, sc):
                continue  # v3.21：被排除的平台不进入筛选项元数据
            if sc and sn and site_map.get(sc) != sn:
                site_map[sc] = sn
                changed = True
            cc, cn = clean(r.get("companyCode")), clean(r.get("companyName"))
            if cc and cn and comp_map.get(cc) != cn:
                comp_map[cc] = cn
                changed = True
        if changed:
            META["sites"] = [{"code": k, "name": v} for k, v in sorted(site_map.items(), key=lambda kv: kv[1])]
            META["companies"] = [{"code": k, "name": v} for k, v in sorted(comp_map.items(), key=lambda kv: kv[1])]
    if changed:
        save_meta()


def excluded_sites():
    """后端统一排除的服务平台（config.json 的 excludeSites，名称或编码均可）。"""
    with CONFIG_LOCK:
        return [str(s).strip() for s in (CONFIG.get("excludeSites") or []) if str(s).strip()]


def apply_site_exclusions(raw_rows):
    """过滤掉 config.excludeSites 里的服务平台记录；返回 (保留的订单, 被排除的订单数)。"""
    ex = excluded_sites()
    if not ex or not raw_rows:
        return list(raw_rows or []), 0
    out = []
    dropped = 0
    for r in raw_rows:
        sn = clean(r.get("siteName"))
        sc = clean(r.get("siteCode"))
        if any(e == sn or e == sc or (sn and e in sn) for e in ex):
            dropped += 1
            continue
        out.append(r)
    return out, dropped


def excel_only_sites():
    """只写入本地 Excel、不在操作台展示也不发群的平台（config.excelOnlySites，名称或编码）。"""
    with CONFIG_LOCK:
        return [str(s).strip() for s in (CONFIG.get("excelOnlySites") or []) if str(s).strip()]


def site_excel_only(name, code):
    ex = excel_only_sites()
    if not ex:
        return False
    n, c = clean(name), clean(code)
    return any(e == n or e == c or (n and e in n) for e in ex)


def split_excel_only_rows(raw_rows):
    """把「只入 Excel」平台的记录从查询结果里拆出来；返回 (操作台/发送用记录, 仅入 Excel 记录)。"""
    main, only = [], []
    for r in raw_rows or []:
        if site_excel_only(r.get("siteName"), r.get("siteCode")):
            only.append(r)
        else:
            main.append(r)
    return main, only


def auto_send_excluded_sites():
    """默认不自动发群的平台（仍会展示、可人工勾选发送）。"""
    with CONFIG_LOCK:
        return [str(x).strip() for x in (CONFIG.get("autoSendExcludeSites") or []) if str(x).strip()]


def site_auto_send_excluded(row):
    """该行所属服务平台是否属于「不自动发送」（自动发送会被跳过，人工勾选仍可发）。"""
    ex = auto_send_excluded_sites()
    if not ex or not row:
        return False
    sn = clean(row.get("服务平台") or row.get("siteName"))
    sc = clean(row.get("服务平台编码") or row.get("siteCode"))
    return any(e == sn or e == sc or (sn and e in sn) for e in ex)


def driver_plate_sites():
    """适用「按司机合并、车牌取体积最大一单」群消息规则的服务平台（config.driverPlateSites）。"""
    with CONFIG_LOCK:
        return [str(x).strip() for x in (CONFIG.get("driverPlateSites") or []) if str(x).strip()]


def site_driver_plate_rule(row):
    """该行是否适用「司机固定、车牌取组内体积最大 CP 单」的群消息规则（仅影响发群文字，不影响 Excel/明细）。"""
    sites = driver_plate_sites()
    if not sites or not row:
        return False
    sn = clean(row.get("服务平台") or row.get("siteName"))
    sc = clean(row.get("服务平台编码") or row.get("siteCode"))
    return any(e == sn or e == sc or (sn and e in sn) for e in sites)


def public_meta():
    with META_LOCK:
        sites = [x for x in META["sites"] if not _site_excluded_entry(x.get("name"), x.get("code"))]
        companies = list(META["companies"])
    return {
        "sites": sites,
        "companies": companies,
        "statuses": [{"code": code, "name": name} for name, code in
                     sorted(((v, k) for k, v in STATUS_MAP.items()), key=lambda x: STATUS_ORDER.index(x[0]))],
        "batchKeys": [{"key": k, "label": v} for k, v in BATCH_KEY_LABELS.items()],
        "maxRangeDays": 120,
        "maxBatchItems": 100,
    }


load_meta()


def public_config():
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        return {
            "wecom": {
                "botId": w.get("botId") or "",
                "hasSecret": bool(w.get("secret")),
                "secretMasked": "••••••••" if w.get("secret") else "",
                "hasWebhook": bool(w.get("webhookUrl")),
                "webhookMasked": ("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=••••" if w.get("webhookUrl") else ""),
                "defaultGroupChatId": w.get("defaultGroupChatId") or "",
                "defaultGroupName": w.get("defaultGroupName") or "",
                "lastGroupChatId": w.get("lastGroupChatId") or "",
                "lastGroupAt": w.get("lastGroupAt") or "",
                "allowedUserIds": list(w.get("allowedUserIds") or []),
                "sendFiles": list(w.get("sendFiles") or ["zip"]),
                "routes": route_public_list(),
                "knownGroups": known_groups_list(),
                "personalTargets": personal_targets(),
            },
            "dailyPush": dict(CONFIG["dailyPush"]),
            "cookie": dict(CONFIG["cookie"]),
        }


def update_config(patch):
    """按前端提交的局部配置更新并落盘。返回 (config_changed_wecom, daily_changed)。"""
    wecom_changed = False
    with CONFIG_LOCK:
        w_in = patch.get("wecom") if isinstance(patch.get("wecom"), dict) else None
        if w_in is not None:
            w = CONFIG["wecom"]
            before = json.dumps([w.get("botId"), w.get("secret")], ensure_ascii=False)
            if "botId" in w_in:
                w["botId"] = str(w_in.get("botId") or "").strip()
            if w_in.get("clearSecret"):
                w["secret"] = ""
            elif w_in.get("secret") and "•" not in str(w_in.get("secret")):
                w["secret"] = str(w_in.get("secret")).strip()
            if w_in.get("clearWebhook"):
                w["webhookUrl"] = ""
            elif w_in.get("webhookUrl") and "•" not in str(w_in.get("webhookUrl")):
                w["webhookUrl"] = str(w_in.get("webhookUrl")).strip()
            if "defaultGroupChatId" in w_in:
                w["defaultGroupChatId"] = str(w_in.get("defaultGroupChatId") or "").strip()
                if "defaultGroupName" in w_in:
                    w["defaultGroupName"] = str(w_in.get("defaultGroupName") or "").strip()
                if not w["defaultGroupChatId"]:
                    w["defaultGroupName"] = ""
            if "allowedUserIds" in w_in:
                val = w_in.get("allowedUserIds")
                if isinstance(val, str):
                    val = re.split(r"[,，;；\s]+", val)
                w["allowedUserIds"] = [x.strip() for x in (val or []) if x and x.strip()]
            if "sendFiles" in w_in:
                val = w_in.get("sendFiles")
                if isinstance(val, str):
                    val = [val]
                kinds = [k for k in (val or []) if k in ("zip", "summary", "detail")]
                w["sendFiles"] = kinds or ["zip"]
            if "routes" in w_in and isinstance(w_in.get("routes"), list):
                w["routes"] = sanitize_routes(w_in.get("routes"))
            after = json.dumps([w.get("botId"), w.get("secret")], ensure_ascii=False)
            wecom_changed = before != after
        dp_in = patch.get("dailyPush") if isinstance(patch.get("dailyPush"), dict) else None
        if dp_in is not None:
            dp = CONFIG["dailyPush"]
            if "enabled" in dp_in:
                dp["enabled"] = bool(dp_in.get("enabled"))
            if dp_in.get("mode") in ("interval", "daily"):
                dp["mode"] = dp_in["mode"]
            if dp_in.get("time"):
                t = str(dp_in.get("time")).strip()
                if re.match(r"^\d{2}:\d{2}$", t):
                    dp["time"] = t
            if "intervalMinutes" in dp_in:
                try:
                    dp["intervalMinutes"] = max(5, min(1440, int(float(dp_in.get("intervalMinutes") or 60))))
                except Exception:
                    pass
            if dp_in.get("range") in ("yesterday", "today", "last3d", "last7d"):
                dp["range"] = dp_in["range"]
            if "includePending" in dp_in:
                dp["includePending"] = bool(dp_in.get("includePending"))
            if "statusCodes" in dp_in:
                val = dp_in.get("statusCodes")
                if isinstance(val, str):
                    val = re.split(r"[,，;；\s]+", val)
                codes = [str(c).strip() for c in (val or []) if str(c).strip() in STATUS_MAP]
                dp["statusCodes"] = list(dict.fromkeys(codes))
            if "notifyWhenEmpty" in dp_in:
                dp["notifyWhenEmpty"] = bool(dp_in.get("notifyWhenEmpty"))
        ck_in = patch.get("cookie") if isinstance(patch.get("cookie"), dict) else None
        if ck_in is not None:
            ck = CONFIG["cookie"]
            try:
                ck["refreshEveryHours"] = max(0.0, min(48.0, float(ck_in.get("refreshEveryHours", ck.get("refreshEveryHours", 4)))))
            except Exception:
                pass
            try:
                ck["probeEveryMinutes"] = max(0.5, min(120.0, float(ck_in.get("probeEveryMinutes", ck.get("probeEveryMinutes", 30)))))
            except Exception:
                pass
        acc_in = patch.get("accounts") if isinstance(patch.get("accounts"), list) else None
        accounts_changed = False
        if acc_in is not None:
            new_acc = normalize_account_specs(acc_in)
            accounts_changed = json.dumps(new_acc, ensure_ascii=False, sort_keys=True) != \
                json.dumps(CONFIG.get("accounts") or [], ensure_ascii=False, sort_keys=True)
            CONFIG["accounts"] = new_acc
        save_config(CONFIG)
    if accounts_changed:
        reset_account_pool()
    return wecom_changed


# ---------------- 日志 ----------------

def log(msg):
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with LOG_LOCK:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            # 日志超过 ~1MB 时裁剪
            if os.path.getsize(LOG_PATH) > 1024 * 1024:
                with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as rf:
                    lines = rf.readlines()[-1500:]
                with open(LOG_PATH, "w", encoding="utf-8") as wf:
                    wf.writelines(lines)
    except Exception:
        pass


# ---------------- 数据整理 / 导出 ----------------

def reset_account_pool():
    """按当前配置的 accounts 重建多账号池（改配置后调用）。"""
    global ANNTO
    ANNTO = AnntoAccountPool(CONFIG.get("accounts"))
    return ANNTO


ANNTO = AnntoAccountPool(CONFIG.get("accounts"))


from format_utils import (
    clean, date_part, minute_part, latest_stamp_text, uniq_join,
    fmt_num, fmt_int, fmt_vol, split_wh_names,
)


# ---------------- 安得商品维度明细：按品类拆方数/台数 + 各仓方数（v3.35） ----------------
# 接口 queryItemList（发车单详情页「商品维度」同一只读接口），每张 CP 单一次请求；
# 已确认/已发车的 CP 才查，结果按 CP 单号长期缓存到 .cache/anto_items.json，后续查询/发送不再重复请求。
ANTO_ITEMS_LOCK = threading.Lock()
_ANTO_ITEMS_MEM = {"loaded": False, "data": {}}
ANTO_CAT_ORDER = ["厨热", "空调", "洗衣机", "冰箱", "其他"]
ANTO_CAT_PREFIX = [
    ("厨热", ("厨房和热水",)),
    ("空调", ("家用空调",)),
    ("洗衣机", ("洗衣机",)),
    ("冰箱", ("冰箱",)),
]
ANTO_CAT_WH = [
    ("厨热", ("厨热", "热水器", "烟机", "灶具")),
    ("空调", ("家用基地", "家用空调", "空调")),
    ("洗衣机", ("洗衣机", "滚筒")),
    ("冰箱", ("冰箱", "冷柜")),
]


def anto_category(item_class, item_name="", wh_name=""):
    """按商品的事业部分类 itemClassName 归到 厨热 / 空调 / 洗衣机 / 冰箱；判定不了再用仓库名兜底，最后归「其他」。"""
    cls = clean(item_class)
    for name, keys in ANTO_CAT_PREFIX:
        if any(k in cls for k in keys):
            return name
    wh = clean(wh_name)
    for name, keys in ANTO_CAT_WH:
        if any(k in wh for k in keys):
            return name
    return "其他"


def _anto_items_load():
    with ANTO_ITEMS_LOCK:
        if _ANTO_ITEMS_MEM["loaded"]:
            return _ANTO_ITEMS_MEM["data"]
        data = {}
        try:
            with open(ANTO_ITEMS_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
        _ANTO_ITEMS_MEM["data"] = data
        _ANTO_ITEMS_MEM["loaded"] = True
        return data


def _anto_items_save(data):
    with ANTO_ITEMS_LOCK:
        _ANTO_ITEMS_MEM["data"] = data
        _ANTO_ITEMS_MEM["loaded"] = True
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = ANTO_ITEMS_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, ANTO_ITEMS_PATH)
        except Exception as exc:
            log("save anto items cache failed: %s" % exc)


# ---------------- 仓库简称与地址脱敏规则（已抽离至 warehouse_rules.py + warehouse_rules.json） ----------------
import warehouse_rules as WAREHOUSE_RULES
from warehouse_rules import (
    _norm_addr, simplify_receiver_name, short_delivery_addr, delivery_city, _norm_dest_text,
    DEST_SHORTNAME_RULES, BINGXI_SHORTNAME_RULES, WUHU_SHORTNAME_RULES, CUSTOMER_HUB_RULES,
    BINGXI_CAT_KEYWORDS, WEIFANG_CHUANHUA_ADDR_KW, DEST_BRAND_SUFFIXES, RECV_CHANNEL_RULES,
    CENTER_ADDR_KEYWORDS, HENGAN_ADDR_KEYWORDS, HOME_APP_CAT_KEYWORDS,
    _is_external_hengan_cat, _recv_channel, _is_center_label, _match_custom_warehouse_rule,
    dest_shortname,
)
WAREHOUSE_RULES.set_custom_rules_provider(lambda: LEDGER.list_custom_rules(include_disabled=False))


def anto_cat_sorted(cats):
    """把品类 dict/list 规整为按 厨热→空调→洗衣机→冰箱→其他 排序、方数>0 的列表。"""
    if isinstance(cats, dict):
        cats = list(cats.values())
    out = [dict(c) for c in (cats or []) if float(c.get("vol") or 0) > 0]
    out.sort(key=lambda c: (ANTO_CAT_ORDER.index(c["name"]) if c.get("name") in ANTO_CAT_ORDER else 99, str(c.get("name"))))
    return out


def dest_display_name(ds):
    """送货地显示名：单一收货客户用简化客户名（upperReceiverName）；多客户共用送货地时用地址简称。"""
    recvs = []
    for x in (ds.get("receivers") or []):
        x = clean(x)
        if x and x not in recvs:
            recvs.append(x)
    if len(recvs) == 1:
        return simplify_receiver_name(recvs[0])
    if clean(ds.get("addr")):
        return short_delivery_addr(ds.get("addr"))
    nm = clean(ds.get("name"))
    return simplify_receiver_name(nm) if nm else ""


def anto_items_summary(rows):
    """把一张 CP 的商品明细行汇总为 {cats, whs, dests, rows, vol, qty}。

    dests：按送货地（收货地址归一化）× 品类 的构成，供群消息体积分行使用；
    每项 {addr, receivers(收货客户 upperReceiverName 列表), cats:[{name,vol,qty}], vol, qty}。
    """
    cats, whs, dests = {}, {}, {}
    total_vol, total_qty = 0.0, 0.0
    n = 0
    for x in rows or []:
        if not isinstance(x, dict):
            continue
        n += 1
        wh = clean(x.get("whName"))
        cat = anto_category(x.get("itemClassName"), x.get("itemName"), wh)
        try:
            vol = float(x.get("loadedVolume") or 0)
        except Exception:
            vol = 0.0
        try:
            qty = float(x.get("actQty") or 0)
        except Exception:
            qty = 0.0
        c = cats.setdefault(cat, {"name": cat, "vol": 0.0, "qty": 0.0})
        c["vol"] += vol
        c["qty"] += qty
        total_vol += vol
        total_qty += qty
        if wh:
            w = whs.setdefault(wh, {"name": wh, "vol": 0.0})
            w["vol"] += vol
        addr = _norm_addr(x.get("receiverDetailAddr"))
        if addr:
            # v3.65：同一地址按收货客户的渠道分组（中心仓/大库 与 电商菜鸟/京配/京东 等同址时分开计方数）
            rcv = clean(x.get("upperReceiverName"))
            rch = _recv_channel(rcv)
            ds = dests.setdefault((addr, rch), {"addr": addr, "channel": rch, "receivers": [], "cats": {}})
            if rcv and rcv not in ds["receivers"]:
                ds["receivers"].append(rcv)
            dc = ds["cats"].setdefault(cat, {"name": cat, "vol": 0.0, "qty": 0.0})
            dc["vol"] += vol
            dc["qty"] += qty
    cat_list = [cats[k] for k in ANTO_CAT_ORDER if k in cats and (cats[k]["vol"] > 0 or cats[k]["qty"] > 0)]
    cat_list += [v for k, v in cats.items() if k not in ANTO_CAT_ORDER and (v["vol"] > 0 or v["qty"] > 0)]
    wh_list = [{"name": v["name"], "vol": round(v["vol"], 4)} for v in whs.values() if v["vol"] > 0]
    wh_list.sort(key=lambda x: (-x["vol"], x["name"]))
    dest_list = []
    for _k, ds in dests.items():
        addr = ds["addr"]
        dcs = anto_cat_sorted(ds["cats"])
        d_vol = sum(float(c["vol"]) for c in dcs)
        d_qty = sum(float(c["qty"]) for c in dcs)
        dest_list.append({
            "addr": addr,
            "channel": ds.get("channel") or "",
            "receivers": ds["receivers"],
            "name": dest_display_name({"addr": addr, "receivers": ds["receivers"]}),
            "cats": [{"name": c["name"], "vol": round(c["vol"], 4), "qty": round(c["qty"], 4)} for c in dcs],
            "vol": round(d_vol, 4),
            "qty": round(d_qty, 4),
        })
    dest_list.sort(key=lambda x: (-x["vol"], x["name"]))
    return {
        "cats": [{"name": c["name"], "vol": round(c["vol"], 4), "qty": round(c["qty"], 4)} for c in cat_list],
        "whs": wh_list,
        "dests": dest_list,
        "rows": n,
        "vol": round(total_vol, 4),
        "qty": round(total_qty, 4),
        "destSplit": 2,   # v3.65：dests 按收货客户渠道拆分的缓存版本标识
    }


def _anto_fetch_items(cp):
    rows = ANNTO.query_items(cp)
    return anto_items_summary(rows)


def _merge_cats_whs(infos):
    """合并多张 CP 的商品汇总（品类按 厨热/空调/洗衣机/冰箱/其他 排序；仓库按方数从大到小）。"""
    cats, whs, names = {}, {}, []
    for info in infos or []:
        if not info:
            continue
        for c in info.get("cats") or []:
            nm = clean(c.get("name")) or "其他"
            a = cats.setdefault(nm, {"name": nm, "vol": 0.0, "qty": 0.0,
                                     "order": ANTO_CAT_ORDER.index(nm) if nm in ANTO_CAT_ORDER else 99})
            a["vol"] += float(c.get("vol") or 0)
            a["qty"] += float(c.get("qty") or 0)
        for w in info.get("whs") or []:
            nm = clean(w.get("name"))
            if not nm:
                continue
            a = whs.setdefault(nm, {"name": nm, "vol": 0.0})
            a["vol"] += float(w.get("vol") or 0)
            if nm not in names:
                names.append(nm)
    cat_list = [{"name": v["name"], "vol": round(v["vol"], 4), "qty": round(v["qty"], 4)}
                for v in sorted(cats.values(), key=lambda x: (x["order"], -x["vol"]))]
    wh_list = [{"name": v["name"], "vol": round(v["vol"], 4)} for v in whs.values()]
    wh_list.sort(key=lambda x: (-x["vol"], x["name"]))
    return cat_list, wh_list, names


def _dests_need_recv_split(info):
    """旧缓存（v3.65 前按地址合并收货客户）是否需要重查：同址客户里存在不同渠道（如 孝感RDC + 孝感电商仓）。"""
    for d in (info or {}).get("dests") or []:
        classes = set(_recv_channel(x) for x in (d.get("receivers") or []) if clean(x))
        classes.discard("")
        if len(classes) > 1:
            return True
        if classes and len(d.get("receivers") or []) > 1:
            # 同址既有渠道客户又有非渠道客户（如 电商样品-财务仓 + 安得正品-财务）
            if any(not _recv_channel(x) for x in (d.get("receivers") or []) if clean(x)):
                return True
    return False


def enrich_anto_items(summary_rows, detail_rows, fetch=None, job_id=None):
    """为已确认/已发车的 CP 补商品维度汇总，并挂到明细行（单 CP）与汇总行（整趟合并）。

    - 明细行（CP）已确认（日期非空）且缓存里没有 → 调 queryItemList（每单一次，1~2 秒节流），成功后长期缓存；
    - 明细行挂 _cats / _whs，并在 _whNames 为空时用仓库名补齐（安得有些 CP 的 whNames 为空）；
    - 汇总行按 CP 单号合并：_cats（品类方数/台数）、_catsComplete（该趟 CP 是否都有品类）、_whs、_whNames（仓库个数/名称）。
    """
    fetch = fetch or _anto_fetch_items
    cache = _anto_items_load()
    dirty = False
    cp_info = {}
    need_fetch_cps = []
    cached_hits = 0
    seen_need = set()
    for d in detail_rows or []:
        cp = clean(d.get("cp单号"))
        if not cp:
            continue
        cached = cache.get(cp)
        if cached and "dests" in cached and cached.get("destSplit"):
            cp_info[cp] = cached
            cached_hits += 1
            continue
        if cached and "dests" in cached and not _dests_need_recv_split(cached):
            cached["destSplit"] = 2   # 旧缓存同址客户渠道一致，可直接沿用
            cp_info[cp] = cached
            cached_hits += 1
            dirty = True
            continue
        if not clean(d.get("日期")):
            if cached:
                cp_info[cp] = cached
            continue  # 未确认/未发车：数据还没装车，不查
        if cp not in seen_need:
            seen_need.add(cp)
            need_fetch_cps.append(cp)

    if job_id:
        est = ("，预计约 %d 秒" % max(2, int(len(need_fetch_cps) * 1.3))) if need_fetch_cps else ""
        PROGRESS.emit(
            job_id,
            "安得 · 商品明细：缓存命中 %d 张，需联网新补 %d 张%s" % (cached_hits, len(need_fetch_cps), est),
            pct=48,
        )
    try:
        total_need = max(1, len(need_fetch_cps))
        for idx_c, cp in enumerate(need_fetch_cps, 1):
            PROGRESS.check_cancelled(job_id)
            if job_id:
                PROGRESS.emit(
                    job_id,
                    "安得 · 补全商品明细 %d/%d：%s" % (idx_c, len(need_fetch_cps), cp),
                    pct=48 + int(34.0 * idx_c / total_need),
                )
            try:
                info = fetch(cp)
            except JobCancelledError:
                raise
            except Exception as exc:
                log("anto query_items failed %s: %s" % (cp, exc))
                info = None
            if not info or not (info.get("cats") or info.get("whs")):
                continue
            info["at"] = state_now()
            cache[cp] = info
            cp_info[cp] = info
            dirty = True
    finally:
        if dirty:
            _anto_items_save(cache)
    # 未确认/未发车的 CP 不查明细接口；若该 CP 的仓库名只指向单一品类（如「厨热基地仓」「家用基地仓」），
    # 用 CP 自己的方数/台数直接兜底归到该品类（不缓存，仅本次内存），让多 CP 趟的品类构成尽量完整。
    fallback_cats = {}
    for d in detail_rows or []:
        cp = clean(d.get("cp单号"))
        if not cp or cp in cp_info:
            continue
        names = [clean(w) for w in (d.get("_whNames") or []) if clean(w)]
        if not names:
            continue
        cats_set = {anto_category("", "", w) for w in names}
        if len(cats_set) != 1 or "其他" in cats_set:
            continue
        try:
            vol = float(d.get("体积") or 0)
        except Exception:
            vol = 0.0
        try:
            qty = float(d.get("台数") or 0)
        except Exception:
            qty = 0.0
        if vol <= 0 and qty <= 0:
            continue
        fallback_cats[cp] = [{"name": next(iter(cats_set)), "vol": round(vol, 4), "qty": round(qty, 4)}]
    for d in detail_rows or []:
        cp = clean(d.get("cp单号"))
        info = cp_info.get(cp)
        if info:
            d["_cats"] = list(info.get("cats") or [])
            d["_whs"] = list(info.get("whs") or [])
            d["_dests"] = list(info.get("dests") or [])
            if not d.get("_whNames"):
                d["_whNames"] = [w["name"] for w in (info.get("whs") or []) if clean(w.get("name"))]
        elif fallback_cats.get(cp):
            d["_cats"] = list(fallback_cats[cp])
    for r in summary_rows or []:
        cps = cp_tokens(r)
        cat_infos = []
        for cp in cps:
            if cp in cp_info:
                cat_infos.append(cp_info[cp])
            elif cp in fallback_cats:
                cat_infos.append({"cats": fallback_cats[cp]})
        if not cat_infos:
            continue
        cats, _, _ = _merge_cats_whs(cat_infos)
        if cats:
            r["_cats"] = cats
            r["_catsComplete"] = all(cp in cp_info or cp in fallback_cats for cp in cps)
        wh_infos = [cp_info[cp] for cp in cps if cp in cp_info]
        if wh_infos:
            _, whs, names = _merge_cats_whs(wh_infos)
            if whs:
                r["_whs"] = whs
            if names:
                old = list(r.get("_whNames") or [])
                for nm in names:
                    if nm not in old:
                        old.append(nm)
                r["_whNames"] = old
    return cp_info


def anto_cats_line(r, cache=None):
    """群消息「品类」行：厨热 132.0589方 448台、空调 …；无数据返回空串。"""
    cats = r.get("_cats")
    complete = r.get("_catsComplete")
    if not cats:
        c2 = cache if cache is not None else _anto_items_load()
        infos = [c2.get(cp) for cp in cp_tokens(r) if c2.get(cp)]
        if not infos:
            return ""
        cats, _, _ = _merge_cats_whs(infos)
        complete = all(cp in c2 for cp in cp_tokens(r))
    if not cats:
        return ""
    parts = []
    for c in cats:
        nm = clean(c.get("name")) or "其他"
        parts.append("%s %s方 %s台" % (nm, fmt_num(c.get("vol"), 4), fmt_num(c.get("qty"), 0)))
    return ("品类（部分）：" if complete is False else "品类：") + "、".join(parts)


def anto_wh_line(r, cache=None):
    """群消息「装货仓」行：装货仓 2个：仓A 59.8方、仓B 123.6方；未知时返回空串。"""
    names = [clean(x) for x in (r.get("_whNames") or []) if clean(x)]
    whs = r.get("_whs") or []
    if not names and whs:
        names = [clean(w.get("name")) for w in whs if clean(w.get("name"))]
    if not names:
        c2 = cache if cache is not None else _anto_items_load()
        infos = [c2.get(cp) for cp in cp_tokens(r) if c2.get(cp)]
        _, whs, names = _merge_cats_whs(infos)
    if not names:
        # 安得系统本身未登记发货仓（whNames 为空、商品明细 whName 也为空，如部分纸品外协单）
        if "_whNames" in r and clean(r.get("日期")):
            return "装货仓：未登记"
        return ""
    vol_by = {clean(w.get("name")): w.get("vol") for w in whs if clean(w.get("name"))}
    show_vol = all((vol_by.get(nm) or 0) > 0 for nm in names)
    parts = []
    for nm in names:
        parts.append("%s %s方" % (nm, fmt_num(vol_by.get(nm), 4)) if show_vol else nm)
    return "装货仓 %d个：%s" % (len(names), "、".join(parts))


def anto_wh_count(r, cache=None):
    """该趟装货仓个数（群消息只显示数量作参考，不暴露具体仓名）；未知返回 0。"""
    names = [clean(x) for x in (r.get("_whNames") or []) if clean(x)]
    whs = r.get("_whs") or []
    if not names and whs:
        names = [clean(w.get("name")) for w in whs if clean(w.get("name"))]
    if not names:
        c2 = cache if cache is not None else _anto_items_load()
        infos = [c2.get(cp) for cp in cp_tokens(r) if c2.get(cp)]
        _, whs, names = _merge_cats_whs(infos)
    uniq = []
    for nm in names:
        nm = clean(nm)
        if nm and nm not in uniq:
            uniq.append(nm)
    return len(uniq)


def anto_base_line(r):
    """服务平台行：装了多个仓库时在后面附「  N装」（两个空格），未知仓库不附。"""
    base = r.get("服务平台") or "-"
    n = anto_wh_count(r)
    return "%s  %d装" % (base, n) if n else base


def anto_group_cats_text(g):
    """客户/地址分组行的品类文本：厨热 118.7634方、洗衣机 67.5144方；无数据返回空串。"""
    cats = [c for c in (g.get("cats") or {}).values() if float(c.get("vol") or 0) > 0]
    if not cats:
        return ""
    cats.sort(key=lambda c: (ANTO_CAT_ORDER.index(c["name"]) if c["name"] in ANTO_CAT_ORDER else 99, c["name"]))
    return "、".join("%s %s方" % (c["name"], fmt_num(c["vol"], 4)) for c in cats)


def anto_volume_segments(g, full=False):
    """体积构成行：按 (送货地, 品类) 拆分；只有一种构成时返回 []（保持单行体积）。

    送货地在同一地址下多客户共用时用地址简称，单一收货客户用简化客户名；
    某维度只有一种取值时该段不显示（如全是冰箱就不写"冰箱"）。
    full=True（v3.42 多地址统一拆行用）：即使只有一段也返回，且送货地、品类都显示；
    无送货地明细时用该组地址简称当送货地标签。
    """
    dests = []
    for ds in (g.get("dests") or {}).values():
        cs = anto_cat_sorted(ds.get("cats"))
        dvol = sum(float(c["vol"]) for c in cs)
        if dvol <= 0:
            try:
                dvol = float(ds.get("vol") or 0)
            except Exception:
                dvol = 0.0
        if dvol > 0:
            dests.append({"ds": ds, "cats": cs, "vol": dvol})
    if dests:
        # 送货地明细只覆盖了部分 CP（如未确认 CP 没有商品明细，只按仓库名兜底了品类）时，
        # 不能按送货地拆（否则分行合计对不上总额），退回按品类拆（品类覆盖整趟）。
        try:
            gvol = float(g.get("volume") or 0)
        except Exception:
            gvol = 0.0
        dsum = sum(x["vol"] for x in dests)
        if gvol > 0 and abs(dsum - gvol) > 0.01:
            dests = []
    if dests:
        segs = []
        for x in sorted(dests, key=lambda z: (-z["vol"], dest_display_name(z["ds"]))):
            nm = dest_display_name(x["ds"])
            # v3.49：体积行前缀改为送货地址「省后面的城市」（如 宜春）；v3.58：能匹配内部仓库简称的用简称（如 苏州大库/南宁天猫）
            daddr = clean(x["ds"].get("addr")) or clean(g.get("addr"))
            city = delivery_city(daddr) or delivery_city(g.get("addr"))
            for c in x["cats"]:
                segs.append({"label": nm, "city": city, "addr": daddr,
                             "receivers": x["ds"].get("receivers") or [],
                             "cat": c["name"], "vol": float(c["vol"])})
        if len(segs) <= 1 and not full:
            return []
        if full:
            return segs
        show_label = len(dests) > 1
        show_cat = len({x["cat"] for x in segs}) > 1
        for sg in segs:
            if not show_label:
                sg["label"] = ""
            if not show_cat:
                sg["cat"] = ""
        return segs
    cats = anto_cat_sorted(g.get("cats"))
    if len(cats) > 1 or (full and cats):
        lab = short_delivery_addr(g.get("addr")) if (full and clean(g.get("addr"))) else ""
        city = delivery_city(g.get("addr"))
        daddr = clean(g.get("addr"))
        return [{"label": lab, "city": city, "addr": daddr, "receivers": g.get("receivers") or [],
                 "cat": c["name"], "vol": float(c["vol"])} for c in cats]
    return []


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([
                r["日期"], r["服务平台"], r["车牌号"], r["司机名字"], r["电话"],
                fmt_num(r["台数"], 0), fmt_num(r["体积"], 4), fmt_num(r.get("毛重"), 3), r["cp单号"], r["收货地址"],
            ])


# ---------------- 本地 Excel / TXT 保存（不发到企业微信群） ----------------

from excel_exporter import XLSX_WIDTHS, write_xlsx as _write_xlsx_shared


def local_export_dir():
    with CONFIG_LOCK:
        d = str(CONFIG.get("localExportDir") or "").strip()
    return d or DEFAULT_LOCAL_EXPORT_DIR


def write_xlsx(path, summary_rows, detail_rows):
    """一个 Excel 工作簿两个 Sheet：按车汇总、按车明细（已抽离至 excel_exporter.py）。"""
    return _write_xlsx_shared(path, summary_rows, detail_rows, columns=COLUMNS, widths=XLSX_WIDTHS)


def summary_row_key(r):
    """按车汇总行的唯一键：日期 + 车牌号 + CP单号（同车新增订单会视为新数据）。
    日期列现在带时分（YYYY-MM-DD HH:MM），键里仍取日期部分，保证与历史已发送/已保存记录兼容。"""
    return "S|%s|%s|%s" % (date_part(r.get("日期") or ""), r.get("车牌号") or "", r.get("cp单号") or "")


def detail_row_key(r):
    """按车明细行的唯一键：日期 + 车牌号 + CP单号（键里日期同样只取日期部分）。"""
    return "D|%s|%s|%s" % (date_part(r.get("日期") or ""), r.get("车牌号") or "", r.get("cp单号") or "")


def cp_tokens(r):
    """拆分一行的 CP单号（汇总行可能是多个 cp 用顿号连接）。"""
    return [t for t in re.split(r"[、,，;；\s]+", str(r.get("cp单号") or "").strip()) if t]


def cp_key(r, cp):
    """按「车牌号 + CP单号」记录的订单级键，用于判断汇总/筛选子集是否已发送、已保存。"""
    return "C|%s|%s" % (r.get("车牌号") or "", cp)


def row_signature(kind, r):
    """行内容指纹：用于判断「已保存过」的行此后内容是否又有变化（体积/地址/日期/司机/状态等更新）。"""
    vals = [str(kind)]
    for col in COLUMNS:
        v = r.get(col)
        if isinstance(v, float):
            v = round(v, 4)
        elif isinstance(v, str):
            v = v.strip()
            if col == "日期":
                # 日期列新增时分后，指纹仍按日期部分计算，避免升级后把所有已保存旧行当成“更新”重写 Excel
                v = re.sub(r"(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}", r"\1", v)
        vals.append("" if v is None else str(v))
    return hashlib.md5("|".join(vals).encode("utf-8")).hexdigest()[:16]


def row_is_dispatched(r):
    """该行是否已有发车日期（空表示整车/该单还未发车：待到车、待装车等）。"""
    return bool(str(r.get("日期") or "").strip())


def row_saved_state(hist, r, kind):
    """判断一行相对历史记录的保存状态。

    返回 (state, exact_key, sig)：
    - "new"     —— 从未保存过，需要写入；
    - "updated" —— 保存过，但内容（体积/地址/日期/司机/电话等）变化了，需要按新内容再写；
    - "saved"   —— 已保存且内容未变，跳过。
    老版本历史记录没有内容指纹：视为已保存（不重复写），由 record_saved_sig 补记指纹，
    之后若内容再变化即可被识别为 "updated"。
    """
    v = (hist or {}).get("vehicles") or {}
    exact = summary_row_key(r) if kind == "S" else detail_row_key(r)
    rec = v.get(exact) or {}
    sig = row_signature(kind, r)
    if rec.get("savedAt"):
        if rec.get("savedSig") and rec.get("savedSig") != sig:
            return "updated", exact, sig
        return "saved", exact, sig
    toks = cp_tokens(r)
    if toks and all((v.get(cp_key(r, cp)) or {}).get("savedAt") for cp in toks):
        return "saved", exact, sig
    return "new", exact, sig


def record_saved_sig(pairs, when=""):
    """为「已保存」的行补记内容指纹（不改动 savedAt），使后续内容变化能被识别为更新。pairs: [(key, sig)]"""
    if not pairs:
        return
    with HISTORY_LOCK:
        hist = _read_history()
        v = hist.setdefault("vehicles", {})
        changed = False
        for k, sig in pairs:
            if not k or not sig:
                continue
            rec = v.setdefault(k, {})
            rec["key"] = k
            if not rec.get("savedAt"):
                rec["savedAt"] = when or state_now()
            if rec.get("savedSig") != sig:
                rec["savedSig"] = sig
                changed = True
        if changed:
            _write_history(hist)


def mark_saved(sig_items, keys, when, file_name=""):
    """写入保存记录：sig_items 为 [(key, sig)]（带内容指纹），keys 为仅记 savedAt 的键（CP 级等）。"""
    with HISTORY_LOCK:
        hist = _read_history()
        v = hist.setdefault("vehicles", {})
        for k, sig in sig_items:
            rec = v.setdefault(k, {})
            rec["key"] = k
            rec["savedAt"] = when
            rec["savedSig"] = sig
            if file_name:
                rec["lastSavedFile"] = file_name
        for k in keys:
            if not k:
                continue
            rec = v.setdefault(k, {})
            rec["key"] = k
            rec["savedAt"] = when
            if file_name:
                rec["lastSavedFile"] = file_name
        _write_history(hist)


def cp_sent_any(hist_v, cp):
    """v3.74：判断某个 CP 是否已发过群——只看 CP 本身，不再绑定当时的车牌号/行键。
    上游事后把 CP 改挂到别的车牌（或重新分组、改客户简称）时，已发过的 CP 不重复发。
    兼容旧记录（C|车牌|CP）与新记录（P|CP，mark_history 发送时写入）。"""
    cp = clean(cp)
    if not cp:
        return False
    v = hist_v or {}
    if (v.get("P|" + cp) or {}).get("sentAt"):
        return True
    suf = "|" + cp
    for k, rec in v.items():
        if k.startswith("C|") and k.endswith(suf) and (rec or {}).get("sentAt"):
            return True
    return False


def _site_shows_plate(site_name):
    """v3.77：该平台发的群消息里是否展示「在途车牌」（芜湖各平台 / config.driverPlateSites）。
    只有展示在途车牌的平台，车牌改动才会改变消息内容，才适用「车牌改后补发一次」。"""
    sn = clean(site_name)
    if not sn:
        return False
    if "芜湖" in sn:
        return True
    for e in driver_plate_sites():
        if e == sn or e in sn:
            return True
    return False


def site_plate_repost_rule(row):
    """v3.77：该行是否适用「已发过、系统在途车牌又改了 → 自动补发一次」。"""
    if not row:
        return False
    return _site_shows_plate(row.get("服务平台") or row.get("siteName") or row.get("site"))


def _legacy_cp_sent_plate(hist_v, cp):
    """从旧记录 C|车牌|CP 里取该 CP 发时的在途车牌（仅兼容旧数据）。"""
    suf = "|" + clean(cp)
    for k, rec in (hist_v or {}).items():
        if k.startswith("C|") and k.endswith(suf) and (rec or {}).get("sentAt"):
            parts = k.split("|")
            return clean(parts[1]) if len(parts) >= 2 else ""
    return ""


def _cp_sent_record(hist_v, cp):
    """v3.77：返回 (发送记录, 发时车在途车牌)。优先 P|CP（含 plate 字段），兼容旧 C|车牌|CP。"""
    cp = clean(cp)
    v = hist_v or {}
    if not cp:
        return {}, ""
    rec = v.get("P|" + cp) or {}
    if (rec or {}).get("sentAt"):
        return rec, clean(rec.get("plate")) or _legacy_cp_sent_plate(v, cp)
    suf = "|" + cp
    for k, r0 in v.items():
        if k.startswith("C|") and k.endswith(suf) and (r0 or {}).get("sentAt"):
            parts = k.split("|")
            return (r0 or {}), (clean(parts[1]) if len(parts) >= 2 else "")
    return {}, ""


def cp_plate_repost_needed(hist_v, cp, cur_plate):
    """v3.77：已发过的 CP，其后系统里在途车牌又改了 → 允许按改好后的车牌补发一次。
    条件：① 该 CP 已发过且知道发时的在途车牌；② 当前订单在途车牌非空且与发时不同；
    ③ 还没因车牌变更补发过（plateRepostAt 为空）。
    同一 CP 最多因车牌变更补发一次：补发后写 plateRepostAt，之后再改车牌也不重复发（不循环）。"""
    cp, cur_plate = clean(cp), clean(cur_plate)
    if not (cp and cur_plate):
        return False
    rec, sent_plate = _cp_sent_record(hist_v, cp)
    if not sent_plate or rec.get("plateRepostAt"):
        return False
    return sent_plate != cur_plate


def cp_sent_settled(hist_v, cp, cur_plate, site=""):
    """v3.77：该 CP 是否「已发送且不需要再发」——cp_sent_any 之上叠加「车牌变更补发一次」。
    非在途车牌展示的平台：发过即算已发（与 v3.74 一致）。"""
    if not cp_sent_any(hist_v, cp):
        return False
    if not _site_shows_plate(site):
        return True
    return not cp_plate_repost_needed(hist_v, cp, cur_plate)


def record_cp_sent_plates(cp_plates, when):
    """v3.77：记录每个 CP 发送时的在途车牌（P|CP.plate）。
    若此前已有不同的发时车牌、且尚未补发过 → 标记 plateRepostAt（这次发送即车牌变更后的补发，只补一次）。"""
    items = [(clean(cp), clean(pl)) for cp, pl in (cp_plates or {}).items() if clean(cp) and clean(pl)]
    if not items:
        return
    changed = False
    with HISTORY_LOCK:
        hist = _read_history()
        v = hist.setdefault("vehicles", {})
        for cp, pl in items:
            rec = v.get("P|" + cp)
            # 只更新本次 mark_history 刚写入的 P|CP 记录（测试里 mark_history 被替换时不会误写真实历史）
            if not (rec or {}).get("sentAt") or clean(rec.get("sentAt")) != clean(when):
                continue
            old = clean(rec.get("plate"))
            if old and old != pl and not rec.get("plateRepostAt"):
                rec["plateRepostAt"] = when
                rec["plateRepostFrom"] = old
            rec["plate"] = pl
            rec["plateAt"] = when
            changed = True
        if changed:
            _write_history(hist)


def ensure_cp_plate_baseline(state, hist):
    """v3.77：旧发送记录没有发时车牌时，用旧 C|车牌|CP 记录（没有则用当前状态的在途车牌）补记基准，
    不追溯补发；只用于以后检测「系统里在途车牌又改了」。返回可能更新过的 hist。"""
    v = (hist or {}).get("vehicles") or {}
    now_cp_plate = {}
    for r in (state or {}).get("summaryRows") or []:
        if not site_plate_repost_rule(r):
            continue
        pl = clean(r.get("车牌号"))
        if not pl:
            continue
        for cp in cp_tokens(r):
            now_cp_plate.setdefault(cp, pl)
    updates = {}
    for cp, cur in now_cp_plate.items():
        prec = v.get("P|" + cp) or {}
        old_legacy = _legacy_cp_sent_plate(v, cp)
        if prec.get("sentAt"):
            if clean(prec.get("plate")):
                continue
            base = old_legacy or cur
            updates[cp] = (base, "")
        elif old_legacy:
            updates[cp] = (old_legacy, (v.get("C|%s|%s" % (old_legacy, cp)) or {}).get("sentAt") or "")
    if not updates:
        return hist
    with HISTORY_LOCK:
        st = _read_history()
        vv = st.setdefault("vehicles", {})
        for cp, (base, legacy_when) in updates.items():
            rec = vv.setdefault("P|" + cp, {})
            rec["key"] = "P|" + cp
            if not rec.get("sentAt") and legacy_when:
                rec["sentAt"] = legacy_when
                rec["sendCount"] = int(rec.get("sendCount") or 0) or 1
                rec["lastSentAt"] = legacy_when
            if not clean(rec.get("plate")):
                rec["plate"] = base
                rec["plateAt"] = state_now()
                rec["plateBaseline"] = True
        _write_history(st)
        return st


def row_has_status(hist, r, kind, field):
    """判断一行是否已有某状态：优先按 CP 订单级判断（该行所有 CP 都已处理），否则回退整行键。
    v3.74：sentAt 按「CP 本身」的 cp_sent_any（车牌/分组/客户名变化后已发过的仍算已发）。
    v3.77：展示在途车牌的平台（芜湖/按司机合并），已发 CP 在系统里车牌又改了 → 视为未发（待自动补发一次）。"""
    v = (hist or {}).get("vehicles") or {}
    exact = summary_row_key(r) if kind == "S" else detail_row_key(r)
    toks = cp_tokens(r)
    if toks:
        if field == "sentAt":
            site = clean(r.get("服务平台"))
            plate = clean(r.get("车牌号"))
            if all(cp_sent_settled(v, cp, plate, site) for cp in toks):
                return True
            if any(cp_sent_any(v, cp) for cp in toks):
                return False  # 已有 CP 级发送记录：以 CP 判定为准（可能待车牌变更补发）
            return bool((v.get(exact) or {}).get(field))
        if all((v.get(cp_key(r, cp)) or {}).get(field) for cp in toks):
            return True
    return bool((v.get(exact) or {}).get(field))


def _read_history():
    vehicles = LEDGER.load_namespace("annto", mirror_json_path=HISTORY_PATH, mirror_root_key="vehicles")
    return {"vehicles": vehicles}


def _write_history(hist):
    LEDGER.save_namespace("annto", (hist or {}).get("vehicles") or {},
                          mirror_json_path=HISTORY_PATH, mirror_root_key="vehicles", backup=True)


def load_history():
    with HISTORY_LOCK:
        return _read_history()


def load_history_safe():
    """读取历史：损坏时不静默假装全部未发，而是显式返回 (空历史, 错误原因)。"""
    try:
        return load_history(), ""
    except LedgerCorruptError as exc:
        return {"vehicles": {}}, str(exc)


def mark_history(keys, field, when, extra=None):
    """记录行状态：field 为 savedAt（已存本地 Excel）或 sentAt（已发到群）。"""
    keys = [k for k in (keys or []) if k]
    if not keys:
        return
    with HISTORY_LOCK:
        hist = _read_history()
        v = hist.setdefault("vehicles", {})
        for k in keys:
            rec = v.setdefault(k, {})
            rec["key"] = k
            rec[field] = when
            if field == "sentAt":
                rec["sendCount"] = int(rec.get("sendCount") or 0) + 1
                rec["lastSentAt"] = when
            if extra:
                rec.update(extra)
        _write_history(hist)


def annotate_rows(state, hist=None):
    """给展示行附上发送状态/保存状态；并给出默认勾选（未发送过的新车）。"""
    corrupt_err = ""
    if hist is None:
        hist, corrupt_err = load_history_safe()
    state["ledgerCorrupt"] = bool(corrupt_err)
    state["ledgerError"] = corrupt_err
    if corrupt_err:
        # 账本损坏时禁止把车辆标成“可默认勾选”，全部进入需核对态防止误发
        for r in state.get("summaryRows") or []:
            r["_key"] = summary_row_key(r)
            r["_sent"] = False
            r["_ledgerUncertain"] = True
        state["defaultKeys"] = []
        state["sentCount"] = 0
        state["unsentCount"] = len(state.get("summaryRows") or [])
        return state
    # v3.77：旧发送记录补记发时车牌基准（不触发补发，只用于以后检测车牌改动）
    try:
        hist = ensure_cp_plate_baseline(state, hist)
    except Exception as exc:
        log("ensure cp plate baseline failed: %s" % exc)
    uncertain_keys = {u.get("unit_key") for u in LEDGER.list_uncertain_attempts("annto")}
    v = hist.get("vehicles") or {}
    summary = state.get("summaryRows") or []
    for r in summary:
        k = summary_row_key(r)
        rec = v.get(k) or {}
        r["_key"] = k
        r["_ledgerUncertain"] = False
        r["_sendUncertain"] = k in uncertain_keys
        sent = row_has_status(hist, r, "S", "sentAt")
        r["_sent"] = bool(sent)
        repost = []
        if not sent and site_plate_repost_rule(r):
            plate_now = clean(r.get("车牌号"))
            for cp in cp_tokens(r):
                if cp_plate_repost_needed(v, cp, plate_now):
                    _old_rec, old_pl = _cp_sent_record(v, cp)
                    repost.append({"cp": cp, "from": old_pl, "to": plate_now})
        r["_repost"] = repost
        recs = [rec] + [v.get(cp_key(r, cp)) or {} for cp in cp_tokens(r)]
        recs += [v.get("P|" + cp) or {} for cp in cp_tokens(r)]  # v3.74：按 CP 本身的发送记录
        sent_times = [x.get("sentAt") for x in recs if x.get("sentAt")]
        r["_sentAt"] = (max(sent_times) if sent_times else "") if sent else ""
        r["_sendCount"] = max([int(x.get("sendCount") or 0) for x in recs] or [0]) if sent else 0
        saved_times = [x.get("savedAt") for x in recs if x.get("savedAt")]
        r["_savedAt"] = max(saved_times) if saved_times else ""
        # 受保护平台（如芜湖清水基干中心）：保留在信息栏展示，但默认不勾选/不自动发群，需人工勾选
        r["_autoSendBlocked"] = site_auto_send_excluded(r)
    for r in state.get("detailRows") or []:
        r["_key"] = detail_row_key(r)
        r["_saved"] = row_has_status(hist, r, "D", "savedAt")
    state["defaultKeys"] = [r["_key"] for r in summary if not r.get("_sent") and not r.get("_autoSendBlocked")]
    state["sentCount"] = sum(1 for r in summary if r.get("_sent"))
    state["unsentCount"] = len(summary) - state["sentCount"]
    return state


def _clear_held_marks(state):
    for r in (state or {}).get("summaryRows") or []:
        r.pop("_held", None)
        r.pop("_heldReason", None)
        r.pop("_heldPending", None)
        r.pop("_heldCar", None)
        r.pop("_unverified", None)
        r.pop("_mixed", None)


UNVERIFIED_REASON = "齐套未核实：回查接口失败，先扣住，等下一轮再查"


def truck_sent_split(hist, rows):
    """清水一车里（发过的 CP，从没发过的 CP）。两边都有，就是「混有已发旧单」。
    全车都发过、只是在途车牌改了的不算混有，仍按「改车牌补发一次」处理。"""
    hist_v = (hist or {}).get("vehicles") or {}
    old, new = [], []
    for r in rows or []:
        done = row_has_status(hist, r, "S", "sentAt")
        for cp in cp_tokens(r):
            box = old if done or cp_sent_any(hist_v, cp) else new
            if cp not in old and cp not in new:
                box.append(cp)
    return old, new


def apply_deferred_marks(deferred):
    """把自动发送的扣留结果标到行上（仅用于操作台信息栏展示，不影响发送逻辑）。"""
    for d in deferred or []:
        if not d.get("waiting"):
            continue
        rows = d.get("rows") or ([d["row"]] if d.get("row") is not None else [])
        for r in rows:
            if d.get("unverified"):
                # 不知道齐没齐：与确定未齐套分开显示，但同样不自动发、不默认勾选
                r["_unverified"] = True
                continue
            if d.get("mixed"):
                r["_mixed"] = True
                continue
            r["_held"] = True
            r["_heldReason"] = d.get("reason") or ""
            r["_heldPending"] = list(d.get("pending") or [])
            r["_heldCar"] = d.get("car") or ""


def refresh_default_keys(state):
    summary = (state or {}).get("summaryRows") or []
    state["defaultKeys"] = [r["_key"] for r in summary
                            if not state.get("ledgerCorrupt") and not r.get("_sendUncertain")
                            and not r.get("_stale") and not r.get("_sent") and not r.get("_autoSendBlocked")
                            and not r.get("_held") and not r.get("_unverified") and not r.get("_mixed")]
    state["unverifiedCount"] = sum(1 for r in summary if r.get("_unverified") and not r.get("_sent"))
    state["heldCount"] = sum(1 for r in summary if r.get("_held") and not r.get("_sent"))
    state["sentCount"] = sum(1 for r in summary if r.get("_sent"))
    state["unsentCount"] = len(summary) - state["sentCount"]
    return state


def unverified_unit(row, rows, car=""):
    """齐套回查失败的扣留项。宁可晚发一轮，也不发半截车。"""
    return {"car": car or clean(row.get("车牌号")), "row": row, "rows": list(rows), "waiting": True,
            "unverified": True, "reason": UNVERIFIED_REASON, "pending": []}


def annotate_hold_rows(state, hist=None, keep_prev_on_unverified=False):
    """v3.22：在操作台信息栏标记「会被自动发送扣留」的未发送车辆（本轮 CP 未全部装车/在途）。

    只做展示标记：扣留行仍不自动发群、也不默认勾选；发送逻辑本身不变（自动发送仍会扣留，
    人工在操作台勾选后点发送仍可按勾选强制发送）。
    当 keep_prev_on_unverified=True（手动发完某辆车后刷新）且安得回查失败/无该车数据时，
    保守保留未发送车辆原有的扣留标记，避免离线或会话过期把没齐套的车误释放成可发送。
    """
    rows = state.get("summaryRows") or []
    prev_held = {}
    if keep_prev_on_unverified:
        for r in rows:
            if r.get("_held"):
                prev_held[summary_row_key(r)] = (
                    r.get("_heldReason") or "",
                    list(r.get("_heldPending") or []),
                    r.get("_heldCar") or "",
                )
    _clear_held_marks(state)
    if hist is None:
        hist = load_history()
    unsent = [r for r in rows if not r.get("_sent") and not r.get("_autoSendBlocked")]
    deferred = []
    checked_cars = set()
    checked_rule_keys = set()
    if unsent:
        rule_targets = [r for r in unsent if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
        normal_targets = [r for r in unsent if not (site_driver_plate_rule(r) and clean(r.get("司机名字")))]
        try:
            if normal_targets:
                _, d1 = prepare_auto_units(normal_targets, state, hist, checked_cars=checked_cars)
                deferred.extend(d1)
        except Exception as exc:
            log("annotate hold (normal) failed: %s" % exc)
            deferred.extend(unverified_unit(r, [r]) for r in normal_targets)
        try:
            if rule_targets:
                _, d2 = prepare_auto_rule_units(state, rule_targets, hist, checked_keys=checked_rule_keys)
                deferred.extend(d2)
        except Exception as exc:
            log("annotate hold (rule) failed: %s" % exc)
            deferred.extend(unverified_unit(r, [r]) for r in rule_targets)
    apply_deferred_marks(deferred)
    if keep_prev_on_unverified and prev_held:
        for r in unsent:
            if r.get("_held"):
                continue
            rk = summary_row_key(r)
            if rk not in prev_held:
                continue
            is_rule = site_driver_plate_rule(r) and clean(r.get("司机名字"))
            verified = (rk in checked_rule_keys) if is_rule else (clean(r.get("车牌号")) in checked_cars)
            if not verified:
                reason, pend, hcar = prev_held[rk]
                r["_held"] = True
                r["_heldReason"] = reason
                r["_heldPending"] = pend
                r["_heldCar"] = hcar
                r.pop("_unverified", None)   # 上次已查明缺哪张单，比「未核实」更具体
    refresh_default_keys(state)
    return state


def vehicle_detail_index(state):
    """按 (车牌号, 服务平台, 趟次) 建明细索引，供每车信息拆分「客户/地址 与体积」。"""
    exact = {}
    by_car_trip = {}
    by_car = {}
    for d in (state or {}).get("detailRows") or []:
        car = clean(d.get("车牌号"))
        site = clean(d.get("服务平台"))
        tid = d.get("_trip")
        exact.setdefault((car, site, tid), []).append(d)
        by_car_trip.setdefault((car, tid), []).append(d)
        by_car.setdefault(car, []).append(d)
    return {"exact": exact, "by_car_trip": by_car_trip, "by_car": by_car}


# 注意：v3.71 起在途车牌始终取订单当前车牌，下列快照读写函数已停用（不再写入/读取），仅保留定义避免旧引用报错。
_PLATE_SNAPSHOT_LOCK = threading.RLock()
_PLATE_SNAPSHOT_MEM = {"mtime": None, "data": {}}


def plate_snapshot_load():
    """读取 CP→在途车牌快照（首次发群时锁定的车牌）。文件不存在时返回 {}。"""
    try:
        mt = os.path.getmtime(PLATE_SNAPSHOT_PATH)
    except Exception:
        mt = None
    with _PLATE_SNAPSHOT_LOCK:
        mem = _PLATE_SNAPSHOT_MEM
        if mt is not None and mem.get("mtime") == mt:
            return dict(mem.get("data") or {})
        data = {}
        if mt is not None:
            try:
                with open(PLATE_SNAPSHOT_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                data = raw.get("plates") if isinstance(raw, dict) and isinstance(raw.get("plates"), dict) else (raw if isinstance(raw, dict) else {})
            except Exception:
                data = {}
        mem["mtime"] = mt
        mem["data"] = data
        return dict(data)


def snapshot_plate(cp):
    """取某个 CP 已锁定的在途车牌；没有则返回空串。"""
    cp = clean(cp)
    if not cp:
        return ""
    e = plate_snapshot_load().get(cp)
    if isinstance(e, dict):
        return clean(e.get("plate"))
    return clean(e)


def record_plate_snapshots(cps, plates, source="send"):
    """v3.66：发群时把每个 CP 当前的在途车牌锁定进快照。
    只写首次（已有快照的 CP 不覆盖）：同事装好货后把车牌改回占位车牌，重发时仍用装货当时发出去的车牌。"""
    pairs = {}
    for cp in cps or []:
        cp = clean(cp)
        pl = clean((plates or {}).get(cp))
        if cp and pl:
            pairs[cp] = pl
    if not pairs:
        return 0
    with _PLATE_SNAPSHOT_LOCK:
        cur = plate_snapshot_load()
        changed = 0
        for cp, pl in pairs.items():
            if cur.get(cp):
                continue
            cur[cp] = {"plate": pl, "at": state_now(), "source": source}
            changed += 1
        if not changed:
            return 0
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = PLATE_SNAPSHOT_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=1)
            os.replace(tmp, PLATE_SNAPSHOT_PATH)
            _PLATE_SNAPSHOT_MEM["mtime"] = os.path.getmtime(PLATE_SNAPSHOT_PATH)
            _PLATE_SNAPSHOT_MEM["data"] = cur
        except Exception as exc:
            log("plate snapshot save failed: %s" % exc)
            return 0
    return changed


def unit_cp_plates(state, unit):
    """从当前 state 明细里取发送单元覆盖的各 CP 实时车牌（合并单元取明细原始车牌 _origPlate / 车牌号）。"""
    cps = []
    unit_rows = unit.get("rows") or [unit.get("row") or {}]
    for r_ in unit_rows:
        for cp in cp_tokens(r_):
            if cp not in cps:
                cps.append(cp)
    for cp in unit.get("cps") or []:
        if cp not in cps:
            cps.append(cp)
    want = set(cps)
    plates = {}
    if want:
        for d in (state or {}).get("detailRows") or []:
            cp = clean(d.get("cp单号"))
            if cp in want and cp not in plates:
                pl = clean(d.get("_origPlate")) or clean(d.get("车牌号"))
                if pl:
                    plates[cp] = pl
    return cps, plates


def vehicle_addresses(r, detail_index=None):
    """整理一辆车的收货地址与对应体积（按地址归并，保持出现顺序）。

    返回 [{addr, volume, qty, cps}]；明细缺失时退回汇总行（仅一个地址、只有总体积）。
    """
    car = clean(r.get("车牌号"))
    site = clean(r.get("服务平台"))
    tid = r.get("_trip")
    details = []
    if detail_index:
        details = list(detail_index["exact"].get((car, site, tid)) or [])
        if not details:
            details = list(detail_index.get("by_car_trip", {}).get((car, tid)) or [])
        if not details and tid is None:
            details = list(detail_index["by_car"].get(car) or [])
    groups = []
    seen = {}
    for d in details:
        addr = clean(d.get("收货地址"))
        if not addr:
            continue
        g = seen.get(addr)
        if g is None:
            g = {"addr": addr, "volume": 0.0, "qty": 0.0, "cps": [], "cp_plates": {}, "cats": {}, "dests": {}}
            seen[addr] = g
            groups.append(g)
        try:
            g["volume"] += float(d.get("体积") or 0)
        except Exception:
            pass
        # v3.39：按客户/地址分组累计品类方数（通常一张 CP 一个品类，冰洗可能同单混装）
        dcats = d.get("_cats")
        if not dcats:
            cp0 = clean(d.get("cp单号"))
            if cp0:
                inf = _anto_items_load().get(cp0) or {}
                dcats = inf.get("cats") or []
        for c in dcats or []:
            nm = clean(c.get("name"))
            if not nm:
                continue
            e = g["cats"].get(nm)
            if e is None:
                e = g["cats"][nm] = {"name": nm, "vol": 0.0, "qty": 0.0}
            try:
                e["vol"] += float(c.get("vol") or 0)
                e["qty"] += float(c.get("qty") or 0)
            except Exception:
                pass
        # v3.40：按送货地（收货地址）× 品类 累计构成，供"体积"处拆行
        for ds0 in (d.get("_dests") or []):
            akey = clean(ds0.get("addr")) or clean(ds0.get("name"))
            if not akey:
                continue
            # v3.65：同一地址可能同时是中心仓和渠道仓（如安得物流园里既有安得正品又有京东正品），按简称分行
            _rcv0 = [clean(x) for x in (ds0.get("receivers") or []) if clean(x)]
            _cat0 = " ".join(clean(c.get("name")) for c in (ds0.get("cats") or []) if clean(c.get("name")))
            _lab0 = dest_shortname(ds0.get("addr") or "", None, _rcv0, site=clean(d.get("服务平台")), cat=_cat0)
            if _lab0:
                akey = akey + "|" + _lab0
            de = g["dests"].get(akey)
            if de is None:
                de = g["dests"][akey] = {"addr": clean(ds0.get("addr")), "name": clean(ds0.get("name")),
                                         "receivers": [], "cats": {}}
            for rc in (ds0.get("receivers") or []):
                rc = clean(rc)
                if rc and rc not in de["receivers"]:
                    de["receivers"].append(rc)
            for c in (ds0.get("cats") or []):
                nm = clean(c.get("name"))
                if not nm:
                    continue
                e = de["cats"].get(nm)
                if e is None:
                    e = de["cats"][nm] = {"name": nm, "vol": 0.0, "qty": 0.0}
                try:
                    e["vol"] += float(c.get("vol") or 0)
                    e["qty"] += float(c.get("qty") or 0)
                except Exception:
                    pass
        try:
            g["qty"] += float(d.get("台数") or 0)
        except Exception:
            pass
        cp = clean(d.get("cp单号"))
        if cp and cp not in g["cps"]:
            g["cps"].append(cp)
        # v3.18：记录该 CP 在系统里登记的在途车牌（合并消息里明细车牌会被统一改成真实车牌，原车牌存在 _origPlate）
        # v3.71：在途车牌 = 车辆在途时订单里的车牌，始终取订单当前车牌（不再用发群快照锁定）
        plate = clean(d.get("_origPlate")) or clean(d.get("车牌号"))
        if cp and plate and cp not in g["cp_plates"]:
            g["cp_plates"][cp] = plate
    if not groups:
        addrs = [a.strip() for a in re.split(r"[；;]+", str(r.get("收货地址") or "")) if a.strip()]
        addrs = list(dict.fromkeys(addrs))
        if addrs:
            groups = [{"addr": a, "volume": None, "qty": None, "cps": [], "cp_plates": {}} for a in addrs]
    return groups


def cp_confirm_time_index(state):
    """按 (车牌号, 趟次, CP单号) 建每个 CP 的确认（最终生成在途）时间索引，精确到分钟。"""
    idx = {}
    for d in (state or {}).get("detailRows") or []:
        cp = clean(d.get("cp单号"))
        car = clean(d.get("车牌号"))
        t = minute_part(d.get("日期") or d.get("_dispatchTime") or "")
        if not cp or not t:
            continue
        idx[(car, d.get("_trip"), cp)] = t
        idx.setdefault((car, None, cp), t)
    return idx


def build_vehicle_messages(state=None, rows=None, show_cp_plates=False):
    """群里发送的「每车一条信息」：无统计合计，各字段独立成行。

    规则：
    - 首行显示该车最后一次（最新）CP 确认的时间（不再加「在途时间：」前缀）；
    - 多个 CP 单号 / 多个收货地址：每个各占一行（地址按 地址1/地址2/地址3 标注）；
      CP 单号后跟该 CP 自己的确认时间（两个空格分隔）；
    - 送多个地址（多个客户）时，体积拆成「客户1 xx方 / 客户2 xx方 … 合计 xx方」；
      只有一个地址时保持一行总体积「xx方」；
    - show_cp_plates=True（仅按司机合并的群消息）时，每个客户行后附该客户各 CP 在系统里
      登记的在途车牌号，按出现顺序标 1号、2号、3号……（不限个数，有 4号/5号…也会依次列出），供后勤区分。
    """
    if rows is None:
        rows = (state or {}).get("summaryRows") or []
    detail_index = vehicle_detail_index(state) if state else {}
    cp_times = cp_confirm_time_index(state) if state else {}
    msgs = []
    for r in rows:
        groups = vehicle_addresses(r, detail_index)
        # 地址顺序与汇总表（按车汇总的收货地址列）保持一致，未知的排后面
        sum_addrs = [a.strip() for a in re.split(r"[；;]+", str(r.get("收货地址") or "")) if a.strip()]
        sum_addrs = list(dict.fromkeys(sum_addrs))
        if groups and sum_addrs:
            groups.sort(key=lambda g: sum_addrs.index(g["addr"]) if g["addr"] in sum_addrs else len(sum_addrs))
        # CP 单号顺序同样以汇总表为准，明细里多出的补充在后
        cps = []
        for cp in cp_tokens(r):
            if cp not in cps:
                cps.append(cp)
        for g in groups:
            for cp in g["cps"]:
                if cp not in cps:
                    cps.append(cp)

        # 每个 CP 的确认时间（优先按本车本趟明细，缺失则退回汇总行日期）
        car = clean(r.get("车牌号"))
        tid = r.get("_trip")
        cp_time_map = {}
        for cp in cps:
            t = cp_times.get((car, tid, cp)) or cp_times.get((car, None, cp)) or ""
            if t:
                cp_time_map[cp] = t
        valid_times = [minute_part(t) for t in cp_time_map.values() if minute_part(t)]
        # 整条信息开头的时间 = 该车最后一单 CP 确认的时间（最新）
        final_time = max(valid_times) if valid_times else latest_stamp_text(r.get("日期"))
        lines = []
        if final_time:
            lines.append(final_time)
        lines.extend([
            anto_base_line(r),
            # v3.76：抬头车牌用装货时的真实车牌（ocrVehicleCard），在途被改回虚假车牌也不影响抬头
            (clean(r.get("_ocrPlate")) or clean(r.get("车牌号")) or "-"),
            r.get("司机名字") or "-",
            r.get("电话") or "-",
            "%s台" % fmt_num(r.get("台数"), 0),
        ])

        site_name = clean(r.get("服务平台"))
        # v3.49：芜湖平台（含芜湖清水基干中心）的体积行一律保留「（在途车牌：1号 …）」；
        # 其他基地维持原逻辑（仅按司机合并的消息 show_cp_plates=True 才附在途车牌）
        want_plates = show_cp_plates or ("芜湖" in site_name)

        def _plates_suffix(g):
            if not want_plates:
                return ""
            seen_p = []
            for cp in cps:
                pl = (g.get("cp_plates") or {}).get(cp)
                if pl and pl not in seen_p:
                    seen_p.append(pl)
            for cp in g.get("cps") or []:
                pl = (g.get("cp_plates") or {}).get(cp)
                if pl and pl not in seen_p:
                    seen_p.append(pl)
            if not seen_p:
                return ""
            return "（在途车牌：%s）" % "；".join(
                "%d号 %s" % (j, pl) for j, pl in enumerate(seen_p, 1))

        def _plates_suffix_multi(gs):
            """v3.66：合并后的一行可能对应多个地址组，按 CP 顺序汇总各组的在途车牌（去重，依次标 1号/2号…）。"""
            if not want_plates:
                return ""
            seen_p = []
            cp_order = list(cps)
            for g in gs:
                for cp in g.get("cps") or []:
                    if cp not in cp_order:
                        cp_order.append(cp)
            for cp in cp_order:
                for g in gs:
                    pl = (g.get("cp_plates") or {}).get(cp)
                    if pl and pl not in seen_p:
                        seen_p.append(pl)
            if not seen_p:
                return ""
            return "（在途车牌：%s）" % "；".join(
                "%d号 %s" % (j, pl) for j, pl in enumerate(seen_p, 1))

        # v3.49：所有车辆（单地址/多地址、单构成/多构成）的体积行统一按 (送货地址城市 × 品类) 逐行输出；
        # v3.66：同一客户（同一简称 + 同一品类）的多行合并为一行（体积累加、在途车牌去重合并），
        # 避免出现两个「贵阳京东」、两个「贵阳安得」；多行时补「合计 xx方」，只有一行时不写冗余合计。
        seg_pairs = []
        if groups:
            for g in groups:
                segs = anto_volume_segments(g, full=True)
                if not segs:
                    seg_pairs = []
                    break
                for sg in segs:
                    seg_pairs.append((g, sg))
        if seg_pairs:
            merged_segs = []
            m_idx = {}
            for g, sg in seg_pairs:
                lab = dest_shortname(sg.get("addr"), sg.get("city"), sg.get("receivers"), site=site_name, cat=sg.get("cat")) or clean(sg.get("label"))
                cat = clean(sg.get("cat"))
                key = (lab, cat) if lab else ("#", clean(sg.get("addr")), cat)
                m = m_idx.get(key)
                if m is None:
                    m = {"label": lab, "fallback": clean(sg.get("label")), "cat": cat, "vol": 0.0, "groups": []}
                    m_idx[key] = m
                    merged_segs.append(m)
                try:
                    m["vol"] += float(sg.get("vol") or 0)
                except Exception:
                    pass
                if not any(x is g for x in m["groups"]):
                    m["groups"].append(g)
            for m in merged_segs:
                # v3.79：品类为「其他」（恒安外部业务未细分品类）时体积行不显示「其他」二字
                cat_txt = "" if clean(m["cat"]) == "其他" else clean(m["cat"])
                parts = [x for x in (m["label"] or m["fallback"], cat_txt) if x]
                parts.append("%s方" % fmt_num(m["vol"], 4))
                line = " ".join(parts)
                if want_plates:
                    line += _plates_suffix_multi(m["groups"])
                lines.append(line)
            if len(merged_segs) > 1:
                total_vol = sum(float(g["volume"] or 0) for g in groups)
                total = r.get("体积")
                lines.append("合计 %s方" % fmt_num(total if total is not None else total_vol, 4))
        elif len(groups) > 1:
            if len(anto_cat_sorted(r.get("_cats"))) > 1:
                # 多地址但完全没有明细（如仅合并了 _cats）：按整车品类拆行，避免丢掉品类
                for c in anto_cat_sorted(r.get("_cats")):
                    lines.append("%s %s方" % (c["name"], fmt_num(c.get("vol"), 4)))
                lines.append("合计 %s方" % fmt_num(r.get("体积"), 4))
            else:
                split_ok = all(g["volume"] is not None for g in groups)
                if split_ok:
                    # 无品类明细的兜底：按客户列出体积（附在途车牌，按平台规则）
                    for i, g in enumerate(groups, 1):
                        line = "客户%d %s方" % (i, fmt_num(g["volume"], 4))
                        gt = anto_group_cats_text(g)
                        if gt:
                            line += "  " + gt
                        line += _plates_suffix(g)
                        lines.append(line)
                    total_vol = sum(float(g["volume"] or 0) for g in groups)
                    total = r.get("体积")
                    lines.append("合计 %s方" % fmt_num(total if total is not None else total_vol, 4))
                else:
                    line = "%s方" % fmt_num(r.get("体积"), 4)
                    if groups:
                        line += _plates_suffix(groups[0])
                    lines.append(line)
        else:
            line = "%s方" % fmt_num(r.get("体积"), 4)
            if groups:
                line += _plates_suffix(groups[0])
            lines.append(line)
        lines.append("毛重 %s吨" % fmt_num(r.get("毛重"), 3))
        # v3.42：体积行按送货地×品类拆开后，不再单列「品类：」行（按用户 12-22 合肥基干中心示例格式）
        # v3.38：装货仓不再单列仓名行，只在服务平台行显示「N装」（见 anto_base_line）
        for cp in cps:
            ct = cp_time_map.get(cp) or ""
            lines.append("%s  %s" % (cp, ct) if ct else cp)
        addrs = list(dict.fromkeys(clean(g.get("addr")) for g in groups if clean(g.get("addr"))))
        if addrs:
            # v3.66：多个地址分行显示（不再用分号拼在一行）
            lines.append("地址：%s" % addrs[0])
            for a in addrs[1:]:
                lines.append(a)
        msgs.append("\n".join(lines))
    return msgs


# 部分平台（芜湖清水基干中心）的群消息特殊规则：
# 工作人员为不同体积档位先填了虚假车牌把订单锁成待装车，同一位司机名下的多张 CP 单实际是同一辆真实车；
# 发群时以「司机」为固定值合并成一条信息，车牌号取组内「单张 CP 单体积最大」的那一单的车牌。
# 只影响发到企业微信群的文字，Excel/明细/操作台表格仍按系统原始数据。
DRIVER_MERGE_GAP_MINUTES = 180  # 同司机相邻确认时间间隔 ≤ 3 小时视为同一批装车（同一辆真实车）


def _row_confirm_minute(row):
    return minute_part((row or {}).get("日期") or (row or {}).get("_dispatchTime") or "")


def _parse_minute(text):
    try:
        return datetime.datetime.strptime(str(text)[:16], "%Y-%m-%d %H:%M")
    except Exception:
        return None


def _driver_rule_clusters(rule_rows):
    """v3.75：以「司机」为固定值把同一平台同一司机的所有 CP 归为一车（同一司机 = 同一辆车）。
    不再按确认时间间隔切分，也不再按订单当前车牌拆分 —— 上游把 CP 改挂到别的车牌、或货物明细被调整后，
    这些 CP 仍归属该司机的固定车号（由司机匹配次数最多的车号决定），一条信息里固定带全部 CP 单号。
    返回 [(cluster_key, [rows...])]。"""
    buckets = {}
    order = []
    for r in rule_rows or []:
        drv = clean(r.get("司机名字"))
        site = clean(r.get("服务平台"))
        if not drv:
            continue
        k = (site, drv)
        if k not in buckets:
            buckets[k] = []
            order.append(k)
        buckets[k].append(r)
    return [("%s|%s" % (site, drv), buckets[(site, drv)]) for (site, drv) in order]


def _plate_candidates(state, pool_rows):
    """收集一批行（同司机同批）里出现过的车牌及各自「单张 CP 单最大体积」。
    优先按明细行逐张 CP 比较；明细缺失时退回按汇总行体积比较。返回 {车牌: 最大单张体积}（保持首次出现顺序）。"""
    detail_index = vehicle_detail_index(state)
    cands = {}
    for r in pool_rows or []:
        car = clean(r.get("车牌号"))
        site = clean(r.get("服务平台"))
        tid = r.get("_trip")
        details = []
        if detail_index:
            details = list(detail_index["exact"].get((car, site, tid)) or [])
            if not details:
                details = list(detail_index.get("by_car_trip", {}).get((car, tid)) or [])
        items = []
        for d in details:
            try:
                vol = float(d.get("体积") or 0)
            except Exception:
                vol = 0.0
            # v3.71：在途车牌始终取订单当前车牌（不再用发群快照锁定）
            items.append((vol, clean(d.get("车牌号")) or car))
        if not items:
            try:
                vol = float(r.get("体积") or 0)
            except Exception:
                vol = 0.0
            items.append((vol, car))
        for vol, plate in items:
            if not plate:
                continue
            if plate not in cands or vol > cands[plate] + 1e-9:
                cands[plate] = vol
    return cands


def _pick_plate_by_max_cp_volume(state, pool_rows):
    """在一批行（同司机同批）里，取「单张 CP 单体积最大」的那一单的车牌号（v3.19 起仅作历史无记录时的退化规则）。"""
    cands = _plate_candidates(state, pool_rows)
    best_plate, best_vol = "", None
    for plate, vol in cands.items():
        if best_vol is None or vol > best_vol + 1e-9:
            best_vol = vol
            best_plate = plate
    return best_plate


# ---- v3.19：过去 30 天「司机-车牌」匹配次数统计（用于确认真实车牌的第二条依据）----
DRIVER_PLATE_HISTORY_DAYS = 30
PLATE_HISTORY_TTL_SECONDS = 1800  # 历史统计缓存 30 分钟
_PLATE_HISTORY_LOCK = threading.Lock()
_PLATE_HISTORY_MEM = {"at": 0.0, "data": None}


def _plate_history_path():
    return os.path.join(CACHE_DIR, "plate_history_30d.json")


def _driver_plate_site_key(site):
    """历史统计用的平台归一化键：芜湖清水基干中心早期在系统里叫「芜湖基干中心」，两者视为同一平台合并统计。"""
    s = clean(site)
    for canon in driver_plate_sites():
        if s == canon or s == canon.replace("清水", ""):
            return canon
    return s


def _build_plate_history():
    """拉取过去 30 天（按确认时间）已确认发车的订单，按 服务平台 → 司机 → 车牌 统计出现次数。"""
    now = datetime.datetime.now()
    start_day = (now - datetime.timedelta(days=DRIVER_PLATE_HISTORY_DAYS)).date()
    # 创建时间可能早于确认时间，查询起点再向前回看 CONFIRM_LOOKBACK_DAYS 天，再本地按确认时间过滤
    q_start = (start_day - datetime.timedelta(days=CONFIRM_LOOKBACK_DAYS)).strftime("%Y-%m-%d 00:00:00")
    q_end = now.strftime("%Y-%m-%d 23:59:59")
    # 一次取大页（30 天约 600 条，2 页内），避免 100 条/页翻页时接口排序变化导致跨页重复、去重后丢单
    raw = ANNTO.query_by_page(q_start, q_end, page_size=1000)
    cutoff = start_day.strftime("%Y-%m-%d 00:00:00")
    rule_sites = set(driver_plate_sites())
    pending_cutoff = (now - datetime.timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    counts = {}
    pending = []
    n = 0
    for o in raw or []:
        if _site_excluded_entry(o.get("siteName"), o.get("siteCode")):
            continue  # v3.21：被排除平台（如佛山基干中心）不参与统计
        site = _driver_plate_site_key(o.get("siteName"))
        drv = clean(o.get("driver"))
        plate = clean(o.get("vehicleCard"))
        if not drv or not plate:
            continue
        status = clean(o.get("dispatchStatus"))
        # 规则平台（芜湖清水）近 7 天还没完成装车/在途的订单：自动发送前做「同司机同批齐套」扣留判断
        if site in rule_sites and status not in VEHICLE_READY_STATUS_CODES:
            cp = clean(o.get("dispatchNo"))
            ctime = clean(o.get("createTime"))
            if cp and (not ctime or ctime >= pending_cutoff):
                pending.append({"site": site, "driver": drv, "cp": cp, "plate": plate,
                                "status": status, "createTime": ctime})
        t = clean(o.get("finalDispatchTime") or o.get("dispatchTime"))
        if not t or t < cutoff:
            continue
        d = counts.setdefault(site, {}).setdefault(drv, {})
        d[plate] = int(d.get(plate, 0)) + 1
        n += 1
    return {"fetchedAt": state_now(), "days": DRIVER_PLATE_HISTORY_DAYS, "orders": n,
            "counts": counts, "pending": pending}


def _plate_history_fresh(data, now_ts=None):
    if not data:
        return False
    try:
        ts = datetime.datetime.strptime(str(data.get("fetchedAt"))[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return False
    return ((now_ts or time.time()) - ts) < PLATE_HISTORY_TTL_SECONDS


def plate_history(force=False):
    """过去 30 天各平台/司机/车牌匹配次数（内存 + .cache/plate_history_30d.json 缓存，30 分钟刷新）。"""
    global _PLATE_HISTORY_MEM
    scope = annto_request.get()
    if scope and scope["keys"]:
        # 单账号的司机记录不能污染全账号定时任务的缓存。
        if force or scope["history"] is None:
            try:
                scope["history"] = _build_plate_history()
            except AnntoError as exc:
                log("single account plate history unavailable: %s" % exc)
                scope["history"] = {}  # 仍可用本批车牌，不能借用另一账号的记录
        return scope["history"]
    with _PLATE_HISTORY_LOCK:
        mem = _PLATE_HISTORY_MEM or {}
        if not force and mem.get("data") and (time.time() - float(mem.get("at") or 0)) < PLATE_HISTORY_TTL_SECONDS:
            return mem["data"]
        file_data = None
        try:
            with open(_plate_history_path(), "r", encoding="utf-8") as f:
                file_data = json.load(f)
        except Exception:
            file_data = None
        if not force and _plate_history_fresh(file_data):
            _PLATE_HISTORY_MEM = {"at": time.time(), "data": file_data}
            return file_data
        try:
            data = _build_plate_history()
            try:
                with open(_plate_history_path(), "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
            except Exception as exc:
                log("plate history save failed: %s" % exc)
            _PLATE_HISTORY_MEM = {"at": time.time(), "data": data}
            log("plate history refreshed: %d orders, %d sites" % (
                int(data.get("orders") or 0), len(data.get("counts") or {})))
            return data
        except Exception as exc:
            log("plate history refresh failed: %s" % exc)
            data = dict(file_data or {"fetchedAt": "", "days": DRIVER_PLATE_HISTORY_DAYS, "orders": 0, "counts": {}},
                        refreshFailed=True)   # 车牌次数仍可参考，未装车清单已过期，不能用来放行
            # 失败时 5 分钟后再重试，避免每次发送都卡在失败的查询上
            _PLATE_HISTORY_MEM = {"at": time.time() - max(0, PLATE_HISTORY_TTL_SECONDS - 300), "data": data}
            return data


def driver_plate_counts(site, driver, history=None):
    """某平台某司机过去 30 天各车牌的匹配次数（dict：车牌 → 次数）。"""
    h = history if history is not None else plate_history()
    return (((h or {}).get("counts") or {}).get(_driver_plate_site_key(site)) or {}).get(clean(driver)) or {}


# ---- v3.75：司机固定车号 + 固定 CP 清单（发群时锁定，之后不因上游改车牌/改货物而变化）----
DRIVER_FIX_PATH = os.path.join(CACHE_DIR, "driver_plate_fix.json")
DRIVER_FIX_LOCK = threading.Lock()


def _driver_fix_key(site, driver):
    return "%s|%s" % (_driver_plate_site_key(site), clean(driver))


def driver_fix_load():
    try:
        with open(DRIVER_FIX_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("units"), dict):
            return d
    except Exception:
        pass
    return {"units": {}}


def driver_fix_get(site, driver):
    """取某平台某司机已固定的车号/CP 清单（没有返回 {}）。"""
    if not (clean(site) and clean(driver)):
        return {}
    return (driver_fix_load().get("units") or {}).get(_driver_fix_key(site, driver)) or {}


PLATE_RE = re.compile(r"^[\u4e00-\u9fa5][A-Z][A-Z0-9]{4,5}[A-Z0-9挂学警港澳]$")


def driver_fix_set(site, driver, plate):
    """人工校准「司机 → 固定车号」，用于司机换车。只改车号，不改 CP 清单和发送时间。"""
    site, driver = clean(site), clean(driver)
    plate = re.sub(r"[\s·.]+", "", clean(plate)).upper()
    if not (site and driver):
        raise ValueError("缺少中心或司机")
    if not PLATE_RE.match(plate):
        raise ValueError("车牌格式不对，请填完整车牌，例如 皖N12345")
    with DRIVER_FIX_LOCK:
        d = driver_fix_load()
        rec = d.setdefault("units", {}).setdefault(_driver_fix_key(site, driver), {})
        previous = clean(rec.get("plate"))
        rec.update(site=_driver_plate_site_key(site), driver=driver, plate=plate, manualAt=state_now())
        if previous and previous != plate:
            rec["previousPlate"] = previous
        tmp = DRIVER_FIX_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, DRIVER_FIX_PATH)
    log("driver plate calibrated by hand: %s|%s %s -> %s" % (site, driver, previous or "-", plate))
    return dict(rec)


def driver_fix_save(site, driver, plate, cps=None, msg="", when=None):
    """记录「司机 → 固定车号 + 固定 CP 单号清单」：已发过群后锁定，后续新 CP 并进同一辆车（同一车号）。"""
    site, driver, plate = clean(site), clean(driver), clean(plate)
    if not (site and driver and plate):
        return {}
    with DRIVER_FIX_LOCK:
        d = driver_fix_load()
        units = d.setdefault("units", {})
        k = _driver_fix_key(site, driver)
        rec = units.get(k) or {}
        rec["site"] = _driver_plate_site_key(site)
        rec["driver"] = driver
        rec["plate"] = plate
        merged_cps = list(rec.get("cps") or [])
        for cp in cps or []:
            cp = clean(cp)
            if cp and cp not in merged_cps:
                merged_cps.append(cp)
        rec["cps"] = merged_cps
        if msg:
            rec["msg"] = msg
        if not rec.get("firstSentAt"):
            rec["firstSentAt"] = when or state_now()
        rec["lastSentAt"] = when or state_now()
        units[k] = rec
        tmp = DRIVER_FIX_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            os.replace(tmp, DRIVER_FIX_PATH)
        except Exception as exc:
            log("driver fix save failed: %s" % exc)
        return rec


def _pick_driver_history_plate(site, drv, prefer_plates=None, cands=None):
    """司机过去 30 天匹配次数最多的车号（次数相同优先本批出现过的，再比本批单张最大体积）。"""
    if not (clean(site) and clean(drv)):
        return ""
    hist = driver_plate_counts(site, drv) or {}
    prefer = set(prefer_plates or [])
    best, best_key = "", None
    for plate, cnt in hist.items():
        try:
            c = int(cnt or 0)
        except Exception:
            c = 0
        if c <= 0:
            continue
        in_batch = 1 if plate in prefer else 0
        try:
            vol = float((cands or {}).get(plate, 0) or 0)
        except Exception:
            vol = 0.0
        key = (c, in_batch, vol)
        if best_key is None or key > best_key:
            best_key, best = key, plate
    return best


PLATE_SOURCES = ("拍照识别", "固定车牌", "近30天常用", "最大一单")
PLATE_FROM_ORDER = "平台登记"      # 普通中心没有拍照识别结果时，用平台订单上登记的车牌
# v4.9 及以前存进页面缓存的旧叫法，读出来时换成新叫法，不必重新获取
_OLD_PLATE_SOURCES = dict(zip(("装货识别", "已固定车号", "30 天最多", "最大体积"), PLATE_SOURCES))


def resolve_real_plate(state, pool_rows):
    """以司机为固定值确定真实车牌，返回 (车牌, 来源)。来源依次是 PLATE_SOURCES 里的四级：
    ① 装货时拍照识别的真实车牌（ocrVehicleCard，同组多张 CP 取出现次数最多的）；
    ② 该司机已固定的车号（发群时锁定，或在页面上人工校准，见 driver_plate_fix.json）；
    ③ 该司机过去 30 天匹配次数最多的车号（即使当前订单已被上游改挂成别的车牌）；
    ④ 都没有时，取本批出现过的车牌里单张 CP 体积最大的。"""
    rows = list(pool_rows or [])
    ocr_stat = {}
    for _r in rows:
        _op = clean(_r.get("_ocrPlate"))
        if _op:
            ocr_stat[_op] = ocr_stat.get(_op, 0) + 1
    if ocr_stat:
        return max(ocr_stat.items(), key=lambda kv: kv[1])[0], PLATE_SOURCES[0]
    site = clean(rows[0].get("服务平台")) if rows else ""
    drv = clean(rows[0].get("司机名字")) if rows else ""
    if site and drv:
        fix = driver_fix_get(site, drv)
        if clean(fix.get("plate")):
            return clean(fix["plate"]), PLATE_SOURCES[1]
    cands = _plate_candidates(state, pool_rows)
    if site and drv:
        if "_historyPlate" in rows[0]:
            top, source = rows[0]["_historyPlate"], rows[0].get("_historySource") or PLATE_SOURCES[2]
            source = _OLD_PLATE_SOURCES.get(source, source)
        else:
            top = _pick_driver_history_plate(site, drv, prefer_plates=list(cands.keys()), cands=cands)
            source = PLATE_SOURCES[2]
        if top:
            return top, source
    best_plate, best_vol = "", None
    for plate, vol in cands.items():
        if best_vol is None or vol > best_vol + 1e-9:
            best_vol, best_plate = vol, plate
    return best_plate, PLATE_SOURCES[3] if best_plate else ""


def _pick_real_plate(state, pool_rows):
    return resolve_real_plate(state, pool_rows)[0]


def build_driver_merged_message(state, group_rows, pool_rows):
    """为「同司机同批」的多行生成一条群消息：司机固定、车牌取组内单张 CP 体积最大的那一单的车牌；
    台数/体积为合计，CP 各占一行（各自确认时间），多地址/多客户按原格式拆分。
    仅用于发到企业微信群里的文字；state/Excel/操作台表格数据不变。"""
    if not group_rows:
        return ""
    # CP 行按确认时间从早到晚排列，方便对照
    group_rows = sorted(group_rows, key=lambda r: (_row_confirm_minute(r) or "", summary_row_key(r)))
    plate = _pick_real_plate(state, pool_rows or group_rows) or clean(group_rows[0].get("车牌号"))
    # 电话优先取真实车牌那一行，其次组内第一个非空
    phone = ""
    for r in list(group_rows) + list(pool_rows or []):
        if clean(r.get("车牌号")) == plate and clean(r.get("电话")):
            phone = clean(r.get("电话"))
            break
    if not phone:
        for r in list(group_rows) + list(pool_rows or []):
            if clean(r.get("电话")):
                phone = clean(r.get("电话"))
                break
    cps = []
    for r in group_rows:
        for cp in cp_tokens(r):
            if cp not in cps:
                cps.append(cp)
    addrs = []
    for r in group_rows:
        for a in re.split(r"[；;]+", str(r.get("收货地址") or "")):
            a = a.strip()
            if a and a not in addrs:
                addrs.append(a)
    qty, vol = 0.0, 0.0
    for r in group_rows:
        try:
            qty += float(r.get("台数") or 0)
        except Exception:
            pass
        try:
            vol += float(r.get("体积") or 0)
        except Exception:
            pass
    gross = 0.0
    for r in group_rows:
        try:
            gross += float(r.get("毛重") or 0)
        except Exception:
            pass
    stamps = [s for s in (_row_confirm_minute(r) for r in group_rows) if s]
    merged = dict(group_rows[0])
    merged["车牌号"] = plate
    merged["_ocrPlate"] = plate
    merged["电话"] = phone
    merged["台数"] = qty
    merged["体积"] = round(vol, 4)
    merged["毛重"] = round(gross, 3)
    merged["cp单号"] = "、".join(cps)
    merged["收货地址"] = "；".join(addrs)
    if stamps:
        merged["日期"] = max(stamps)
    merged["_trip"] = None
    # v3.35：合并组内各行的品类构成（方数/台数）与装货仓
    infos = [{"cats": r.get("_cats") or [], "whs": r.get("_whs") or []}
             for r in group_rows if r.get("_cats") or r.get("_whs")]
    if infos:
        mc, mw, _ = _merge_cats_whs(infos)
        if mc:
            merged["_cats"] = mc
            merged["_catsComplete"] = all(bool(r.get("_cats")) and r.get("_catsComplete") is not False
                                          for r in group_rows)
        if mw:
            merged["_whs"] = mw
    names = []
    for r in group_rows:
        for nm in r.get("_whNames") or []:
            if nm and nm not in names:
                names.append(nm)
    if names:
        merged["_whNames"] = names
    # 把组内各行的明细行重新挂到「固定车牌 + 无趟次」下，复用原有地址/客户体积/CP 时间拼装逻辑
    keys = {(clean(r.get("车牌号")), clean(r.get("服务平台")), r.get("_trip")) for r in group_rows}
    det = []
    for d in (state or {}).get("detailRows") or []:
        dk = (clean(d.get("车牌号")), clean(d.get("服务平台")), d.get("_trip"))
        if dk in keys:
            nd = dict(d)
            # v3.76：抬头车牌用装货真实车牌（plate），括号内在途车牌用订单当前车牌（_origPlate）
            nd["_origPlate"] = clean(d.get("车牌号"))
            nd["车牌号"] = plate
            nd["_trip"] = None
            det.append(nd)
    view = {"detailRows": det}
    msgs = build_vehicle_messages(view, rows=[merged], show_cp_plates=True)
    return msgs[0] if msgs else ""


def build_manual_send_units(state, targets):
    """操作台人工勾选发送的发送单元：普通平台一行一条；
    适用「按司机合并」规则的平台（芜湖清水基干中心）把同司机同批的勾选行合并成一条，
    车牌取该司机本批全部订单（不只勾选的）里单张 CP 体积最大的那一单的车牌。"""
    targets = list(targets or [])
    rule_rows = [r for r in targets if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
    cluster_of, cluster_pool = {}, {}
    if rule_rows:
        all_rule = [r for r in (state.get("summaryRows") or [])
                    if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
        for ck, rows in _driver_rule_clusters(all_rule):
            for r in rows:
                cluster_of[summary_row_key(r)] = ck
            cluster_pool[ck] = rows
    grouped = {}
    slots = []
    for r in targets:
        if not (site_driver_plate_rule(r) and clean(r.get("司机名字"))):
            slots.append(("unit", {"row": r, "rows": [r], "msg": build_vehicle_messages(state, rows=[r])[0],
                                   "cps": cp_tokens(r), "merged": False,
                                   "cp_plates": {cp: clean(r.get("车牌号")) for cp in cp_tokens(r)}}))
            continue
        ck = cluster_of.get(summary_row_key(r)) or ("single|" + summary_row_key(r))
        if ck not in grouped:
            grouped[ck] = []
            slots.append(("cluster", ck))
        grouped[ck].append(r)
    units = []
    for kind, val in slots:
        if kind == "unit":
            units.append(val)
            continue
        rows = grouped[val]
        pool = cluster_pool.get(val) or rows
        # v3.75：以司机为固定值 —— 同一司机的整车信息固定带该司机全部已发车 CP 单号（不只勾选的那几张）
        full_rows = [r for r in pool if row_is_dispatched(r)] or list(rows)
        for r in rows:
            if r not in full_rows:
                full_rows.append(r)
        cps = []
        for r_ in full_rows:
            for cp in cp_tokens(r_):
                if cp and cp not in cps:
                    cps.append(cp)
        cp_plates = {}
        for r_ in full_rows:
            for cp in cp_tokens(r_):
                cp_plates.setdefault(cp, clean(r_.get("车牌号")))
        units.append({"row": full_rows[0], "rows": list(full_rows),
                      "msg": build_driver_merged_message(state, full_rows, pool),
                      "plate": _pick_real_plate(state, pool),
                      "cps": cps, "cp_plates": cp_plates, "merged": True, "mergedByDriver": True})
    return units


def unit_row_keys(units):
    """发送单元覆盖的全部汇总行键（一条合并信息可能对应多行）。"""
    keys = []
    for u in units or []:
        for r in (u.get("rows") or [u.get("row")]):
            k = summary_row_key(r) if r else ""
            if k and k not in keys:
                keys.append(k)
    return keys


def build_short_text(state, rows=None):
    """本地 txt 速览：每车一条信息，车与车之间空一行（与群内发送文字一致）。"""
    msgs = build_vehicle_messages(state, rows=rows)
    if not msgs:
        return "（本次筛选无数据）"
    return "\n\n".join(msgs)


def save_local_exports(state, push_mode=False, push_keys=None):
    """把新数据保存到本地 Excel / TXT（不发群）。

    规则（v3.24 推送时保存 + 与发送同口径 + 严格查重去重）：
    - 只在「推送」时调用（定时推送 / 企微口令导出 / 操作台人工发送选中到群），操作台手动查询不保存；
    - 一次推送最多保存一个 Excel：**只保存本轮按发送逻辑真正发到群里的车辆**（push_keys 为本轮实际
      成功发到群的行键，含芜湖清水按司机合并发送对应的原始行），被扣留/待齐套/未发车的车辆不保存；
      仅入 Excel 的平台（如佛山基干中心）本轮新增/更新的已发车行照常只写 Excel、不发群；
      本轮没有新信息则不保存任何文件；
    - 「新生成」识别沿用原逻辑：按该趟最后一张 CP 确认时间归属；默认只保存已发车（有发车日期）的车，
      待到车/待装车等未发车的不落盘（config.json 的 excelOnlyDispatched 可关闭）；
    - 严格查重：与之前保存过的信息查重去重 —— 整行或 CP 只要保存过就不再保存（内容变化也不重复写）；
      同车同趟后来新增了 CP 时，只保存新增的 CP（按明细重新汇总台数/体积/日期/地址），旧 CP 不重复写入。
    """
    out_dir = local_export_dir()
    os.makedirs(out_dir, exist_ok=True)
    hist = load_history()
    main_rows = state.get("summaryRows") or []
    main_detail_rows = state.get("detailRows") or []
    # v3.23：只入 Excel 的平台（如佛山基干中心）只写进 Excel，不进 TXT 速览、不在操作台展示
    excel_sum_rows = [dict(r, _excelOnly=True) for r in (state.get("excelOnlySummaryRows") or [])]
    excel_det_rows = [dict(r, _excelOnly=True) for r in (state.get("excelOnlyDetailRows") or [])]
    with CONFIG_LOCK:
        only_dispatched = bool(CONFIG.get("excelOnlyDispatched", True))

    held_sum = []
    if push_keys is not None:
        # 与发送同口径：只保留本轮真正发到群里的行（push_keys 为本轮成功发送的行键），
        # 被扣留/待齐套/未发的行不保存；仅入 Excel 平台的行不受此限制（只写 Excel、不发群）
        pk = set(str(k) for k in push_keys)
        kept = [r for r in main_rows if summary_row_key(r) in pk]
        held_sum = [r for r in main_rows if summary_row_key(r) not in pk]
        main_rows = kept
        sent_pairs = set()
        for r in kept:
            plate = clean(r.get("车牌号"))
            for cp in cp_tokens(r):
                sent_pairs.add((plate, cp))
                sent_pairs.add(("", cp))
        main_detail_rows = [r for r in main_detail_rows
                            if (clean(r.get("车牌号")), clean(r.get("cp单号"))) in sent_pairs
                            or ("", clean(r.get("cp单号"))) in sent_pairs]

    rows = main_rows + excel_sum_rows
    detail_rows = main_detail_rows + excel_det_rows

    pending_sum = []   # 未发车而暂存的汇总行
    pending_det = []   # 未发车而暂存的明细行
    new_sum, new_det = [], []
    sig_pairs = []     # 需写入的 [(key, sig)]
    vhist = (hist or {}).get("vehicles") or {}

    def exact_saved(r, kind):
        k = summary_row_key(r) if kind == "S" else detail_row_key(r)
        return bool((vhist.get(k) or {}).get("savedAt"))

    def cp_saved(r, cp):
        return bool((vhist.get(cp_key(r, cp)) or {}).get("savedAt"))

    def trim_summary_to_cps(r, cps):
        """汇总行里只有部分 CP 未保存过时，只保留未保存的 CP，并按明细重新汇总台数/体积/日期/地址。"""
        cpset = set(cps)
        dets = [d for d in main_detail_rows
                if clean(d.get("cp单号")) in cpset and clean(d.get("车牌号")) == clean(r.get("车牌号"))
                and row_is_dispatched(d)]
        out = dict(r)
        out["cp单号"] = "、".join(cps)
        if dets:
            out["台数"] = sum(float(d.get("台数") or 0) for d in dets)
            out["体积"] = round(sum(float(d.get("体积") or 0) for d in dets), 4)
            out["毛重"] = round(sum(float(d.get("毛重") or 0) for d in dets), 3)
            dates = [clean(d.get("日期")) for d in dets if clean(d.get("日期"))]
            if dates:
                out["日期"] = max(dates)
            out["收货地址"] = uniq_join([clean(d.get("收货地址")) for d in dets if clean(d.get("收货地址"))], "；")
        return out

    # 按车汇总行：整行已保存 → 跳过；否则只保留尚未保存过的 CP（全部是新 CP 时按原行保存）
    for r in rows:
        if only_dispatched and not row_is_dispatched(r):
            pending_sum.append(r)
            continue
        if exact_saved(r, "S"):
            continue
        toks = cp_tokens(r)
        if toks:
            unsaved = [cp for cp in toks if not cp_saved(r, cp)]
            if not unsaved:
                continue
            rr = r if len(unsaved) == len(toks) else trim_summary_to_cps(r, unsaved)
        else:
            rr = r
        new_sum.append(rr)
        sig_pairs.append((summary_row_key(rr), row_signature("S", rr)))

    # 按车明细行：整行已保存或该 CP 已保存 → 跳过（严格查重去重）
    for r in detail_rows:
        if only_dispatched and not row_is_dispatched(r):
            pending_det.append(r)
            continue
        if exact_saved(r, "D"):
            continue
        cp = clean(r.get("cp单号"))
        if cp and cp_saved(r, cp):
            continue
        new_det.append(r)
        sig_pairs.append((detail_row_key(r), row_signature("D", r)))

    when = state_now()
    write_sum = new_sum
    write_det = new_det
    saved = {"dir": out_dir, "savedAt": when, "excel": [], "txt": None,
             "newVehicles": len(new_sum), "updatedVehicles": 0,
             "newOrders": len(new_det), "updatedOrders": 0,
             "pendingSkipped": len(pending_sum), "heldSkipped": len(held_sum),
             "skippedVehicles": len(rows), "skippedOrders": len(detail_rows),
             "skipped": False, "message": ""}

    if not write_sum and not write_det:
        saved["skipped"] = True
        if push_mode:
            if not rows and not detail_rows:
                if held_sum:
                    saved["message"] = "本轮推送没有发到群的车辆（%d 车被扣留/待齐套未发），未保存 Excel/TXT" % len(held_sum)
                else:
                    saved["message"] = "本轮推送没有新的在途发货信息，未保存 Excel/TXT"
            elif pending_sum and len(pending_sum) >= len(rows):
                saved["message"] = "本轮推送的新车尚未发车（待到车/待装车），未保存 Excel/TXT"
            else:
                saved["message"] = "本轮推送的新信息均已保存过（已查重去重），未重复保存 Excel/TXT"
        elif not rows and not detail_rows:
            saved["message"] = "本次查询没有发运数据，无需保存 Excel/TXT"
        elif pending_sum and len(pending_sum) >= len(rows):
            saved["message"] = "本次查询的 %d 车均未发车（待到车/待装车），暂不保存 Excel/TXT，发车后会自动保存" % len(rows)
        else:
            saved["message"] = "没有新增数据（共 %d 车：均已保存过或尚未发车），未重复保存 Excel/TXT" % len(rows)
        state["local"] = saved
        return saved

    start = str(state.get("start") or "")
    end = str(state.get("end") or "")
    tag = start.replace("-", "") if start == end else "%s-%s" % (start.replace("-", ""), end.replace("-", ""))
    stamp = datetime.datetime.now().strftime("%H%M%S")
    base = "%s_%s" % (tag or datetime.date.today().strftime("%Y%m%d"), stamp)
    if HAS_XLSX:
        xlsx_path = os.path.join(out_dir, "按车发运数据_%s.xlsx" % base)
        write_xlsx(xlsx_path, write_sum, write_det)
        saved["excel"].append({"name": os.path.basename(xlsx_path), "path": xlsx_path,
                               "size": os.path.getsize(xlsx_path)})
    else:
        for nm, rs in (("汇总", write_sum), ("明细", write_det)):
            if not rs:
                continue
            p = os.path.join(out_dir, "按车发运数据_%s_%s.csv" % (nm, base))
            write_csv(p, rs)
            saved["excel"].append({"name": os.path.basename(p), "path": p, "size": os.path.getsize(p)})
    excel_name = saved["excel"][0]["name"] if saved["excel"] else ""

    saved["skippedVehicles"] = len(rows) - len(write_sum)
    saved["skippedOrders"] = len(detail_rows) - len(write_det)
    parts = []
    if new_sum:
        parts.append("新增 %d 车" % len(new_sum))
    parts.append("%d 单" % len(write_det))
    msg = "本次保存 " + " / ".join(parts)
    excel_only_n = sum(1 for r in write_sum if r.get("_excelOnly"))
    if excel_only_n:
        msg += "（其中仅入 Excel 的平台 %d 车：%s，不在操作台展示也不发群）" % (
            excel_only_n, "、".join(sorted({clean(r.get("服务平台")) for r in write_sum if r.get("_excelOnly")})))
    skipped_n = len(rows) - len(write_sum)
    if skipped_n > 0:
        extra = []
        done_n = skipped_n - len(pending_sum)
        if done_n > 0:
            extra.append("已保存过 %d 车（查重去重）未重复写入" % done_n)
        if pending_sum:
            extra.append("未发车 %d 车暂不保存（发车后自动保存）" % len(pending_sum))
        if extra:
            msg += "；" + "，".join(extra)
    if held_sum:
        msg += "；另有 %d 车被扣留/待齐套未发群，未保存" % len(held_sum)
    saved["skipped"] = False
    saved["message"] = msg

    cp_keys = [cp_key(r, cp) for r in (write_sum + write_det) for cp in cp_tokens(r)]
    mark_saved(sig_pairs, cp_keys, when, excel_name)
    for r in write_sum:
        r["_savedAt"] = when
    txt_path = ""
    txt_rows = [r for r in write_sum if not r.get("_excelOnly")]
    if txt_rows:
        txt_path = os.path.join(out_dir, "发运速览_%s.txt" % base)
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(build_short_text(state, rows=txt_rows))
        saved["txt"] = {"name": os.path.basename(txt_path), "path": txt_path, "size": os.path.getsize(txt_path)}
    try:
        if saved.get("excel"):
            LEDGER.record_export("annto", saved["excel"][0]["path"], txt_path=txt_path,
                                 row_count=len(write_sum), summary=msg)
    except Exception as exc:
        log("record annto export to ledger failed: %s" % exc)
    state["local"] = saved
    return saved


def push_save_after_send(state, res):
    """推送/发送完成后保存本轮 Excel（v3.24）。

    与发送同口径：只保存本轮按发送逻辑真正发到群里的车辆（res.selectedKeys，含芜湖清水按司机
    合并发送对应的原始行）+ 仅入 Excel 平台（如佛山基干中心）本轮新增/更新的已发车行；
    被扣留/待齐套/未发的车辆不保存；与之前保存过的信息查重去重；没有任何新信息则不保存任何文件。
    """
    keys = set(str(k) for k in ((res or {}).get("selectedKeys") or []))
    if int((res or {}).get("sent") or 0) <= 0:
        keys = set()
    try:
        saved = save_local_exports(state, push_mode=True, push_keys=keys)
    except Exception as exc:
        log("push save local exports failed: %s" % exc)
        saved = {"skipped": True, "excel": [], "txt": None, "message": "保存 Excel 失败：%s" % exc}
        state["local"] = saved
    try:
        persist_state(state)
    except Exception as exc:
        log("persist state after push save failed: %s" % exc)
    export_cache_clear()   # 发送/保存后已发标记与本地导出变化，作废查询缓存
    log("push save excel saved=%s msg=%s" % (not bool(saved.get("skipped")), saved.get("message") or ""))
    return saved


def order_confirm_time(o):
    """订单被确认为在途（司机最终生成在途/发车）的时间。"""
    return clean(o.get("dispatchTime")) or clean(o.get("finalDispatchTime"))


def trip_final_confirm_time(orders):
    """该车该趟（同一轮）的最后确认时间 = 最后一单 CP 的确认时间（取最大值）。"""
    vals = [order_confirm_time(o) for o in (orders or [])]
    vals = [v for v in vals if v]
    return max(vals) if vals else ""


def process_rows(raw_rows, include_pending=True, by_trip=True, confirm_start=None, confirm_end=None):
    """整理按车汇总 / 按车明细。

    by_trip=True 时按「车牌 + 趟次」汇总：同一辆车在查询区间内跑了多趟（以抵达划分趟次）时，
    每一趟各自成一行，不会把不同趟/不同司机/不同服务平台的数据合并到同一行。

    confirm_start / confirm_end（YYYY-MM-DD）：按确认时间筛选——每辆车（每趟）以
    「最后一单 CP 的确认时间」落在该日期区间内为准（未确认/未发车的趟不计入）。
    """
    raw_rows = list(raw_rows or [])
    if confirm_start or confirm_end:
        cs = str(confirm_start or "")[:10]
        ce = str(confirm_end or "")[:10]
        kept = []
        by_car_f = defaultdict(list)
        for r in raw_rows:
            by_car_f[clean(r.get("vehicleCard"))].append(r)
        for car, orders in by_car_f.items():
            for tr in group_vehicle_trips(orders):
                ft = trip_final_confirm_time(tr["orders"])
                if not ft:
                    continue
                d = ft[:10]
                if cs and d < cs:
                    continue
                if ce and d > ce:
                    continue
                kept.extend(tr["orders"])
        raw_rows = kept
    recs = []
    trip_of = {}
    if by_trip:
        raw_by_car = defaultdict(list)
        for r in raw_rows or []:
            raw_by_car[clean(r.get("vehicleCard"))].append(r)
        for car, orders in raw_by_car.items():
            for ti, tr in enumerate(group_vehicle_trips(orders)):
                for o in tr["orders"]:
                    trip_of[id(o)] = ti
    for r in raw_rows:
        # 司机最终生成在途（发车）的时间：dispatchTime / finalDispatchTime，精确到分钟显示在「日期」同一栏
        dispatch_time = order_confirm_time(r)
        if not include_pending and not dispatch_time:
            continue
        recs.append({
            "日期": minute_part(dispatch_time),
            "服务平台": clean(r.get("siteName")),
            "车牌号": clean(r.get("vehicleCard")),
            # v3.76：装货时的真实车牌（安得 ocrVehicleCard；车辆在途后 vehicleCard 可能被改回虚假车牌）
            "_ocrPlate": clean(r.get("ocrVehicleCard")),
            "_accountId": clean(r.get("_accountId")),
            "_accountName": clean(r.get("_accountName")),
            "司机名字": clean(r.get("driver")),
            "电话": clean(r.get("driverContactWay")),
            "台数": float(r.get("loadedEa") or 0),
            "体积": float(r.get("loadedVolume") or 0),
            "毛重": round(float(r.get("totalGrossWeight") or 0) / 1000.0, 3),
            "cp单号": clean(r.get("dispatchNo")),
            "收货地址": clean(r.get("receiverDetailAddr")),
            "_dispatchTime": dispatch_time,
            "_createTime": clean(r.get("createTime")),
            "_status": STATUS_MAP.get(clean(r.get("dispatchStatus")), clean(r.get("dispatchStatus"))),
            "_city": clean(r.get("receiverCityName")),
            "_trip": (trip_of.get(id(r), 0) if by_trip else 0),
            # v3.35：发货仓（安得 whNames，逗号拼接的多个仓库名）
            "_whNames": split_wh_names(r.get("whNames")),
        })

    by_car = defaultdict(list)
    for x in recs:
        by_car[x["车牌号"]].append(x)

    cars_sorted = sorted(by_car.keys(), key=lambda car: (by_car[car][0]["服务平台"], car))

    detail_rows = []
    for car in cars_sorted:
        vs = sorted(by_car[car], key=lambda x: (x["_trip"], x["_dispatchTime"] != "", x["_dispatchTime"], x["_createTime"]), reverse=True)
        detail_rows.extend(vs)

    summary_rows = []
    for car in cars_sorted:
        trips = defaultdict(list)
        for x in by_car[car]:
            trips[x["_trip"]].append(x)
        for ti in sorted(trips.keys()):
            vs = trips[ti]
            first = vs[0]
            # 按车汇总每车只显示一次时间，且取该车最后一次（最新）生成在途/确认的时间
            disp_times = [x["_dispatchTime"] for x in vs if x["_dispatchTime"]]
            wh_names = []
            for x in vs:
                for w in x.get("_whNames") or []:
                    if w not in wh_names:
                        wh_names.append(w)
            ocr_stat = {}
            for x in vs:
                _op = clean(x.get("_ocrPlate"))
                if _op:
                    ocr_stat[_op] = ocr_stat.get(_op, 0) + 1
            ocr_plate = max(ocr_stat.items(), key=lambda kv: kv[1])[0] if ocr_stat else ""
            st_seen = []
            for x in vs:
                sn = clean(x.get("_status"))
                if sn and sn not in st_seen:
                    st_seen.append(sn)
            st_seen.sort(key=lambda s: STATUS_ORDER.index(s) if s in STATUS_ORDER else 99)
            summary_rows.append({
                "日期": minute_part(max(disp_times)) if disp_times else "",
                "服务平台": first["服务平台"],
                "车牌号": car,
                "_ocrPlate": ocr_plate,
                "司机名字": first["司机名字"],
                "电话": first["电话"],
                "台数": sum(x["台数"] for x in vs),
                "体积": round(sum(x["体积"] for x in vs), 4),
                "毛重": round(sum(x["毛重"] for x in vs), 3),
                "cp单号": uniq_join([x["cp单号"] for x in vs], "、"),
                "收货地址": uniq_join([x["收货地址"] for x in vs], "；"),
                "_status": " / ".join(st_seen),
                "_statuses": st_seen,
                "_trip": ti,
                "_whNames": wh_names,
                "_accountId": clean(first.get("_accountId")),
                "_accountName": clean(first.get("_accountName")),
            })

    pending_orders = sum(1 for x in recs if not x["_dispatchTime"])
    pending_vehicles = sum(1 for car in cars_sorted if not any(x["_dispatchTime"] for x in by_car[car]))
    status_counter = defaultdict(int)
    for x in recs:
        status_counter[x["_status"]] += 1
    status_counts = [{"name": name, "count": status_counter.get(name, 0)} for name in STATUS_ORDER if status_counter.get(name, 0) > 0]
    for name, count in status_counter.items():
        if name not in STATUS_ORDER:
            status_counts.append({"name": name, "count": count})

    stats = {
        "orders": len(recs),
        "vehicles": len(cars_sorted),
        "qty": sum(x["台数"] for x in recs),
        "volume": round(sum(x["体积"] for x in recs), 4),
        "gross": round(sum(x["毛重"] for x in recs), 3),
        "pendingOrders": pending_orders,
        "pendingVehicles": pending_vehicles,
        "sites": len({x["服务平台"] for x in recs if x["服务平台"]}),
        "cities": len({x["_city"] for x in recs if x["_city"]}),
    }

    def public_row(r):
        out = {k: (int(round(r[k])) if k == "台数" else (round(float(r[k]), 4) if k == "体积" else (round(float(r[k]), 3) if k == "毛重" else r[k]))) for k in COLUMNS}
        out["_trip"] = int(r.get("_trip") or 0)
        out["_whNames"] = list(r.get("_whNames") or [])
        out["_ocrPlate"] = clean(r.get("_ocrPlate"))
        if r.get("_accountId"):
            out["_accountId"] = clean(r.get("_accountId"))
        if r.get("_accountName"):
            out["_accountName"] = clean(r.get("_accountName"))
        if r.get("_status"):
            out["_status"] = clean(r.get("_status"))
        if r.get("_statuses"):
            out["_statuses"] = list(r.get("_statuses") or [])
        return out

    return {
        "stats": stats,
        "statusCounts": status_counts,
        "summaryRows": [public_row(r) for r in summary_rows],
        "detailRows": [public_row(r) for r in detail_rows],
    }


def undeparted_rows(raw_rows, start, end):
    """整趟都还没有确认时间的车，单独整理成（汇总行, 明细行）。

    这些车没有归属日期，按建单日期判断是否在所选范围内（_inRange）。只用于查看和手动导出：
    不进 summaryRows，因此不会进入群消息、默认勾选、发送账本和发送后的归档。
    范围外的也保留，芜湖清水要靠它们列出司机名下还没装车的单。
    """
    groups, by_car = [], defaultdict(list)
    for o in raw_rows or []:
        if clean(o.get("dispatchNo")):
            by_car[clean(o.get("vehicleCard"))].append(o)
    for car, orders in by_car.items():
        # 没有车牌的单互相没有关系，不能按「空车牌」并成一车
        trips = [t["orders"] for t in group_vehicle_trips(orders)] if car else [[o] for o in orders]
        groups.extend(t for t in trips if not trip_final_confirm_time(t))
    summary, detail = [], []
    for orders in groups:
        part = process_rows(orders, by_trip=False)
        created = {clean(o.get("dispatchNo")): clean(o.get("createTime")) for o in orders}
        row = part["summaryRows"][0]
        key = "P|%s|%s|%s" % (row["服务平台"], row["车牌号"], row["cp单号"])
        for r in [row] + part["detailRows"]:
            r.update(_pendingOnly=True, _trip=key,
                     _createdAt=max(created.get(cp, "") for cp in cp_tokens(r)))
        row.update(_key=key, _inRange=any(start <= t[:10] <= end for t in created.values()))
        summary.append(row)
        detail.extend(part["detailRows"])
    summary.sort(key=lambda r: (r["服务平台"], r["_createdAt"], r["_key"]))
    return summary, detail


def split_tokens(text):
    """把逗号/分号/空格分隔的文本拆成去重后的列表。"""
    out = []
    for seg in re.split(r"[,，;；\s]+", str(text or "").strip()):
        seg = seg.strip()
        if seg and seg not in out:
            out.append(seg)
    return out


def parse_dt_input(value, is_end=False):
    """解析前端 datetime-local / 日期 / 日期时间字符串，返回 YYYY-MM-DD HH:MM:SS。"""
    s = str(value or "").strip().replace("T", " ").replace("/", "-")
    if not s:
        raise ValueError("时间不能为空")
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = (23, 59, 59) if is_end else (0, 0, 0)
        return "%04d-%02d-%02d %02d:%02d:%02d" % (y, mo, d, hh, mm, ss)
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})[ ](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$", s)
    if not m:
        raise ValueError("时间格式应为 YYYY-MM-DD HH:MM")
    y, mo, d, hh, mm = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
    ss = int(m.group(6)) if m.group(6) else (59 if is_end else 0)
    try:
        dt = datetime.datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        raise ValueError("时间无效：%s" % s)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def normalize_export_request(body):
    """把操作台提交的筛选条件规范化成安得接口查询参数与展示文案。"""
    body = body or {}
    cs_raw = body.get("createStart") or body.get("createTimeStart")
    ce_raw = body.get("createEnd") or body.get("createTimeEnd")
    if not cs_raw or not ce_raw:
        start_date = str(body.get("start") or "").strip()
        end_date = str(body.get("end") or "").strip()
        date_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
        if not date_re.match(start_date) or not date_re.match(end_date):
            raise ValueError("请选择创建时间的开始和结束时间")
        cs_raw, ce_raw = start_date, end_date
    try:
        q_start = parse_dt_input(cs_raw, is_end=False)
        q_end = parse_dt_input(ce_raw, is_end=True)
    except ValueError as exc:
        raise ValueError(str(exc))
    if q_start > q_end:
        raise ValueError("创建时间的开始不能晚于结束")
    d1 = datetime.datetime.strptime(q_start[:10], "%Y-%m-%d").date()
    d2 = datetime.datetime.strptime(q_end[:10], "%Y-%m-%d").date()
    if (d2 - d1).days > 120:
        raise ValueError("导出日期跨度请控制在 120 天以内，避免单次数据量过大")

    include_pending = bool(body.get("includePending", True))
    send_to_wecom = bool(body.get("sendToWecom", False))
    extra = {}
    echo = ["确认日期：%s ~ %s（按该车最后一张 CP 的确认时间）" % (q_start[:10], q_end[:10])]

    batch_key = str(body.get("batchKey") or "").strip()
    batch_value = str(body.get("batchValue") or "").strip()
    if batch_value:
        if batch_key not in BATCH_KEY_LABELS:
            raise ValueError("请选择批量单号类型（发车单号 / 运输单号 / 客户订单号等）")
        toks = split_tokens(batch_value)
        if not toks:
            raise ValueError("请输入要查询的单号")
        if len(toks) > 100:
            raise ValueError("单号一次最多查询 100 单（当前 %d 个）" % len(toks))
        extra[batch_key] = toks
        shown = "、".join(toks[:5])
        echo.append("%s：%s%s" % (BATCH_KEY_LABELS[batch_key], shown, (" 等 %d 单" % len(toks)) if len(toks) > 5 else ""))

    cust = str(body.get("customerOrderNo") or body.get("custOrderNo") or "").strip()
    if cust:
        toks = split_tokens(cust)
        if len(toks) > 100:
            raise ValueError("客户订单号一次最多查询 100 单（当前 %d 个）" % len(toks))
        extra["customerOrderNoList"] = toks
        shown = "、".join(toks[:5])
        echo.append("客户订单号：%s%s" % (shown, (" 等 %d 单" % len(toks)) if len(toks) > 5 else ""))

    statuses = body.get("dispatchStatus")
    if isinstance(statuses, str):
        statuses = split_tokens(statuses)
    statuses = [str(x).strip() for x in (statuses or []) if str(x).strip() in STATUS_MAP]
    if statuses:
        extra["dispatchStatus"] = statuses
        ordered = sorted(set(statuses), key=lambda c: STATUS_ORDER.index(STATUS_MAP[c]))
        echo.append("发车单状态：" + "、".join(STATUS_MAP[x] for x in ordered))

    meta = public_meta()
    site_map = {x["code"]: x["name"] for x in meta["sites"]}
    site_codes = body.get("siteCodes") or []
    if isinstance(site_codes, str):
        site_codes = split_tokens(site_codes)
    site_codes = [c for c in site_codes if c in site_map]
    if site_codes:
        extra["siteCodeList"] = site_codes
        extra["siteNameList"] = [site_map[c] for c in site_codes]
        echo.append("服务平台：" + "、".join(extra["siteNameList"]))

    comp_map = {x["code"]: x["name"] for x in meta["companies"]}
    comp_codes = body.get("companyCodes") or []
    if isinstance(comp_codes, str):
        comp_codes = split_tokens(comp_codes)
    comp_codes = [c for c in comp_codes if c in comp_map]
    if comp_codes:
        extra["companyCodeList"] = comp_codes
        extra["companyNameList"] = [comp_map[c] for c in comp_codes]
        echo.append("分公司：" + "、".join(extra["companyNameList"]))

    dispatchers = split_tokens(body.get("dispatchers"))
    if dispatchers:
        extra["createUserNameDispatchList"] = dispatchers[:50]
        echo.append("调度人员：" + "、".join(dispatchers[:5]) + (" 等" if len(dispatchers) > 5 else ""))

    vehicle_cards = split_tokens(body.get("vehicleCards"))
    if vehicle_cards:
        extra["vehicleCardList"] = vehicle_cards[:50]
        echo.append("车牌号：" + "、".join(vehicle_cards[:5]) + (" 等" if len(vehicle_cards) > 5 else ""))

    drivers = split_tokens(body.get("drivers"))
    if drivers:
        # 该接口的司机条件字段为字符串（逗号分隔），不是数组
        extra["driver"] = ",".join(drivers[:50])
        echo.append("司机：" + "、".join(drivers[:5]) + (" 等" if len(drivers) > 5 else ""))

    for prefix in ("depart", "arrive"):
        sk, ek, label = TIME_PARAM_PAIRS[prefix]
        s_raw = body.get(prefix + "Start")
        e_raw = body.get(prefix + "End")
        if s_raw or e_raw:
            if not (s_raw and e_raw):
                raise ValueError("%s需同时选择开始和结束时间" % label)
            try:
                ps = parse_dt_input(s_raw, is_end=False)
                pe = parse_dt_input(e_raw, is_end=True)
            except ValueError as exc:
                raise ValueError("%s：%s" % (label, exc))
            if ps > pe:
                raise ValueError("%s的开始不能晚于结束" % label)
            extra[sk] = ps
            extra[ek] = pe
            echo.append("%s：%s ~ %s" % (label, ps[:16], pe[:16]))

    cvf = str(body.get("carrierVisibleFlag") or "").strip().upper()
    if cvf in ("Y", "N"):
        extra["carrierVisibleFlag"] = cvf
        echo.append("是否下发：" + ("是" if cvf == "Y" else "否"))
    account_keys = body.get("accounts")
    if "accounts" in body:
        if not isinstance(account_keys, list) or not all(isinstance(k, str) and k for k in account_keys):
            raise ValueError("安得账号格式错误")
        known = {a["id"] for a in ANNTO.enabled_accounts()}
        if not known or not set(account_keys).issubset(known):
            raise ValueError("所选安得账号不存在或已停用")
        if send_to_wecom:
            raise ValueError("请先查询并核对后再发送")
        account_keys = [] if set(account_keys) == known else list(dict.fromkeys(account_keys))

    workspace = body.get("workspace") is True
    if workspace and (account_keys is None or extra or not include_pending):
        # 按状态、车牌等条件去取数，会让整车少单、方数和归属日期都算错，筛选只能在取回之后做
        raise ValueError("工作台只按账号和日期取全部单据，其他条件请在结果里筛选")
    return {
        "workspace": workspace,
        "account_keys": account_keys,
        "start": q_start[:10],
        "end": q_end[:10],
        "query_range": (q_start, q_end),
        "include_pending": include_pending,
        "send_to_wecom": send_to_wecom,
        "param_extra": extra,
        "echo": echo,
    }


def human_size(n):
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / 1024.0 / 1024.0)


def query_annto_range(q_start, q_end, extra_param=None, chunk_days=55, job_id=None):
    """查询安得发车单；上游接口单次跨度不能超过 62 天，超长区间自动拆成多个时间窗口后再合并去重。"""
    def _on_prog(kind, acc_name, a, b, c):
        if not job_id:
            return
        if kind == "account_start":
            PROGRESS.emit(job_id, "安得 · 开始拉取账号【%s】（%d/%d）…" % (acc_name, a, b), pct=10 + int(25.0 * (a - 1) / max(1, b)))
        elif kind == "page":
            PROGRESS.emit(job_id, "安得 · 【%s】第 %d 页已拉 %d 单（累计 %d 单）" % (acc_name, a, b, c))
        elif kind == "account_done":
            PROGRESS.emit(job_id, "安得 · 【%s】拉取完成，共 %d 单" % (acc_name, c), pct=10 + int(28.0 * a / max(1, b)))
        elif kind == "account_error":
            PROGRESS.emit(job_id, "安得 · 【%s】查询失败：%s" % (acc_name, c))

    def _cancel():
        if job_id:
            PROGRESS.check_cancelled(job_id)

    def _call(cs, ce):
        if job_id:
            return ANNTO.query_by_page(cs, ce, extra_param=extra_param, on_progress=_on_prog, cancel_check=_cancel)
        return ANNTO.query_by_page(cs, ce, extra_param=extra_param)

    try:
        s_day = datetime.datetime.strptime(str(q_start)[:10], "%Y-%m-%d").date()
        e_day = datetime.datetime.strptime(str(q_end)[:10], "%Y-%m-%d").date()
    except Exception:
        return _call(q_start, q_end)
    if (e_day - s_day).days <= chunk_days:
        return _call(q_start, q_end)
    merged = []
    seen = set()
    cur = s_day
    while cur <= e_day:
        _cancel()
        nxt = min(e_day, cur + datetime.timedelta(days=chunk_days))
        cs = cur.strftime("%Y-%m-%d") + " 00:00:00"
        ce = nxt.strftime("%Y-%m-%d") + " 23:59:59"
        if job_id:
            PROGRESS.emit(job_id, "安得 · 分段拉取 %s ~ %s …" % (cs[:10], ce[:10]))
        part = _call(cs, ce)
        for r in part or []:
            rid = r.get("id") if r.get("id") is not None else r.get("dispatchNo")
            key = ("id", rid) if r.get("id") is not None else ("cp", str(r.get("dispatchNo") or ""))
            if key in seen:
                continue
            seen.add(key)
            merged.append(r)
        cur = nxt + datetime.timedelta(days=1)
    log("query_annto_range %s ~ %s split into chunks (%d rows)" % (q_start, q_end, len(merged)))
    return merged


def _console_snapshot():
    for path in (CONSOLE_STATE_PATH, STATE_PATH):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f) or {}
        except FileNotFoundError:
            continue
    return {}


def _snapshot_driver_plates(state):
    # 页面打开详情或发送预览只读本次查询的司机历史，避免意外触发跨账号联网。
    rules = [r for r in state["summaryRows"] if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
    for _, rows in _driver_rule_clusters(rules):
        plate, source = ("", "") if any(r.get("_ocrPlate") for r in rows) else resolve_real_plate(state, rows)
        for row in rows:
            row["_historyPlate"], row["_historySource"] = plate, source


def run_export_data(start, end, include_pending=True, trigger="console", param_extra=None,
                    filter_echo=None, query_range=None, tag_suffix="", save_local=True, job_id=None,
                    account_keys=None, workspace=False):
    if account_keys is None:
        return _run_export_data(start, end, include_pending, trigger, param_extra, filter_echo,
                                query_range, tag_suffix, save_local, job_id)
    if trigger != "console" or save_local:
        raise ValueError("分账号查询仅适用于操作台手动查数")
    with annto_selection(account_keys):
        return _run_export_data(start, end, include_pending, trigger, param_extra, filter_echo,
                                query_range, tag_suffix, save_local, job_id, workspace)


def _run_export_data(start, end, include_pending, trigger, param_extra, filter_echo, query_range,
                     tag_suffix, save_local, job_id, workspace=False):
    """直连接口查询 → 整理按车数据 → 生成供企业微信发送的 CSV/ZIP → 更新最近状态。返回 state dict。

    save_local=False 时不在这里保存本地 Excel：推送流程在发送完成后调用 push_save_after_send，
    只有本轮有新信息才保存一份 Excel（v3.24）。"""
    if not EXPORT_LOCK.acquire(blocking=False):
        raise BusyError("已有导出任务正在进行，请稍候再试。")
    if job_id:
        PROGRESS.start("annto", "正在联网查询安得（%s ~ %s）" % (start, end), job_id=job_id)
    try:
        t0 = time.time()
        # 导出日期语义 = 确认（最后 CP 发车）时间：接口按创建时间向前多取 CONFIRM_LOOKBACK_DAYS 天，
        # 再在本地按「该趟最后一张 CP 的确认时间」落在 [start, end] 内过滤
        try:
            _sd = datetime.datetime.strptime(str(start)[:10], "%Y-%m-%d").date()
            _ed = datetime.datetime.strptime(str(end)[:10], "%Y-%m-%d").date()
        except Exception:
            raise ValueError("导出日期范围无效")
        q_start = (_sd - datetime.timedelta(days=CONFIRM_LOOKBACK_DAYS)).strftime("%Y-%m-%d") + " 00:00:00"
        q_end = _ed.strftime("%Y-%m-%d") + " 23:59:59"
        if job_id:
            PROGRESS.emit(job_id, "安得 · 拉取发车单区间 %s ~ %s（含前推 %d 天防漏跨日单）" % (q_start[:10], q_end[:10], CONFIRM_LOOKBACK_DAYS), pct=6)
        scope = annto_request.get()
        prior = _console_snapshot() if scope is not None else {}
        try:
            raw_rows = query_annto_range(q_start, q_end, extra_param=param_extra, job_id=job_id)
        except AnntoError as exc:
            if scope is not None and (prior.get("start"), prior.get("end")) == (start, end):
                PROGRESS.check_cancelled(job_id)
                # 全查遇主账号失败时会中止，未完成的整个查询范围不能标为已刷新。
                failures = [dict(id=a["id"], name=a["name"], ok=False, message=str(exc), count=0)
                            for a in ANNTO.enabled_accounts() if not scope["keys"] or a["id"] in scope["keys"]]
                failed = dict(prior, summaryRows=[], detailRows=[], accountResults=failures,
                              excelOnlySummaryRows=[], excelOnlyDetailRows=[],
                              pendingRows=[], pendingDetailRows=[], trigger="console",
                              dataComplete=bool(scope["keys"]))
                state = merge_annto(prior, failed, [a["id"] for a in ANNTO.enabled_accounts()])
                refresh_default_keys(state)
                persist_state(state)
            raise
        PROGRESS.check_cancelled(job_id)
        acc_errors = list(ANNTO.last_errors()) if hasattr(ANNTO, "last_errors") else []
        acc_results = list(ANNTO.last_results()) if hasattr(ANNTO, "last_results") else []
        if scope and scope.get("results"):
            acc_results = list(scope["results"].values())
            acc_errors = [r["name"] + "：" + r["message"] for r in acc_results if not r["ok"]]
            failed = {r["id"] for r in acc_results if not r["ok"]}
            raw_rows = [r for r in raw_rows if r.get("_accountId") not in failed]
            del scope["results"]
        data_complete = not bool(acc_errors)
        raw_rows, excluded_n = apply_site_exclusions(raw_rows)
        # v3.23：只入 Excel 的平台（如佛山基干中心）单独整理，不进操作台表格、不参与发送
        raw_rows, raw_excel_only = split_excel_only_rows(raw_rows)
        update_meta_from_rows(raw_rows)
        if job_id:
            PROGRESS.emit(job_id, "安得 · 共拉回 %d 条原始记录，正在按车归并…" % len(raw_rows), pct=42)
        processed = process_rows(raw_rows, include_pending=include_pending,
                                 confirm_start=str(start)[:10], confirm_end=str(end)[:10])
        pending_rows, pending_details = undeparted_rows(raw_rows, start, end) if workspace else ([], [])
        if job_id:
            PROGRESS.emit(job_id, "安得 · 归并得到 %d 辆车 / %d 张 CP" % (processed["stats"]["vehicles"], processed["stats"]["orders"]), pct=46)
        # v3.35：已发车/已确认的 CP 补商品维度明细（品类方数/台数 + 各仓方数），结果长期缓存
        try:
            enrich_anto_items(processed["summaryRows"], processed["detailRows"], job_id=job_id)
        except JobCancelledError:
            raise
        except Exception as exc:
            log("enrich anto items failed: %s" % exc)
        stats = processed["stats"]
        excel_only_processed = None
        if raw_excel_only:
            try:
                excel_only_processed = process_rows(raw_excel_only, include_pending=include_pending,
                                                    confirm_start=str(start)[:10], confirm_end=str(end)[:10])
            except Exception as exc:
                log("process excel-only rows failed: %s" % exc)
                excel_only_processed = None
        if excluded_n:
            log("excluded %d orders from configured sites: %s" % (excluded_n, excluded_sites()))

        tag = "%s_%s" % (start.replace("-", ""), end.replace("-", ""))
        if tag_suffix:
            tag += "_" + tag_suffix
        if not include_pending:
            tag += "_仅已发车"
        sum_name = "按车发运数据_汇总_%s.csv" % tag
        det_name = "按车发运数据_明细_%s.csv" % tag
        zip_name = "按车发运数据_%s.zip" % tag

        os.makedirs(EXPORT_DIR, exist_ok=True)
        sum_path = os.path.join(EXPORT_DIR, sum_name)
        det_path = os.path.join(EXPORT_DIR, det_name)
        zip_path = os.path.join(EXPORT_DIR, zip_name)

        write_csv(sum_path, processed["summaryRows"])
        write_csv(det_path, processed["detailRows"])
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(sum_path, arcname=sum_name)
            zf.write(det_path, arcname=det_name)

        def file_info(name, kind, label):
            p = os.path.join(EXPORT_DIR, name)
            size = os.path.getsize(p)
            return {
                "name": name,
                "kind": kind,
                "label": label,
                "size": size,
                "sizeText": human_size(size),
                "url": "/files/" + urllib.parse.quote(name),
            }

        files = [
            file_info(zip_name, "zip", "全部打包（ZIP，用于企业微信发送）"),
            file_info(sum_name, "summary", "按车汇总 CSV %d 辆车" % stats["vehicles"]),
            file_info(det_name, "detail", "按车明细 CSV %d 单" % stats["orders"]),
        ]

        state = {
            "ok": True,
            "empty": False,
            "revision": uuid.uuid4().hex,
            "exportedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "fetchedAt": state_now(),
            "start": start,
            "end": end,
            "queryStart": q_start,
            "queryEnd": q_end,
            "includePending": bool(include_pending),
            "dateBasis": "confirm-last-cp",
            "filters": list(filter_echo or []) + (["已排除平台：%s" % "、".join(excluded_sites())] if excluded_n else []),
            "excludedOrders": excluded_n,
            "paramExtra": dict(param_extra or {}),
            "stats": stats,
            "statusCounts": processed["statusCounts"],
            "files": files,
            "summaryRows": processed["summaryRows"],
            "detailRows": processed["detailRows"],
            # 仅写入本地 Excel 的平台（不在操作台展示、不发群、不记发送状态）
            "excelOnlySummaryRows": (excel_only_processed or {}).get("summaryRows") or [],
            "excelOnlyDetailRows": (excel_only_processed or {}).get("detailRows") or [],
            "excelOnlySites": excel_only_sites(),
            "trigger": trigger,
            "source": "直连安得查询接口",
            "accountErrors": acc_errors,
            "accountResults": acc_results,
            "dataComplete": data_complete,
        }
        if workspace:
            state.update(workspace=True, pendingRows=pending_rows, pendingDetailRows=pending_details)

        # 附上每车「是否已发送/已保存」状态（默认只勾选未发送的新车）
        PROGRESS.check_cancelled(job_id)
        annotate_rows(state)
        # v3.22：标记会被自动发送扣留的车辆（仅展示，不改变发送行为）
        if job_id:
            PROGRESS.emit(job_id, "安得 · 正在核对未齐套扣留单据…", pct=88)
        try:
            if scope is not None:
                held = {r["_key"]: r for r in prior.get("summaryRows", []) if r.get("_held") and r.get("_key")}
                for r in state["summaryRows"]:
                    prev = held.get(r["_key"])
                    if prev and prev.get("_accountId") == r.get("_accountId"):
                        for k in ("_held", "_heldReason", "_heldPending", "_heldCar"):
                            r[k] = prev.get(k)
            annotate_hold_rows(state, keep_prev_on_unverified=scope is not None)
        except Exception as exc:
            log("annotate hold rows failed: %s" % exc)

        if scope is not None:
            _snapshot_driver_plates(state)
            state = merge_annto(prior, state, [a["id"] for a in ANNTO.enabled_accounts()])
            refresh_default_keys(state)
            PROGRESS.check_cancelled(job_id)
        # 表格与速览文本保存到本地（只写新增未保存过的数据，避免重复；不发到群）
        if save_local:
            try:
                save_local_exports(state)
            except Exception as exc:
                log("save local exports failed: %s" % exc)
                state["local"] = {}
        else:
            # v3.24：推送流程在发送完成后按「本轮是否有新信息」决定是否保存 Excel
            state["local"] = {"skipped": True, "excel": [], "txt": None,
                              "message": "仅推送时保存 Excel（本轮有新信息才保存，无新信息不保存）"}

        persist_state(state)
        cost = time.time() - t0
        log("export ok trigger=%s range=%s~%s includePending=%s filters=%s orders=%d vehicles=%d excelOnlyRows=%d cost=%.2fs" % (
            trigger, q_start, q_end, include_pending, len(param_extra or {}),
            stats["orders"], stats["vehicles"], len(state.get("excelOnlySummaryRows") or []), cost))
        if job_id:
            PROGRESS.finish(job_id, ok=True, message="安得查询完成：%d 辆车 / %d 单（耗时 %.1f 秒）" % (stats["vehicles"], stats["orders"], cost))
        return state
    except JobCancelledError as exc:
        if job_id:
            PROGRESS.finish(job_id, ok=False, cancelled=True, message=str(exc))
        raise
    except Exception as exc:
        if job_id:
            PROGRESS.finish(job_id, ok=False, message=str(exc))
        raise
    finally:
        EXPORT_LOCK.release()


def state_now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def persist_state(state):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)
    # 手动查询单独保留快照，防止后台定时推送静默覆盖正在核对的手动筛选列表
    if (state or {}).get("trigger") == "console":
        tmp_c = CONSOLE_STATE_PATH + ".tmp"
        with open(tmp_c, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp_c, CONSOLE_STATE_PATH)


# ---------------- 企业微信消息文案 ----------------

def range_label_text(start, end):
    return start if start == end else "%s ~ %s" % (start, end)


def build_summary_markdown(state):
    st = state.get("stats") or {}
    lines = []
    lines.append("**安得业务 · 发运数据导出完成**")
    lines.append("> 统计日期：%s（%s）" % (range_label_text(state.get("start", ""), state.get("end", "")),
                                          "含未发车" if state.get("includePending") else "仅已发车"))
    lines.append("> 发车单：**%s** 单 · 车辆：**%s** 辆" % (fmt_int(st.get("orders")), fmt_int(st.get("vehicles"))))
    lines.append("> 实发台数：**%s** · 实发体积：**%s** · 毛重：**%s 吨**" % (fmt_int(st.get("qty")), fmt_vol(st.get("volume")), fmt_num(st.get("gross"), 3)))
    if state.get("includePending"):
        lines.append("> 未发车：%s 单 / %s 辆 · 服务平台 %s 个" % (
            fmt_int(st.get("pendingOrders")), fmt_int(st.get("pendingVehicles")), fmt_int(st.get("sites"))))
    lines.append("")
    loc = state.get("local") or {}
    if loc.get("excel"):
        lines.append('<font color="comment">Excel 已保存本地：%s</font>' % os.path.join(
            loc.get("dir", ""), loc["excel"][0].get("name", "")))
        lines.append('<font color="comment">表格不发群，群内仅发文本速览（按车明细见下方文字）</font>')
    lines.append('<font color="comment">导出时间 %s · 直连安得接口</font>' % state.get("exportedAt", ""))
    return "\n".join(lines)


HELP_TEXT = "\n".join([
    "**发运数据导出助手 · 口令说明**",
    "",
    "在群里 @我 或单聊发送以下口令（默认只发没发送过的新车，发过的不重复发）：",
    "• `导出` —— 导出当天最新发运信息；有新车就按车发送，没有新车回复「无新发货信息」",
    "• `导出2天` —— 导出近 2 天内在途车辆（状态=在途），同样只发未发送过的新车",
    "• `导出3天 全部` —— 近 3 天不限状态；`导出2天 抵达` 可指定其他状态",
    "• `导出 今日` / `导出 昨日` / `导出 本周` / `导出 2026-12-21 2026-12-23`",
    "• `状态` —— 查看服务与登录凭据状态",
    "• `刷新登录` —— 更新安得登录凭据",
    "• `绑定 恒安测试` —— 在目标群里发送，把本群绑定为同名分群（分群推送：恒安→恒安测试、无锡→无锡测试、芜湖/合肥/滁州→芜湖合肥测试、武汉/重庆→武汉测试）",
    "• `分群` —— 查看分群推送规则与各群绑定状态",
    "• `设为默认群` —— 把当前群设为默认推送群（未绑定分群或未匹配规则时使用）",
    "",
    "导出完成后在群里按车发送信息（每车一条，各字段独立成行，无统计合计）；Excel/TXT 只保存本地新增数据，不发群。"
    "如需重发以前发过的车辆，只能在操作台页面上手动勾选后点「发送选中到群」。",
])


def build_status_text():
    h = health_payload()
    wc = h.get("wecom") or {}
    ck = h.get("cookie") or {}
    wcfg = h.get("wecomConfig") or {}
    state_map = {"connected": "已连接", "connecting": "连接中", "disconnected": "已断开", "error": "异常", "disabled": "未配置"}
    lines = [
        "**发运数据操作台 · 运行状态**",
        "> 服务已运行：%s" % fmt_uptime(h.get("uptimeSec", 0)),
        "> 数据通道：直连安得接口（非浏览器模拟）",
        "> 登录凭据：%s%s" % ("有效" if ck.get("valid") else ("未知" if ck.get("valid") is None else "失效"),
                          (" · 校验于 " + ck.get("checkedAt")) if ck.get("checkedAt") else ""),
        "> 企业微信机器人：%s" % state_map.get(wc.get("state"), wc.get("state") or "未配置"),
    ]
    if wc.get("lastError"):
        lines.append("> 机器人提示：%s" % wc.get("lastError"))
    if wcfg.get("defaultGroupChatId") or wcfg.get("lastGroupChatId"):
        lines.append("> 默认推送群：%s" % (wcfg.get("defaultGroupName") or wcfg.get("defaultGroupChatId") or wcfg.get("lastGroupChatId")))
    rts = route_public_list()
    if any(r.get("bound") for r in rts):
        lines.append("> 分群推送：" + "、".join(
            "%s%s" % (r["groupName"], "✓" if r.get("bound") else "（未绑定）") for r in rts))
    if not wcfg.get("botConfigured"):
        lines.append("")
        lines.append("群机器人 Webhook：%s" % ("已配置" if wcfg.get("webhookConfigured") else "未配置"))
    return "\n".join(lines)


def fmt_uptime(sec):
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h >= 24:
        return "%d 天 %d 小时" % (h // 24, h % 24)
    return "%d 小时 %d 分" % (h, m)


# ---------------- 企业微信发送 ----------------

def pick_files(state, kinds):
    out = []
    files = state.get("files") or []
    for kind in kinds or ["zip"]:
        for f in files:
            if f.get("kind") == kind:
                out.append(f)
                break
    return out


def file_abs_path(f):
    return os.path.join(EXPORT_DIR, os.path.basename(f.get("name") or ""))


def wecom_target_chat():
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        return (w.get("defaultGroupChatId") or w.get("lastGroupChatId") or "").strip()


def get_wecom_cfg():
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        return {"botId": w.get("botId") or "", "secret": w.get("secret") or "",
                "webhookUrl": w.get("webhookUrl") or "",
                "sendFiles": list(w.get("sendFiles") or ["zip"])}


# ---------------- 分群推送（v3.41） ----------------
# 规则：按「平台 + 服务平台关键词」把每车信息发到对应企业微信群；分群启用后未绑定的分群不发（避免发错群），绑定后自动补发。
PLATFORM_LABELS = {"annto": "安得", "hengan": "恒安", "konka": "康佳/新飞", "*": "全部平台", "": "全部平台"}


def get_routes():
    with CONFIG_LOCK:
        rs = CONFIG["wecom"].get("routes")
        if rs is None:
            rs = json.loads(json.dumps(DEFAULT_CONFIG["wecom"]["routes"]))
            CONFIG["wecom"]["routes"] = rs
        return [dict(r) for r in rs if isinstance(r, dict)]


def routes_active():
    """是否启用分群推送：任意一条规则绑定了群 ChatID 即视为启用。"""
    return any(str(r.get("chatId") or "").strip() for r in get_routes())


def route_match(platform, site=""):
    """按平台 + 服务平台匹配第一条规则；未命中时返回该平台的 isDefault 兜底规则（可能为 None）。"""
    site = clean(site)
    fallback = None
    for r in get_routes():
        rp = str(r.get("platform") or "").strip()
        if rp not in ("", "*") and rp != platform:
            continue
        kws = [clean(k) for k in (r.get("sites") or []) if clean(k)]
        if kws and ("*" in kws or any(k and k in site for k in kws)):
            return r
        if r.get("isDefault") and fallback is None:
            fallback = r
    return fallback


def route_resolve(platform, site=""):
    """返回 (chatid, groupName, warning)。分群启用后（routes_active）不会把信息发错群：
    - 命中规则且已绑定：chatid/groupName，无警告；
    - 命中规则但未绑定：chatid 为空 + 警告（该车暂不发送、不记为已发送，绑定后自动补发）；
    - 未命中任何规则：chatid 为空 + 警告（提示配置兜底分群）。"""
    r = route_match(platform, site)
    if r:
        cid = str(r.get("chatId") or "").strip()
        gname = str(r.get("groupName") or "").strip()
        if cid:
            return cid, gname, ""
        warn = ("分群「%s」尚未绑定群 ChatID，对应车辆暂不发送（请在目标群 @机器人 发送「绑定 %s」）"
                % (gname or "未命名", gname or "群名称")) if gname else ""
        return "", gname, warn
    return "", "", "未匹配到分群规则（请在操作台「分群推送」中配置兜底分群）"


def route_public_list():
    """供页面/接口展示的路由规则（含是否已绑定）。"""
    out = []
    for r in get_routes():
        kws = [clean(k) for k in (r.get("sites") or []) if clean(k)]
        out.append({
            "groupName": str(r.get("groupName") or ""),
            "platform": str(r.get("platform") or ""),
            "sites": kws,
            "chatId": str(r.get("chatId") or ""),
            "isDefault": bool(r.get("isDefault")),
            "bound": bool(str(r.get("chatId") or "").strip()),
            "boundAt": str(r.get("boundAt") or ""),
        })
    return out


def known_groups_list():
    with CONFIG_LOCK:
        kg = dict((CONFIG["wecom"].get("knownGroups") or {}))
    out = []
    for cid, ent in kg.items():
        ent = ent if isinstance(ent, dict) else {}
        out.append({"chatId": cid, "alias": str(ent.get("alias") or ""),
                    "lastAt": str(ent.get("lastAt") or ""), "lastUser": str(ent.get("lastUser") or ""),
                    "lastText": str(ent.get("lastText") or "")})
    out.sort(key=lambda x: x.get("lastAt") or "", reverse=True)
    return out


def personal_targets():
    """v3.54 可发送的个人会话（智能机器人单聊）：优先私聊回调记录，其次配置的「允许操作的用户」。
    返回 [{id, userid, chatId, label, lastAt, source}]；id 为实际发送目标（有 userid 用 userid，否则 chatid）。"""
    out, seen = [], set()
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        ku = dict(w.get("knownUsers") or {})
        allowed = list(w.get("allowedUserIds") or [])
    items = sorted(ku.items(), key=lambda kv: str((kv[1] or {}).get("lastAt") or ""), reverse=True)
    for cid, ent in items:
        ent = ent if isinstance(ent, dict) else {}
        uid = str(ent.get("userid") or "").strip()
        key = uid or str(cid).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({"id": key, "userid": uid, "chatId": str(cid or ""),
                    "label": uid or ("个人 " + str(cid or "")[-6:]),
                    "lastAt": str(ent.get("lastAt") or ""), "source": "单聊记录"})
    for uid in allowed:
        uid = str(uid or "").strip()
        if uid and uid not in seen:
            seen.add(uid)
            out.append({"id": uid, "userid": uid, "chatId": "", "label": uid,
                        "lastAt": "", "source": "允许操作的用户"})
    return out


def resolve_personal_target(target):
    """校验并归一化个人发送目标；无效返回空字符串。"""
    t = str(target or "").strip()
    if not t:
        return ""
    for x in personal_targets():
        if t in (x.get("id"), x.get("userid"), x.get("chatId")):
            return str(x.get("id") or t)
    return ""


def personal_label(tid):
    t = str(tid or "").strip()
    for x in personal_targets():
        if x.get("id") == t:
            return str(x.get("label") or t)
    return t


def sanitize_routes(raw):
    """把前端/配置提交的路由列表整理为合法结构。"""
    out = []
    seen = set()
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        name = clean(item.get("groupName"))[:40]
        if not name or name in seen:
            continue
        seen.add(name)
        pf = clean(item.get("platform"))
        if pf in ("安得", "annto", "AND", "and"):
            pf = "annto"
        elif pf in ("恒安", "hengan", "HENGAN"):
            pf = "hengan"
        elif pf in ("康佳", "新飞", "康佳/新飞", "konka"):
            pf = "konka"
        elif pf in ("*", "全部", "所有", ""):
            pf = "*" if pf in ("*", "全部", "所有") else "annto"
        else:
            pf = "annto"
        s = item.get("sites")
        if isinstance(s, str):
            s = re.split(r"[,，、;；\s]+", s)
        kws = []
        for k in (s or []):
            k = clean(k)
            if k and k not in kws:
                kws.append(k)
        if pf == "hengan" and not kws:
            kws = ["*"]
        if not kws:
            kws = ["*"]
        out.append({"groupName": name, "platform": pf, "sites": kws,
                    "chatId": str(item.get("chatId") or "").strip(),
                    "isDefault": bool(item.get("isDefault"))})
    return out


def route_bind_group(chatid, chattype, name):
    """企微口令「绑定 <群名称>」：把当前群绑定为同名分群规则。"""
    if chattype != "group" or not chatid:
        return "请在群聊中发送该口令，例如在目标群里 @我 发送「绑定 恒安测试」。"
    name = clean(name)[:40]
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        kg = w.setdefault("knownGroups", {})
        ent = dict(kg.get(chatid) or {}) if isinstance(kg.get(chatid), dict) else {}
        ent["alias"] = name
        ent["boundAt"] = state_now()
        ent["lastAt"] = ent.get("lastAt") or state_now()
        kg[chatid] = ent
        routes = w.get("routes")
        if routes is None:
            routes = json.loads(json.dumps(DEFAULT_CONFIG["wecom"]["routes"]))
            w["routes"] = routes
        hit = None
        for r in routes:
            if isinstance(r, dict) and clean(r.get("groupName")) == name:
                hit = r
                break
        if hit is None:
            save_config(CONFIG)
            names = "、".join(clean(r.get("groupName")) for r in routes if isinstance(r, dict) and clean(r.get("groupName")))
            return "已记录本群名称为「%s」，但分群规则里没有同名群（现有：%s）。如需新增请在操作台「分群推送」里添加。" % (
                name, names or "无")
        old = clean(hit.get("chatId"))
        hit["chatId"] = chatid
        hit["boundAt"] = state_now()
        save_config(CONFIG)
    log("route group bound: %s -> %s" % (name, chatid))
    msg = "已把本群绑定为分群「%s」" % name
    if old and old != chatid:
        msg += "（原先绑定的是另一个群 %s，已替换）" % old[-6:]
    pf = clean(hit.get("platform"))
    kws = [clean(k) for k in (hit.get("sites") or []) if clean(k)]
    if pf == "hengan":
        msg += "。之后恒安的发运信息都会发到本群。"
    elif not kws or "*" in kws:
        msg += "。之后安得的全部发货信息都会发到本群。"
    else:
        msg += "。之后安得「%s」的发货信息会发到本群。" % "、".join(kws)
    return msg


def routes_summary_text():
    """口令「分群」回执：当前分群规则与绑定状态。"""
    rs = route_public_list()
    if not rs:
        return "当前没有配置分群推送规则，所有信息发到默认推送群。"
    lines = ["**分群推送规则**（未绑定的分群对应车辆暂不发送，绑定后自动补发）"]
    for r in rs:
        pf = PLATFORM_LABELS.get(r.get("platform") or "", r.get("platform") or "")
        sites = "全部" if (not r.get("sites") or "*" in r.get("sites")) else "、".join(r.get("sites"))
        state = ("已绑定 " + r["chatId"][-6:]) if r.get("bound") else "未绑定"
        lines.append("• %s（%s · %s）— %s%s" % (
            r.get("groupName"), pf, sites, state, " · 兜底" if r.get("isDefault") else ""))
    lines.append("")
    lines.append("在目标群里 @我 发送「绑定 群名称」即可绑定该群。")
    return "\n".join(lines)


SERVICE = WeComService(get_wecom_cfg, on_command=None, on_event=None, logger=log)


BOT_SEND_INTERVAL = 3.2   # 每条之间间隔（秒）：逐车发送约 18 条/分钟，避免触发企微频控
BOT_RETRY_WAITS = (25, 45, 60, 90)

# 自动发送前的「整车齐套」检查：同车多个 CP 单号，需全部完成装车/在途后才发到群里。
# 按「抵达」把该车的订单切分成趟次：只检查「本行 CP 所在这一趟及之后（上次抵达后、下次抵达前）」的 CP，
# 这一轮还有未完成装车的就扣住整车；更早之前（上一次抵达前）遗留的未装车旧 CP 不再扣住本轮。
VEHICLE_WAIT_LOOKBACK_DAYS = 7    # 回查窗口（v3.16 由 30 天改为 7 天，与导出回看口径一致），导出区间更长时按区间放宽
VEHICLE_READY_STATUS_CODES = ("40", "50", "60", "100")  # 在途 / 抵达 / 待签收 / 完成
VEHICLE_ARRIVED_STATUS_CODES = ("50", "60", "100")      # 抵达 / 待签收 / 完成（这一趟已抵达）
VEHICLE_PENDING_HINTS = {"30": "未发车(30)"}             # 已知但未在 STATUS_MAP 的未就绪状态提示

def order_trip_time(o):
    """订单归趟用时间：有发车时间用发车时间，未发车用建单时间。"""
    return clean(o.get("dispatchTime")) or clean(o.get("createTime")) or ""


def order_arrival_time(o):
    """订单抵达时间：仅抵达/待签收/完成的订单才有；字段缺失时依次退回完成/发车/建单时间。"""
    if clean(o.get("dispatchStatus")) not in VEHICLE_ARRIVED_STATUS_CODES:
        return ""
    for f in ("arrivalTime", "completionTime", "dispatchTime", "createTime"):
        v = clean(o.get(f))
        if v:
            return v
    return ""


def group_vehicle_trips(orders):
    """把一辆车的订单按「抵达」切分趟次（上一次抵达之后 ~ 下一次抵达之前 为同一趟）。

    - 订单按发车/建单时间排序；本趟内一旦有订单抵达（抵达/待签收/完成），抵达时间之后才发车/建单的订单
      开启下一趟（即上一次抵达之后的新一轮 CP）；
    - 同一趟的多个 CP 抵达时间略有先后也归在同一趟；
    - v3.25：同一车牌但司机不同也切分为不同趟（芜湖清水基干中心使用虚假车牌，同一车牌会被不同司机
      在不同趟次复用，不能把不同司机的订单混进同一趟/同一行）；
    - 返回 [{orders: [...], closed: bool}]，closed=True 表示这一趟已有订单抵达。
    """
    seq = [o for o in (orders or []) if clean(o.get("dispatchNo"))]
    seq.sort(key=lambda o: (order_trip_time(o), clean(o.get("createTime"))))
    trips = []
    cur = []
    cur_arr = ""
    cur_drv = ""
    for o in seq:
        t = order_trip_time(o)
        drv = clean(o.get("driver"))
        driver_changed = bool(cur and cur_drv and drv and drv != cur_drv)
        if cur and ((cur_arr and t and t > cur_arr) or driver_changed):
            trips.append({"orders": cur, "closed": bool(cur_arr)})
            cur, cur_arr, cur_drv = [], "", ""
        cur.append(o)
        if drv and not cur_drv:
            cur_drv = drv
        a = order_arrival_time(o)
        if a and a > cur_arr:
            cur_arr = a
    if cur:
        trips.append({"orders": cur, "closed": bool(cur_arr)})
    return trips


def _is_frequency_error(exc):
    t = str(exc or "").lower()
    return ("frequency" in t) or ("846607" in t) or ("频率" in t) or ("限流" in t) or ("too frequent" in t)


def _friendly_send_error(exc):
    if _is_frequency_error(exc):
        return "企业微信发送频率超限（errcode 846607）"
    return str(exc or "")


def _bot_send_one(fn):
    """执行一次机器人发送；遇到企微频率限制时等待后重试。"""
    last = None
    for k in range(len(BOT_RETRY_WAITS) + 1):
        try:
            return fn()
        except Exception as exc:
            last = exc
            if not _is_frequency_error(exc) or k >= len(BOT_RETRY_WAITS):
                raise
            wait = BOT_RETRY_WAITS[k]
            log("wecom frequency limited, wait %ss before retry (%d/%d): %s" % (wait, k + 1, len(BOT_RETRY_WAITS), exc))
            time.sleep(wait)
    raise last


def _deliver_bot_sync(msgs, req_id, origin_chatid, target_chatid, on_sent=None):
    """通过智能机器人发送：每车一条信息（无统计合计；Excel 不发群）。带频控节流、重试与逐条回调。"""
    msgs = msgs or ["（本次筛选无数据）"]
    chat = origin_chatid or target_chatid
    sent = 0
    for idx, m in enumerate(msgs):
        if req_id and idx == 0:
            # 用 req_id 回复第一条，其余用主动推送发到会话
            _bot_send_one(lambda mm=m: SERVICE.call(lambda bot: bot.reply_markdown(req_id, mm), timeout=25))
        elif chat:
            _bot_send_one(lambda mm=m: SERVICE.call(lambda bot: bot.send_markdown(chat, mm), timeout=25))
        elif req_id:
            _bot_send_one(lambda mm=m: SERVICE.call(lambda bot: bot.reply_markdown(req_id, mm), timeout=25))
        else:
            raise WeComError("缺少目标群 chatid")
        sent += 1
        if on_sent:
            try:
                on_sent(idx)
            except Exception as exc:
                log("on_sent callback failed: %s" % exc)
        if sent < len(msgs):
            time.sleep(BOT_SEND_INTERVAL)
    return sent


def fetch_vehicle_orders_bulk(cars, days=None, end_date=None):
    """按车牌批量查最近 N 天的全部 CP 订单（含待到车/待装车），返回 {车牌: [raw订单]}。"""
    cars = [clean(c) for c in cars if clean(c)]
    out = {}
    if not cars:
        return out
    days = max(1, int(days or VEHICLE_WAIT_LOOKBACK_DAYS))
    end_d = end_date or datetime.date.today()
    start_d = end_d - datetime.timedelta(days=days - 1)
    qs = start_d.strftime("%Y-%m-%d") + " 00:00:00"
    qe = end_d.strftime("%Y-%m-%d") + " 23:59:59"
    for i in range(0, len(cars), 40):
        chunk = cars[i:i + 40]
        raw = query_annto_range(qs, qe, extra_param={"vehicleCardList": chunk})
        for o in raw or []:
            car = clean(o.get("vehicleCard"))
            if car:
                out.setdefault(car, []).append(o)
    return out


def prepare_auto_units(targets, state, hist, checked_cars=None):
    """自动发送前逐车核对「本轮 CP 是否都已装车/在途」并合并同车多个 CP。

    「本轮」= 该车按抵达切分趟次后，本行 CP 所在的那一趟以及之后的各趟
    （即上一次抵达之后、下一次抵达之前这一轮；更早之前遗留的旧 CP 不参与扣留）。

    - 本轮里只要还有 CP 处于「待到车 / 待装车」等未完成装车状态，整车先扣住不发；
    - 本轮 CP 都进入在途（或更后阶段：抵达/待签收/完成）后，把该车尚未发送过的
      本轮 CP 合并成一条完整的整车信息再发（体积/台数按合并后的合计）；
    - 返回 (units, deferred)：units 为可发送项 {row, msg, cps, merged}；
      deferred 为本次扣住的 {car, row, waiting, reason, pending}。
    """
    deferred = []
    if not targets:
        return [], deferred
    hist_v = (hist or {}).get("vehicles") or {}
    # 回查窗口：至少 VEHICLE_WAIT_LOOKBACK_DAYS 天（覆盖上一次抵达），导出区间更长时按区间放宽
    today = datetime.date.today()
    look_days = VEHICLE_WAIT_LOOKBACK_DAYS
    try:
        st = str(state.get("start") or "")
        if st:
            st_d = datetime.datetime.strptime(st[:10], "%Y-%m-%d").date()
            look_days = max(look_days, (today - st_d).days + 3)
    except Exception:
        pass
    try:
        by_car = fetch_vehicle_orders_bulk([clean(r.get("车牌号")) for r in targets], days=look_days, end_date=today)
    except Exception as exc:
        # v3.79 在这里直接放行；2026-12-26 业务确认改为先扣住，等下一轮回查
        log("vehicle readiness check unavailable, hold %d row(s) until next round: %s" % (len(targets), exc))
        return [], [unverified_unit(r, [r]) for r in targets]

    def fallback(row):
        return {"row": row, "msg": build_vehicle_messages(state, rows=[row])[0],
                "cps": cp_tokens(row), "merged": False}

    units = []
    for row in targets:
        car = clean(row.get("车牌号"))
        orders = by_car.get(car) or []
        if not orders:
            # 窗口内查不到该车订单（极少见）：不阻塞，退回按当前行发送
            units.append(fallback(row))
            continue
        trips = group_vehicle_trips(orders)
        own = set(cp_tokens(row))
        own_idx = [i for i, tr in enumerate(trips)
                   if any(clean(o.get("dispatchNo")) in own for o in tr["orders"])]
        if not own_idx:
            units.append(fallback(row))
            continue
        if checked_cars is not None:
            checked_cars.add(car)
        # 本轮：本行 CP 所在那一趟（上一次抵达之后、下一次抵达之前这一轮）；行内经多趟合并时取覆盖范围
        scope = trips[min(own_idx):max(own_idx) + 1]
        pending = []
        site_row = clean(row.get("服务平台"))
        for tr in scope:
            for o in tr["orders"]:
                code = clean(o.get("dispatchStatus"))
                if code in VEHICLE_READY_STATUS_CODES:
                    continue
                cp = clean(o.get("dispatchNo"))
                if cp_sent_settled(hist_v, cp, clean(o.get("vehicleCard")), site_row):
                    # 已人工发送过的未装车 CP 不再重复阻塞本轮（v3.74 按 CP 本身；v3.77 含车牌变更待补发的一次）
                    continue
                pending.append("%s（%s）" % (cp or "-", STATUS_MAP.get(code) or VEHICLE_PENDING_HINTS.get(code) or code or "状态未知"))
        if pending:
            deferred.append({"car": car, "row": row, "rows": [row], "waiting": True,
                             "reason": "本轮还有 CP 未完成装车/在途（上次抵达后的 CP 需全部装车）",
                             "pending": pending})
            continue
        # 本轮内尚未发送过的在途/抵达 CP 合并成这一车的整车信息
        batch = []
        for tr in scope:
            for o in tr["orders"]:
                cp = clean(o.get("dispatchNo"))
                if not cp:
                    continue
                # v3.77：已发过但系统在途车牌改了的 CP 也纳入本轮 → 按改好后的车牌补发一次
                if cp_sent_settled(hist_v, cp, clean(o.get("vehicleCard")), site_row):
                    continue
                if clean(o.get("dispatchStatus")) not in VEHICLE_READY_STATUS_CODES:
                    continue
                batch.append(o)
        if not batch:
            deferred.append({"car": car, "row": row, "waiting": False,
                             "reason": "该车本轮没有未发送的新 CP", "pending": []})
            continue
        processed = process_rows(batch, include_pending=True, by_trip=False)
        try:
            enrich_anto_items(processed["summaryRows"], processed["detailRows"])
        except Exception as exc:
            log("enrich anto items (auto) failed: %s" % exc)
        syn = {"summaryRows": processed["summaryRows"], "detailRows": processed["detailRows"]}
        msg = build_vehicle_messages(syn, rows=syn["summaryRows"])[0]
        cps = []
        for d in syn["detailRows"]:
            cp = clean(d.get("cp单号"))
            if cp and cp not in cps:
                cps.append(cp)
        cp_plate_map = {}
        for o in batch:
            cpo = clean(o.get("dispatchNo"))
            if cpo:
                cp_plate_map[cpo] = clean(o.get("vehicleCard")) or clean(row.get("车牌号"))
        units.append({"row": row, "msg": msg, "cps": cps,
                      "cp_plates": {cp: cp_plate_map.get(cp, clean(row.get("车牌号"))) for cp in cps},
                      "merged": True})
    return units, deferred


def prepare_auto_rule_units(state, rule_targets, hist, checked_keys=None):
    """自动发送（口令/定时推送）里，适用「按司机合并」规则的平台（芜湖清水基干中心）：
    同司机同批未发送的行合并成一条信息（车牌按 30 天匹配次数 + 本批最大体积双依据判定）；
    合并前按司机做齐套检查：该司机近 7 天还有未完成装车/在途、且未发送过的 CP → 整批先扣住。
    返回 (units, deferred)，结构与 prepare_auto_units 一致。"""
    deferred = []
    if not rule_targets:
        return [], deferred
    hist_v = (hist or {}).get("vehicles") or {}
    all_rule = [r for r in (state.get("summaryRows") or [])
                if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
    cluster_of, cluster_pool = {}, {}
    for ck, rows in _driver_rule_clusters(all_rule):
        for r in rows:
            cluster_of[summary_row_key(r)] = ck
        cluster_pool[ck] = rows
    grouped, slots = {}, []
    for r in rule_targets:
        ck = cluster_of.get(summary_row_key(r)) or ("single|" + summary_row_key(r))
        if ck not in grouped:
            grouped[ck] = []
            slots.append(ck)
        grouped[ck].append(r)
    try:
        hist_data = plate_history()
        # 沿用旧记录（refreshFailed）或缺少未装车清单，都不能证明这位司机的单已装完
        hist_ok = (isinstance(hist_data, dict) and isinstance(hist_data.get("pending"), list)
                   and not hist_data.get("refreshFailed"))
    except Exception:
        hist_data = {}
        hist_ok = False
    if checked_keys is not None and hist_ok:
        for r in rule_targets:
            checked_keys.add(summary_row_key(r))
    pending_by = {}
    for p in (hist_data or {}).get("pending") or []:
        pending_by.setdefault((clean(p.get("site")), clean(p.get("driver"))), []).append(p)
    units = []
    for ck in slots:
        rows = grouped[ck]
        pool = cluster_pool.get(ck) or rows
        r0 = pool[0]
        site = clean(r0.get("服务平台"))
        drv = clean(r0.get("司机名字"))
        if not hist_ok:
            deferred.append(unverified_unit(rows[0], rows, _pick_real_plate(state, pool) or drv))
            continue
        pend = []
        for p in pending_by.get((_driver_plate_site_key(site), drv)) or []:
            cp = clean(p.get("cp"))
            if not cp:
                continue
            if cp_sent_settled(hist_v, cp, clean(p.get("plate")), site):
                continue  # 已发送过的未装车 CP 不再阻塞（v3.74 按 CP 本身；v3.77 含车牌变更待补发的一次）
            code = clean(p.get("status"))
            pend.append("%s（%s）" % (cp, STATUS_MAP.get(code) or VEHICLE_PENDING_HINTS.get(code) or code or "状态未知"))
        if pend:
            deferred.append({"car": _pick_real_plate(state, pool) or clean(r0.get("车牌号")) or drv,
                             "row": rows[0], "rows": list(rows), "waiting": True,
                             "reason": "同司机还有 CP 未完成装车/在途（需全部装车后一起发送）",
                             "pending": pend})
            continue
        # v3.25：合并信息按「整个司机批次」拼装（含此前已单独发过的同批 CP），避免补发时只剩部分 CP
        # 单独成一条看起来像单独发货；整批一起标记已发送，之后整批不再重复发。
        full_rows = [r for r in pool if row_is_dispatched(r)] or list(rows)
        # 发过的 CP 又混进新单：可能是同一车货的后半车，也可能是同一司机的下一趟，程序分不清，
        # 一律拦下等人工核对，免得把旧单再发一遍。
        old, new = truck_sent_split(hist, full_rows)
        if old and new:
            deferred.append({"car": _pick_real_plate(state, pool) or drv, "row": rows[0], "rows": list(rows),
                             "waiting": True, "mixed": True, "sentCps": old, "newCps": new, "pending": [],
                             "reason": "混有已发旧单：已发 %d 张，新单 %d 张，请人工核对后再发" % (len(old), len(new))})
            continue
        cps = []
        for r in full_rows:
            for cp in cp_tokens(r):
                if cp not in cps:
                    cps.append(cp)
        cp_plates = {}
        for r_ in full_rows:
            for cp in cp_tokens(r_):
                cp_plates.setdefault(cp, clean(r_.get("车牌号")))
        units.append({"row": full_rows[0], "rows": list(full_rows),
                      "msg": build_driver_merged_message(state, full_rows, pool),
                      "plate": _pick_real_plate(state, pool),
                      "cps": cps, "cp_plates": cp_plates, "merged": True, "mergedByDriver": True})
    return units, deferred


def deliver_wecom(state, chatid=None, req_id=None, origin_chatid=None, keys=None, custom_messages=None):
    """串行执行发送：逐车限速期间其他触发请求排队，避免并发叠加触发频控。"""
    if not SEND_LOCK.acquire(timeout=20):
        res = {"ok": False, "channel": "", "sent": 0,
               "message": "上一条导出结果还在逐车发送中（每条间隔约 3 秒），请稍后再试"}
        with RUNTIME_LOCK:
            RUNTIME["lastWecomResult"] = dict(res, at=state_now())
        return res
    try:
        return _deliver_wecom_locked(state, chatid=chatid, req_id=req_id,
                                     origin_chatid=origin_chatid, keys=keys,
                                     custom_messages=custom_messages)
    finally:
        SEND_LOCK.release()


def send_selected_personal(state, keys, target, custom_messages=None):
    """v3.54 把勾选的车辆信息发送到个人企业微信会话（机器人单聊）。
    与发群相互独立：不标记已发送、不保存 Excel、不改动状态，群推送/补发不受影响。"""
    tid = resolve_personal_target(target)
    if not tid:
        return {"ok": False, "channel": "personal", "personal": True, "sent": 0,
                "message": "没有可用的个人发送目标：请先在企业微信里直接私聊机器人发一句话（如「帮助」）自动登记，或在「企业微信联动」的「允许操作的用户 ID」中填写 userid。"}
    rows = state.get("summaryRows") or []
    keyset = set(str(k).strip() for k in (keys or []) if str(k).strip())
    targets = [r for r in rows if summary_row_key(r) in keyset]
    if not targets:
        return {"ok": False, "channel": "personal", "personal": True, "sent": 0,
                "message": "未在当前查询结果中找到勾选的车辆，请重新勾选后再发送到个人"}
    units = build_manual_send_units(state, targets)
    if custom_messages and isinstance(custom_messages, dict):
        for u in units:
            r0 = (u.get("rows") or [u["row"]])[0]
            uk = summary_row_key(r0)
            edited = custom_messages.get(uk)
            if edited is None:
                for rx in (u.get("rows") or []):
                    rk = summary_row_key(rx)
                    if rk in custom_messages:
                        edited = custom_messages[rk]
                        break
            if isinstance(edited, str) and edited.strip():
                u["msg"] = edited.strip()

    msgs = [u["msg"] for u in units]
    total = len(msgs)
    label = personal_label(tid)
    if SERVICE.status().get("state") != "connected":
        return {"ok": False, "channel": "personal", "personal": True, "sent": 0, "total": total,
                "message": "企微机器人尚未连接，无法发送到个人（%s）" % label}
    if not SEND_LOCK.acquire(timeout=20):
        return {"ok": False, "channel": "personal", "personal": True, "sent": 0, "total": total,
                "message": "上一条消息还在逐条发送中（每条间隔约 3 秒），请稍后再试"}
    sent, ok, err = 0, False, ""
    try:
        for i, m in enumerate(msgs):
            _bot_send_one(lambda mm=m: SERVICE.call(lambda bot: bot.send_markdown(tid, mm), timeout=25))
            sent += 1
            if sent < total:
                time.sleep(BOT_SEND_INTERVAL)
        ok = True
    except Exception as exc:
        err = _friendly_send_error(exc)
        log("personal send failed (sent %d/%d target=%s): %s" % (sent, total, tid, exc))
    finally:
        SEND_LOCK.release()
    if ok:
        msg = "已把 %d 条车辆信息发送到个人（%s）；不改动已发送状态、不保存 Excel，群推送/补发不受影响" % (total, label)
    else:
        msg = "已发送 %d/%d 条到个人（%s），失败：%s" % (sent, total, label, err)
    res = {"ok": ok, "channel": "personal", "personal": True, "target": tid, "targetLabel": label,
           "sent": sent, "total": total, "message": msg}
    with RUNTIME_LOCK:
        RUNTIME["lastWecomResult"] = dict(res, at=state_now())
    return res


def _deliver_wecom_locked(state, chatid=None, req_id=None, origin_chatid=None, keys=None, custom_messages=None):
    """把导出结果发送到企业微信：每车一条信息（无统计合计；Excel 只存本地不发群）。

    keys=None：默认只发「未发送过的新车」（口令/定时触发用）；
    keys=[...]：明确按勾选发送（空列表 = 未勾选，什么都不发）。
    每成功发出一条就立即记为已发送（中途被频控/失败中断也不丢进度，重试只补发剩余车辆）。
    返回 {ok, channel, message, sent, skipped?, selectedKeys?}。
    """
    try:
        LEDGER.ensure_writable(_ledger_mirrors())
        hist = load_history()
    except LedgerCorruptError as exc:
        msg = "已停止发送：%s（请到「设置」或顶栏红字横幅处用备份恢复后再操作）" % exc
        res = {"ok": False, "channel": "none", "sent": 0, "ledgerCorrupt": True, "message": msg}
        with RUNTIME_LOCK:
            RUNTIME["lastWecomResult"] = dict(res, at=state_now())
        return res
    rows = state.get("summaryRows") or []
    explicit = keys is not None
    if explicit:
        keyset = set(str(k).strip() for k in keys if str(k).strip())
        targets = [r for r in rows if summary_row_key(r) in keyset]
        if not targets:
            msg = ("未勾选任何车辆，未发送到群；请在下方结果中勾选后再点「发送选中到群」"
                   if not keyset else
                   "勾选的车辆不在本次查询结果中，未发送到群；请在下方结果中重新勾选后再发送")
            res = {"ok": True, "channel": "none", "sent": 0, "skipped": True, "message": msg,
                   "selectedKeys": []}
            with RUNTIME_LOCK:
                RUNTIME["lastWecomResult"] = dict(res, at=state_now())
            return res
    else:
        targets = [r for r in rows if not row_has_status(hist, r, "S", "sentAt")]
        # 跳过上次发送超时「结果不明」的车辆，防止下一轮定时推送盲目重复发群
        uncertain_keys = {u.get("unit_key") for u in LEDGER.list_uncertain_attempts("annto")}
        # 清水一车合成一条消息，结果不明只记在其中一行上：整车都要跳过，否则会从别的行把整车再发一遍
        for _ck, pool in _driver_rule_clusters([r for r in rows if site_driver_plate_rule(r)]):
            pool_keys = {summary_row_key(r) for r in pool}
            if pool_keys & uncertain_keys:
                uncertain_keys |= pool_keys
        uncertain_skipped = [r for r in targets if summary_row_key(r) in uncertain_keys]
        if uncertain_skipped:
            targets = [r for r in targets if summary_row_key(r) not in uncertain_keys]
            log("auto send skipped %d uncertain vehicle(s) waiting for manual confirmation" % len(uncertain_skipped))
        # 受保护平台（如芜湖清水基干中心）不自动发群：仍展示在信息栏，人工勾选后可发
        blocked_sites = [r for r in targets if site_auto_send_excluded(r)]
        if blocked_sites:
            targets = [r for r in targets if not site_auto_send_excluded(r)]
            log("auto send skipped %d vehicle(s) from autoSendExcludeSites: %s" % (
                len(blocked_sites), "、".join(sorted({clean(r.get("服务平台")) for r in blocked_sites}))))
        if not targets:
            if uncertain_skipped:
                msg = "有 %d 车上次发送超时结果不明，已自动跳过不重发，请先对照企微群人工确认" % len(uncertain_skipped)
            else:
                msg = "没有新的车辆信息需要发送（已发送过的车辆默认不重复发送；如需重发请在操作台勾选后点「发送选中到群」）"
            res = {"ok": True, "channel": "none", "sent": 0, "skipped": True, "message": msg,
                   "uncertainSkipped": [summary_row_key(r) for r in uncertain_skipped]}
            with RUNTIME_LOCK:
                RUNTIME["lastWecomResult"] = dict(res, at=state_now())
            return res

    deferred = []
    if explicit:
        # 操作台人工勾选发送：严格按勾选发送，不做齐套扣留；
        # 适用「按司机合并」的平台（芜湖清水基干中心）把同司机同批勾选行合并成一条，车牌取组内体积最大一单
        units = build_manual_send_units(state, targets)
    else:
        # 自动发送（企微口令/定时推送）：本轮 CP（上次抵达后、下次抵达前）需全部完成装车/在途后才发；未齐的先扣住
        # 芜湖清水基干中心（driverPlateSites）：同司机同批合并成一条，按司机做齐套检查
        rule_targets = [r for r in targets if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
        normal_targets = [r for r in targets if not (site_driver_plate_rule(r) and clean(r.get("司机名字")))]
        units, deferred = prepare_auto_units(normal_targets, state, hist)
        if rule_targets:
            ru, rd = prepare_auto_rule_units(state, rule_targets, hist)
            deferred.extend(rd)
            if ru:
                order = {summary_row_key(r): i for i, r in enumerate(targets)}
                units = units + ru
                units.sort(key=lambda u: order.get(summary_row_key((u.get("rows") or [u["row"]])[0]), 10 ** 9))
        if not units:
            waiting, unverified, mixed = split_waiting(deferred)
            if unverified or mixed:
                msg = "没有发送：" + "；".join(x for x in (
                    unverified_text(unverified), mixed_text(mixed),
                    "另有 %d 车未齐套" % len(waiting) if waiting else "") if x)
            elif waiting:
                msg = "没有发送：%d 车本轮还有 CP 未完成装车/在途，待本轮 CP 全部装车在途后会自动补发（%s）" % (
                    len(waiting),
                    "；".join("%s 还有 %s" % (d["car"], "、".join(d["pending"][:3])) for d in waiting[:6]))
            else:
                msg = "没有新的车辆信息需要发送（已发送过的车辆默认不重复发送；如需重发请在操作台勾选后点「发送选中到群」）"
            res = {"ok": True, "channel": "none", "sent": 0, "skipped": True, "message": msg,
                   "deferred": deferred}
            with RUNTIME_LOCK:
                RUNTIME["lastWecomResult"] = dict(res, at=state_now())
            return res

    if custom_messages and isinstance(custom_messages, dict):
        for u in units:
            r0 = (u.get("rows") or [u["row"]])[0]
            uk = summary_row_key(r0)
            edited = custom_messages.get(uk)
            if edited is None:
                for rx in (u.get("rows") or []):
                    rk = summary_row_key(rx)
                    if rk in custom_messages:
                        edited = custom_messages[rk]
                        break
            if isinstance(edited, str) and edited.strip():
                u["msg"] = edited.strip()

    msgs = [u["msg"] for u in units]
    total = len(msgs)
    hold, unverified, mixed = split_waiting(deferred)
    hold_note = "".join("；" + x for x in (unverified_text(unverified), mixed_text(mixed)) if x)
    hold_note += ("；另有 %d 车待本轮 CP 全部装车/在途后再发（%s）" % (
        len(hold), "、".join(d["car"] for d in hold[:6]))) if hold else ""
    merged_note = ("；%s已按司机合并发送（以司机固定值匹配车号：司机历史匹配次数最多的车号，CP 固定归入该车号）" % "、".join(sorted({
        clean(r.get("服务平台")) for u in units if u.get("mergedByDriver")
        for r in (u.get("rows") or [u.get("row")]) if clean(r.get("服务平台"))}))) if any(
        u.get("mergedByDriver") for u in units) else ""
    cfg = get_wecom_cfg()
    errors = []
    bot_state = SERVICE.status().get("state")
    forced_chat = (chatid or "").strip()   # 仅当调用方明确指定目标群时强制发到该群
    routing = routes_active()
    use_routing = routing and not forced_chat
    target = (forced_chat or wecom_target_chat() or "").strip()
    ok_send = False
    channel = ""
    sent_count = [0]
    route_notes = []
    route_stats = []

    def mark_sent(idx):
        unit = units[idx]
        when = state_now()
        # 合并发送时（同车多 CP / 芜湖清水同司机多单）：把这条信息覆盖的所有行与 CP 都记为已发送（已发过的不重复计数）
        hv = (load_history().get("vehicles") or {})
        unit_rows = unit.get("rows") or [unit["row"]]
        sent_keys = []
        # v3.77：记录每个 CP 本次发送时的在途车牌（订单当前车牌）；车牌与上次不同即视为车牌变更后补发
        cp_plates_new = {}
        for cp, pl in (unit.get("cp_plates") or {}).items():
            if clean(cp) and clean(pl):
                cp_plates_new[clean(cp)] = clean(pl)
        for r_ in unit_rows:
            sk = summary_row_key(r_)
            if sk and sk not in sent_keys:
                sent_keys.append(sk)
            cps_for_row = list(cp_tokens(r_))
            if len(unit_rows) == 1 and unit.get("cps"):
                for cp in unit["cps"]:
                    if cp not in cps_for_row:
                        cps_for_row.append(cp)
            rp = clean(r_.get("车牌号"))
            for cp in cps_for_row:
                ck = cp_key(r_, cp)
                if ck not in sent_keys and not cp_sent_any(hv, cp):
                    sent_keys.append(ck)
                pk = "P|" + cp
                if pk not in sent_keys:
                    sent_keys.append(pk)
                if cp not in cp_plates_new and rp:
                    cp_plates_new[cp] = rp
        mark_history(sent_keys, "sentAt", when, None)
        try:
            record_cp_sent_plates(cp_plates_new, when)
        except Exception as exc:
            log("record cp sent plates failed: %s" % exc)
        # v3.75：按司机合并发送成功后锁定「司机 → 固定车号 + 固定 CP 单号清单」
        # （之后上游改车牌/改货物/明细变动，这些 CP 仍固定在该车号下，不再另发新车牌的信息）
        if unit.get("mergedByDriver") and unit_rows:
            r0u = unit_rows[0]
            site_u = clean(r0u.get("服务平台"))
            drv_u = clean(r0u.get("司机名字"))
            plate_u = clean(unit.get("plate")) or _pick_real_plate(state, unit_rows)
            if site_u and drv_u and plate_u:
                cps_u = []
                for r_ in unit_rows:
                    for cp in cp_tokens(r_):
                        if cp and cp not in cps_u:
                            cps_u.append(cp)
                for cp in (unit.get("cps") or []):
                    if cp and cp not in cps_u:
                        cps_u.append(cp)
                try:
                    driver_fix_save(site_u, drv_u, plate_u, cps_u, unit.get("msg") or "", when)
                except Exception as exc:
                    log("driver fix save after send failed: %s" % exc)
        for r_ in unit_rows:
            r_["_sent"] = True
            r_["_sentAt"] = when
            r_["_sendCount"] = int(r_.get("_sendCount") or 0) + 1
        state["defaultKeys"] = [summary_row_key(r) for r in rows if not r.get("_sent") and not r.get("_autoSendBlocked")]
        state["sentCount"] = sum(1 for r in rows if r.get("_sent"))
        state["unsentCount"] = len(rows) - state["sentCount"]
        sent_count[0] += 1
        try:
            persist_state(state)
        except Exception as exc:
            log("persist state after send failed: %s" % exc)

    if use_routing:
        # v3.41：分群推送 —— 按「平台 + 服务平台」把每车信息发到各自绑定的企业微信群
        chat_meta = []
        for u in units:
            rows_u = u.get("rows") or [u["row"]]
            site = clean(rows_u[0].get("服务平台"))
            cid, gname, warn = route_resolve("annto", site)
            chat_meta.append((cid, gname, warn))
            if warn and warn not in route_notes:
                route_notes.append(warn)
        stat_map = {}
        last_ts = [0.0]
        if bot_state == "connected":
            try:
                for idx, m in enumerate(msgs):
                    cid, gname, _warn = chat_meta[idx]
                    if not cid:
                        r0 = units[idx].get("row") or {}
                        car = clean(r0.get("车牌号")) or "车辆"
                        if gname:
                            errors.append("%s 未发送：分群「%s」尚未绑定群 ChatID" % (car, gname))
                        else:
                            errors.append("%s 未发送：%s" % (car, _warn or "未匹配到分群规则"))
                        continue
                    st = stat_map.get(cid)
                    if st is None:
                        st = {"name": gname or ("群 " + cid[-6:]), "chatId": cid, "sent": 0, "total": 0}
                        stat_map[cid] = st
                        route_stats.append(st)
                    st["total"] += 1
                    wait = BOT_SEND_INTERVAL - (time.time() - last_ts[0])
                    if last_ts[0] and wait > 0:
                        time.sleep(wait)
                    r0_u = (units[idx].get("rows") or [units[idx]["row"]])[0]
                    ukey = summary_row_key(r0_u)
                    uplate = clean(units[idx].get("plate")) or clean(r0_u.get("车牌号"))
                    aid = LEDGER.record_send_attempt("annto", ukey, "sending", plate=uplate,
                                                     group_name=st["name"], chat_id=cid, message_preview=m)
                    try:
                        _bot_send_one(lambda cc=cid, mm=m: SERVICE.call(
                            lambda bot: bot.send_markdown(cc, mm), timeout=25))
                    except Exception as exc:
                        is_to = _is_timeout_error(exc)
                        LEDGER.update_send_attempt(aid, "uncertain" if is_to else "failed", str(exc))
                        tip = "（发送超时，结果不明，已标入「需核对」，请先对照企微群确认后再决定是否重发）" if is_to else ""
                        errors.append("发送到分群「%s」失败：%s%s" % (st["name"], _friendly_send_error(exc), tip))
                        log("deliver route %s failed at msg %d/%d: %s" % (st["name"], idx + 1, total, exc))
                        raise
                    LEDGER.update_send_attempt(aid, "sent")
                    last_ts[0] = time.time()
                    st["sent"] += 1
                    mark_sent(idx)
            except Exception as exc:
                log("deliver routing stopped (sent %d/%d): %s" % (sent_count[0], total, exc))
        else:
            errors.append("企微机器人尚未连接")
        if sent_count[0] == total and total > 0:
            rt_txt = "、".join("%s %d条" % (s["name"], s["sent"]) for s in route_stats)
            res = {"ok": True, "channel": "bot", "sent": total, "routed": True,
                   "routes": [{"name": s["name"], "chatId": s["chatId"], "sent": s["sent"], "total": s["total"]}
                              for s in route_stats],
                   "routesText": rt_txt, "routeNotes": route_notes,
                   "message": "已按分群发送到企业微信（%s；共 %d 条信息%s；Excel 仅存本地、不发群）%s%s%s" % (
                       rt_txt, total, "，按勾选发送" if explicit else "", hold_note, merged_note,
                       ("；" + "；".join(route_notes)) if route_notes else ""),
                   "deferred": deferred}
            ok_send = True
            channel = "bot"
    elif bot_state == "connected" and (req_id or target):
        try:
            sent = _deliver_bot_sync(msgs, req_id, origin_chatid, target, on_sent=mark_sent)
            if sent != total:
                raise WeComError("仅发送 %d/%d 条" % (sent, total))
            res = {"ok": True, "channel": "bot", "sent": sent,
                   "message": "已发送到企业微信%s（%d 条信息%s；Excel 仅存本地、不发群）%s%s" % (
                       "群聊" if (target or origin_chatid) else "会话", sent,
                       "，按勾选发送" if explicit else "", hold_note, merged_note),
                   "deferred": deferred}
            ok_send = True
            channel = "bot"
        except Exception as exc:
            errors.append("智能机器人发送失败：%s" % _friendly_send_error(exc))
            log("deliver bot failed (sent %d/%d): %s" % (sent_count[0], total, exc))

    # 机器人一条都没发出去时才回落到 Webhook，避免已发出的部分被重复发送（分群推送模式下不回落单群 Webhook）
    if not ok_send and sent_count[0] == 0 and not use_routing and webhook_key(cfg.get("webhookUrl")):
        try:
            for i, m in enumerate(msgs):
                r0_u = (units[i].get("rows") or [units[i]["row"]])[0]
                ukey = summary_row_key(r0_u)
                uplate = clean(units[i].get("plate")) or clean(r0_u.get("车牌号"))
                aid = LEDGER.record_send_attempt("annto", ukey, "sending", plate=uplate,
                                                 group_name="Webhook", message_preview=m)
                try:
                    webhook_send_markdown(cfg["webhookUrl"], m)
                except Exception as exc:
                    is_to = _is_timeout_error(exc)
                    LEDGER.update_send_attempt(aid, "uncertain" if is_to else "failed", str(exc))
                    raise
                LEDGER.update_send_attempt(aid, "sent")
                mark_sent(i)
                if i < total - 1:
                    time.sleep(3.3)  # 群机器人 Webhook 约 20 条/分钟
            res = {"ok": True, "channel": "webhook", "sent": total,
                   "message": "已通过群机器人 Webhook 发送到企业微信群（%d 条信息%s；Excel 仅存本地、不发群）%s%s" % (
                       total, "，按勾选发送" if explicit else "", hold_note, merged_note),
                   "deferred": deferred}
            ok_send = True
            channel = "webhook"
        except Exception as exc:
            errors.append("群机器人 Webhook 发送失败：%s" % _friendly_send_error(exc))
            log("deliver webhook failed (sent %d/%d): %s" % (sent_count[0], total, exc))

    if ok_send:
        # v3.22：刷新扣留标记（已发出的行不再是扣留；手动发送时重算未发送车辆的扣留状态，防止未齐套车辆变成可发送）
        try:
            if explicit:
                annotate_hold_rows(state, keep_prev_on_unverified=True)
            else:
                _clear_held_marks(state)
                apply_deferred_marks(deferred)
                refresh_default_keys(state)
            persist_state(state)
        except Exception as exc:
            log("refresh hold marks after send failed: %s" % exc)
        res["selectedKeys"] = unit_row_keys(units)
        with RUNTIME_LOCK:
            RUNTIME["lastWecomResult"] = dict(res, at=state_now())
        return res

    done = sent_count[0]
    notes = ("；" + "；".join(route_notes)) if route_notes else ""
    if done > 0:
        msg = ("已发送 %d/%d 车，其余 %d 车未发送。已发送的 %d 车已记录为「已发送」，稍后重试只会补发剩余的 %d 车。原因：%s%s"
               % (done, total, total - done, done, total - done, "；".join(errors), notes))
    else:
        msg = ("；".join(errors) + notes if errors
               else "尚未配置企业微信机器人（在操作台「企业微信联动」中配置 BotID/Secret 或群机器人 Webhook）")
    res = {"ok": False, "channel": channel, "sent": done, "message": msg,
           "selectedKeys": unit_row_keys(units[:done]),
           "routed": bool(use_routing),
           "routes": [{"name": s["name"], "chatId": s["chatId"], "sent": s["sent"], "total": s["total"]}
                      for s in route_stats],
           "deferred": deferred}
    with RUNTIME_LOCK:
        RUNTIME["lastWecomResult"] = dict(res, at=state_now())
    return res


def route_platforms(default="annto"):
    """v3.78：所有已配置分群的平台（含恒安 hengan 等非安得平台）；default 至少在内。
    「无新发货信息」回执要发给所有已绑定分群（恒安测试 等也按 2 小时推送周期回执）。"""
    plats = []
    if routes_active():
        for r in get_routes():
            rp = str(r.get("platform") or "").strip()
            if rp and rp != "*" and rp not in plats:
                plats.append(rp)
    d = str(default or "").strip()
    if d and d not in plats:
        plats.insert(0, d)
    return plats


def notify_route_groups(md, platform="annto", skip_chatids=None, platforms=None):
    """把提醒文本（如定时推送「无新发货信息」回执）发给该平台已绑定的全部分群。
    platforms（v3.78）：可一次传多个平台（如 ["annto","hengan"]，回执发给所有绑定分群）；
    不传时只按 platform 过滤。通配平台 "*" / 空平台的规则都算命中且只发一次。
    skip_chatids（v3.73）：本轮已经收到新发货信息的分群跳过，只给没收到新信息的分群补回执。
    同一 ChatID 只发一次；逐群间隔 BOT_SEND_INTERVAL 避免频控。
    没有可用分群（未启用分群或全部未绑定）时回退 notify_markdown（默认推送群）；
    若只是被 skip_chatids 全部跳过，则不再回退默认群。
    返回 {ok, sent, total, groups, failed}。"""
    skip = set(str(x).strip() for x in (skip_chatids or []) if str(x).strip())
    allowed = set(str(x).strip() for x in (platforms or []) if str(x).strip()) or None
    all_targets = []
    seen = set()
    if routes_active():
        for r in get_routes():
            rp = str(r.get("platform") or "").strip()
            if allowed is not None:
                if rp not in ("", "*") and rp not in allowed:
                    continue
            elif rp not in ("", "*") and rp != platform:
                continue
            cid = str(r.get("chatId") or "").strip()
            if not cid or cid in seen:
                continue
            seen.add(cid)
            all_targets.append((cid, str(r.get("groupName") or "").strip() or ("群 " + cid[-6:])))
    targets = [t for t in all_targets if t[0] not in skip]
    if not all_targets:
        ok = bool(notify_markdown(md))
        return {"ok": ok, "sent": 1 if ok else 0, "total": 1,
                "groups": ["默认推送群"] if ok else [], "failed": [] if ok else ["默认推送群"]}
    if not targets:
        return {"ok": True, "sent": 0, "total": 0, "groups": [], "failed": []}
    if SERVICE.status().get("state") != "connected":
        ok = bool(notify_markdown(md))
        return {"ok": ok, "sent": 1 if ok else 0, "total": 1,
                "groups": ["默认推送群(机器人未连接回落)"] if ok else [],
                "failed": [] if ok else ["企微机器人尚未连接"]}
    sent, failed, names = 0, [], []
    if not SEND_LOCK.acquire(timeout=20):
        return {"ok": False, "sent": 0, "total": len(targets), "groups": [],
                "failed": ["发送通道繁忙（有其他群发任务），本条空数据提示未发送"]}
    try:
        for i, (cid, gname) in enumerate(targets):
            if i:
                time.sleep(BOT_SEND_INTERVAL)
            try:
                _bot_send_one(lambda cc=cid: SERVICE.call(
                    lambda bot: bot.send_markdown(cc, md), timeout=15))
                sent += 1
                names.append(gname)
            except Exception as exc:
                failed.append("%s：%s" % (gname, _friendly_send_error(exc)))
                log("notify route group %s failed: %s" % (gname, exc))
    finally:
        SEND_LOCK.release()
    return {"ok": sent > 0 and not failed, "sent": sent, "total": len(targets),
            "groups": names, "failed": failed}


def notify_markdown(md, platform=None, site=""):
    """发送提醒文本（登录失效等），优先智能机器人推送群，其次 Webhook。
    platform 指定时（如恒安）优先按分群路由发送，未绑定则回退默认推送群。"""
    target = wecom_target_chat()
    if platform and routes_active():
        cid, _gname, _warn = route_resolve(platform, site)
        if cid:
            target = cid
        else:
            target = target or ""  # 分群未绑定时提醒类消息仍发默认推送群（不丢提醒）
    try:
        if SERVICE.status().get("state") == "connected" and target:
            SERVICE.call(lambda bot: bot.send_markdown(target, md), timeout=15)
            return True
    except Exception as exc:
        log("notify bot failed: %s" % exc)
    try:
        url = get_wecom_cfg().get("webhookUrl")
        if webhook_key(url):
            webhook_send_markdown(url, md)
            return True
    except Exception as exc:
        log("notify webhook failed: %s" % exc)
    return False


def hengan_send_one(md, row=None):
    """恒安消息发送：按分群路由「恒安测试」发送（未启用分群时发默认推送群）；
    复用同一个企微机器人和安得发送锁（串行发送，避免叠加触发频控）。"""
    if routes_active():
        site = clean((row or {}).get("服务平台")) if isinstance(row, dict) else ""
        cid, gname, warn = route_resolve("hengan", site)
        if not cid:
            raise WeComError(warn or ("分群「%s」尚未绑定推送群（请在目标群里 @机器人 发送「绑定 恒安测试」）" % (
                gname or "恒安测试")))
        target = cid
    else:
        target = wecom_target_chat()
    if not target:
        raise WeComError("还没有推送目标群（请先在操作台配置，或让机器人在目标群收到消息）")
    if not SEND_LOCK.acquire(timeout=30):
        raise WeComError("安得/恒安正在发送中，请稍后再试")
    try:
        if SERVICE.status().get("state") != "connected":
            raise WeComError("企微机器人尚未连接")
        _bot_send_one(lambda: SERVICE.call(lambda bot: bot.send_markdown(target, md), timeout=25))
    finally:
        SEND_LOCK.release()


def hengan_send_personal(md, target):
    """v3.54 恒安消息发送到个人企业微信会话（机器人单聊）；返回目标显示名。"""
    tid = resolve_personal_target(target)
    if not tid:
        raise WeComError("个人发送目标无效或不存在（请先在企业微信里私聊机器人发一句话登记）")
    if not SEND_LOCK.acquire(timeout=30):
        raise WeComError("安得/恒安正在发送中，请稍后再试")
    try:
        if SERVICE.status().get("state") != "connected":
            raise WeComError("企微机器人尚未连接")
        _bot_send_one(lambda: SERVICE.call(lambda bot: bot.send_markdown(tid, md), timeout=25))
    finally:
        SEND_LOCK.release()
    return personal_label(tid)


def konka_send_one(md, unit=None):
    """敏思达消息发送：按分群路由（默认「敏思达测试」）发送；复用同一个企微机器人和发送锁。"""
    if routes_active():
        site = clean((unit or {}).get("routeSite") or (unit or {}).get("account")) if isinstance(unit, dict) else ""
        cid, gname, warn = route_resolve("konka", site)
        if not cid:
            raise WeComError(warn or ("分群「%s」尚未绑定推送群（请在目标群里 @机器人 发送「绑定 敏思达测试」）" % (
                gname or "敏思达测试")))
        target = cid
    else:
        target = wecom_target_chat()
    if not target:
        raise WeComError("还没有推送目标群（请先在操作台配置，或让机器人在目标群收到消息）")
    if not SEND_LOCK.acquire(timeout=30):
        raise WeComError("其他平台正在发送中，请稍后再试")
    try:
        if SERVICE.status().get("state") != "connected":
            raise WeComError("企微机器人尚未连接")
        _bot_send_one(lambda: SERVICE.call(lambda bot: bot.send_markdown(target, md), timeout=25))
    finally:
        SEND_LOCK.release()


def konka_send_personal(md, target):
    """敏思达消息发送到个人企业微信会话（机器人单聊）；返回目标显示名。"""
    return hengan_send_personal(md, target)


# ---------------- 登录凭据维护 ----------------

def set_cookie_runtime(valid, message):
    with RUNTIME_LOCK:
        RUNTIME["cookieValid"] = valid
        RUNTIME["cookieMessage"] = message or ""
        RUNTIME["cookieCheckedAt"] = state_now()
        RUNTIME["cookieCheckedTs"] = time.time()


def refresh_cookie_now(manual=False, alert=True):
    """刷新所有安得账号的登录凭据（主账号走 ego lite，其余账号走各自独立 Chrome 窗口），仅读取 Cookie。"""
    if not COOKIE_OP_LOCK.acquire(blocking=manual):
        return {"ok": False, "message": "正在刷新登录凭据，请稍候", "needLogin": False}
    try:
        res = ANNTO.refresh_all()
        with RUNTIME_LOCK:
            RUNTIME["cookieRefreshedTs"] = time.time()
            RUNTIME["cookieRefreshedAt"] = state_now()
        set_cookie_runtime(bool(res.get("ok")), res.get("message") or "")
        if res.get("ok"):
            res["valid"] = True
        log("cookie refresh manual=%s ok=%s msg=%s" % (manual, res.get("ok"), res.get("message")))
        if alert and not res.get("ok"):
            with RUNTIME_LOCK:
                last_alert = RUNTIME.get("lastAlertTs") or 0
                can_alert = time.time() - last_alert > 1800
                if can_alert:
                    RUNTIME["lastAlertTs"] = time.time()
            if can_alert:
                notify_markdown("**发运数据操作台提醒**\n> 安得登录凭据刷新未成功，部分账号可能查不到数据。\n> %s\n> 请在操作台点击「刷新登录凭据」；若提示需要登录，请到对应的浏览器窗口（ego lite 或独立 Chrome 窗口）完成登录后再刷新。" % (
                    res.get("message") or ""))
        return res
    finally:
        COOKIE_OP_LOCK.release()


def cookie_keeper_loop():
    if not runtime_env.is_live():
        log("cookie keeper disabled: 测试模式不自动刷新安得登录凭据")
        return
    time.sleep(8)
    while True:
        try:
            with CONFIG_LOCK:
                probe_min = float(CONFIG["cookie"].get("probeEveryMinutes") or 30)
                refresh_h = float(CONFIG["cookie"].get("refreshEveryHours") or 0)
            now = time.time()
            with RUNTIME_LOCK:
                last_check = RUNTIME.get("cookieCheckedTs") or 0
                last_ref = RUNTIME.get("cookieRefreshedTs") or 0
            if now - last_check >= probe_min * 60:
                ok, msg = ANNTO.probe()
                set_cookie_runtime(ok, msg)
                if not ok:
                    log("cookie probe failed: %s" % msg)
                    refresh_cookie_now(manual=False, alert=True)
            elif refresh_h > 0 and now - last_ref >= refresh_h * 3600:
                log("proactive cookie refresh")
                refresh_cookie_now(manual=False, alert=True)
        except Exception as exc:
            log("cookie keeper error: %s" % exc)
        time.sleep(10)


# ---------------- 定时推送（按间隔 / 每日定时） ----------------

RANGE_LABELS = {"yesterday": "昨日", "today": "今日", "last3d": "近3天", "last7d": "近7天"}
PUSH_STATE_PATH = os.path.join(CACHE_DIR, "push_state.json")


def range_to_dates(rng):
    today = datetime.date.today()
    if rng == "today":
        return today, today
    if rng == "last3d":
        return today - datetime.timedelta(days=2), today
    if rng == "last7d":
        return today - datetime.timedelta(days=6), today
    d = today - datetime.timedelta(days=1)
    return d, d


def _load_push_state():
    try:
        with open(PUSH_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_push_state(ts):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = PUSH_STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"lastIntervalPushTs": ts}, f)
        os.replace(tmp, PUSH_STATE_PATH)
    except Exception as exc:
        log("save push state failed: %s" % exc)


def _interval_bounds(dp):
    """返回 (间隔分钟, 间隔秒)，限制 5 分钟 ~ 24 小时。"""
    try:
        minutes = max(5, min(1440, int(float(dp.get("intervalMinutes") or 60))))
    except Exception:
        minutes = 60
    return minutes, minutes * 60


def _init_interval_baseline(dp):
    """首次启用/升级后若没有上次推送时间，以当前时间作为基线（一个间隔后首次推送）。"""
    if (dp.get("mode") or "interval") != "interval":
        return
    with RUNTIME_LOCK:
        if RUNTIME.get("lastIntervalPushTs"):
            return
    try:
        ts = float(_load_push_state().get("lastIntervalPushTs") or 0)
    except Exception:
        ts = 0.0
    if ts <= 0:
        ts = time.time()
        _save_push_state(ts)
    with RUNTIME_LOCK:
        RUNTIME["lastIntervalPushTs"] = ts


def empty_push_notice(start, end, dp, res):
    """定时推送没有新车可发时的群内回执：回一条「无新发货信息」（带检查时间），
    方便在群里直接确认操作台仍在按时检查、只是没有新数据；有待齐套装车的车辆时附简短原因。"""
    rng = RANGE_LABELS.get(dp.get("range") or "", "")
    lines = [
        NO_NEW_REPLY,
        "检查时间：%s" % state_now(),
        "统计区间：%s ~ %s%s" % (start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
                             ("（%s）" % rng) if rng else ""),
    ]
    hold, _, mixed = split_waiting((res or {}).get("deferred"))
    for d in hold[:4]:
        lines.append("待齐套装车：%s 还有 %s" % (
            d.get("car") or "", "、".join((d.get("pending") or [])[:3])))
    if len(hold) > 4:
        lines.append("…另有 %d 车同样待本轮 CP 全部装车/在途后再发" % (len(hold) - 4))
    for d in mixed[:4]:
        lines.append("待人工核对：%s 混有已发旧单（已发 %d 张，新单 %d 张）" % (
            d.get("car") or "", len(d.get("sentCps") or []), len(d.get("newCps") or [])))
    if len(mixed) > 4:
        lines.append("…另有 %d 车同样混有已发旧单" % (len(mixed) - 4))
    return "\n".join(lines)


def incomplete_push_notice(start, end, dp, errors):
    """当有账号查询失败/失效导致本轮数据不完整时，改发「本轮数据不完整」提醒，不再误报无新发货信息。"""
    rng = RANGE_LABELS.get(dp.get("range") or "", "")
    lines = [
        "本轮数据不完整",
        "检查时间：%s" % state_now(),
        "统计区间：%s ~ %s%s" % (start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
                             ("（%s）" % rng) if rng else ""),
        "异常原因：%s" % ("；".join(errors) if errors else "部分账号查询失败"),
        "说明：为防漏单，本次不发「无新发货信息」，请尽快在操作台重新登录异常账号后核对。",
    ]
    return "\n".join(lines)


def _hengan_receipt_decision(start, end, dp, res):
    """独立核查恒安自身最新状态，避免安得定时推送替恒安群误发「无新发货信息」。
    返回 (should_send, note_text, reason)。
    - 若恒安最近查询存在报错/账号失效 → 改发「本轮数据不完整（恒安：...）」；
    - 若恒安最近状态里有尚未发送的可发在途趟次 → 不发误导性的无新发货信息；
    - 其余情况（恒安无异常且无待发，或未单独拉数）→ 正常发送标准空回执。
    """
    if HENGAN_CONSOLE is None:
        return True, empty_push_notice(start, end, dp, res), "ok"
    try:
        hst = HENGAN_CONSOLE.read_state()
    except Exception:
        return True, empty_push_notice(start, end, dp, res), "ok"
    if not hst or hst.get("empty"):
        return True, empty_push_notice(start, end, dp, res), "ok"
    errs = [str(e).strip() for e in (hst.get("errors") or []) if str(e).strip()]
    if errs:
        return True, incomplete_push_notice(start, end, dp, ["恒安：" + "；".join(errs)]), "hengan_incomplete"
    try:
        HENGAN_CONSOLE.annotate(hst)
    except Exception:
        pass
    unsent_ready = [r for r in (hst.get("summaryRows") or [])
                    if r.get("_sendable") and not r.get("_sent") and not r.get("_held")]
    if unsent_ready:
        return False, "", "hengan_has_pending_%d" % len(unsent_ready)
    return True, empty_push_notice(start, end, dp, res), "ok"


def split_waiting(deferred):
    """把扣留项分成（确定未齐套，回查失败未核实，混有已发旧单）。"""
    waiting = [d for d in deferred or [] if d.get("waiting")]
    return ([d for d in waiting if not d.get("unverified") and not d.get("mixed")],
            [d for d in waiting if d.get("unverified")], [d for d in waiting if d.get("mixed")])


def mixed_text(items):
    if not items:
        return ""
    return "%d 车混有已发旧单，已拦下，请到操作台芜湖清水页核对后再发（%s）" % (
        len(items), "、".join(d.get("car") or "" for d in items[:6]))


def unverified_text(items):
    return "%d 车齐套未核实（回查接口失败），已先扣住，等下一轮再查" % len(items) if items else ""


def _dispatch_scheduled_empty_notices(start, end, dp, res, state, skip_chatids=None):
    """按平台独立判定并分发空回执：安得看安得完整度，恒安看恒安自身状态，不再互相错报；敏思达无定时推送，不代发空回执。"""
    all_plats = [p for p in route_platforms("annto") if p != "konka"]
    has_hengan = "hengan" in all_plats
    # 有车没核实成齐套时，不能回「无新发货信息」
    _, unverified, _ = split_waiting((res or {}).get("deferred"))
    an_errors = list(state.get("accountErrors") or []) + ([unverified_text(unverified)] if unverified else [])
    an_complete = bool(state.get("dataComplete", True)) and not unverified
    an_note = (empty_push_notice(start, end, dp, res) if an_complete
               else incomplete_push_notice(start, end, dp, an_errors))
    if has_hengan:
        hg_send, hg_note, hg_reason = _hengan_receipt_decision(start, end, dp, res)
    else:
        hg_send, hg_note, hg_reason = False, "", "no_hengan"

    # 若安得完整且恒安也正常无待发，按原配置分群顺序一次性发出（保持发送顺序与节流完全一致）
    if an_complete and (not has_hengan or hg_reason == "ok"):
        return notify_route_groups(an_note, platform="annto", skip_chatids=skip_chatids, platforms=all_plats)

    groups_all, failed_all = [], []
    sent_all, total_all = 0, 0
    ok_all = True
    if has_hengan:
        if hg_send:
            nr_h = notify_route_groups(hg_note, platform="hengan", skip_chatids=skip_chatids, platforms=["hengan"])
            sent_all += int(nr_h.get("sent") or 0)
            total_all += int(nr_h.get("total") or 0)
            groups_all.extend(nr_h.get("groups") or [])
            failed_all.extend(nr_h.get("failed") or [])
            if not nr_h.get("ok") and int(nr_h.get("total") or 0) > 0:
                ok_all = False
        else:
            log("skip hengan empty receipt because hengan own state=%s" % hg_reason)

    other_plats = [p for p in all_plats if p != "hengan"]
    if other_plats:
        nr = notify_route_groups(an_note, platform="annto", skip_chatids=skip_chatids, platforms=other_plats)
        sent_all += int(nr.get("sent") or 0)
        total_all += int(nr.get("total") or 0)
        groups_all.extend(nr.get("groups") or [])
        failed_all.extend(nr.get("failed") or [])
        if not nr.get("ok") and int(nr.get("total") or 0) > 0:
            ok_all = False

    return {"ok": ok_all, "sent": sent_all, "total": total_all, "groups": groups_all, "failed": failed_all}


def _run_scheduled_push(dp, trigger):
    """执行一次定时推送：按配置范围查询并只发送未发送过的新车（口径与企微「导出」口令一致）。"""
    try:
        LEDGER.ensure_writable(_ledger_mirrors())
    except LedgerCorruptError as exc:
        log("scheduled push aborted: ledger corrupt: %s" % exc)
        return {"ok": False, "sent": 0, "ledgerCorrupt": True, "message": "已停止定时推送：%s" % exc}
    start, end = range_to_dates(dp.get("range") or "last3d")
    extra = {}
    codes = [str(c).strip() for c in (dp.get("statusCodes") or []) if str(c).strip()]
    if codes:
        extra["dispatchStatus"] = codes
    log("scheduled push start trigger=%s range=%s~%s statuses=%s" % (
        trigger, start, end, ",".join(codes) if codes else "全部"))
    state = run_export_data(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"),
                            bool(dp.get("includePending", True)), trigger=trigger,
                            param_extra=(extra or None), save_local=False)
    res = deliver_wecom(state)  # v3.41：分群推送由 deliver_wecom 内部按平台/服务平台路由；未启用时仍发默认群
    # v3.24：本轮推送有新信息才保存一份 Excel（含仅入 Excel 的平台）；没有新信息则不保存
    saved = push_save_after_send(state, res)
    summary = {"at": state_now(), "ok": bool(res.get("ok")), "sent": int(res.get("sent") or 0),
               "skipped": bool(res.get("skipped")), "message": res.get("message") or "",
               "excelSaved": not bool(saved.get("skipped")), "excelMessage": saved.get("message") or ""}
    # 本轮没有新车可发的分群各回一条回执（按平台各自核查完整度与待发状态，不误报）
    if res.get("ok") and dp.get("notifyWhenEmpty", True):
        try:
            got_groups = {str(x.get("chatId") or "").strip()
                          for x in (res.get("routes") or []) if int(x.get("sent") or 0) > 0}
            if not int(res.get("sent") or 0):
                nr = _dispatch_scheduled_empty_notices(start, end, dp, res, state, skip_chatids=None)
                summary["emptyNotified"] = bool(nr.get("ok"))
                summary["emptyNoticeGroups"] = nr.get("groups") or []
                log("scheduled push empty notice ok=%s sent=%s/%s groups=%s failed=%s" % (
                    nr.get("ok"), nr.get("sent"), nr.get("total"),
                    "、".join(nr.get("groups") or []) or "-", "；".join(nr.get("failed") or []) or "-"))
            elif res.get("routed") and got_groups:
                nr = _dispatch_scheduled_empty_notices(start, end, dp, res, state, skip_chatids=got_groups)
                if int(nr.get("total") or 0) > 0:
                    summary["emptyNotified"] = bool(nr.get("ok"))
                    summary["emptyNoticeGroups"] = nr.get("groups") or []
                    log("scheduled push empty notice for other groups ok=%s sent=%s/%s groups=%s failed=%s" % (
                        nr.get("ok"), nr.get("sent"), nr.get("total"),
                        "、".join(nr.get("groups") or []) or "-", "；".join(nr.get("failed") or []) or "-"))
        except Exception as exc:
            summary["emptyNotified"] = False
            log("scheduled push empty notice failed: %s" % exc)
    with RUNTIME_LOCK:
        RUNTIME["lastPushAt"] = summary["at"]
        RUNTIME["lastPushResult"] = summary
    log("scheduled push delivered trigger=%s ok=%s sent=%s excel=%s msg=%s" % (
        trigger, res.get("ok"), summary["sent"], summary.get("excelMessage") or "", summary["message"]))
    return res


def _push_runtime_info(dp):
    """供页面/接口展示：当前推送方式、上次结果、下次预计推送时间。"""
    now = datetime.datetime.now()
    info = {"enabled": bool(dp.get("enabled")),
            "mode": dp.get("mode") if dp.get("mode") in ("interval", "daily") else "interval",
            "range": dp.get("range") or "last3d",
            "statusCodes": list(dp.get("statusCodes") or [])}
    with RUNTIME_LOCK:
        info["lastPushAt"] = RUNTIME.get("lastPushAt") or ""
        info["lastPushResult"] = RUNTIME.get("lastPushResult")
        last_ts = float(RUNTIME.get("lastIntervalPushTs") or 0)
    if info["mode"] == "interval":
        minutes, interval_sec = _interval_bounds(dp)
        info["intervalMinutes"] = minutes
        info["nextPushAt"] = (datetime.datetime.fromtimestamp(last_ts + interval_sec).strftime("%Y-%m-%d %H:%M:%S")
                              if (info["enabled"] and last_ts > 0) else "")
    else:
        info["intervalMinutes"] = None
        info["nextPushAt"] = ""
        t = str(dp.get("time") or "08:30")
        if info["enabled"] and re.match(r"^\d{2}:\d{2}$", t):
            nxt = now.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0)
            with RUNTIME_LOCK:
                done_today = RUNTIME.get("lastDailyPushDate") == now.strftime("%Y-%m-%d")
            if done_today or nxt <= now:
                nxt += datetime.timedelta(days=1)
            info["nextPushAt"] = nxt.strftime("%Y-%m-%d %H:%M:%S")
    return info


def scheduler_loop():
    if not runtime_env.is_live():
        log("scheduler disabled: " + runtime_env.TEST_MODE_MESSAGE)
        return
    while True:
        try:
            with CONFIG_LOCK:
                dp = dict(CONFIG["dailyPush"])
            if dp.get("enabled"):
                now_dt = datetime.datetime.now()
                mode = dp.get("mode") if dp.get("mode") in ("interval", "daily") else "interval"
                if mode == "interval":
                    _init_interval_baseline(dp)
                    minutes, interval_sec = _interval_bounds(dp)
                    with RUNTIME_LOCK:
                        last_ts = float(RUNTIME.get("lastIntervalPushTs") or 0)
                    now_ts = time.time()
                    if last_ts <= 0 or now_ts - last_ts >= interval_sec:
                        with RUNTIME_LOCK:
                            RUNTIME["lastIntervalPushTs"] = now_ts
                        _save_push_state(now_ts)
                        try:
                            _run_scheduled_push(dp, "interval-push")
                        except BusyError:
                            # 有手工导出/发送正在进行：不推进计时，下一轮立即重试
                            keep = last_ts if last_ts > 0 else (now_ts - interval_sec)
                            with RUNTIME_LOCK:
                                RUNTIME["lastIntervalPushTs"] = keep
                            _save_push_state(keep)
                else:
                    hhmm = now_dt.strftime("%H:%M")
                    today = now_dt.strftime("%Y-%m-%d")
                    with RUNTIME_LOCK:
                        already = RUNTIME.get("lastDailyPushDate") == today
                    if hhmm == dp.get("time") and not already:
                        with RUNTIME_LOCK:
                            RUNTIME["lastDailyPushDate"] = today
                        try:
                            _run_scheduled_push(dp, "daily-push")
                        except BusyError:
                            with RUNTIME_LOCK:
                                RUNTIME["lastDailyPushDate"] = ""
        except Exception as exc:
            log("scheduler error: %s" % exc)
        time.sleep(15)


# ---------------- 口令解析（已抽离至 wecom_commands.py） ----------------
from wecom_commands import DATE_FULL_RE, DATE_COMPACT_RE, DATE_SHORT_RE, _mkdate, parse_command_text as _parse_cmd_impl


def parse_command_text(raw):
    return _parse_cmd_impl(
        raw, today=datetime.date.today(), help_text=HELP_TEXT,
        status_map=STATUS_MAP, status_order=STATUS_ORDER,
    )


# ---------------- 口令执行（企业微信 & 测试） ----------------

def record_command(text, userid, chattype):
    with RUNTIME_LOCK:
        RUNTIME["lastCommand"] = {"text": (text or "")[:200], "userid": userid or "", "chattype": chattype or "", "at": state_now()}


def bind_group(chatid, chattype):
    if chattype != "group" or not chatid:
        return "请在群聊中发送该口令（或先把机器人拉进群再 @我 发送「设为默认群」）。"
    with CONFIG_LOCK:
        CONFIG["wecom"]["defaultGroupChatId"] = chatid
        CONFIG["wecom"]["defaultGroupName"] = CONFIG["wecom"].get("defaultGroupName") or ("群 " + chatid[-6:])
        CONFIG["wecom"]["lastGroupChatId"] = chatid
        CONFIG["wecom"]["lastGroupAt"] = state_now()
        save_config(CONFIG)
    log("group bound as default: %s" % chatid)
    return "已把当前群设为默认推送群。之后在操作台点击「导出并发送到群」、单聊发送「导出」以及每日定时推送，都会发到这个群。"


def build_command_query(parsed):
    """把口令解析结果转成导出查询参数（日期 + 状态筛选）与筛选回显。"""
    extra = {}
    echo = ["确认日期：%s ~ %s（按该车最后一张 CP 的确认时间）" % (parsed["start"], parsed["end"])]
    codes = parsed.get("statusCodes") or []
    if codes:
        extra["dispatchStatus"] = list(codes)
        echo.append("发车单状态：" + "、".join(STATUS_MAP[c] for c in codes))
    return extra, echo


NO_NEW_REPLY = "无新发货信息"


def skipped_reply_text(res):
    """无车可发时的群回复：默认只回「无新发货信息」；若有车在等本轮 CP 全部装车/在途，附上简短原因。"""
    hold, unverified, mixed = split_waiting((res or {}).get("deferred"))
    if unverified:
        return "本轮数据不完整（%s）" % "；".join(x for x in (
            unverified_text(unverified), mixed_text(mixed), "另有 %d 车未齐套" % len(hold) if hold else "") if x)
    if mixed:
        return "%s（%s）" % (NO_NEW_REPLY, "；".join(x for x in (
            mixed_text(mixed), "另有 %d 车未齐套" % len(hold) if hold else "") if x))
    if not hold:
        return NO_NEW_REPLY
    parts = []
    for d in hold[:4]:
        parts.append("%s 还有 %s" % (d.get("car") or "", "、".join((d.get("pending") or [])[:3])))
    more = " 等" if len(hold) > 4 else ""
    return "%s（%d 车待本轮 CP 全部装车/在途后再发：%s%s）" % (NO_NEW_REPLY, len(hold), "；".join(parts), more)


def command_export(parsed, chatid, chattype, userid, req_id):
    """在企业微信会话中执行导出并回发。返回 {"ok": bool, "needReply": bool, "reply": str}"""
    extra, echo = build_command_query(parsed)
    try:
        state = run_export_data(parsed["start"], parsed["end"], parsed["includePending"],
                                trigger="wecom-command", param_extra=extra, filter_echo=echo,
                                save_local=False)
    except BusyError as exc:
        return {"ok": False, "needReply": True, "reply": str(exc)}
    except AnntoError as exc:
        msg = "导出失败：%s" % exc
        if exc.need_login:
            msg = "导出失败：安得登录凭据已失效。\n请在操作台点击「刷新登录凭据」，或在此发送「刷新登录」重试。"
        return {"ok": False, "needReply": True, "reply": msg}
    if chattype == "group" or not wecom_target_chat():
        # 群聊：直接在当前群回复；单聊且未绑定群：也直接回给本人
        target = chatid if chattype == "group" else (chatid or userid)
        res = deliver_wecom(state, req_id=req_id, origin_chatid=target)
        saved = push_save_after_send(state, res)
        if res.get("ok"):
            if res.get("skipped"):
                # 没有可发的新车（或车辆还在等其余 CP 装车/在途）：只回短提示，Excel 也只在有新增时保存
                return {"ok": True, "needReply": True, "reply": skipped_reply_text(res)}
            if res.get("routed"):
                # v3.41：分群推送时各车信息已发到各自分群，当前群只回一条简短汇总
                return {"ok": True, "needReply": True,
                        "reply": "导出完成，%s%s" % (res.get("message") or "",
                                                   ("\n" + saved.get("message")) if saved.get("message") else "")}
            return {"ok": True, "needReply": False, "reply": ""}
        return {"ok": False, "needReply": True,
                "reply": "⚠️ 导出完成，但发送到群失败：%s\n%s" % (
                    res.get("message"), saved.get("message") or "")}
    # 单聊且已绑定群：推送到群（启用分群推送时按平台/服务平台路由），并在单聊里回一条结果
    res = deliver_wecom(state)
    saved = push_save_after_send(state, res)
    if res.get("ok") and res.get("skipped"):
        text = skipped_reply_text(res)
    elif res.get("ok"):
        if res.get("routed"):
            text = "导出完成，%s；%s。" % (res.get("message") or "", saved.get("message") or "")
        else:
            text = "已按车发送到默认群（%d 条信息，无统计合计）；%s。" % (
                int(res.get("sent") or 0), saved.get("message") or "")
    else:
        text = "⚠️ 发送到群失败：%s；%s" % (res.get("message"), saved.get("message") or "")
    return {"ok": bool(res.get("ok")), "needReply": True, "reply": text}


def handle_test_command(text):
    """操作台“口令测试”：解析并执行，但不实际发送到企业微信。"""
    parsed = parse_command_text(text)
    t = parsed.get("type")
    if t == "reply":
        return {"ok": True, "reply": parsed["text"]}
    if t == "status":
        return {"ok": True, "reply": build_status_text()}
    if t == "bind_group":
        return {"ok": True, "reply": "（测试模式）设为默认群需要企业微信在群里 @机器人 发送才会生效。"}
    if t == "bind_route":
        return {"ok": True, "reply": "（测试模式）绑定分群「%s」需要企业微信在目标群里 @机器人 发送才会生效。" % parsed.get("name")}
    if t == "routes_status":
        return {"ok": True, "reply": routes_summary_text()}
    if t == "refresh_cookie":
        res = refresh_cookie_now(manual=True, alert=False)
        return {"ok": bool(res.get("ok")), "reply": res.get("message") or ""}
    if t == "export":
        extra, echo = build_command_query(parsed)
        try:
            state = run_export_data(parsed["start"], parsed["end"], parsed["includePending"],
                                    trigger="command-test", param_extra=extra, filter_echo=echo,
                                    save_local=False)
        except BusyError as exc:
            return {"ok": False, "reply": str(exc)}
        except AnntoError as exc:
            return {"ok": False, "reply": "导出失败：%s" % exc}
        rows = state.get("summaryRows") or []
        n_sent = sum(1 for r in rows if r.get("_sent"))
        xinfo = "测试模式不保存 Excel（正式推送本轮有新信息时才保存一份）"
        scope = "%s（确认日期 %s ~ %s）· %s" % (parsed.get("label") or "", parsed["start"], parsed["end"],
                                       parsed.get("statusLabel") or "全部状态")
        unsent_rows = [r for r in rows if not r.get("_sent") and not r.get("_autoSendBlocked")]
        blocked_n = sum(1 for r in rows if not r.get("_sent") and r.get("_autoSendBlocked"))
        # 与正式推送同口径：清水按司机合并判断，其余按车
        hist = load_history()
        rule_rows = [r for r in unsent_rows if site_driver_plate_rule(r) and clean(r.get("司机名字"))]
        units, deferred = prepare_auto_units([r for r in unsent_rows if r not in rule_rows], state, hist)
        rule_units, rule_deferred = prepare_auto_rule_units(state, rule_rows, hist)
        units, deferred = units + rule_units, deferred + rule_deferred
        blocked_txt = ("\n默认不自动发群 %d 车（%s，需在操作台手动勾选后发送）" % (
            blocked_n, "、".join(sorted({clean(r.get("服务平台")) for r in rows if not r.get("_sent") and r.get("_autoSendBlocked")})))
            if blocked_n else "")
        waiting, unverified, mixed = split_waiting(deferred)
        wait_txt = "".join("\n" + x for x in (unverified_text(unverified), mixed_text(mixed)) if x)
        if waiting:
            wait_txt += "\n待本轮 CP 全部装车/在途后再发 %d 车：%s" % (
                len(waiting),
                "；".join("%s 还有 %s" % (d["car"], "、".join(d["pending"][:3])) for d in waiting[:5]))
        if not units:
            return {"ok": True, "reply": "导出完成【%s】：共 %d 车，没有可发送的新车（已发送 %d 车、不重复发送）。%s%s\n正式执行时群内将回复：%s\nExcel / TXT：%s\n（测试模式：未实际发送到企业微信群）" % (
                scope, len(rows), n_sent, wait_txt, blocked_txt, skipped_reply_text({"deferred": deferred}), xinfo)}
        return {"ok": True, "reply": "导出完成【%s】：共 %d 车，本次可发送 %d 车（正式执行时按车发送 %d 条信息，每车一条、无合计）、已发送 %d 车（不重复发送）。%s%s\nExcel / TXT：%s\n（测试模式：未实际发送到企业微信群）" % (
            scope, len(rows), len(units), len(units), n_sent, wait_txt, blocked_txt, xinfo)}
    return {"ok": False, "reply": "未识别的口令"}


async def on_wecom_command(frame):
    """企业微信智能机器人消息回调（运行在机器人事件循环线程）。"""
    body = frame.get("body") or {}
    req_id = (frame.get("headers") or {}).get("req_id") or ""
    chattype = body.get("chattype") or "single"
    chatid = body.get("chatid") or ""
    userid = ((body.get("from") or {}).get("userid")) or ""
    bot = SERVICE.bot
    if bot is None:
        return
    msgtype = body.get("msgtype") or ""
    text = ((body.get("text") or {}).get("content")) or ""
    # v3.54：记录私聊机器人的个人会话，供操作台「发送到个人」使用（发任何消息都会登记）
    if chattype == "single" and (chatid or userid):
        try:
            with CONFIG_LOCK:
                w = CONFIG["wecom"]
                ku = w.setdefault("knownUsers", {})
                key = chatid or userid
                ent = dict(ku.get(key) or {}) if isinstance(ku.get(key), dict) else {}
                ent.update({"chatid": chatid or "", "userid": userid or "",
                            "lastAt": state_now(), "lastText": (text or "")[:60]})
                ku[key] = ent
                save_config(CONFIG)
        except Exception as exc:
            log("record personal chat failed: %s" % exc)
    if msgtype != "text":
        try:
            await bot.reply_markdown(req_id, "目前只支持文本口令，发送「帮助」查看口令说明。")
        except Exception:
            pass
        return
    # 记录群会话（自动作为默认推送目标；同时记录全部来消息的群，供操作台绑定分群）
    if chattype == "group" and chatid:
        with CONFIG_LOCK:
            w = CONFIG["wecom"]
            w["lastGroupChatId"] = chatid
            w["lastGroupAt"] = state_now()
            kg = w.setdefault("knownGroups", {})
            ent = dict(kg.get(chatid) or {}) if isinstance(kg.get(chatid), dict) else {}
            ent.update({"lastAt": state_now(), "lastUser": userid, "lastText": (text or "")[:60]})
            kg[chatid] = ent
            save_config(CONFIG)
    record_command(text, userid, chattype)
    log("wecom command chattype=%s userid=%s text=%s" % (chattype, userid, text[:120]))

    # 允许的用户（为空表示不限制）
    with CONFIG_LOCK:
        allowed = list(CONFIG["wecom"].get("allowedUserIds") or [])
    if allowed and userid not in allowed:
        try:
            await bot.reply_markdown(req_id, "没有操作权限。如需开通，请让管理员在操作台把您的 userid 加入「允许操作的用户」。")
        except Exception:
            pass
        return

    parsed = parse_command_text(text)
    ptype = parsed.get("type")
    try:
        if ptype == "reply":
            await bot.reply_markdown(req_id, parsed["text"])
        elif ptype == "status":
            await bot.reply_markdown(req_id, build_status_text())
        elif ptype == "bind_group":
            await bot.reply_markdown(req_id, bind_group(chatid, chattype))
        elif ptype == "bind_route":
            await bot.reply_markdown(req_id, route_bind_group(chatid, chattype, parsed.get("name") or ""))
        elif ptype == "routes_status":
            await bot.reply_markdown(req_id, routes_summary_text())
        elif ptype == "refresh_cookie":
            res = await asyncio_to_thread(refresh_cookie_now, True, False)
            await bot.reply_markdown(req_id, res.get("message") or "已执行刷新")
        elif ptype == "export":
            res = await asyncio_to_thread(command_export, parsed, chatid, chattype, userid, req_id)
            if res.get("needReply") and res.get("reply"):
                await bot.reply_markdown(req_id, res["reply"])
        else:
            await bot.reply_markdown(req_id, HELP_TEXT)
    except Exception as exc:
        log("wecom command handle error: %s" % exc)
        try:
            await bot.reply_markdown(req_id, "处理失败：%s" % exc)
        except Exception:
            pass


async def on_wecom_event(frame):
    body = frame.get("body") or {}
    event = body.get("event") or {}
    etype = event.get("eventtype") if isinstance(event, dict) else ""
    log("wecom event: %s" % etype)


def asyncio_to_thread(fn, *args):
    import asyncio
    return asyncio.to_thread(fn, *args)


# 组装机器人回调
import asyncio  # noqa: E402

SERVICE._on_command = on_wecom_command
SERVICE._on_event = on_wecom_event


# ---------------- 状态汇总 ----------------

def health_payload():
    with CONFIG_LOCK:
        w = CONFIG["wecom"]
        dp = dict(CONFIG["dailyPush"])
        ck_cfg = dict(CONFIG["cookie"])
        wcfg = {
            "botConfigured": bool(w.get("botId") and w.get("secret")),
            "webhookConfigured": bool(webhook_key(w.get("webhookUrl"))),
            "defaultGroupChatId": w.get("defaultGroupChatId") or "",
            "defaultGroupName": w.get("defaultGroupName") or "",
            "lastGroupChatId": w.get("lastGroupChatId") or "",
            "lastGroupAt": w.get("lastGroupAt") or "",
            "sendFiles": list(w.get("sendFiles") or ["zip"]),
        }
    cookie = ANNTO.cookie_summary()
    with RUNTIME_LOCK:
        rt = dict(RUNTIME)
    cookie.update({
        "valid": rt.get("cookieValid"),
        "message": rt.get("cookieMessage") or "",
        "checkedAt": rt.get("cookieCheckedAt") or "",
        "refreshedAt": rt.get("cookieRefreshedAt") or "",
    })
    return {
        "ok": True,
        "version": VERSION,
        "testMode": not runtime_env.is_live(),
        "mode": "direct-api",
        "time": state_now(),
        "uptimeSec": int(time.time() - START_TIME),
        "wecom": SERVICE.status(),
        "wecomConfig": wcfg,
        "cookie": cookie,
        "accounts": ANNTO.account_statuses(),
        "dailyPush": dp,
        "pushRuntime": _push_runtime_info(dp),
        "dailyPushLabels": RANGE_LABELS,
        "sendFileLabels": SEND_FILE_LABELS,
        "localExportDir": local_export_dir(),
        "xlsxEnabled": HAS_XLSX,
        "ego": bool(find_ego()),
        "keepAwake": KEEP_AWAKE_ACTIVE,
        "lastWecom": rt.get("lastWecomResult"),
        "lastCommand": rt.get("lastCommand"),
    }


# ---------------- HTTP 服务 ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = "DispatchConsole/2.0"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path, content_type, download_name=None, cache_control="no-store"):
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        if download_name:
            quoted = urllib.parse.quote(download_name)
            self.send_header("Content-Disposition", "attachment; filename=\"export\"; filename*=UTF-8''" + quoted)
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            return None

    # ----- 本地接口防护：只接受本机 Host + 本操作台页面发起的请求 -----
    def _allowed_origins(self):
        port = self.server.server_port
        return {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}

    def _host_allowed(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_port
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port)

    def _guard_post(self):
        """校验 POST 来源：Host 必须是本机；带 Origin/Referer 时必须来自本操作台页面；
        必须带自定义请求头 X-Requested-With（跨站页面无法伪造，浏览器会先做预检而被拦下）。"""
        if not self._host_allowed():
            return "仅允许本机访问操作台接口"
        allowed = self._allowed_origins()
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in allowed:
            return "非操作台页面发起的请求，已拒绝"
        referer = (self.headers.get("Referer") or "").strip().lower()
        if referer:
            scheme_host = "/".join(referer.split("/")[:3])
            if scheme_host not in allowed:
                return "非操作台页面发起的请求，已拒绝"
        if (self.headers.get("X-Requested-With") or "").strip() != "dispatch-console":
            return "缺少操作台请求标识，已拒绝（请刷新页面后重试）"
        return ""

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self._host_allowed():
            self._send_json({"ok": False, "message": "仅允许本机访问操作台接口"}, 403)
            return

        if path in ("/", "/index.html", "/next", "/next/"):
            app_index = os.path.join(BASE_DIR, "static", "app", "index.html")
            if os.path.isfile(app_index):
                self._send_file(app_index, "text/html; charset=utf-8")
                return
            if not os.path.exists(INDEX_PATH):
                self._send_json({"ok": False, "message": "index.html 不存在"}, 500)
                return
            self._send_file(INDEX_PATH, "text/html; charset=utf-8")
            return

        if path in ("/classic", "/classic/"):
            if os.path.exists(INDEX_PATH):
                self._send_file(INDEX_PATH, "text/html; charset=utf-8")
                return
            self._send_json({"ok": False, "message": "经典对照页面不存在"}, 404)
            return

        if path == "/legacy":
            legacy_path = os.path.join(BASE_DIR, "legacy.html")
            if os.path.exists(legacy_path):
                self._send_file(legacy_path, "text/html; charset=utf-8")
                return
            self._send_json({"ok": False, "message": "旧版对照页面不存在"}, 404)
            return

        if path.startswith("/static/"):
            rel = urllib.parse.unquote(path[len("/static/"):])
            mime_map = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".mjs": "application/javascript; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".ico": "image/x-icon",
                ".woff2": "font/woff2",
                ".woff": "font/woff",
                ".ttf": "font/ttf",
                ".json": "application/json; charset=utf-8",
                ".map": "application/json; charset=utf-8",
            }
            if rel.startswith("app/"):
                sub = rel[len("app/"):]
                if not sub or "\\" in sub or "\x00" in sub:
                    self._send_json({"ok": False, "message": "非法静态资源路径"}, 400)
                    return
                app_root = os.path.realpath(os.path.join(BASE_DIR, "static", "app"))
                fp = os.path.realpath(os.path.join(app_root, *sub.split("/")))
                if not fp.startswith(app_root + os.sep):
                    self._send_json({"ok": False, "message": "非法静态资源路径"}, 400)
                    return
                if not os.path.isfile(fp):
                    self._send_json({"ok": False, "message": "资源不存在"}, 404)
                    return
                ext = os.path.splitext(fp)[1].lower()
                ctype = mime_map.get(ext, "application/octet-stream")
                cache = "public, max-age=31536000, immutable" if sub.startswith("assets/") else "no-store"
                self._send_file(fp, ctype, cache_control=cache)
                return
            safe = os.path.basename(rel)
            if safe != rel or not safe:
                self._send_json({"ok": False, "message": "非法静态资源路径"}, 400)
                return
            fp = os.path.join(BASE_DIR, "static", safe)
            if not os.path.isfile(fp):
                self._send_json({"ok": False, "message": "资源不存在"}, 404)
                return
            ext = os.path.splitext(safe)[1].lower()
            ctype = mime_map.get(ext, "application/octet-stream")
            self._send_file(fp, ctype)
            return

        if path == "/api/v2/progress/stream":
            self._handle_progress_stream(parsed)
            return

        if path.startswith("/api/v2/"):
            self._handle_v2("GET", parsed)
            return

        if path == "/api/health":
            self._send_json(health_payload())
            return

        if path == "/api/config":
            self._send_json({"ok": True, "config": public_config()})
            return

        if path == "/api/state":
            if os.path.exists(STATE_PATH):
                try:
                    with open(STATE_PATH, "r", encoding="utf-8") as f:
                        st = json.load(f) or {}
                    # v3.23：仅入 Excel 的平台数据不下发到操作台页面（操作台不体现）
                    for k in ("excelOnlySummaryRows", "excelOnlyDetailRows"):
                        st.pop(k, None)
                    self._send_json(st)
                    return
                except Exception:
                    pass
            self._send_json({"empty": True})
            return

        if path == "/api/meta":
            self._send_json({"ok": True, "meta": public_meta()})
            return

        if path == "/api/wecom/personal":
            self._send_json({"ok": True, "targets": personal_targets()})
            return

        if path.startswith("/api/hengan/"):
            self._handle_hengan_get(parsed)
            return

        if path.startswith("/api/konka/"):
            self._handle_konka("GET", path)
            return

        if path.startswith("/files/"):
            name = urllib.parse.unquote(path[len("/files/"):])
            safe = os.path.basename(name)
            if safe != name or not safe:
                self._send_json({"ok": False, "message": "非法文件名"}, 400)
                return
            fp = os.path.join(EXPORT_DIR, safe)
            if not os.path.isfile(fp):
                self._send_json({"ok": False, "message": "文件不存在，请重新导出"}, 404)
                return
            if safe.lower().endswith(".zip"):
                ctype = "application/zip"
            elif safe.lower().endswith(".csv"):
                ctype = "text/csv; charset=utf-8"
            else:
                ctype = "application/octet-stream"
            self._send_file(fp, ctype, download_name=safe)
            return

        self._send_json({"ok": False, "message": "Not Found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        guard = self._guard_post()
        if guard:
            self._send_json({"ok": False, "message": guard}, 403)
            return

        if path == "/api/export":
            self._handle_export()
        elif path == "/api/config":
            self._handle_config()
        elif path == "/api/wecom/test":
            self._handle_wecom_test()
        elif path == "/api/cookie/refresh":
            res = refresh_cookie_now(manual=True, alert=False)
            self._send_json({"ok": bool(res.get("ok")), "message": res.get("message") or "", "result": res,
                             "cookie": health_payload().get("cookie")}, 200 if res.get("ok") else 400)
        elif path == "/api/cookie/import":
            self._handle_cookie_import()
        elif path == "/api/command":
            self._handle_command_test()
        elif path == "/api/send":
            self._handle_send()
        elif path.startswith("/api/hengan/"):
            self._handle_hengan_post(path[len("/api/hengan/"):])
        elif path.startswith("/api/konka/"):
            self._handle_konka("POST", path)
        elif path.startswith("/api/v2/"):
            self._handle_v2("POST", parsed)
        else:
            self._send_json({"ok": False, "message": "Not Found"}, 404)

    # ----- 按需 SSE 进度流（任务结束后自动关闭连接） -----
    def _handle_progress_stream(self, parsed):
        qs = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query or "").items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            for chunk in PROGRESS.iter_sse(job_id=qs.get("jobId") or None, scope=qs.get("scope") or None):
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    # ----- 新版十屏工作台聚合接口（/api/v2/*） -----
    def _handle_v2(self, method, parsed):
        if WORKBENCH_API is None:
            self._send_json({"ok": False, "message": "工作台模块未加载：%s" % _WORKBENCH_IMPORT_ERR}, 500)
            return
        sub = parsed.path[len("/api/v2/"):].strip("/")
        qs = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query or "").items()}
        body = self._read_json() if method == "POST" else {}
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        try:
            this_mod = sys.modules[__name__]
            code, obj = WORKBENCH_API.handle_get(this_mod, sub, qs) if method == "GET" else \
                WORKBENCH_API.handle_post(this_mod, sub, body)
        except Exception as exc:
            log("v2 %s %s error: %s" % (method, sub, exc))
            code, obj = 500, {"ok": False, "message": "工作台接口错误：%s" % exc}
        self._send_json(obj, code)

    # ----- 康佳 / 新飞（独立模块 konka_console，只读展示） -----
    def _handle_konka(self, method, path):
        if KONKA_CONSOLE is None:
            self._send_json({"ok": False, "message": "康佳模块未加载：%s" % _KONKA_IMPORT_ERR}, 500)
            return
        sub = path[len("/api/konka/"):].strip("/")
        body = self._read_json() if method == "POST" else {}
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        try:
            code, obj = KONKA_CONSOLE.handle_get(sub) if method == "GET" else KONKA_CONSOLE.handle_post(sub, body)
        except Exception as exc:
            log("konka %s %s error: %s" % (method, sub, exc))
            code, obj = 500, {"ok": False, "message": "康佳接口错误：%s" % exc}
        self._send_json(obj, code)

    # ----- 恒安业务（独立模块 hengan_console，与安得数据/信息栏互不影响） -----
    def _handle_hengan_get(self, parsed):
        if HENGAN_CONSOLE is None:
            self._send_json({"ok": False, "message": "恒安模块未加载：%s" % _HENGAN_IMPORT_ERR}, 500)
            return
        sub = parsed.path[len("/api/hengan/"):].strip("/") or "state"
        qs = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query or "").items()}
        try:
            code, obj = HENGAN_CONSOLE.handle_get(sub, qs)
        except Exception as exc:
            log("hengan GET %s error: %s" % (sub, exc))
            code, obj = 500, {"ok": False, "message": "恒安接口错误：%s" % exc}
        self._send_json(obj, code)

    def _handle_hengan_post(self, sub):
        if HENGAN_CONSOLE is None:
            self._send_json({"ok": False, "message": "恒安模块未加载：%s" % _HENGAN_IMPORT_ERR}, 500)
            return
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        try:
            code, obj = HENGAN_CONSOLE.handle_post(sub.strip("/"), body)
        except Exception as exc:
            log("hengan POST %s error: %s" % (sub, exc))
            code, obj = 500, {"ok": False, "message": "恒安接口错误：%s" % exc}
        self._send_json(obj, code)

    # ----- 导出 / 查询展示 -----
    def _handle_export(self):
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        try:
            req = normalize_export_request(body)
        except ValueError as exc:
            self._send_json({"ok": False, "message": str(exc)}, 400)
            return
        send_to_wecom = req["send_to_wecom"]
        job_id = str(body.get("jobId") or "").strip() or None
        has_extra = bool(req["param_extra"]) or not req["include_pending"]
        tag_suffix = "筛选" if has_extra else ""
        # 手动查询（不发群）同一条件 60 秒内直接复用缓存；要发群/发送的流程必须重新查询
        cache_key = (req["start"], req["end"], bool(req["include_pending"]),
                     json.dumps(req["param_extra"] or {}, sort_keys=True, ensure_ascii=False, default=str))
        if req["account_keys"] is None and not send_to_wecom and not body.get("force"):
            cached = export_cache_get(cache_key)
            if cached is not None:
                if job_id:
                    PROGRESS.start("annto", "查询安得（命中 60 秒缓存）", job_id=job_id)
                    PROGRESS.finish(job_id, ok=True, message="安得命中 60 秒查询缓存，共 %d 辆" % len(cached.get("summaryRows") or []))
                self._send_json(cached, 200)
                return

        try:
            state = run_export_data(req["start"], req["end"], req["include_pending"], trigger="console",
                                    param_extra=req["param_extra"], filter_echo=req["echo"],
                                    tag_suffix=tag_suffix, save_local=False, job_id=job_id,
                                    account_keys=req["account_keys"], workspace=req["workspace"])
        except JobCancelledError as exc:
            self._send_json({"ok": False, "cancelled": True, "message": str(exc)}, 200)
            return
        except BusyError as exc:
            self._send_json({"ok": False, "message": str(exc)}, 409)
            return
        except AnntoError as exc:
            if exc.need_login:
                set_cookie_runtime(False, str(exc))
                self._send_json({"ok": False, "code": "NEED_LOGIN",
                                 "message": "安得登录凭据已失效：%s\n请点击操作台「刷新登录凭据」，刷新后再试。" % exc}, 401)
            else:
                self._send_json({"ok": False, "message": "查询安得接口失败：%s" % exc}, 502)
            return
        except Exception as exc:
            log("export error: %s" % exc)
            self._send_json({"ok": False, "message": "查询失败：%s" % exc}, 500)
            return

        # 成功后刷新凭据有效标记
        with RUNTIME_LOCK:
            RUNTIME["cookieValid"] = True
            RUNTIME["cookieMessage"] = "凭据有效"
            RUNTIME["cookieCheckedAt"] = state_now()
            RUNTIME["cookieCheckedTs"] = time.time()

        payload = dict(state)
        if send_to_wecom:
            export_cache_clear()
            target = (str(body.get("chatid") or "").strip() or None)  # v3.41：仅在明确指定群时强制发该群，否则按分群路由
            raw_keys = body.get("keys", None)
            if raw_keys is not None:
                if isinstance(raw_keys, str):
                    raw_keys = [raw_keys]
                if not isinstance(raw_keys, list):
                    raw_keys = []
                raw_keys = [str(k).strip() for k in raw_keys if str(k).strip()]
            w = deliver_wecom(state, chatid=target, keys=raw_keys)
            push_save_after_send(state, w)
            payload = dict(state)
            payload["wecom"] = w
            if raw_keys is not None:
                payload["selectedKeys"] = w.get("selectedKeys") or []
        elif req["account_keys"] is None:
            export_cache_put(cache_key, state)
        else:
            payload.pop("excelOnlySummaryRows", None)
            payload.pop("excelOnlyDetailRows", None)
        self._send_json(payload, 200)

    # ----- 把当前展示结果中人工勾选的车辆发送到企业微信群（可重发） -----
    def _handle_send(self):
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        keys = body.get("keys") or []
        if isinstance(keys, str):
            keys = [keys]
        keys = [str(k).strip() for k in keys if str(k).strip()]
        if not keys:
            self._send_json({"ok": False, "message": "请先勾选要发送到群的车辆"}, 400)
            return
        if not os.path.exists(STATE_PATH):
            self._send_json({"ok": False, "message": "当前没有可发送的查询结果，请先查询并展示数据"}, 400)
            return
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception as exc:
            self._send_json({"ok": False, "message": "读取查询结果失败：%s" % exc}, 500)
            return
        annotate_rows(state)
        custom_messages = body.get("customMessages") if isinstance(body.get("customMessages"), dict) else None
        if body.get("personal"):
            # v3.54：发送到个人（机器人单聊），不改已发送状态、不存 Excel
            ptarget = str(body.get("personalTarget") or body.get("target") or "").strip()
            res = send_selected_personal(state, keys, ptarget, custom_messages=custom_messages)
            self._send_json({"ok": bool(res.get("ok")), "wecom": res, "message": res.get("message") or ""},
                            200 if res.get("ok") else 400)
            return
        target = (str(body.get("chatid") or "").strip() or None)  # v3.41：默认按分群路由
        res = deliver_wecom(state, chatid=target, keys=keys, custom_messages=custom_messages)
        push_save_after_send(state, res)
        export_cache_clear()
        try:
            persist_state(state)
        except Exception as exc:
            log("persist state after manual send failed: %s" % exc)
        self._send_json({"ok": bool(res.get("ok")), "wecom": res, "state": state,
                         "message": res.get("message") or ""}, 200)

    # ----- 配置 -----
    def _handle_config(self):
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        try:
            wecom_changed = update_config(body)
        except Exception as exc:
            self._send_json({"ok": False, "message": "保存配置失败：%s" % exc}, 500)
            return
        if wecom_changed:
            SERVICE.reload()
            log("wecom bot config changed, reloading connection")
        self._send_json({"ok": True, "config": public_config(), "health": health_payload()})

    def _handle_wecom_test(self):
        body = self._read_json() or {}
        target = body.get("chatid") or wecom_target_chat() or None
        if not target:
            self._send_json({"ok": False, "message": "还没有推送目标群：请先把机器人拉进群并在群里 @机器人 发一句话（或让机器人收到任意群消息），或配置群机器人 Webhook。"}, 400)
            return
        # v3.42：body.markdown 可选，用于给指定会话发自定义通知（不传则发默认可视测试文案）
        md = str(body.get("markdown") or "").strip()[:3000] or (
            "**发运数据操作台 · 测试消息**\n> 企业微信推送通道连接正常。\n> 发送时间：%s" % state_now())
        cfg = get_wecom_cfg()
        bot_state = SERVICE.status().get("state")
        if bot_state == "connected":
            try:
                SERVICE.call(lambda bot: bot.send_markdown(target, md), timeout=20)
                self._send_json({"ok": True, "message": "已通过智能机器人向目标群发送测试消息。", "channel": "bot"})
                return
            except Exception as exc:
                if not webhook_key(cfg.get("webhookUrl")):
                    self._send_json({"ok": False, "message": "智能机器人发送失败：%s" % exc}, 500)
                    return
        if webhook_key(cfg.get("webhookUrl")):
            try:
                webhook_send_markdown(cfg["webhookUrl"], md)
                self._send_json({"ok": True, "message": "已通过群机器人 Webhook 发送测试消息。", "channel": "webhook"})
                return
            except Exception as exc:
                self._send_json({"ok": False, "message": "群机器人 Webhook 发送失败：%s" % exc}, 500)
                return
        self._send_json({"ok": False, "message": "企业微信机器人尚未连接：请检查 BotID / Secret 是否正确，或配置群机器人 Webhook。"}, 400)

    def _handle_cookie_import(self):
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        cookie_text = str(body.get("cookie") or "").strip()
        if not cookie_text:
            self._send_json({"ok": False, "message": "请粘贴 Cookie 字符串"}, 400)
            return
        try:
            n = ANNTO.import_cookie_string(cookie_text)
        except Exception as exc:
            self._send_json({"ok": False, "message": "导入失败：%s" % exc}, 400)
            return
        ok, msg = ANNTO.probe()
        set_cookie_runtime(ok, msg)
        self._send_json({"ok": ok, "message": ("已导入 %d 条 Cookie，校验通过。" % n) if ok else ("已导入 %d 条 Cookie，但校验失败：%s" % (n, msg)),
                         "cookie": health_payload().get("cookie")}, 200 if ok else 400)

    def _handle_command_test(self):
        body = self._read_json()
        if body is None:
            self._send_json({"ok": False, "message": "请求参数格式错误"}, 400)
            return
        text = str(body.get("text") or "")
        res = handle_test_command(text)
        self._send_json({"ok": bool(res.get("ok")), "reply": res.get("reply") or ""})


# ---------------- 后台常驻：防止系统空闲自动睡眠（屏幕仍可正常黑屏） ----------------

KEEP_AWAKE_ACTIVE = False


GUARDIAN_HEARTBEAT = os.path.join(CACHE_DIR, "guardian_heartbeat.json")


def _spawn_guardian():
    """由服务端补拉常驻守护（守护挂了服务还在时互相兜底）。"""
    try:
        exe = sys.executable or "python"
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        pyw = cand if os.path.exists(cand) else exe
        flags = 0x08000000
        if os.name == "nt":
            flags |= 0x00000008
        err_path = os.path.join(CACHE_DIR, "guardian_spawn.log")
        errf = open(err_path, "ab")
        proc = subprocess.Popen([pyw, os.path.join(BASE_DIR, "guardian_loop.py")], cwd=BASE_DIR,
                                stdin=subprocess.DEVNULL, stdout=errf, stderr=errf,
                                creationflags=flags, close_fds=True)
        log("guardian heartbeat stale, respawned guardian_loop.py pid=%s exe=%s" % (proc.pid, pyw))
    except Exception as exc:
        log("respawn guardian failed: %s" % exc)


def guardian_watch_loop():
    """每 10 秒检查守护心跳；超过 35 秒未更新说明守护已不在，立即补拉。测试模式不拉守护，关掉窗口即停止。"""
    if not runtime_env.is_live():
        return
    time.sleep(3)
    while True:
        try:
            ts = 0.0
            try:
                with open(GUARDIAN_HEARTBEAT, "r", encoding="utf-8") as f:
                    ts = float(f.read().strip() or 0)
            except Exception:
                ts = 0.0
            if time.time() - ts > 35:
                _spawn_guardian()
                time.sleep(10)
        except Exception as exc:
            log("guardian watch error: %s" % exc)
        time.sleep(10)


def keep_awake_loop():
    """定时重置系统空闲睡眠计时，避免电脑自动睡眠/休眠导致定时推送与企微长连接被冻结。
    只请求 ES_SYSTEM_REQUIRED（不请求 ES_DISPLAY_REQUIRED），所以屏幕仍会按电源计划黑屏省电；
    插电永不睡眠/合盖不睡眠另由电源计划设置配合。"""
    global KEEP_AWAKE_ACTIVE
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        kernel32 = ctypes.windll.kernel32
        while True:
            ok = kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            KEEP_AWAKE_ACTIVE = bool(ok)
            time.sleep(60)
    except Exception as exc:
        KEEP_AWAKE_ACTIVE = False
        log("keep awake thread error: %s" % exc)


# ---------------- 入口 ----------------

def _acquire_single_instance_lock():
    """Windows 单实例锁（文件锁）：避免开机自启与守护任务同时拉起两个实例。
    成功返回打开的文件对象（需保持引用），已有实例在运行返回 None。"""
    try:
        import msvcrt
    except Exception:
        return True  # 非 Windows：不做文件锁
    path = os.path.join(CACHE_DIR, "server.lock")
    try:
        f = open(path, "a+b")
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except Exception:
        return None


def _port_in_use(port):
    import socket
    try:
        with socket.create_connection((HOST, port), timeout=0.6):
            return True
    except OSError:
        return False


def main():
    global CONFIG
    os.makedirs(CACHE_DIR, exist_ok=True)
    with CONFIG_LOCK:
        CONFIG = load_config()
    port = int(os.environ.get("CONSOLE_PORT", str(CONFIG.get("port") or DEFAULT_PORT)))
    lock = _acquire_single_instance_lock()
    if lock is None or _port_in_use(port):
        log("操作台已在运行（端口 %d 已被监听），本次启动退出，不重复启动实例" % port)
        return
    try:
        server = ThreadingHTTPServer((HOST, port), Handler)
    except OSError as exc:
        log("端口 %d 已被占用（可能操作台已在运行）：%s，本次启动退出" % (port, exc))
        return
    server.daemon_threads = True

    SERVICE.start()
    if KONKA_CONSOLE is not None:
        KONKA_CONSOLE.start(log, send_one=konka_send_one, send_personal=konka_send_personal,
                            export_dir=lambda: os.path.join(local_export_dir(), "康佳新飞"))
    if HENGAN_CONSOLE is not None:
        try:
            HENGAN_CONSOLE.start(send_one=hengan_send_one, notify_markdown=(lambda md: notify_markdown(md, platform="hengan")), log=log,
                                 send_personal=hengan_send_personal,
                                 wecom_connected=lambda: SERVICE.status().get("state") == "connected")
        except Exception as exc:
            log("hengan console start failed: %s" % exc)
    threading.Thread(target=cookie_keeper_loop, name="CookieKeeper", daemon=True).start()
    threading.Thread(target=scheduler_loop, name="Scheduler", daemon=True).start()
    threading.Thread(target=keep_awake_loop, name="KeepAwake", daemon=True).start()
    threading.Thread(target=guardian_watch_loop, name="GuardianWatch", daemon=True).start()

    url = "http://%s:%d/" % (HOST, port)
    log("console v%s listening at %s (direct-api mode)" % (VERSION, url))
    if os.environ.get("OPEN_BROWSER") == "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        import traceback
        log("server main loop crashed: %s\n%s" % (exc, traceback.format_exc()))
    except Exception as exc:
        import traceback
        log("server main loop crashed: %s\n%s" % (exc, traceback.format_exc()))
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
