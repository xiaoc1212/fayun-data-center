# -*- coding: utf-8 -*-
"""恒安（恒快发 TMS）三基地发运数据模块 h1.11

与安得操作台同一个服务进程、同一个企微机器人：
- 拉取：山东 / 上虞 / 芜湖三基地账号（hengan_accounts.py 维护会话）调用 getDispatchPage；
- 归纳：同一基地 + 车牌 + 计划装车日（pickupDate）归为一趟（同一车牌一天一趟）：
  前一天 16-17 点报的次日计划 + 当天 14:00 前陆续加的加单（多张派车单 / 同单多客户）自动合并；
  次日新计划 pickupDate 不同，自动分成新的一趟；已取消派车单直接排除；
- 可发规则（每天 14:00、22:00 两个定时点，消息以发车日期为准，不按建单日期）：
  只按「已实际发车（有发车时间）」整理发运信息：一趟的日期锚点 = 发车时间 > 装车时间 > 计划装车日（pickupDate）；
  锚点日 14:00 之前一律扣留；14:00 之后已实际发车即可发，仍未发车（已派车/已到位/已装车未离场）等 22:00 再检查：
  届时已发车就发，仍未发车 → 当日不发；
- 汇总界面：按车汇总（每趟一车）与按送货客户汇总（客户按名称归并，如 合肥电商 / 合肥RDC / 合肥B2C），
  两者都只统计已发车趟；客户地址可能相同但客户不同，按 customerList.customerName 区分；
- 群消息：按安得格式套用（时间 / 基地 / 车牌 / 司机 / 电话 / 台数 / 方数 / 派车单号+时间 / 地址）；
- 保存 Excel：发送成功后才保存，只保存本轮成功发到群的趟；与历史严格查重（整趟或单张派车单
  保存过都不再写；同趟新增派车单只写新增的），文件名 恒安发运数据_<起>-<止>_<时分秒>.xlsx。
"""
import copy
import datetime
import hashlib
import json
import os
import random
import re
import sys
import threading
import time

import runtime_env
from query_scope import merge_scopes

runtime_env.add_libs_path()

BASE_DIR = runtime_env.BASE_DIR
DATA_DIR = runtime_env.DATA_DIR
OUTPUT_DIR = os.path.dirname(BASE_DIR)
HENGAN_DIR = os.path.join(runtime_env.CACHE_DIR, "hengan")
STATE_PATH = os.path.join(HENGAN_DIR, "state.json")
HISTORY_PATH = os.path.join(HENGAN_DIR, "history.json")
CONFIG_PATH = os.path.join(HENGAN_DIR, "config.json")
PUSH_STATE_PATH = os.path.join(HENGAN_DIR, "push_state.json")
ITEMS_CACHE_PATH = os.path.join(HENGAN_DIR, "item_wh.json")

import hengan_accounts as HA  # noqa: E402
from ledger_db import LedgerCorruptError  # noqa: E402
from progress_bus import PROGRESS, JobCancelledError  # noqa: E402

LEDGER = None


def set_ledger(db):
    global LEDGER
    LEDGER = db


def _is_timeout_error(exc):
    s = str(exc or "").lower()
    return isinstance(exc, TimeoutError) or ("timeout" in s) or ("timed out" in s) or ("超时" in s)

VERSION = "h1.18"
COLUMNS = ["日期", "服务平台", "车牌号", "司机名字", "电话", "台数", "体积", "毛重", "cp单号", "收货地址",
           "开单台数", "开单体积", "开单毛重"]
XLSX_WIDTHS = {"日期": 21, "服务平台": 14, "车牌号": 13, "司机名字": 11, "电话": 15,
               "台数": 9, "体积": 11, "毛重": 10, "cp单号": 34, "收货地址": 52,
               "开单台数": 11, "开单体积": 12, "开单毛重": 11}
DEFAULT_LOCAL_EXPORT_DIR = runtime_env.HENGAN_EXPORT_DIR

DEFAULT_PUSH_TIMES = ["14:00", "22:00"]   # 恒安每天只发两次：14:00 主批次、22:00 补查未发车的趟
PUSH_GATE_TIME = (14, 0)                  # 计划（发车）日当天 14:00 前一律不发（等当天加单完成）
PUSH_CUTOFF_TIME = (22, 0)                # 22:00 后仍未实际发车 → 当日不发

# 送货客户归并：恒安 customerList 的客户名称区分「客户/渠道」，但收货地址常常相同
# （例如 上虞成品仓 与 湖里电商成品仓（上虞）地址一样，却是两个客户）。
# 按「城市+渠道」统一归并，供「按送货客户汇总」使用；未列出的名称保留原名。
CUSTOMER_ALIASES = {
    # 电商（湖里电商成品仓（城市））
    "湖里电商成品仓（合肥）": "合肥电商",
    "湖里电商成品仓（上虞）": "上虞电商",
    "湖里电商成品仓（潍坊）": "潍坊电商",
    # B2C
    "恒安B2C集货仓（合肥）": "合肥B2C",
    # RDC（各成品仓）
    "合肥成品仓": "合肥RDC",
    "上虞成品仓": "上虞RDC",
    "潍坊成品仓": "潍坊RDC",
    "哈尔滨成品仓": "哈尔滨RDC",
    "太原成品仓": "太原RDC",
    "长春成品仓": "长春RDC",
    # 以下不归并，直接按系统/开单里的实际客户名称显示（避免推断混淆）：
    # 合肥成品芜湖仓、山东干巾成品仓、南京成品淮安仓、南京成品苏州仓 → 保留原名
}
LOOKBACK_DAYS = 7           # 按建单时间向前多取天数，本地再按发车日期归属
PAGE_SIZE = 200
MAX_PAGES = 20
SELF_CARRIER_CODES = {"0063001511"}          # 青岛正弘物流有限公司（只显示自己的数据）
SELF_CARRIER_NAMES = {"青岛正弘物流有限公司"}
SEND_INTERVAL = 3.2         # 每趟之间间隔（秒），与安得共用企微频控节奏
QUERY_CACHE_SECONDS = 60    # 同一范围手动查询，60 秒内重复点击直接复用本地缓存（不再打对方接口）
PUSH_JITTER_MAX_SECONDS = 300   # 定时推送在整点后随机偏移 0~5 分钟触发，避免每天整点整秒固定请求
PAGE_INTERVAL_RANGE = (1.0, 2.0)   # 翻页间隔 1~2 秒随机
BASE_INTERVAL_RANGE = (0.5, 1.0)   # 三个基地依次查询之间的间隔 0.5~1 秒

DEFAULT_CONFIG = {
    "localExportDir": DEFAULT_LOCAL_EXPORT_DIR,
    # 定时推送：每天 times 中的时间点各检查一次；默认关闭（先在操作台预览群消息，确认文案后再开启）
    "dailyPush": {"enabled": False, "times": list(DEFAULT_PUSH_TIMES), "notifyWhenEmpty": False},
}

EXCEL_LOCK = threading.Lock()
OP_LOCK = threading.Lock()
HISTORY_LOCK = threading.Lock()
CONFIG_LOCK = threading.RLock()

CONFIG = None
RUNTIME = {"lastIntervalTs": 0.0, "lastDailyDate": "", "lastPushAt": "", "lastPushResult": None,
           "lastQueryAt": ""}
_CALLBACKS = {"send_one": None, "notify": None, "log": print, "wecom_connected": None, "send_personal": None}


class HenganError(Exception):
    pass


class BusyError(Exception):
    pass


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    fn = _CALLBACKS.get("log")
    try:
        fn("[hengan] %s" % msg)
    except Exception:
        pass


def clean(v):
    if v is None:
        return ""
    return str(v).strip()


def date_part(s):
    s = clean(s).replace("T", " ")
    return s[:10] if len(s) >= 10 else s


def minute_part(s):
    s = clean(s).replace("T", " ")
    return s[:16] if len(s) >= 16 else (s[:10] if len(s) >= 10 else s)


def parse_dt(s):
    s = clean(s)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.datetime.strptime(s[:19] if fmt.endswith("%S") else s[:16], fmt)
        except Exception:
            pass
    return None


def fmt_num(value, nd):
    try:
        f = float(value or 0)
    except Exception:
        return ""
    if nd == 0:
        return str(int(round(f)))
    s = ("%." + str(nd) + "f") % f
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _atomic_write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


# ---------------- 配置 / 状态 / 历史 ----------------
def _deep_merge(base, patch):
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    global CONFIG
    with CONFIG_LOCK:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    cfg = _deep_merge(cfg, json.load(f) or {})
            except Exception:
                pass
        else:
            _atomic_write_json(CONFIG_PATH, cfg)
        dp = cfg.get("dailyPush") or {}
        cfg["dailyPush"] = {"enabled": bool(dp.get("enabled")),
                            "times": normalize_push_times(dp.get("times")),
                            "notifyWhenEmpty": bool(dp.get("notifyWhenEmpty"))}
        CONFIG = cfg
        return cfg


def get_config():
    with CONFIG_LOCK:
        return copy.deepcopy(CONFIG if CONFIG is not None else load_config())


def save_config_patch(patch):
    global CONFIG
    with CONFIG_LOCK:
        cfg = load_config()
        cfg = _deep_merge(cfg, patch or {})
        cfg["localExportDir"] = str(cfg.get("localExportDir") or "").strip() or DEFAULT_LOCAL_EXPORT_DIR
        dp = cfg.get("dailyPush") or {}
        dp["times"] = normalize_push_times(dp.get("times"))
        for old_key in ("mode", "intervalMinutes", "time", "range"):
            dp.pop(old_key, None)
        cfg["dailyPush"] = dp
        _atomic_write_json(CONFIG_PATH, cfg)
        CONFIG = cfg
        return copy.deepcopy(cfg)


def local_export_dir():
    with CONFIG_LOCK:
        d = str((CONFIG or {}).get("localExportDir") or "").strip()
    return d or DEFAULT_LOCAL_EXPORT_DIR


def read_state():
    if not os.path.exists(STATE_PATH):
        return {"empty": True}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {"empty": True}
    except Exception:
        return {"empty": True}


def persist_state(state):
    os.makedirs(HENGAN_DIR, exist_ok=True)
    # 后台任务不得覆盖调度员正在查看的手动查询结果。
    target = STATE_PATH if state.get("trigger", "console") == "console" else STATE_PATH + ".background"
    _atomic_write_json(target, state)


def all_base_keys():
    """全部恒安基地账号 key（顺序与 accounts.json 一致）。"""
    try:
        accs = HA.load_accounts().get("accounts") or []
    except Exception:
        accs = []
    return [str(a.get("key") or "").strip() for a in accs if str(a.get("key") or "").strip()]


def normalize_base_keys(keys):
    """h1.17 操作台「查询」按上方所选基地拉取：None / 空 / 含全部基地 → None（查全部）；
    否则返回按账号顺序排列的所选基地 key 列表。"""
    all_keys = all_base_keys()
    if keys is None:
        return None
    if isinstance(keys, str):
        keys = [k for k in re.split(r"[,，\s]+", keys) if k]
    if not isinstance(keys, (list, tuple)):
        raise ValueError("基地列表格式错误")
    want = [str(k or "").strip() for k in keys if str(k or "").strip()]
    if not want:
        return None
    sel = [k for k in all_keys if k in want]
    if not sel or set(want) != set(sel):
        raise ValueError("所选基地无效：" + "、".join(want))
    if len(sel) >= len(all_keys):
        return None
    return sel


def _scope_sig(keys):
    """基地范围签名（全量 / None 统一为全部基地 key 排序后比较）。"""
    allk = all_base_keys()
    if not keys:
        return sorted(allk)
    ks = set(str(k) for k in keys)
    return sorted(k for k in allk if k in ks)


def cached_state_for(start_date, end_date, ttl=QUERY_CACHE_SECONDS, base_keys=None):
    """同一范围、最近 ttl 秒内刚查过且没有报错：返回本地缓存状态（手动重复点查询时不再打对方接口）。
    h1.17：缓存还需基地范围一致（只查 山东 不能复用三基地的结果，反之亦然）。"""
    try:
        st = read_state()
    except Exception:
        return None
    if not st or st.get("empty") or not st.get("ok"):
        return None
    if st.get("start") != start_date or st.get("end") != end_date:
        return None
    if _scope_sig(st.get("baseKeys")) != _scope_sig(base_keys):
        return None
    if st.get("errors") or (st.get("scopeResults") and base_keys):
        return None
    try:
        at = datetime.datetime.strptime(str(st.get("exportedAt") or "")[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None
    age = (datetime.datetime.now() - at).total_seconds()
    if age < -5 or age > ttl:
        return None
    st["cached"] = True
    st["cachedAgeSec"] = round(max(age, 0.0), 1)
    annotate(st)
    return st


def load_history():
    if LEDGER is not None:
        rows = LEDGER.load_namespace("hengan", mirror_json_path=HISTORY_PATH, mirror_root_key="rows")
        return {"rows": rows, "updatedAt": ""}
    if not os.path.exists(HISTORY_PATH):
        return {"rows": {}, "updatedAt": ""}
    with open(HISTORY_PATH, "r", encoding="utf-8") as f:
        hist = json.load(f) or {}
    if not isinstance(hist, dict) or not isinstance(hist.get("rows"), dict):
        raise LedgerCorruptError("恒安历史文件已损坏或格式异常")
    return hist


def _save_history(hist):
    hist["updatedAt"] = now_str()
    if LEDGER is not None:
        LEDGER.save_namespace("hengan", hist.get("rows") or {},
                              mirror_json_path=HISTORY_PATH, mirror_root_key="rows",
                              extra_json={"updatedAt": hist["updatedAt"]}, backup=True)
        return
    _atomic_write_json(HISTORY_PATH, hist)


def normalize_push_times(times):
    """规范化每日推送时间点列表（HH:MM，去重、升序、最多 4 个；为空回默认 14:00 / 22:00）。"""
    out = []
    if isinstance(times, (list, tuple)):
        for t in times:
            s = str(t or "").strip()
            m = re.match(r"^(\d{1,2}):(\d{2})$", s)
            if not m:
                continue
            hh, mm = int(m.group(1)), int(m.group(2))
            if 0 <= hh < 24 and 0 <= mm < 60:
                s2 = "%02d:%02d" % (hh, mm)
                if s2 not in out:
                    out.append(s2)
    out.sort()
    return out[:4] if out else list(DEFAULT_PUSH_TIMES)


PUSH_TIMES_PER_DAY = 2
# 每次推送会随机延后 0~PUSH_JITTER_MAX_SECONDS 秒。时间点加上最长延后仍要落在当天，否则那一次会跨零点漏发
PUSH_LATEST = (datetime.datetime(2000, 1, 2) - datetime.timedelta(seconds=PUSH_JITTER_MAX_SECONDS + 60)).strftime("%H:%M")


def check_push_times(times):
    """保存前检查推送时间：固定一天两次，且最晚不超过 PUSH_LATEST。返回规范化后的时间。"""
    raw = [str(t or "").strip() for t in times] if isinstance(times, (list, tuple)) else []
    out = normalize_push_times(raw) if raw else []
    if len(raw) != PUSH_TIMES_PER_DAY or len(out) != PUSH_TIMES_PER_DAY or any(
            not re.match(r"^\d{1,2}:\d{2}$", t) for t in raw):
        raise ValueError("恒安固定一天推送两次，请填两个不同的时间，例如 14:00 和 22:00")
    if out[-1] > PUSH_LATEST:
        raise ValueError("推送时间最晚填 %s。程序会随机延后最多 %d 分钟，再晚可能跨过零点，当天那次就漏了"
                         % (PUSH_LATEST, PUSH_JITTER_MAX_SECONDS // 60))
    return out


def push_times_warning(times):
    """已保存的旧配置不合要求时给页面的提示；不悄悄替换用户的设置。"""
    try:
        check_push_times(times)
    except ValueError as exc:
        return str(exc)
    return ""


def due_push_slots(hhmm, times, done):
    """返回当前时刻已到点且今天还没执行过的推送时间点（不含随机偏移，供兼容/测试使用）。"""
    done_set = set(done or [])
    return [t for t in normalize_push_times(times) if t <= hhmm and t not in done_set]


def slot_offset_seconds(date_str, slot, max_seconds=None):
    """定时推送的随机偏移（秒）：按 日期+时间点 确定性生成，0~max_seconds，重启后偏移不变。"""
    m = PUSH_JITTER_MAX_SECONDS if max_seconds is None else int(max_seconds)
    if m <= 0:
        return 0
    h = hashlib.sha256(("%s|%s|hengan-push-jitter" % (date_str, slot)).encode("utf-8")).digest()
    return int.from_bytes(h[:4], "big") % (m + 1)


def push_slot_due_at(date_str, slot, max_seconds=None):
    """推送时间点的实际触发时刻 = 当天该整点 + 随机偏移（分钟级）。"""
    hh, mm = [int(x) for x in str(slot).split(":")[:2]]
    base = datetime.datetime.strptime(date_str, "%Y-%m-%d").replace(hour=hh, minute=mm, second=0, microsecond=0)
    due = base + datetime.timedelta(seconds=slot_offset_seconds(date_str, slot, max_seconds))
    # 旧配置里可能还有 23:55 以后的时间：延后量收窄到当天之内，晚班不跨自然日
    last = base.replace(hour=23, minute=59, second=0)
    return max(base, min(due, last))


def due_push_slots_now(now_dt, times, done, max_seconds=None):
    """当前时刻已到「整点+随机偏移」且今天还没执行过的推送时间点；错过（重启/离线）则立即补跑。"""
    done_set = set(done or [])
    today = now_dt.strftime("%Y-%m-%d")
    out = []
    for t in normalize_push_times(times):
        if t in done_set:
            continue
        if now_dt >= push_slot_due_at(today, t, max_seconds):
            out.append(t)
    return out


def load_push_state():
    base = {"lastIntervalTs": 0.0, "lastDailyDate": "", "runs": {}, "lastSlot": "", "lastSlotAt": ""}
    if not os.path.exists(PUSH_STATE_PATH):
        return base
    try:
        with open(PUSH_STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
        runs = d.get("runs") if isinstance(d.get("runs"), dict) else {}
        clean_runs = {}
        for day, slots in runs.items():
            if isinstance(slots, list):
                clean_runs[str(day)] = sorted(set(str(x) for x in slots))
        return {"lastIntervalTs": float(d.get("lastIntervalTs") or 0.0),
                "lastDailyDate": str(d.get("lastDailyDate") or ""),
                "runs": clean_runs,
                "lastSlot": str(d.get("lastSlot") or ""),
                "lastSlotAt": str(d.get("lastSlotAt") or "")}
    except Exception:
        return base


def save_push_state(d):
    _atomic_write_json(PUSH_STATE_PATH, d)


# ---------------- 账号 ----------------
def public_accounts(live_check=False):
    data = HA.load_accounts()
    out = []
    changed = False
    for a in data.get("accounts") or []:
        if live_check and a.get("token"):
            try:
                HA.check_account(a)
                changed = True
            except Exception as exc:
                a["status"] = "error"
                a["lastMsg"] = "校验失败：%s" % exc
        exp = HA.parse_expire(a.get("expireAt"))
        left = round((exp - datetime.datetime.now()).total_seconds() / 86400.0, 2) if exp else None
        out.append({"key": a.get("key"), "name": a.get("name"), "userName": a.get("userName") or "",
                    "loginAccount": a.get("loginAccount") or "", "status": a.get("status") or "nologin",
                    "expireAt": a.get("expireAt") or "", "daysLeft": left,
                    "lastMsg": a.get("lastMsg") or "", "lastOkAt": a.get("lastOkAt") or "",
                    "lastCheckAt": a.get("lastCheckAt") or "",
                    "warehouseCode": a.get("warehouseCode") or "", "port": a.get("port")})
    if changed:
        try:
            HA.save_accounts(data)
        except Exception:
            pass
    return out


# ---------------- 拉取原始派车单 ----------------
def normalize_order(raw, acc):
    hs = raw.get("handleStatus") or {}
    custs = []
    for c in raw.get("customerList") or []:
        custs.append({"name": clean(c.get("customerName")), "addr": clean(c.get("customerAddress")),
                      "qty": float(c.get("totalQuantity") or 0),
                      "vol": round(float(c.get("totalVolume") or 0) / 1000.0, 4),
                      "gross": round(float(c.get("totalGrossWeight") or 0) / 1000.0, 3)})
    qty = float(raw.get("totalQuantity") or 0)
    vol = round(float(raw.get("totalVolume") or 0) / 1000.0, 4)
    gross = round(float(raw.get("totalGrossWeight") or 0) / 1000.0, 3)   # 毛重（吨）
    dest = clean(raw.get("destPoint"))
    if not custs:
        custs = [{"name": dest, "addr": "", "qty": qty, "vol": vol, "gross": gross}]
    return {
        "accKey": acc.get("key") or "", "base": acc.get("name") or acc.get("key") or "",
        "no": clean(raw.get("dispatchNo")), "id": clean(raw.get("id")),
        "status": clean(hs.get("code")).upper(), "statusDesc": clean(hs.get("desc")),
        "plate": re.sub(r"\s+", "", clean(raw.get("vehiclePlateNo"))).upper(),
        "driver": clean(raw.get("driverName")), "phone": clean(raw.get("driverWorkPhone")),
        "createTime": clean(raw.get("createTime")), "assignTime": clean(raw.get("assignTime")),
        "inPlaceTime": clean(raw.get("inPlaceTime")), "loadingTime": clean(raw.get("loadingTime")),
        "departureTime": clean(raw.get("departureTime")),
        "pickupDate": clean(raw.get("pickupDate")), "pickupTime": clean(raw.get("pickupTime")),
        "updateTime": clean(raw.get("updateTime")),
        "qty": qty, "vol": vol, "gross": gross, "customers": custs, "destPoint": dest,
        "warehouseName": clean(raw.get("warehouseName")), "cancelReason": clean(raw.get("cancelReason")),
    }


def order_time(o):
    """订单自身的时间锚点（消息/Excel 日期以此为准，不用建单日期）：发车 > 装车 > 计划装车日 > 到位 > 派车 > 建单。"""
    return (clean(o.get("departureTime")) or clean(o.get("loadingTime")) or date_part(o.get("pickupDate"))
            or clean(o.get("inPlaceTime")) or clean(o.get("assignTime")) or clean(o.get("createTime")))


def pull_orders(start_date, end_date, base_keys=None, job_id=None, results=None):
    """拉取建单时间在 [start_date-7天, end_date] 的派车单。返回 (orders, errors)。
    h1.17：base_keys 为所选基地 key 列表（None = 全部三基地）；操作台「查询」只拉所选基地。"""
    data = HA.load_accounts()
    accs = data.get("accounts") or []
    if base_keys:
        want = set(str(k) for k in base_keys)
        accs = [a for a in accs if str(a.get("key") or "") in want]
    if not accs:
        if base_keys:
            raise HenganError("还没有所选基地的恒安账号，请先在恒安发运数据操作台添加并登录")
        raise HenganError("还没有恒安基地账号，请先在恒安发运数据操作台执行 add + login")
    try:
        sd = datetime.datetime.strptime(start_date, "%Y-%m-%d")
        ed = datetime.datetime.strptime(end_date, "%Y-%m-%d")
    except Exception:
        raise HenganError("日期格式应为 YYYY-MM-DD")
    qs = (sd - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d 00:00:00")
    qe = ed.strftime("%Y-%m-%d 23:59:59")
    orders, errors, ok_bases = [], [], 0
    total_bases = max(1, len(accs))
    for a_idx, acc in enumerate(accs):
        PROGRESS.check_cancelled(job_id)
        bname = acc.get("name") or acc.get("key")
        result = {"key": acc["key"], "name": bname, "ok": False, "count": 0}
        if results is not None:
            results.append(result)
        base_pct = 10 + int(50.0 * a_idx / total_bases)
        if not acc.get("token"):
            errors.append("%s：尚未登录" % bname)
            result["message"] = errors[-1]
            PROGRESS.emit(job_id, "恒安 · %s 尚未登录，已跳过" % bname, pct=base_pct)
            continue
        if ("tenant" in acc or "subTenant" in acc) and (
            str(acc.get("tenant") or "").strip() in ("", "0000", "MDAwMA==")
            and str(acc.get("subTenant") or "").strip() in ("", "0000", "MDAwMA==")
        ):
            errors.append("%s：未选定基地租户（0000），请在「设置 → 账号」点重新登录并在窗口左上角选择对应基地" % bname)
            result["message"] = errors[-1]
            PROGRESS.emit(job_id, "恒安 · %s 未选定基地租户（0000），已跳过" % bname, pct=base_pct)
            continue
        PROGRESS.emit(job_id, "恒安 · 正在查询 %s（%d/%d）…" % (bname, a_idx + 1, total_bases), pct=base_pct)
        page_orders, received = [], 0
        try:
            for page in range(1, MAX_PAGES + 1):
                PROGRESS.check_cancelled(job_id)
                st, j = HA.query_dispatch_page(acc, size=PAGE_SIZE, current=page, start=qs, end=qe)
                if st != 200 or j.get("code") != 0:
                    raise HenganError(str(j.get("msg") or ("HTTP %s" % st)))
                data_page = j.get("data") or {}
                recs = data_page.get("records")
                if not isinstance(recs, list):
                    raise HenganError("派车单列表缺失")
                received += len(recs)
                for raw in recs:
                    # 网页账号本身只返回本承运商（青岛正弘）的派车单；这里再做一次防御性过滤，
                    # 异常情况下出现其他承运商的单直接丢弃、不进入后续任何处理。
                    if _foreign_carrier(raw):
                        continue
                    o = normalize_order(raw, acc)
                    # 物流状态（签到/进场/离场）与实际装货量直接取同一条网页记录的字段，
                    # 不再调用恒快达小程序端接口（不越权、不额外发请求）。
                    if _is_own_carrier(raw):
                        o["track"] = raw
                    page_orders.append(o)
                total = data_page.get("total")
                PROGRESS.emit(job_id, "恒安 · %s 第 %d 页已拉 %d 单" % (bname, page, len(page_orders)),
                              pct=min(62, base_pct + int(40.0 / total_bases)))
                if total is not None and received > int(total):
                    raise HenganError("派车单总数不一致")
                if len(recs) < PAGE_SIZE or (total is not None and received == int(total)):
                    if total is not None and received != int(total):
                        raise HenganError("派车单分页未取完整")
                    break
                if job_id:
                    PROGRESS.sleep(job_id, random.uniform(*PAGE_INTERVAL_RANGE))   # 还有下一页：随机等 1~2 秒
                else:
                    time.sleep(random.uniform(*PAGE_INTERVAL_RANGE))
            else:
                raise HenganError("派车单超过分页上限")
            orders.extend(page_orders)
            ok_bases += 1
            result.update(ok=True, count=len(page_orders), message="",
                          matched=sum(1 for o in page_orders if o.get("track")))
            PROGRESS.emit(job_id, "恒安 · %s 查询完成（%d 单）" % (bname, len(page_orders)))
        except JobCancelledError:
            raise
        except Exception as exc:
            errors.append("%s：请求失败 %s" % (acc.get("name"), exc))
            result["message"] = errors[-1]
            PROGRESS.emit(job_id, "恒安 · %s 请求异常：%s" % (bname, exc))
        if a_idx < len(accs) - 1:
            if job_id:
                PROGRESS.sleep(job_id, random.uniform(*BASE_INTERVAL_RANGE))   # 下一个基地前随机等 0.5~1 秒
            else:
                time.sleep(random.uniform(*BASE_INTERVAL_RANGE))
    if ok_bases == 0 and results is None:
        raise HenganError("所查基地数据拉取全部失败：" + "；".join(errors or ["未知错误"]))
    return orders, errors


# ---------------- 物流状态 + 实际装货量（取恒安网页派车单记录自带字段） ----------------
def _is_own_carrier(raw):
    """是否青岛正弘自己的派车单（transportCarrierCode / transportCarrierName）。"""
    return (clean(raw.get("transportCarrierCode")) in SELF_CARRIER_CODES
            or clean(raw.get("transportCarrierName")) in SELF_CARRIER_NAMES)


def _foreign_carrier(raw):
    """明确属于其他承运商的记录；承运商字段为空时按自己的处理（网页账号只返回自己的数据）。"""
    code = clean(raw.get("transportCarrierCode"))
    name = clean(raw.get("transportCarrierName"))
    if not code and not name:
        return False
    return not _is_own_carrier(raw)


def _to_float(v):
    try:
        return float(str(v).replace(",", ""))
    except Exception:
        return None


def _station_map(rec):
    out = {}
    for m in rec.get("dispatchStationInfos") or []:
        code = clean((m.get("platformOperationType") or {}).get("code")).upper()
        if code and code not in out:
            out[code] = m
    return out


def _track_state(rec):
    """从恒快达派车单推导物流状态：已派车 → 已到位 → 已装车 → 在途 → 已到达 → 场外排队 → 卸货中 → 已卸货 → 已离场。"""
    hs = rec.get("handleStatus") or {}
    code = clean(hs.get("code")).upper()
    desc = clean(hs.get("desc"))
    if "CANCEL" in code or "取消" in desc:
        return {"kind": "cancelled", "label": "已取消", "rank": 0, "at": ""}
    st = _station_map(rec)
    ul = st.get("UNLOADING") or {}
    ld = st.get("LOADING") or {}
    u_leave, u_entry, u_sign = clean(ul.get("leavingTime")), clean(ul.get("entryTime")), clean(ul.get("signInTime"))
    if u_leave:                       # 到达卸货地 → 签到 → 场外排队 → 进场 → 离场
        return {"kind": "left", "label": "已离场", "rank": 90, "at": u_leave}
    if u_entry:
        return {"kind": "unloading", "label": "卸货中", "rank": 80, "at": u_entry}
    if u_sign:
        return {"kind": "queue", "label": "场外排队", "rank": 70, "at": u_sign}
    if clean(rec.get("unloadingTime")) or "UNLOAD" in code or "已卸货" in desc:
        return {"kind": "done", "label": "已卸货", "rank": 85,
                "at": clean(rec.get("unloadingTime")) or clean(rec.get("arriveTime")) or ""}
    arr = clean(rec.get("arriveTime"))
    if arr or "ARRIV" in code:
        return {"kind": "arrived", "label": "已到达", "rank": 60, "at": arr}
    dep = clean(rec.get("departureTime"))
    if dep or "TRANSIT" in code or "运输" in desc:
        return {"kind": "transit", "label": "在途", "rank": 50, "at": dep}
    load = clean(rec.get("loadingTime"))
    if load or "LOAD" in code or "已装车" in desc:
        return {"kind": "loaded", "label": "已装车", "rank": 40, "at": load}
    inplace = clean(rec.get("inPlaceTime"))
    if inplace or clean(ld.get("entryTime")) or "PLACE" in code or "到位" in desc:
        return {"kind": "loading", "label": "已到位", "rank": 30, "at": inplace or clean(ld.get("entryTime"))}
    assign = clean(rec.get("assignTime"))
    if assign or code or desc:
        return {"kind": "pending", "label": "已派车", "rank": 20, "at": assign}
    return {"kind": "pending", "label": "已派车", "rank": 10, "at": ""}


def _track_real(rec):
    """实际装货量（恒快达）：只在离场/装车完成后有值（已装车未离场时接口返回 0 → 视为还没有）。"""
    aq, av, ag = _to_float(rec.get("actualQuantity")), _to_float(rec.get("actualVolume")), _to_float(rec.get("actualGrossWeight"))
    if not aq and not av and not ag:
        return None
    return {"qty": round(aq or 0, 4), "vol": round((av or 0) / 1000.0, 4), "gross": round((ag or 0) / 1000.0, 3)}


def _order_track(o):
    """单张派车单的恒快达信息（物流状态 + 实装量）。"""
    rec = o.get("track") or {}
    if not rec:
        return {}
    st = _track_state(rec)
    out = {"logi": st["label"], "logiKind": st["kind"], "logiRank": st["rank"], "logiAt": st["at"]}
    real = _track_real(rec)
    if real:
        out.update({"realQty": real["qty"], "realVol": real["vol"], "realGross": real["gross"]})
    return out


def _trip_track_metrics(orders):
    """按趟汇总恒快达信息：物流状态取进展最靠前的一单；实装量只汇总已有实际值的单。"""
    best, best_rank = None, -1
    real_qty = real_vol = real_gross = 0.0
    has_real = False
    for o in orders:
        rk = int(o.get("logiRank") or 0)
        if o.get("logi") and rk >= best_rank:
            best, best_rank = o, rk
        if o.get("realVol") is not None:
            has_real = True
            real_qty += float(o.get("realQty") or 0)
            real_vol += float(o.get("realVol") or 0)
            real_gross += float(o.get("realGross") or 0)
    out = {"_logiState": "", "_logiKind": "", "_logiAt": "", "_hasReal": False,
           "_realQty": None, "_realVol": None, "_realGross": None}
    if best:
        out.update({"_logiState": best.get("logi") or "", "_logiKind": best.get("logiKind") or "",
                    "_logiAt": best.get("logiAt") or ""})
    if has_real:
        out.update({"_hasReal": True, "_realQty": round(real_qty, 4),
                    "_realVol": round(real_vol, 4), "_realGross": round(real_gross, 3)})
    return out


# ---------------- 归纳：派车单 -> 趟 ----------------
def _is_cancelled(o):
    return o.get("status") in ("CANCELLED", "CANCELED") or "取消" in (o.get("statusDesc") or "")


def cluster_trips(orders):
    """按 基地 + 车牌 + 计划装车日（pickupDate）归趟。

    同一车牌一天只有一趟；前一天 16-17 点报的次日计划与当天 14:00 前加的加单
    （多一张派车单 / 同单多客户）pickupDate 相同 → 自动合为一趟；次日新计划 pickupDate 不同 → 自动分开。
    pickupDate 缺失时退回用该单的时间锚点日期。
    """
    groups = {}
    for o in orders:
        if _is_cancelled(o) or not o.get("no") or not o.get("plate"):
            continue
        pday = date_part(o.get("pickupDate")) or date_part(order_time(o))
        groups.setdefault((o["accKey"], o["plate"], pday), []).append(o)
    trips = []
    for key, arr in groups.items():
        arr.sort(key=lambda o: (order_time(o) or "", o.get("no") or ""))
        trips.append(arr)
    return trips


def _cust_addr_line(c):
    name, addr = clean(c.get("name")), clean(c.get("addr"))
    if name and addr:
        return "%s（%s）" % (addr, name)
    return addr or name


def _addr_plain(c):
    return clean(c.get("addr")) or clean(c.get("name"))


def customer_group(name):
    """把恒安客户名称归并为「城市+渠道」客户简称（合肥电商 / 合肥RDC / 合肥B2C …）。未列出的保留原名。"""
    nm = clean(name)
    return CUSTOMER_ALIASES.get(nm, nm or "未填写客户")


def _is_departed_row(r):
    """是否已实际发车（有发车时间 / 物流状态已到在途及以后）。兼容旧缓存行。"""
    if r.get("_departed") is not None:
        return bool(r.get("_departed"))
    if r.get("_hasDeparture"):
        return True
    return clean(r.get("_logiKind")) in ("transit", "arrived", "queue", "unloading", "done", "left")


def _is_report_row(r):
    """是否纳入汇总 / 可发送：已实际发车（有发车时间）或有司机（司机已进厂：已到位/已装车）。
    其余（仅已派车、无司机且未发车）不纳入。兼容旧缓存行。"""
    if _is_departed_row(r):
        return True
    if r.get("_hasDriver") is not None:
        return bool(r.get("_hasDriver"))
    return bool(clean(r.get("司机名字")))


def _is_sendable_row(r):
    """是否可发送（并可在发送成功后存入 Excel）：只限已实际发车（在途及以后：有发车时间或物流状态到在途），
    且已过 14:00 发送门槛、未被扣留。已装车/已到位但尚未发车的趟只进汇总展示，不发群、不存 Excel。"""
    return not r.get("_stale") and bool(r.get("_ready")) and not r.get("_held") and _is_report_row(r) and _is_departed_row(r)


def _fnum(v):
    try:
        return float(v or 0)
    except Exception:
        return 0.0


def _real_of_order(o):
    """订单员回填的实装量 (qty, vol, gross)；未回填返回 None。
    兼容完整派车单（_tm 已算好）与 summaryRows._orders 的 brief（realQty/realVol/realGross）。"""
    tm = o.get("_tm") or {}
    rq = o.get("realQty") if "realQty" in o else tm.get("realQty")
    rv = o.get("realVol") if "realVol" in o else tm.get("realVol")
    rg = o.get("realGross") if "realGross" in o else tm.get("realGross")
    if rq is None and rv is None and rg is None:
        return None
    return (float(rq or 0), float(rv or 0), float(rg or 0))


def _display_customers(orders):
    """h1.18：把订单员回填的实装量按各客户开单占比分摊到每个送货客户。
    qty/vol/gross = 实装（该单未回填则按开单）；open* = 开单量；real* = 实装分摊绝对值；hasReal = 是否用了回填。"""
    out, idx = [], {}
    for o in orders or []:
        custs = o.get("customers") or []
        if not custs:
            continue
        real = _real_of_order(o)
        n = len(custs)
        tot_qty = sum(_fnum(c.get("qty")) for c in custs)
        tot_vol = sum(_fnum(c.get("vol")) for c in custs)
        tot_gross = sum(_fnum(c.get("gross")) for c in custs)
        for c in custs:
            key = (clean(c.get("name")), clean(c.get("addr")))
            a = idx.get(key)
            if a is None:
                a = {"name": key[0], "addr": key[1], "qty": 0.0, "vol": 0.0, "gross": 0.0,
                     "openQty": 0.0, "openVol": 0.0, "openGross": 0.0,
                     "realQty": 0.0, "realVol": 0.0, "realGross": 0.0, "hasReal": False}
                idx[key] = a
                out.append(a)
            cq, cv, cg = _fnum(c.get("qty")), _fnum(c.get("vol")), _fnum(c.get("gross"))
            a["openQty"] += cq
            a["openVol"] += cv
            a["openGross"] += cg
            if real is None:
                a["qty"] += cq
                a["vol"] += cv
                a["gross"] += cg
            else:
                a["hasReal"] = True
                q_share = (cq / tot_qty) if tot_qty > 0 else ((cv / tot_vol) if tot_vol > 0 else 1.0 / n)
                v_share = (cv / tot_vol) if tot_vol > 0 else ((cq / tot_qty) if tot_qty > 0 else 1.0 / n)
                g_share = (cg / tot_gross) if tot_gross > 0 else v_share
                dq, dv, dg = real[0] * q_share, real[1] * v_share, real[2] * g_share
                a["realQty"] += dq
                a["realVol"] += dv
                a["realGross"] += dg
                a["qty"] += dq
                a["vol"] += dv
                a["gross"] += dg
    for a in out:
        for k in ("qty", "vol", "openQty", "openVol", "realQty", "realVol"):
            a[k] = round(a[k], 4)
        for k in ("gross", "openGross", "realGross"):
            a[k] = round(a[k], 3)
    return out


def group_customers(orders):
    """把一趟内各派车单的客户合并：同一（客户名+地址）合并；h1.18 起数值按订单员回填的实装量（未回填按开单）。"""
    return _display_customers(orders)


def _apply_row_metrics(row):
    """h1.18：把汇总行的 台数/体积/毛重 改成回填实装量口径（未回填的派车单按开单量），
    开单量保留在 开单台数/开单体积/开单毛重，并重算 _customers（按实装分摊到客户）。"""
    orders = row.get("_orders") or []
    oq = ov = og = dq = dv = dg = 0.0
    for o in orders:
        q, v, g = _fnum(o.get("qty")), _fnum(o.get("vol")), _fnum(o.get("gross"))
        oq += q
        ov += v
        og += g
        real = _real_of_order(o)
        if real is None:
            dq += q
            dv += v
            dg += g
        else:
            dq += real[0]
            dv += real[1]
            dg += real[2]
    row["台数"] = round(dq, 4)
    row["体积"] = round(dv, 4)
    row["毛重"] = round(dg, 3)
    row["开单台数"] = round(oq, 4)
    row["开单体积"] = round(ov, 4)
    row["开单毛重"] = round(og, 3)
    row["_customers"] = group_customers(orders)
    return row


def _order_brief(o):
    tm = o.get("_tm") or {}
    return {"no": o["no"], "dep": o.get("departureTime") or "", "time": order_time(o),
            "id": o.get("id") or "", "accKey": o.get("accKey") or "",
            "whs": copy.deepcopy(o.get("whs") or []),
            "qty": o.get("qty") or 0, "vol": o.get("vol") or 0, "gross": o.get("gross") or 0,
            "logi": tm.get("logi") or "", "logiKind": tm.get("logiKind") or "",
            "logiRank": tm.get("logiRank") or 0, "logiAt": tm.get("logiAt") or "",
            "realQty": tm.get("realQty"), "realVol": tm.get("realVol"), "realGross": tm.get("realGross"),
            "customers": copy.deepcopy(o.get("customers") or [])}


def summary_key(r):
    return "S|%s|%s|%s" % (date_part(r.get("日期")), clean(r.get("车牌号")), clean(r.get("cp单号")))


def detail_key(r):
    return "D|%s|%s|%s" % (date_part(r.get("日期")), clean(r.get("车牌号")), clean(r.get("cp单号")))


def cp_key(cp):
    return "C|%s" % clean(cp)


def cp_tokens(r):
    return [t for t in re.split(r"[、,，;；\s]+", clean(r.get("cp单号"))) if t]


def row_signature(kind, r):
    vals = [str(kind)]
    for col in COLUMNS:
        v = r.get(col)
        if isinstance(v, float):
            v = round(v, 4)
        elif isinstance(v, str):
            v = v.strip()
            if col == "日期":
                v = date_part(v)
        vals.append("" if v is None else str(v))
    return hashlib.md5("|".join(vals).encode("utf-8")).hexdigest()[:16]


def _trip_gate(anchor_date, has_driver, has_departure, now):
    """按 发车/装车/计划装车日 锚点日与当前时间判定可发状态。

    每天 14:00、22:00 两个发送批次：锚点日 14:00 前一律扣留（before14）；
    14:00 后只有已实际发车（在途及以后）的趟才会发送（h1.13，见 _is_sendable_row）；已装车但未发车的暂不发；
    14:00 仍既无司机又未发车的等 22:00 再检查（wait22）；22:00 仍无司机且未发车 → 当日不发（expired）。
    返回 (held, kind, reason, expired)：kind = before14 / wait22 / expired。"""
    try:
        ad = datetime.datetime.strptime(anchor_date, "%Y-%m-%d").date()
    except Exception:
        return False, "", "", False
    gate = datetime.datetime.combine(ad, datetime.time(*PUSH_GATE_TIME))
    cutoff = datetime.datetime.combine(ad, datetime.time(*PUSH_CUTOFF_TIME))
    if now < gate:
        if ad > now.date():
            return (True, "before14",
                    "计划装车日 %s 的派车计划，%s 14:00 后才发送（不提前发）" % (anchor_date, anchor_date), False)
        return (True, "before14",
                "未到发送时间：%s 14:00 后开始发送（等待当天加单完成）" % anchor_date, False)
    if not has_driver and not has_departure:
        if now < cutoff:
            return (True, "wait22",
                    "无司机（司机未进厂）且未发车，22:00 再检查：届时已发车或有司机才发送", False)
        return (True, "expired", "22:00 仍无司机且未发车，当日不发送", True)
    return False, "", "", False


def build_rows(trips, start_date, end_date, now=None):
    """把趟整理成汇总行 / 明细行。

    日期锚点（消息首行/Excel 日期/查询归属）以发车日期为准：发车时间 > 装车时间 > 计划装车日（pickupDate），
    不用建单日期。可发门槛：锚点日 14:00 前一律扣留；14:00 后有司机（已进厂）或有发车时间（已实际发车）即可发；
    14:00 仍无司机且未发车的等 22:00 再检查，22:00 后仍无司机且未发车 → 当日不发。
    """
    now = now or datetime.datetime.now()
    summary_rows, detail_rows = [], []
    for trip in trips:
        orders = sorted(trip, key=lambda o: (order_time(o), o.get("no") or ""))
        for o in orders:
            o["_tm"] = _order_track(o)
        chosen = [order_time(o) for o in orders if order_time(o)]
        anchor_s = max(chosen) if chosen else ""
        anchor_date = date_part(anchor_s)
        if not anchor_date or anchor_date < start_date or anchor_date > end_date:
            continue
        base = orders[0]["base"]
        plate = orders[0]["plate"]
        driver = next((clean(o.get("driver")) for o in orders if clean(o.get("driver"))), "")
        phone = next((clean(o.get("phone")) for o in orders if clean(o.get("phone"))), "")
        has_driver = bool(driver)
        has_dep = any(clean(o.get("departureTime")) for o in orders)
        pdays = sorted(set(date_part(o.get("pickupDate")) for o in orders if date_part(o.get("pickupDate"))))
        pickup_day = pdays[0] if pdays else anchor_date
        qty = round(sum(float(o.get("qty") or 0) for o in orders), 4)
        vol = round(sum(float(o.get("vol") or 0) for o in orders), 4)
        gross = round(sum(float(o.get("gross") or 0) for o in orders), 3)
        cps = [o["no"] for o in orders]
        custs = group_customers(orders)
        addrs = []
        for c in custs:
            a = _addr_plain(c)
            if a and a not in addrs:
                addrs.append(a)
        statuses = []
        for o in orders:
            sd = o.get("statusDesc") or "未知状态"
            if sd not in statuses:
                statuses.append(sd)
        held, held_kind, reason, expired = _trip_gate(anchor_date, has_driver, has_dep, now)
        row = {
            "日期": minute_part(anchor_s) if len(anchor_s) >= 16 else anchor_date,
            "服务平台": base, "车牌号": plate, "司机名字": driver, "电话": phone,
            "台数": qty, "体积": vol, "毛重": gross, "cp单号": "、".join(cps), "收货地址": "；".join(addrs),
            "_baseKey": orders[0]["accKey"], "_plate": plate, "_driver": driver,
            "_orders": [_order_brief(o) for o in orders], "_customers": custs,
            "_anchorDate": anchor_date, "_pickupDate": pickup_day,
            "_hasDriver": has_driver, "_hasDeparture": has_dep, "_departed": has_dep, "_statuses": statuses,
            "_ready": not held, "_held": held, "_heldKind": held_kind,
            "_heldReason": reason, "_expired": expired,
        }
        row["_key"] = summary_key(row)
        row.update(_trip_track_metrics(row["_orders"]))
        _apply_row_metrics(row)   # h1.18：台数/体积/毛重 按回填实装量口径（未回填按开单）
        summary_rows.append(row)
        for o in orders:
            ot = order_time(o)
            real = _real_of_order(o)
            drow = {
                "日期": minute_part(ot) if len(ot) >= 16 else date_part(ot),
                "服务平台": base, "车牌号": plate, "司机名字": driver,
                "电话": clean(o.get("phone")) or phone,
                "台数": round(real[0], 4) if real is not None else (o.get("qty") or 0),
                "体积": round(real[1], 4) if real is not None else (o.get("vol") or 0),
                "毛重": round(real[2], 3) if real is not None else (o.get("gross") or 0),
                "开单台数": o.get("qty") or 0, "开单体积": o.get("vol") or 0, "开单毛重": o.get("gross") or 0,
                "cp单号": o["no"],
                "收货地址": "；".join(dict.fromkeys([_addr_plain(c) for c in (o.get("customers") or []) if _addr_plain(c)])),
                "_baseKey": row["_baseKey"], "_tripKey": row["_key"], "_held": held,
            }
            drow["_key"] = detail_key(drow)
            drow["_cpKey"] = cp_key(o["no"])
            detail_rows.append(drow)
    summary_rows.sort(key=lambda r: (r.get("日期") or "", r.get("服务平台") or "", r.get("车牌号") or ""), reverse=True)
    return summary_rows, detail_rows


def build_customer_rows(summary_rows):
    """按送货客户汇总（统计可发口径的趟：已实际发车或有司机已进厂的趟；仅已派车无司机的不计入）。

    客户按 customer_group() 归并（如 湖里电商成品仓（合肥）→ 合肥电商、合肥成品仓 → 合肥RDC）；
    h1.18：台数/方数/毛重按订单员回填的实装量统计（未回填的派车单按开单量），实装按同一派车单内各客户占比分摊；
    开单台数/开单方数/开单毛重保留开单口径；车次 = 该客户涉及的已发车趟数（同一趟多张派车单只算 1 车次）。
    """
    agg = {}
    for r in summary_rows or []:
        if not _is_report_row(r):
            continue
        trip = r.get("_key") or summary_key(r)
        plate = clean(r.get("车牌号"))
        base = clean(r.get("服务平台"))
        for o in r.get("_orders") or []:
            dep = clean(o.get("dep")) or clean(r.get("日期"))
            for c in _display_customers([o]):
                g = customer_group(c.get("name"))
                a = agg.setdefault(g, {
                    "客户": g, "services": set(), "trips": set(), "plates": [], "raw": set(), "addrs": set(),
                    "qty": 0.0, "vol": 0.0, "gross": 0.0,
                    "openQty": 0.0, "openVol": 0.0, "openGross": 0.0,
                    "realQty": 0.0, "realVol": 0.0, "realGross": 0.0,
                    "hasReal": False, "lastDepart": "",
                })
                a["qty"] += c["qty"]
                a["vol"] += c["vol"]
                a["gross"] += c["gross"]
                a["openQty"] += c["openQty"]
                a["openVol"] += c["openVol"]
                a["openGross"] += c["openGross"]
                if c.get("hasReal"):
                    a["hasReal"] = True
                    a["realQty"] += c["realQty"]
                    a["realVol"] += c["realVol"]
                    a["realGross"] += c["realGross"]
                if base:
                    a["services"].add(base)
                if plate and plate not in a["plates"]:
                    a["plates"].append(plate)
                a["trips"].add(trip)
                if clean(c.get("name")):
                    a["raw"].add(clean(c.get("name")))
                if clean(c.get("addr")):
                    a["addrs"].add(clean(c.get("addr")))
                if dep and dep > a["lastDepart"]:
                    a["lastDepart"] = dep
    rows = []
    for g, a in agg.items():
        last = a["lastDepart"]
        rows.append({
            "客户": g, "服务平台": "、".join(sorted(a["services"])),
            "车次": len(a["trips"]),
            "台数": round(a["qty"], 4), "方数": round(a["vol"], 4), "毛重": round(a["gross"], 3),
            "开单台数": round(a["openQty"], 4), "开单方数": round(a["openVol"], 4), "开单毛重": round(a["openGross"], 3),
            "车牌号": "、".join(a["plates"]),
            "最近发车": minute_part(last) if len(last) >= 16 else last,
            "_hasReal": a["hasReal"],
            "_realQty": round(a["realQty"], 4) if a["hasReal"] else None,
            "_realVol": round(a["realVol"], 4) if a["hasReal"] else None,
            "_realGross": round(a["realGross"], 3) if a["hasReal"] else None,
            "_rawNames": sorted(a["raw"]), "_addrs": sorted(a["addrs"]),
            "_plates": list(a["plates"]), "_trips": sorted(a["trips"]),
            "_key": "C|%s" % g,
        })
    rows.sort(key=lambda x: (-float(x.get("方数") or 0), x.get("客户") or ""))
    return rows


def build_composition_rows(summary_rows):
    """订单构成明细：一趟车里每个送货客户（构成）单独一行（一个构成一行）。

    构成取恒安派车单列表 customerList.customerName（按系统内实际客户名区分，同名同址合并为一行）；
    h1.18：台数/方数/毛重按订单员回填的实装量分摊（未回填的派车单按开单量）；
    开单台数/开单方数/开单毛重保留开单口径，实装* 为实装分摊绝对值；只统计可发口径的趟；
    同一趟多张派车单的同一客户合并为一行。
    """
    rows = []
    for r in summary_rows or []:
        if not _is_report_row(r):
            continue
        trip = r.get("_key") or summary_key(r)
        base = clean(r.get("服务平台"))
        plate = clean(r.get("车牌号"))
        driver = clean(r.get("司机名字"))
        date_txt = clean(r.get("日期"))
        date_txt = minute_part(date_txt) if len(date_txt) >= 16 else date_txt
        agg = {}
        order_seq = []
        for o in r.get("_orders") or []:
            for c in _display_customers([o]):
                raw = clean(c.get("name"))
                addr = clean(c.get("addr"))
                key = (raw, addr)
                a = agg.get(key)
                if a is None:
                    a = {"raw": raw, "group": customer_group(raw), "addr": addr,
                         "qty": 0.0, "vol": 0.0, "gross": 0.0,
                         "openQty": 0.0, "openVol": 0.0, "openGross": 0.0,
                         "realQty": 0.0, "realVol": 0.0, "realGross": 0.0,
                         "hasReal": False, "cps": []}
                    agg[key] = a
                    order_seq.append(key)
                a["qty"] += c["qty"]
                a["vol"] += c["vol"]
                a["gross"] += c["gross"]
                a["openQty"] += c["openQty"]
                a["openVol"] += c["openVol"]
                a["openGross"] += c["openGross"]
                if c.get("hasReal"):
                    a["hasReal"] = True
                    a["realQty"] += c["realQty"]
                    a["realVol"] += c["realVol"]
                    a["realGross"] += c["realGross"]
                if o.get("no") and o["no"] not in a["cps"]:
                    a["cps"].append(o["no"])
        comps = [agg[k] for k in order_seq]
        comps.sort(key=lambda x: (-float(x["vol"] or 0), x["raw"]))
        for c in comps:
            rows.append({
                "日期": date_txt, "服务平台": base, "车牌号": plate, "司机名字": driver,
                "构成": c["group"], "客户原名": c["raw"],
                "台数": round(c["qty"], 4), "方数": round(c["vol"], 4), "毛重": round(c["gross"], 3),
                "开单台数": round(c["openQty"], 4), "开单方数": round(c["openVol"], 4), "开单毛重": round(c["openGross"], 3),
                "实装台数": round(c["realQty"], 4) if c["hasReal"] else None,
                "实装方数": round(c["realVol"], 4) if c["hasReal"] else None,
                "实装毛重": round(c["realGross"], 3) if c["hasReal"] else None,
                "派车单号": "、".join(c["cps"]),
                "收货地址": c["addr"] or c["raw"],
                "_tripKey": trip, "_hasReal": c["hasReal"],
                "_realQty": round(c["realQty"], 4) if c["hasReal"] else None,
                "_realVol": round(c["realVol"], 4) if c["hasReal"] else None,
                "_realGross": round(c["realGross"], 3) if c["hasReal"] else None,
                "_rawName": c["raw"], "_group": c["group"],
                "_key": "M|%s|%s|%s" % (trip, c["raw"], c["addr"]),
            })
    return rows


# ---------------- 装货仓（恒安派车单明细 dispatchItemList，DN 级 warehouseName，h1.9；h1.10 起不进群消息） ----------------
ITEMS_LOCK = threading.Lock()
_ITEMS_MEM = {"loaded": False, "data": {}}


def _whs_from_items(items):
    """从派车单明细（DN 列表）按实际发货仓 warehouseName 合并方数（totalVolume/1000）。"""
    whs = {}
    for x in items or []:
        if not isinstance(x, dict):
            continue
        nm = clean(x.get("warehouseName"))
        if not nm:
            continue
        try:
            vol = float(x.get("totalVolume") or 0) / 1000.0
        except Exception:
            vol = 0.0
        w = whs.setdefault(nm, {"name": nm, "vol": 0.0})
        w["vol"] += vol
    out = [{"name": v["name"], "vol": round(v["vol"], 4)} for v in whs.values()]
    out.sort(key=lambda x: (-x["vol"], x["name"]))
    return out


def _fetch_cp_warehouses(acc, dispatch_id):
    st, j = HA.query_dispatch_items(acc, dispatch_id)
    if j.get("code") != 0:
        raise HenganError("dispatchItemList 返回 %s（code=%s）" % (j.get("msg") or st, j.get("code")))
    return _whs_from_items(j.get("data") or [])


def _items_cache_load():
    with ITEMS_LOCK:
        if _ITEMS_MEM["loaded"]:
            return _ITEMS_MEM["data"]
        data = {}
        try:
            with open(ITEMS_CACHE_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
        except Exception:
            data = {}
        _ITEMS_MEM["data"] = data
        _ITEMS_MEM["loaded"] = True
        return data


def _items_cache_save(data):
    with ITEMS_LOCK:
        _ITEMS_MEM["data"] = data
        _ITEMS_MEM["loaded"] = True
        try:
            _atomic_write_json(ITEMS_CACHE_PATH, data)
        except Exception as exc:
            log("save hengan item cache failed: %s" % exc)


def _rollup_whs(orders):
    """合并一组派车单 brief 的 whs → (按方数排序的仓库列表, 仓库名列表)。"""
    whs, names = {}, []
    for o in orders or []:
        for w in o.get("whs") or []:
            nm = clean(w.get("name"))
            if not nm:
                continue
            a = whs.setdefault(nm, {"name": nm, "vol": 0.0})
            a["vol"] += float(w.get("vol") or 0)
            if nm not in names:
                names.append(nm)
    lst = [{"name": v["name"], "vol": round(v["vol"], 4)} for v in whs.values()]
    lst.sort(key=lambda x: (-x["vol"], x["name"]))
    return lst, names


def enrich_warehouses(summary_rows, fetch=None, job_id=None):
    """为可发口径（已发车或有司机）的趟补「装货仓」列表（_whs / _whNames）。

    数据来自恒安派车单明细 dispatchItemList（每张派车单一次只读请求，间隔 0.5~1 秒随机）：
    每张送货单 DN 带实际发货仓 warehouseName 与总方数 totalVolume，按仓合并。
    结果按 CP 单号长期缓存到 .cache/hengan/item_wh.json；接口失败不阻塞查询，仅该 CP 不显示装货仓。
    """
    fetch = fetch or _fetch_cp_warehouses
    cache = _items_cache_load()
    dirty = False
    accs = {}
    try:
        accs = {a.get("key"): a for a in (HA.load_accounts().get("accounts") or [])}
    except Exception:
        accs = {}
    need_total = 0
    for r in summary_rows or []:
        if not _is_report_row(r):
            continue
        for o in r.get("_orders") or []:
            cp = clean(o.get("no"))
            if cp and not o.get("whs") and not cache.get(cp) and o.get("id") and accs.get(o.get("accKey")):
                need_total += 1
    if need_total:
        PROGRESS.emit(job_id, "恒安 · 需补全 %d 单装货仓明细…" % need_total, pct=70)
    done_n = 0
    try:
        for r in summary_rows or []:
            if not _is_report_row(r):
                continue
            for o in r.get("_orders") or []:
                cp = clean(o.get("no"))
                if not cp:
                    continue
                if not o.get("whs"):
                    hit = cache.get(cp)
                    if hit:
                        o["whs"] = list(hit.get("whs") or [])
                    elif o.get("id") and accs.get(o.get("accKey")):
                        PROGRESS.check_cancelled(job_id)
                        done_n += 1
                        PROGRESS.emit(job_id, "恒安 · 补全装货仓 %d/%d：%s" % (done_n, need_total, cp),
                                      pct=70 + int(22.0 * done_n / max(1, need_total)))
                        try:
                            whs = fetch(accs[o.get("accKey")], o.get("id"))
                        except Exception as exc:
                            log("hengan dispatchItemList failed %s: %s" % (cp, exc))
                            whs = []
                        if fetch is _fetch_cp_warehouses:
                            if job_id:
                                PROGRESS.sleep(job_id, random.uniform(*BASE_INTERVAL_RANGE))   # 明细请求间隔 0.5~1 秒随机
                            else:
                                time.sleep(random.uniform(*BASE_INTERVAL_RANGE))
                        o["whs"] = list(whs or [])
                        if whs:
                            cache[cp] = {"id": o.get("id"), "whs": list(whs), "at": now_str()}
                            dirty = True
                    else:
                        o["whs"] = []
            wl, names = _rollup_whs(r.get("_orders") or [])
            if wl:
                r["_whs"] = wl
                r["_whNames"] = names
            else:
                r.pop("_whs", None)
                r.pop("_whNames", None)
    finally:
        if dirty:
            _items_cache_save(cache)
    return cache


def wh_line_text(r):
    """群消息「装货仓」行：装货仓 2个：山东干巾成品立体仓 68.6方、山东干巾成品仓 154.3方；未知返回空串。"""
    whs = r.get("_whs") or []
    parts = []
    for w in whs:
        nm = clean(w.get("name"))
        if not nm:
            continue
        v = w.get("vol")
        try:
            has_v = v is not None and float(v) > 0
        except Exception:
            has_v = False
        parts.append("%s %s方" % (nm, fmt_num(float(v), 4)) if has_v else nm)
    if not parts:
        return ""
    return "装货仓 %d个：%s" % (len(parts), "、".join(parts))


def ensure_metrics(state):
    """h1.18：把旧缓存里按开单量统计的汇总行/明细行刷新为「回填实装量」口径（未回填的按开单量）。"""
    if not state or state.get("empty"):
        return state
    if state.get("metricsBuild") == VERSION:
        return state
    for r in state.get("summaryRows") or []:
        _apply_row_metrics(r)
    brief_by_cp = {}
    for r in state.get("summaryRows") or []:
        for o in r.get("_orders") or []:
            cp = clean(o.get("no"))
            if cp:
                brief_by_cp[cp] = o
    for d in state.get("detailRows") or []:
        o = brief_by_cp.get(clean(d.get("cp单号")))
        if not o:
            continue
        oq, ov, og = _fnum(o.get("qty")), _fnum(o.get("vol")), _fnum(o.get("gross"))
        d["开单台数"], d["开单体积"], d["开单毛重"] = round(oq, 4), round(ov, 4), round(og, 3)
        real = _real_of_order(o)
        if real is None:
            d["台数"], d["体积"], d["毛重"] = round(oq, 4), round(ov, 4), round(og, 3)
        else:
            d["台数"], d["体积"], d["毛重"] = round(real[0], 4), round(real[1], 4), round(real[2], 3)
    state["metricsBuild"] = VERSION
    return state


def ensure_derived(state):
    """补齐旧缓存里缺的派生字段：_departed 标记、实装口径指标、customerRows / compositionRows。"""
    if not state or state.get("empty"):
        return state
    state["version"] = VERSION
    ensure_metrics(state)
    for r in state.get("summaryRows") or []:
        if "_departed" not in r:
            r["_departed"] = _is_departed_row(r)
    if "customerRows" not in state or state.get("customerBuild") != VERSION:
        state["customerRows"] = build_customer_rows(state.get("summaryRows") or [])
        state["customerBuild"] = VERSION
    if "compositionRows" not in state or state.get("compositionBuild") != VERSION:
        state["compositionRows"] = build_composition_rows(state.get("summaryRows") or [])
        state["compositionBuild"] = VERSION
    return state

# ---------------- 查重 / 发送/保存标记 ----------------
def _rec(hist, key):
    return (hist.get("rows") or {}).get(key) or {}


def row_has(hist, r, field, kind="S"):
    key = r.get("_key") or (summary_key(r) if kind == "S" else detail_key(r))
    if _rec(hist, key).get(field):
        return True
    toks = cp_tokens(r)
    if toks and all(_rec(hist, cp_key(cp)).get(field) for cp in toks):
        return True
    return False


def annotate(state, hist=None):
    hist = hist or load_history()
    for r in state.get("summaryRows") or []:
        if "_departed" not in r:
            r["_departed"] = _is_departed_row(r)
        rec = _rec(hist, r.get("_key") or summary_key(r))
        sent = row_has(hist, r, "sentAt", "S")
        saved = row_has(hist, r, "savedAt", "S")
        r["_sent"] = bool(sent)
        r["_sentAt"] = clean(rec.get("sentAt"))
        r["_sendCount"] = int(rec.get("sendCount") or 0)
        r["_saved"] = bool(saved)
        r["_savedAt"] = clean(rec.get("savedAt"))
        r["_report"] = _is_report_row(r)
        r["_sendable"] = _is_sendable_row(r)
    return state


def mark_trip_sent(hist, r, when):
    rows = hist.setdefault("rows", {})
    rec = rows.setdefault(r["_key"], {})
    rec["sentAt"] = when
    rec["sendCount"] = int(rec.get("sendCount") or 0) + 1
    rec["plate"] = r.get("车牌号") or ""
    rec["base"] = r.get("服务平台") or ""
    for cp in cp_tokens(r):
        c = rows.setdefault(cp_key(cp), {})
        c["sentAt"] = when
        c["sendCount"] = int(c.get("sendCount") or 0) + 1


# ---------------- 群消息（按安得格式套用） ----------------
def _addr_lines(r):
    """群消息地址列表（h1.15）：各构成（送货客户）地址去重，重复的只保留一个，不同的各占一行；
    无客户地址时回落整行收货地址（按「；」拆开去重）。"""
    addrs = []
    for c in r.get("_customers") or []:
        a = _addr_plain(c)
        if a and a not in addrs:
            addrs.append(a)
    if not addrs:
        for a in re.split(r"[；;]", clean(r.get("收货地址"))):
            a = a.strip()
            if a and a not in addrs:
                addrs.append(a)
    return addrs


def build_trip_message(r):
    """恒安群消息（h1.10 版式，h1.15 统一，h1.18 口径）：日期时间 / 服务平台 / 车牌 / 司机 / 电话 / N件 /
    体积行「客户仓库名 方数方」逐行（所有基地一致，单构成也只写一行带名字；多构成再加「合计 xx方」）/
    毛重 / 派车单号（逐行，不带时间）/ 地址：每个不同地址各占一行，重复地址只写一个。
    h1.18：台数、体积、毛重均按订单员回填的实装量（未回填的派车单按开单量），体积按实装量分摊到各送货客户。"""
    lines = []
    t = minute_part(r.get("日期"))
    if t:
        lines.append(t)
    base = r.get("服务平台") or "-"
    whs = [w for w in (r.get("_whs") or []) if clean(w.get("name"))]
    if whs:
        # h1.11：只体现装了几个仓库（参考），不显示具体仓库名
        lines.append("%s  %d装" % (base, len(whs)))
    else:
        lines.append(base)
    lines.append(r.get("车牌号") or "-")
    lines.append(r.get("司机名字") or "待定")
    lines.append(r.get("电话") or "-")
    lines.append("%s件" % fmt_num(r.get("台数"), 0))
    custs = r.get("_customers") or []
    if custs:
        # h1.15：所有基地统一（芜湖/山东/上虞…）——每个构成（客户仓库）一行「客户仓库名 方数方」，
        # 单构成也带名字（不再只写裸方数）；多构成逐行后再写「合计 xx方」
        for i, c in enumerate(custs, 1):
            nm = clean(c.get("name")) or ("客户%d" % i)
            lines.append("%s %s方" % (nm, fmt_num(c.get("vol"), 4)))
        if len(custs) > 1:
            lines.append("合计 %s方" % fmt_num(r.get("体积"), 4))
    else:
        lines.append("%s方" % fmt_num(r.get("体积"), 4))
    lines.append("毛重 %s吨" % fmt_num(r.get("毛重"), 3))
    for o in r.get("_orders") or []:
        lines.append(o["no"])
    for addr in _addr_lines(r):
        lines.append("地址：%s" % addr)
    return "\n".join(lines)


# ---------------- 保存 Excel（发送成功后才保存，与历史严格查重） ----------------
def _write_xlsx(path, summary_rows, detail_rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    thin = Side(style="thin", color="D5DFEE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def fill_sheet(ws, rows):
        ws.append(COLUMNS)
        for c in range(1, len(COLUMNS) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = Font(bold=True, color="1F3864")
            cell.fill = PatternFill("solid", fgColor="EAF2FF")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border
        for r in rows:
            ws.append([
                r.get("日期") or "", r.get("服务平台") or "", r.get("车牌号") or "", r.get("司机名字") or "",
                str(r.get("电话") or ""), float(r.get("台数") or 0), float(r.get("体积") or 0),
                float(r.get("毛重") or 0), r.get("cp单号") or "", r.get("收货地址") or "",
                float(r.get("开单台数") if r.get("开单台数") is not None else (r.get("台数") or 0)),
                float(r.get("开单体积") if r.get("开单体积") is not None else (r.get("体积") or 0)),
                float(r.get("开单毛重") if r.get("开单毛重") is not None else (r.get("毛重") or 0)),
            ])
        for i, col in enumerate(COLUMNS, 1):
            ws.column_dimensions[get_column_letter(i)].width = XLSX_WIDTHS.get(col, 14)
        for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
            for cell in row:
                cell.number_format = "@"
        for row in ws.iter_rows(min_row=2, min_col=6, max_col=len(COLUMNS)):
            for cell in row:
                cell.number_format = {6: "0", 7: "0.0000", 8: "0.000",
                                      11: "0", 12: "0.0000", 13: "0.000"}.get(cell.column, "General")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    ws1 = wb.active
    ws1.title = "按车汇总"
    fill_sheet(ws1, summary_rows)
    ws2 = wb.create_sheet("按车明细")
    fill_sheet(ws2, detail_rows)
    wb.save(path)


def trim_summary(r, keep_cps):
    ks = set(keep_cps)
    orders = [o for o in (r.get("_orders") or []) if o.get("no") in ks]
    s = copy.deepcopy(r)
    s["cp单号"] = "、".join(o["no"] for o in orders)
    deps = [clean(o.get("dep")) for o in orders if clean(o.get("dep"))]
    s["日期"] = minute_part(max(deps)) if deps else minute_part(max((o.get("time") or "" for o in orders), default=""))
    s["_orders"] = orders
    _apply_row_metrics(s)   # h1.18：台数/体积/毛重 按回填实装量重算（保留开单*）
    custs = s.get("_customers") or []
    s["收货地址"] = "；".join(dict.fromkeys([_addr_plain(c) for c in custs if _addr_plain(c)]))
    wl, names = _rollup_whs(orders)
    if wl:
        s["_whs"] = wl
        s["_whNames"] = names
    else:
        s.pop("_whs", None)
        s.pop("_whNames", None)
    s["_key"] = summary_key(s)
    s.update(_trip_track_metrics(orders))
    return s


def save_local_exports(state, push_mode=False, push_keys=None):
    """只保存可发群且未扣留的趟；push_mode 时限定为本轮成功发到群的趟（push_keys）。"""
    if not EXCEL_LOCK.acquire(timeout=30):
        return {"ok": False, "message": "正在保存 Excel，请稍后", "excel": []}
    try:
        with HISTORY_LOCK:
            hist = load_history()
            rows = [r for r in (state.get("summaryRows") or []) if _is_sendable_row(r)]
            if push_mode:
                keys = set(str(k) for k in (push_keys or []) if k)
                targets = [r for r in rows if r.get("_key") in keys]
            else:
                targets = rows
            detail_by_cp = {}
            for d in state.get("detailRows") or []:
                detail_by_cp.setdefault(clean(d.get("cp单号")), []).append(d)
            out_sum, out_det, sum_marks, cp_marks = [], [], [], []
            skipped_saved = 0
            for r in targets:
                rec = _rec(hist, r["_key"])
                if rec.get("savedAt"):
                    skipped_saved += 1
                    continue
                cps = cp_tokens(r)
                unsaved = [cp for cp in cps if not _rec(hist, cp_key(cp)).get("savedAt")]
                if not unsaved:
                    skipped_saved += 1
                    continue
                srow = copy.deepcopy(r) if len(unsaved) == len(cps) else trim_summary(r, unsaved)
                out_sum.append(srow)
                sum_marks.append((r["_key"], row_signature("S", srow)))
                for cp in unsaved:
                    cp_marks.append(cp_key(cp))
                    for d in detail_by_cp.get(cp) or []:
                        out_det.append(d)
            if not out_sum:
                return {"ok": True, "dir": local_export_dir(), "excel": [], "savedSummary": 0,
                        "savedDetail": 0, "skippedSaved": skipped_saved, "message": "没有新的可保存信息（都已保存过）"}
            d = local_export_dir()
            os.makedirs(d, exist_ok=True)
            start_c = re.sub(r"[^0-9]", "", state.get("start") or "")
            end_c = re.sub(r"[^0-9]", "", state.get("end") or "")
            fname = "恒安发运数据_%s-%s_%s.xlsx" % (start_c, end_c, datetime.datetime.now().strftime("%H%M%S"))
            path = os.path.join(d, fname)
            _write_xlsx(path, out_sum, out_det)
            when = now_str()
            for key, sig in sum_marks:
                rec = hist["rows"].setdefault(key, {})
                rec["savedAt"] = when
                rec["savedSig"] = sig
                rec["savedFile"] = fname
            for k in cp_marks:
                rec = hist["rows"].setdefault(k, {})
                rec["savedAt"] = rec.get("savedAt") or when
                rec["savedFile"] = rec.get("savedFile") or fname
            _save_history(hist)
            try:
                size = os.path.getsize(path)
            except Exception:
                size = 0
            info = {"ok": True, "dir": d, "excel": [{"name": fname, "path": path, "size": size}],
                    "savedSummary": len(out_sum), "savedDetail": len(out_det),
                    "skippedSaved": skipped_saved,
                    "message": "已保存 Excel：%s（%d 趟 / %d 张派车单）" % (fname, len(out_sum), len(out_det))}
            if LEDGER is not None:
                try:
                    LEDGER.record_export("hengan", path, row_count=len(out_sum), summary=info["message"])
                except Exception as exc:
                    log("record hengan export to ledger failed: %s" % exc)
            log("saved excel %s summary=%d detail=%d skipped=%d" % (fname, len(out_sum), len(out_det), skipped_saved))
            return info
    except Exception as exc:
        log("save_local_exports error: %s" % exc)
        return {"ok": False, "message": "保存 Excel 失败：%s" % exc, "excel": []}
    finally:
        EXCEL_LOCK.release()


def push_save_after_send(state, res):
    keys = [k for k in (res.get("selectedKeys") or []) if k]
    if not keys or int(res.get("sent") or 0) <= 0:
        return None
    saved = save_local_exports(state, push_mode=True, push_keys=keys)
    res["local"] = saved
    if saved.get("excel"):
        state["local"] = saved
    annotate(state)
    return saved


# ---------------- 查询 / 发送 ----------------
def run_query(start_date, end_date, trigger="console", base_keys=None, job_id=None):
    if not OP_LOCK.acquire(blocking=False):
        raise BusyError("恒安数据正在查询或发送中，请稍等几秒再试")
    if job_id:
        PROGRESS.start("hengan", "正在联网查询恒安（%s ~ %s）" % (start_date, end_date), job_id=job_id)
    try:
        manual = trigger == "console"
        results = [] if manual else None
        orders, errors = pull_orders(start_date, end_date, base_keys=base_keys, job_id=job_id, results=results)
        PROGRESS.check_cancelled(job_id)
        # 物流状态 / 实际装货量已在 pull_orders 里随同一条网页记录带入（o["track"]），无额外请求
        matched = sum(1 for o in orders if o.get("track"))
        track_errors = []
        PROGRESS.emit(job_id, "恒安 · 正在按车/客户合并 %d 张派车单…" % len(orders), pct=66)
        trips = cluster_trips(orders)
        summary_rows, detail_rows = build_rows(trips, start_date, end_date)
        # h1.9：可发口径的趟补「装货仓」（派车单明细 dispatchItemList，按 CP 缓存，失败不阻塞查询）
        try:
            enrich_warehouses(summary_rows, job_id=job_id)
        except JobCancelledError:
            raise
        except Exception as exc:
            log("enrich warehouses failed: %s" % exc)
        PROGRESS.check_cancelled(job_id)
        state = {
            "ok": True, "empty": False, "version": VERSION, "start": start_date, "end": end_date,
            "exportedAt": now_str(), "trigger": trigger, "errors": errors, "trackErrors": track_errors,
            "baseKeys": list(base_keys) if base_keys else [], "accounts": public_accounts(False),
            "summaryRows": summary_rows, "detailRows": detail_rows,
            "customerBuild": VERSION, "compositionBuild": VERSION, "metricsBuild": VERSION,
        }
        if manual:
            old = read_state()
            if not any(r["ok"] for r in results) and (old.get("start"), old.get("end")) != (start_date, end_date):
                raise HenganError("；".join(errors) or "查询失败")
            state, retained = merge_scopes(old, state, results, "summaryRows", "_baseKey",
                                           "exportedAt", all_base_keys())
            keep = {r["_key"] for r in retained}
            detail_rows.extend(d for d in old.get("detailRows", []) if d.get("_tripKey") in keep)
            summary_rows = state["summaryRows"]
            summary_rows.sort(key=lambda r: (r["日期"], r["服务平台"], r["车牌号"]), reverse=True)
            # 保留原基地的门禁判定，只有重新查询后才允许放行。
            state["errors"] = [r["message"] for r in state["scopeResults"] if not r["ok"]]
            state["results"] = results
            matched = sum(r.get("matched", 0) for r in state["scopeResults"] if r["ok"])
        customer_rows = state["customerRows"] = build_customer_rows(summary_rows)
        composition_rows = state["compositionRows"] = build_composition_rows(summary_rows)
        departed_rows = [r for r in summary_rows if r.get("_departed")]
        report_rows = [r for r in summary_rows if _is_report_row(r)]
        ready = [r for r in report_rows if _is_sendable_row(r)]  # h1.13：只统计已实际发车（在途）可发的趟
        held = [r for r in summary_rows if r.get("_held")]
        state["stats"] = {
            "trips": len(summary_rows), "departed": len(departed_rows),
            "reportable": len(report_rows),
            "pendingTrips": len(summary_rows) - len(report_rows),
            "ready": len(ready), "heldTrips": len(held),
            "heldOrders": sum(len(r.get("_orders") or []) for r in held),
            "wait22": sum(1 for r in held if r.get("_heldKind") == "wait22"),
            "expired": sum(1 for r in held if r.get("_expired")),
            "orders": sum(len(r.get("_orders") or []) for r in summary_rows),
            "qty": round(sum(float(r.get("台数") or 0) for r in report_rows), 4),
            "volume": round(sum(float(r.get("体积") or 0) for r in report_rows), 4),
            "gross": round(sum(float(r.get("毛重") or 0) for r in report_rows), 3),
            "customers": len(customer_rows), "compositions": len(composition_rows),
            "trackMatched": matched, "realTrips": sum(1 for r in summary_rows if r.get("_hasReal")),
            "bases": sorted(set(r.get("服务平台") for r in summary_rows)),
        }
        annotate(state)
        PROGRESS.check_cancelled(job_id)
        persist_state(state)
        RUNTIME["lastQueryAt"] = state["exportedAt"]
        log("query %s~%s bases=%s trigger=%s orders=%d trips=%d ready=%d held=%d errors=%d" % (
            start_date, end_date, ",".join(base_keys) if base_keys else "all",
            trigger, len(orders), len(summary_rows), len(ready), len(held), len(errors)))
        if manual and not any(r["ok"] for r in results):
            raise HenganError("；".join(errors))
        return state
    finally:
        OP_LOCK.release()


def deliver(state, keys=None, trigger="console", custom_messages=None):
    """发送到企业微信群。keys=None：发送所有可发且未发送过的趟；keys=[...]：按勾选发送。"""
    if not OP_LOCK.acquire(blocking=False):
        return {"ok": False, "sent": 0, "message": "恒安数据正在查询或发送中，请稍后再试"}
    try:
        send_one = _CALLBACKS.get("send_one")
        if not send_one:
            return {"ok": False, "sent": 0, "message": "发送通道未就绪"}
        try:
            if LEDGER is not None:
                LEDGER.ensure_writable([("hengan", HISTORY_PATH, "rows")])
            hist = load_history()
        except Exception as exc:
            return {"ok": False, "sent": 0, "ledgerCorrupt": True,
                    "message": "已停止发送：%s" % exc}
        rows = [r for r in (state.get("summaryRows") or []) if _is_sendable_row(r)]
        explicit = keys is not None
        if explicit:
            keyset = set(str(k).strip() for k in keys if str(k).strip())
            targets = [r for r in rows if r.get("_key") in keyset]
            if not targets:
                return {"ok": True, "sent": 0, "skipped": True, "selectedKeys": [],
                        "message": "没有选中可发送的恒安发运信息（未到发送时间/扣留的趟不能发送）"}
        else:
            targets = [r for r in rows if not row_has(hist, r, "sentAt", "S")]
            uncertain_keys = {u.get("unit_key") for u in LEDGER.list_uncertain_attempts("hengan")} if LEDGER else set()
            uncertain_skipped = [r for r in targets if r.get("_key") in uncertain_keys]
            if uncertain_skipped:
                targets = [r for r in targets if r.get("_key") not in uncertain_keys]
                log("auto deliver skipped %d uncertain hengan trip(s)" % len(uncertain_skipped))
            if not targets:
                msg = ("恒安：有 %d 趟上次发送超时结果不明，已自动跳过不重发，请对照企微群核对" % len(uncertain_skipped)) \
                    if uncertain_skipped else "恒安：没有新的发运信息需要发送（已发送过或扣留的趟不重复发送）"
                return {"ok": True, "sent": 0, "skipped": True, "selectedKeys": [],
                        "uncertainSkipped": [r.get("_key") for r in uncertain_skipped], "message": msg}
        sent_keys, sent_count, failed = [], 0, ""
        cm = custom_messages if isinstance(custom_messages, dict) else {}
        for r in targets:
            rk = r.get("_key") or ""
            md = cm.get(rk).strip() if isinstance(cm.get(rk), str) and cm.get(rk).strip() else build_trip_message(r)
            aid = LEDGER.record_send_attempt("hengan", rk, "sending", plate=r.get("车牌号") or "",
                                             group_name=r.get("服务平台") or "", message_preview=md) if LEDGER else 0
            try:
                # h1.12：把趟次行一并传给发送回调，由主服务按分群路由（恒安 → 恒安测试）选择目标群
                send_one(md, r)
            except Exception as exc:
                is_to = _is_timeout_error(exc)
                if LEDGER and aid:
                    LEDGER.update_send_attempt(aid, "uncertain" if is_to else "failed", str(exc))
                failed = str(exc) + ("（发送超时，结果不明，请对照企微群核对后再操作）" if is_to else "")
                log("send trip failed %s %s: %s" % (r.get("车牌号"), r.get("cp单号"), exc))
                break
            if LEDGER and aid:
                LEDGER.update_send_attempt(aid, "sent")
            when = now_str()
            with HISTORY_LOCK:
                h2 = load_history()
                mark_trip_sent(h2, r, when)
                _save_history(h2)
            hist = load_history()
            sent_keys.append(r["_key"])
            sent_count += 1
            if sent_count < len(targets):
                time.sleep(SEND_INTERVAL)
        annotate(state)
        res = {"ok": not failed, "sent": sent_count, "total": len(targets), "selectedKeys": sent_keys,
               "message": ("已发送 %d 趟恒安发运信息到企业微信群" % sent_count) if not failed else
                          ("已发送 %d/%d 趟后中断：%s（已发送的已记录，稍后重试只补发剩余趟）" % (
                              sent_count, len(targets), failed))}
        annotate(state)
        log("deliver trigger=%s sent=%d/%d failed=%s" % (trigger, sent_count, len(targets), failed))
        return res
    finally:
        OP_LOCK.release()


def deliver_personal(rows, target, trigger="console", custom_messages=None):
    """v3.54 把选定趟次发送到个人企业微信会话（机器人单聊）。
    与群发相互独立：不记录已发送、不保存 Excel、不改动状态。支持传入人工微调后的文案。"""
    send_personal = _CALLBACKS.get("send_personal")
    rows = list(rows or [])
    total = len(rows)
    if not send_personal:
        return {"ok": False, "personal": True, "channel": "personal", "sent": 0, "total": total,
                "target": target, "targetLabel": target, "message": "个人发送通道未就绪（服务未注册个人发送回调）"}
    sent, failed, label = 0, "", ""
    for r in rows:
        md = None
        if custom_messages and isinstance(custom_messages, dict):
            edited = custom_messages.get(r.get("_key"))
            if isinstance(edited, str) and edited.strip():
                md = edited.strip()
        if not md:
            md = build_trip_message(r)
        try:
            lb = send_personal(md, target)
            if lb:
                label = str(lb)
        except Exception as exc:
            failed = str(exc)
            log("personal send trip failed %s %s: %s" % (r.get("车牌号"), r.get("cp单号"), exc))
            break
        sent += 1
        if sent < total:
            time.sleep(SEND_INTERVAL)
    label = label or str(target or "")
    ok = not failed and sent == total and total > 0
    if ok:
        msg = "已把 %d 趟恒安发运信息发送到个人（%s）；不改动已发送状态、不保存 Excel，群推送/补发不受影响" % (total, label)
    elif failed:
        msg = "已发送 %d/%d 趟到个人（%s），失败：%s" % (sent, total, label, failed)
    else:
        msg = "没有可发送的恒安发运信息"
    annotate_only = {"ok": ok, "personal": True, "channel": "personal", "sent": sent, "total": total,
                     "target": str(target or ""), "targetLabel": label, "message": msg,
                     "selectedKeys": [r.get("_key") for r in rows[:sent]]}
    log("deliver personal trigger=%s sent=%d/%d target=%s failed=%s" % (trigger, sent, total, target, failed))
    return annotate_only


def _range_for_push(dp=None):
    """恒安定时推送固定查「当天」（日期锚点=发车/装车/计划装车日），跨天延迟装车的也会归到当天。"""
    t = datetime.date.today().strftime("%Y-%m-%d")
    return t, t


def run_scheduled_push(trigger="auto", slot=""):
    cfg = get_config()
    dp = cfg.get("dailyPush") or {}
    start, end = _range_for_push(dp)
    state = run_query(start, end, trigger=trigger)
    res = deliver(state, keys=None, trigger=trigger)
    if int(res.get("sent") or 0) > 0:
        push_save_after_send(state, res)
    state["wecom"] = res
    annotate(state)
    persist_state(state)
    RUNTIME["lastPushAt"] = now_str()
    RUNTIME["lastPushResult"] = {"at": RUNTIME["lastPushAt"], "trigger": trigger, "slot": slot,
                                 "sent": res.get("sent", 0), "message": res.get("message") or ""}
    if not res.get("ok"):
        log("scheduled push issue: %s" % (res.get("message") or ""))
    elif int(res.get("sent") or 0) == 0 and dp.get("notifyWhenEmpty") and _CALLBACKS.get("notify"):
        try:
            errs = state.get("errors") or []
            if errs:
                _CALLBACKS["notify"]("本轮数据不完整（恒安 %s）：%s" % (slot or "定时推送", "；".join(errs)))
            else:
                _CALLBACKS["notify"]("恒安业务：%s 没有可发送的新发运信息" % (slot or "定时推送"))
        except Exception as exc:
            log("notify empty failed: %s" % exc)
    return state, res


def scheduler_loop():
    """每天在配置的时间点（默认 14:00、22:00）各检查发送一次；错过时间点（重启/离线）自动补跑。"""
    if not runtime_env.is_live():
        log("scheduler disabled: " + runtime_env.TEST_MODE_MESSAGE)
        return
    while True:
        try:
            cfg = get_config()
            dp = cfg.get("dailyPush") or {}
            if dp.get("enabled"):
                now = datetime.datetime.now()
                today = now.strftime("%Y-%m-%d")
                hhmm = now.strftime("%H:%M")
                times = normalize_push_times(dp.get("times"))
                ps = load_push_state()
                runs = ps.get("runs") or {}
                done = list(runs.get(today) or [])
                due = due_push_slots_now(now, times, done)
                if due:
                    if OP_LOCK.acquire(blocking=False):
                        OP_LOCK.release()
                        runs = {today: sorted(set(done + due))}
                        ps["runs"] = runs
                        ps["lastSlot"] = due[-1]
                        ps["lastSlotAt"] = now.strftime("%Y-%m-%d %H:%M:%S")
                        save_push_state(ps)
                        try:
                            st, res = run_scheduled_push("daily-push-%s" % due[-1], slot=due[-1])
                            log("push slot=%s sent=%s %s" % (due[-1], res.get("sent"), res.get("message") or ""))
                        except BusyError:
                            # 正忙：撤销本次标记，下个轮询重试
                            if OP_LOCK.acquire(blocking=False):
                                OP_LOCK.release()
                                ps2 = load_push_state()
                                ps2["runs"] = {today: sorted(set(done))}
                                save_push_state(ps2)
                            log("push slot=%s skipped: busy" % due[-1])
                        except Exception as exc:
                            log("push slot=%s failed: %s" % (due[-1], exc))
        except Exception as exc:
            log("scheduler error: %s" % exc)
        time.sleep(15)

# ---------------- HTTP 接口 ----------------
def _keys_from(body):
    keys = body.get("keys")
    if keys is None:
        return None
    if isinstance(keys, str):
        keys = [keys]
    if not isinstance(keys, list):
        return []
    return [str(k).strip() for k in keys if str(k).strip()]


def handle_get(sub, query=None):
    sub = (sub or "state").strip("/") or "state"
    if sub == "state":
        st = read_state()
        st["config"] = public_config()
        if not st.get("empty"):
            ensure_derived(st)
            annotate(st)
            st["accounts"] = public_accounts(False)
            st["config"] = public_config()
            st["server"] = {"version": VERSION, "now": now_str(), "wecomConnected": bool(
                _CALLBACKS.get("wecom_connected") and _CALLBACKS["wecom_connected"]())}
        return 200, st
    if sub == "config":
        return 200, {"ok": True, "config": public_config(), "dir": local_export_dir()}
    if sub == "accounts":
        live = str((query or {}).get("check") or "") in ("1", "true", "yes")
        return 200, {"ok": True, "accounts": public_accounts(live)}
    return 404, {"ok": False, "message": "Not Found"}


def public_config():
    cfg = get_config()
    dp = dict(cfg.get("dailyPush") or {})
    dp["times"] = normalize_push_times(dp.get("times"))
    dp["timesWarning"] = push_times_warning(dp["times"])
    dp["latest"] = PUSH_LATEST
    return {"localExportDir": cfg.get("localExportDir") or DEFAULT_LOCAL_EXPORT_DIR,
            "dailyPush": dp}


def handle_post(sub, body):
    sub = (sub or "").strip("/")
    body = body or {}
    try:
        if sub == "query":
            start = str(body.get("start") or "").strip() or datetime.date.today().strftime("%Y-%m-%d")
            end = str(body.get("end") or "").strip() or start
            for d in (start, end):
                datetime.datetime.strptime(d, "%Y-%m-%d")
            if start > end:
                start, end = end, start
            # h1.17：按上方所选基地查询；bases 为空 / 未传 / 含全部基地 → 查全部三基地
            base_keys = normalize_base_keys(body.get("bases"))
            job_id = str(body.get("jobId") or "").strip() or None
            if not body.get("force"):
                cached = cached_state_for(start, end, base_keys=base_keys)
                if cached:
                    ensure_derived(cached)
                    annotate(cached)
                    cached["config"] = public_config()
                    if job_id:
                        PROGRESS.start("hengan", "查询恒安（命中缓存）", job_id=job_id)
                        PROGRESS.finish(job_id, ok=True, message="恒安命中最近缓存，共 %d 辆" % len(cached.get("summaryRows") or []))
                    return 200, cached
            try:
                state = run_query(start, end, trigger="console", base_keys=base_keys, job_id=job_id)
            except JobCancelledError as exc:
                if job_id:
                    PROGRESS.finish(job_id, ok=False, cancelled=True, message=str(exc))
                return 200, {"ok": False, "cancelled": True, "message": str(exc)}
            except Exception as exc:
                if job_id:
                    PROGRESS.finish(job_id, ok=False, message=str(exc))
                raise
            if job_id:
                complete = all(r["ok"] for r in state["results"])
                PROGRESS.finish(job_id, ok=complete, message="恒安%s · 本次更新 %d 辆" % (
                    "查询完成" if complete else "部分失败", state["refreshedCount"]))
            state["config"] = public_config()
            return 200, state
        if sub == "preview":
            st = read_state()
            if st.get("empty"):
                return 400, {"ok": False, "message": "请先查询恒安数据"}
            ensure_derived(st)
            annotate(st)
            keys = _keys_from(body)
            rows = [r for r in (st.get("summaryRows") or []) if r.get("_sendable") and not r.get("_held")]
            if keys is not None:
                ks = set(keys)
                targets = [r for r in rows if r.get("_key") in ks]
            else:
                targets = [r for r in rows if not r.get("_sent")]
            msgs = [{"key": r["_key"], "plate": r.get("车牌号") or "", "base": r.get("服务平台") or "",
                     "text": build_trip_message(r)} for r in targets]
            return 200, {"ok": True, "messages": msgs}
        if sub == "send":
            keys = _keys_from(body)
            if not keys:
                return 400, {"ok": False, "message": "请先勾选要发送到群的恒安发运信息"}
            st = read_state()
            if st.get("empty"):
                return 400, {"ok": False, "message": "请先查询恒安数据"}
            ensure_derived(st)
            annotate(st)
            cm = body.get("customMessages") if isinstance(body.get("customMessages"), dict) else None
            res = deliver(st, keys=keys, trigger="console", custom_messages=cm)
            push_save_after_send(st, res)
            st["wecom"] = res
            annotate(st)
            persist_state(st)
            st["accounts"] = public_accounts(False)
            st["config"] = public_config()
            return (200 if res.get("ok") else 502), {"ok": bool(res.get("ok")), "wecom": res, "state": st,
                                                      "message": res.get("message") or ""}
        if sub == "send-personal":
            # v3.54：发送选中到个人（机器人单聊）；不改已发送记录、不存 Excel
            keys = _keys_from(body)
            if not keys:
                return 400, {"ok": False, "message": "请先勾选要发送到个人的恒安发运信息"}
            target = str(body.get("target") or "").strip()
            if not target:
                return 400, {"ok": False, "message": "缺少个人发送目标"}
            st = read_state()
            if st.get("empty"):
                return 400, {"ok": False, "message": "请先查询恒安数据"}
            ensure_derived(st)
            annotate(st)
            ks = set(keys)
            rows = [r for r in (st.get("summaryRows") or [])
                    if r.get("_sendable") and not r.get("_held") and r.get("_key") in ks]
            if not rows:
                return 400, {"ok": False, "message": "没有选中可发送的恒安发运信息（未发车 / 未到发送时间 / 扣留的趟不能发送）"}
            res = deliver_personal(rows, target, trigger="console")
            return (200 if res.get("ok") else 502), {"ok": bool(res.get("ok")), "wecom": res,
                                                     "message": res.get("message") or ""}
        if sub == "config":
            patch = {}
            if "localExportDir" in body:
                patch["localExportDir"] = str(body.get("localExportDir") or "").strip()
            old_enabled = bool((get_config().get("dailyPush") or {}).get("enabled"))
            if isinstance(body.get("dailyPush"), dict):
                dp = dict(body.get("dailyPush") or {})
                allowed = {}
                if "enabled" in dp:
                    allowed["enabled"] = bool(dp.get("enabled"))
                if "notifyWhenEmpty" in dp:
                    allowed["notifyWhenEmpty"] = bool(dp.get("notifyWhenEmpty"))
                if "times" in dp:
                    allowed["times"] = check_push_times(dp.get("times"))
                patch["dailyPush"] = allowed
            save_config_patch(patch)
            # 从关闭 → 打开时：今天已经过去的时间点记为已完成，避免一开启就立刻往群里补发；下一时间点自动生效
            new_dp = get_config().get("dailyPush") or {}
            if new_dp.get("enabled") and not old_enabled:
                now = datetime.datetime.now()
                today = now.strftime("%Y-%m-%d")
                hhmm = now.strftime("%H:%M")
                passed = [t for t in normalize_push_times(new_dp.get("times")) if t <= hhmm]
                ps = load_push_state()
                cur = set((ps.get("runs") or {}).get(today) or [])
                cur.update(passed)
                ps["runs"] = {today: sorted(cur)}
                save_push_state(ps)
            return 200, {"ok": True, "config": public_config(), "message": "设置已保存"}
        if sub == "accounts/check":
            return 200, {"ok": True, "accounts": public_accounts(True)}
        if sub == "accounts/login":
            key = str(body.get("account") or body.get("key") or "").strip()
            msg = HA.start_login(key, log_fn=log)
            return 200, {"ok": True, "message": msg, "accounts": HA.public_accounts()}
        if sub == "accounts/check-one":
            key = str(body.get("account") or body.get("key") or "").strip()
            data = HA.load_accounts()
            acc = HA.find_acc(data, key)
            if not acc:
                return 404, {"ok": False, "message": "未找到恒安基地账号：%s" % key}
            r = HA.check_account(acc)
            HA.save_accounts(data)
            return 200, {"ok": r.get("status") == "online", "result": r, "accounts": HA.public_accounts()}
        return 404, {"ok": False, "message": "Not Found"}
    except BusyError as exc:
        return 409, {"ok": False, "message": str(exc)}
    except HenganError as exc:
        return 502, {"ok": False, "message": str(exc)}
    except ValueError as exc:
        return 400, {"ok": False, "message": str(exc) if sub == "config" else "参数错误：%s" % exc}
    except Exception as exc:
        log("handle_post %s error: %s" % (sub, exc))
        return 500, {"ok": False, "message": "恒安接口错误：%s" % exc}


# ---------------- 启动 ----------------
def start(send_one=None, notify_markdown=None, log=None, wecom_connected=None, send_personal=None):
    load_config()
    if send_one:
        _CALLBACKS["send_one"] = send_one
    if send_personal:
        _CALLBACKS["send_personal"] = send_personal
    if notify_markdown:
        _CALLBACKS["notify"] = notify_markdown
    if log:
        _CALLBACKS["log"] = log
    if wecom_connected:
        _CALLBACKS["wecom_connected"] = wecom_connected
    threading.Thread(target=scheduler_loop, name="HenganScheduler", daemon=True).start()
    log("hengan console v%s started" % VERSION)
