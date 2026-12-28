# -*- coding: utf-8 -*-
"""敏思达（康佳 / 新飞）：取数、整理、去重发送、Excel 归档和页面接口。

两个账号各取各的，存下来的每一行仍是一个账号的一张配载单；康佳和新飞同车的合并、
待发计划按目的地整理都在 konka_units.py 里做，这样单独更新一个账号也不会拆散同一车。

- rows：归属日期在查询范围内的配载单；nearRows：范围外但合车时要用到的；plans：还没排车的运单。
- 有「装车完成时间」→ 已发车。新飞的单一直停在待提货，没有这个时间，要借同车康佳单，或由人工确认。
- 数量先用订单明细报表里的实际装车量；整张配载单都没有装车记录时才用开单量。已取消的订单行不算。
"""
import datetime
import json
import os
import re
import tempfile
import threading
import time

import runtime_env
import excel_exporter
import konka_accounts as KA
import konka_units
from ledger_db import LedgerCorruptError
from query_scope import merge_scopes

BASE_DIR = runtime_env.BASE_DIR
STATE_PATH = os.path.join(runtime_env.CACHE_DIR, "konka", "state.json")
HISTORY_PATH = os.path.join(runtime_env.CACHE_DIR, "konka", "sent_history.json")
CONFIRM_PATH = os.path.join(runtime_env.CACHE_DIR, "konka", "departed.json")   # 纯新飞车的人工确认发车
SEND_INTERVAL = 3.0

LOOKBACK_DAYS = 7      # 接口只能按创建时间查；见过创建约 4 天后才发车的单，所以往前多取 7 天再按归属日期筛
MERGE_DAYS = 2         # 康佳可能比新飞晚一天建单，往后多取两天才能合成同一车
PLAN_LOOKBACK_DAYS = 45   # 待发计划看近 45 天建的运单；近 5 个月的真实数据里最久的一张等了 15 天
PLAN_CODES = {"212001", "212002"}   # 待配载、已配载
MAX_RANGE_DAYS = 60
CANCELLED_CODES = {"212012"}
CATEGORIES = ("冰箱", "洗衣机", "冷柜", "冰柜", "空调", "电视", "彩电", "洗碗机", "热水器")
# 很多订单行不写品类，再看描述里的其他说法和机型开头。开头和品类的对应用 2026-08 至 12 月写了品类的订单行核对过
CATEGORY_WORDS = (("滚筒", "洗衣机"), ("全自动", "洗衣机"), ("冷藏", "冰箱"))
CATEGORY_MODELS = (("BCD", "冰箱"), ("BC", "冰箱"), ("AR", "冰箱"), ("XC", "冰箱"), ("XPB", "洗衣机"), ("XQB", "洗衣机"), ("XQG", "洗衣机"),
                   ("KGY", "洗衣机"), ("KGZ", "洗衣机"), ("KHY", "洗衣机"), ("KHZ", "洗衣机"), ("KB", "洗衣机"), ("KFR", "空调"),
                   ("BG", "冷柜"), ("BD", "冷柜"), ("KL", "冷柜"),
                   ("5GW", "冰箱"), ("4GW", "冰箱"), ("40J5", "冰箱"), ("46JW", "冰箱"), ("50JW", "冰箱"))
NO_CATEGORY = "未注明"

QUERY_LOCK = threading.Lock()
_CONFIRM_LOCK = threading.Lock()
HISTORY_LOCK = threading.Lock()
SEND_LOCK = threading.Lock()
LEDGER = None
_LOG = [lambda m: None]
_CALLBACKS = {"send_one": None, "send_personal": None, "export_dir": None}


def set_ledger(ledger):
    global LEDGER
    LEDGER = ledger


def _is_timeout_error(exc):
    if isinstance(exc, TimeoutError):
        return True
    s = str(exc or "").lower()
    return ("timeout" in s) or ("timed out" in s) or ("超时" in s)


def load_history():
    if LEDGER is not None:
        rows = LEDGER.load_namespace("konka", mirror_json_path=HISTORY_PATH, mirror_root_key="rows")
        return {"rows": rows, "updatedAt": ""}
    if not os.path.exists(HISTORY_PATH):
        return {"rows": {}, "updatedAt": ""}
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            hist = json.load(f) or {}
    except Exception as exc:
        raise LedgerCorruptError("敏思达发送记录文件已损坏：%s" % exc)
    if not isinstance(hist, dict) or not isinstance(hist.get("rows"), dict):
        raise LedgerCorruptError("敏思达发送记录文件格式异常")
    return hist


def _save_history(hist):
    hist["updatedAt"] = KA.now_str()
    if LEDGER is not None:
        LEDGER.save_namespace("konka", hist.get("rows") or {},
                              mirror_json_path=HISTORY_PATH, mirror_root_key="rows",
                              extra_json={"updatedAt": hist["updatedAt"]}, backup=True)
        return
    os.makedirs(os.path.dirname(HISTORY_PATH), exist_ok=True)
    tmp = HISTORY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=1)
    os.replace(tmp, HISTORY_PATH)


def mark_unit_sent(hist, keys, when, extra=None):
    rows = hist.setdefault("rows", {})
    for k in keys or []:
        if not k:
            continue
        cur = dict(rows.get(k) or {})
        cur["sentAt"] = cur.get("sentAt") or when
        cur["lastSentAt"] = when
        cur["sendCount"] = int(cur.get("sendCount") or 0) + 1
        if extra:
            for ek, ev in extra.items():
                if ev is not None:
                    cur[ek] = ev
        rows[k] = cur


def clean(v):
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def uniq(values):
    return list(dict.fromkeys(v for v in values if v))


def category(item):
    text = "%s %s" % (clean(item.get("remark")), clean(item.get("mateName")))
    model = clean(item.get("mateCode")).upper()
    return next((c for c in CATEGORIES if c in text), "") \
        or next((c for p, c in CATEGORY_MODELS if model.startswith(p)), "") \
        or next((c for w, c in CATEGORY_WORDS if w in text), NO_CATEGORY)


def cancelled(item):
    """已作废、已取消的订单行还留在报表里，数量也还在，但平台的运单合计已经不含它。"""
    return "作废" in clean(item.get("billStateName")) or "取消" in clean(item.get("alloStateName"))


def region_of(w):
    return "".join(clean(w.get(k)) for k in ("receiverProvince", "receiverCity", "receiverDistrict"))


def address_of(w):
    region, detail = region_of(w), clean(w.get("receiverDetAddress"))
    return detail if detail.startswith(clean(w.get("receiverProvince")) or "\0") else region + detail


def build_customers(waybills):
    """一车多张运单，每张运单一个收货地址；同一客户同一地址合并。"""
    merged = {}
    for w in waybills:
        merged.setdefault((clean(w.get("saleCustName")) or clean(w.get("receiverName")), address_of(w)), []).append(clean(w.get("number")))
    return [{"客户": name, "地址": addr, "运单号": uniq(nos)} for (name, addr), nos in merged.items()]


def load_summary(items):
    """订单明细报表里的实际装车情况。没有装车记录时返回 None。"""
    loaded = [i for i in items if clean(i.get("pickUpTime"))]
    if not loaded:
        return None
    return {"台数": round(sum(num(i.get("saleNumber")) for i in loaded), 4),
            "体积": round(sum(num(i.get("actualVolume")) for i in loaded), 4),
            "时间": max(clean(i.get("pickUpTime")) for i in loaded)}


def loaded_weight(items):
    """报表只有开单重量，按实装台数折算，单位千克。"""
    return sum(num(i.get("weight")) * num(i.get("saleNumber")) / num(i.get("quantity"))
               for i in items if clean(i.get("pickUpTime")) and num(i.get("quantity")))


def build_lines(waybills, items, has_load):
    """一张配载单下的每张运单。整张配载单都没有装车记录才用开单量；有记录时，没装的运单按 0 算。"""
    out = []
    for w in waybills:
        no = clean(w.get("number"))
        mine = items if len(waybills) == 1 else [i for i in items if clean(i.get("waybillNoticeNumber")) == no]
        got = load_summary(mine)
        plan = {"台数": num(w.get("quantity")), "体积": num(w.get("squareQuantity"))}
        use = got or ({"台数": 0, "体积": 0} if has_load else plan)
        full = abs(use["台数"] - plan["台数"]) < 0.005
        out.append({
            "运单号": no, "平台状态": clean(w.get("waybillNoticeStateName")), "区域": region_of(w),
            "客户": clean(w.get("saleCustName")) or clean(w.get("receiverName")), "地址": address_of(w),
            "台数": round(use["台数"], 4), "体积": round(use["体积"], 4), "重量": round((num(w.get("weight")) if full else loaded_weight(mine)) / 1000.0, 3),
            "开单台数": plan["台数"], "开单体积": plan["体积"], "依据": "实装" if got else "未装" if has_load else "开单",
            "品类": uniq(category(i) for i in mine),
        })
    return out


def build_row(acc, transport, waybills, all_items):
    planned = num(transport.get("totalNumber"))
    items = [i for i in all_items if not cancelled(i)]
    loaded = load_summary(items)
    departed = clean(transport.get("deliveryCompletionTime"))
    if departed:
        stage, note = "departed", ""
    else:
        stage = "confirm"
        if not loaded:
            note = "没有发车时间，也没有装车记录"
        elif loaded["台数"] < planned:
            note = "没有发车时间；少装：计划 %g 台，已装 %g 台" % (planned, loaded["台数"])
        else:
            note = "没有发车时间；已装齐"
    if not waybills:
        note = "；".join(filter(None, [note, "没有找到对应的运单，缺客户和地址"]))
    anchor = departed or (loaded or {}).get("时间") or clean(transport.get("createTime"))
    use = loaded or {"台数": planned, "体积": num(transport.get("totalVolume"))}
    weight = loaded_weight(items) if loaded and abs(loaded["台数"] - planned) >= 0.005 else num(transport.get("totalWeight"))
    missing = [i for i in items if not clean(i.get("pickUpTime"))]
    return {
        "_key": "%s|%s" % (acc["key"], clean(transport.get("number"))), "_account": acc["key"],
        "_stage": stage, "_note": note, "_day": anchor[:10],
        "_created": clean(transport.get("createTime")), "_departed": departed,
        "_loads": uniq(sorted(clean(i.get("pickUpTime")) for i in items)), "_regions": uniq(region_of(w) for w in waybills),
        "_warehouses": uniq([clean(transport.get("deliWarehouseName"))] + [clean(i.get("deliWarehouseName")) for i in items]),
        "_cancelled": len(all_items) - len(items), "_lines": build_lines(waybills, items, bool(loaded)),
        "账号": acc["name"], "发车时间": departed[:16], "装车时间": ((loaded or {}).get("时间") or "")[:16],
        "建单时间": clean(transport.get("createTime"))[:16], "系统状态": clean(transport.get("tranStateName")),
        "车牌号": clean(transport.get("licensePlate")), "换车前车牌": clean(transport.get("beforeLicensePlate")),
        "司机名字": clean(transport.get("driverName")), "电话": clean(transport.get("mobilePhone")),
        "台数": round(use["台数"], 4), "体积": round(use["体积"], 4),
        "计划台数": round(planned, 4), "计划体积": round(num(transport.get("totalVolume")), 4),
        "数量依据": "暂用开单" if not loaded else "部分实装" if missing else "全部实装",
        "重量": round(weight / 1000.0, 3),
        "品类": uniq(category(i) for i in items),
        "发货仓库": clean(transport.get("deliWarehouseName")), "承运商": clean(transport.get("supplierName")),
        "发货城市": next((clean(w.get("deliveryCity")) for w in waybills if clean(w.get("deliveryCity"))), ""),
        "单号": clean(transport.get("number")), "客户": build_customers(waybills),
    }


def build_plan(acc, w, all_items):
    """一张还没排车的运单。有订单行就按没取消的订单行合计，全部取消的运单不算计划。"""
    items = [i for i in all_items if not cancelled(i)]
    if all_items and not items:
        return None
    total = lambda field, key: sum(num(i.get(field)) for i in items) if items else num(w.get(key))
    return {
        "_key": "plan|%s|%s" % (acc["key"], clean(w.get("number"))), "_account": acc["key"], "账号": acc["name"],
        "运单号": clean(w.get("number")), "平台状态": clean(w.get("waybillNoticeStateName")), "建单时间": clean(w.get("createTime")),
        "计划日期": min((clean(i.get("intoCarDate"))[:10] for i in items if clean(i.get("intoCarDate"))), default=""),
        "区域": region_of(w), "客户": clean(w.get("saleCustName")) or clean(w.get("receiverName")), "地址": address_of(w),
        "发货城市": clean(w.get("deliveryCity")), "_warehouses": uniq([clean(i.get("deliWarehouseName")) for i in items] or [clean(w.get("deliveryWare"))]),
        "台数": round(total("quantity", "quantity"), 4), "体积": round(total("squareQuantity", "squareQuantity"), 4),
        "重量": round(total("weight", "weight") / 1000.0, 3), "品类": uniq(category(i) for i in items) or [NO_CATEGORY],
        "_cancelled": len(all_items) - len(items),
        "_orders": [{"订单号": clean(i.get("billCode")), "交货单号": clean(i.get("deliveryBillCode")), "品类": category(i), "机型": clean(i.get("mateCode")),
                     "描述": clean(i.get("remark")) or clean(i.get("mateName")), "台数": num(i.get("quantity")), "体积": num(i.get("squareQuantity")),
                     "重量": round(num(i.get("weight")) / 1000.0, 4), "仓库": clean(i.get("deliWarehouseName")), "计划日期": clean(i.get("intoCarDate"))[:10]} for i in items],
    }


def shift(day, days):
    return (datetime.datetime.strptime(day, "%Y-%m-%d") + datetime.timedelta(days=days)).strftime("%Y-%m-%d")


def fetch_account(key, start, end, job_id=None, pct_base=10, pct_span=40):
    """取一个账号的数据，返回（配载单行，待发计划）。三个列表缺一不可：任何一个失败，这个账号就整体报错，不展示残缺结果。"""
    acc = KA.load_account(key)
    if not acc.get("headers"):
        raise KA.LoginExpired("还没有登录")
    today = KA.today()
    last = shift(end, MERGE_DAYS)
    # 运单和订单比配载单建得早；待发计划不受所选日期限制，一直看到今天
    bills = (min(shift(start, -LOOKBACK_DAYS * 2), shift(today, -PLAN_LOOKBACK_DAYS)), max(last, today))
    KA.PROGRESS.check_cancelled(job_id)
    KA.PROGRESS.emit(job_id, "%s · 正在获取运输单…" % acc["name"], pct=pct_base)
    transports = KA.query_all(acc, KA.API_TRANSPORT, KA.query_body(acc, shift(start, -LOOKBACK_DAYS), last), job_id=job_id, stage_label="运输单")
    KA.PROGRESS.emit(job_id, "%s · 运输单 %d 车，正在获取运单…" % (acc["name"], len(transports)), pct=pct_base + int(pct_span * 0.35))
    waybills = KA.query_all(acc, KA.API_WAYBILL, KA.query_body(acc, *bills, prefix=""), job_id=job_id, stage_label="运单")
    KA.PROGRESS.emit(job_id, "%s · 正在获取订单明细报表…" % acc["name"], pct=pct_base + int(pct_span * 0.7))
    by_car, by_bill, bill_items = {}, {}, {}
    for i in KA.query_all(acc, KA.API_ORDER_ITEMS, KA.query_body(acc, *bills, prefix=""), job_id=job_id, stage_label="明细报表"):
        by_car.setdefault(clean(i.get("allocateNumber")), []).append(i)
        bill_items.setdefault(clean(i.get("waybillNoticeNumber")), []).append(i)
    for w in waybills:
        by_bill.setdefault(clean(w.get("allocateNumber")), []).append(w)
    rows, cars = [], {clean(t.get("number")) for t in transports}
    for t in transports:
        if clean(t.get("tranStateCode")) in CANCELLED_CODES:
            continue
        no = clean(t.get("number"))
        rows.append(build_row(acc, t, [w for w in by_bill.get(no) or [] if clean(w.get("waybillNoticeStateCode")) not in CANCELLED_CODES], by_car.get(no) or []))
    plans = [build_plan(acc, w, bill_items.get(clean(w.get("number"))) or []) for w in waybills
             if clean(w.get("waybillNoticeStateCode")) in PLAN_CODES and (clean(w.get("allocateNumber")) or None) not in cars]
    plans = [p for p in plans if p]
    KA.PROGRESS.emit(
        job_id,
        "%s · 取回 %d 车，落在 %s ~ %s 共 %d 辆；待发计划 %d 张运单"
        % (acc["name"], len(transports), start, end, sum(1 for r in rows if start <= r["_day"] <= end), len(plans)),
        pct=pct_base + pct_span,
    )
    return rows, plans


SETS = ("rows", "nearRows", "plans")


def split(state, everything):
    out = dict(state)
    for name in SETS:
        out[name] = [{k: v for k, v in r.items() if k != "_set"} for r in everything if r["_set"] == name]
    out["rows"].sort(key=lambda r: (r["发车时间"] or r["装车时间"] or r["建单时间"], r["_key"]), reverse=True)
    return out


def run_query(start, end, keys, job_id=None):
    if not QUERY_LOCK.acquire(blocking=False):
        raise KA.KonkaError("正在查询，请稍等")
    if job_id:
        KA.PROGRESS.start("konka", "正在获取敏思达（%s ~ %s）" % (start, end), job_id=job_id)
    try:
        everything, results = [], []
        active_specs = [s for s in KA.ACCOUNTS if s["key"] in keys]
        span = int(84 / max(1, len(active_specs)))
        for idx_s, spec in enumerate(active_specs):
            KA.PROGRESS.check_cancelled(job_id)
            key = spec["key"]
            try:
                cars, plans = fetch_account(key, start, end, job_id=job_id, pct_base=10 + idx_s * span, pct_span=span)
                got = [r for r in cars if start <= r["_day"] <= end]
                everything += [dict(r, _set="rows" if start <= r["_day"] <= end else "nearRows") for r in cars] + [dict(p, _set="plans") for p in plans]
                results.append({"key": key, "name": spec["name"], "ok": True, "count": len(got), "message": ""})
                KA.update_account(key, status="online", lastMsg="", lastOkAt=KA.now_str())
            except KA.JobCancelledError:
                raise
            except KA.LoginExpired as exc:
                results.append({"key": key, "name": spec["name"], "ok": False, "count": 0, "message": str(exc)})
                KA.PROGRESS.emit(job_id, "%s · 登录已过期：%s" % (spec["name"], exc))
                if KA.load_account(key).get("headers"):
                    KA.update_account(key, status="expired", lastMsg=str(exc))
            except Exception as exc:
                results.append({"key": key, "name": spec["name"], "ok": False, "count": 0, "message": "获取失败：%s" % exc})
                KA.PROGRESS.emit(job_id, "%s · 获取失败：%s" % (spec["name"], exc))
                KA.update_account(key, lastMsg=str(exc))
        state = split({"ok": True, "empty": False, "start": start, "end": end, "queriedAt": KA.now_str(),
                       "results": results, "complete": all(r["ok"] for r in results)}, everything)
        KA.PROGRESS.check_cancelled(job_id)
        old = read_state()
        if any(r["ok"] for r in results) or (old.get("start"), old.get("end")) == (start, end):
            before = dict(old, _all=[dict(r, _set=name) for name in SETS for r in old.get(name) or []])
            merged, _ = merge_scopes(before, dict(state, _all=everything), results, "_all", "_account", "queriedAt",
                                     [s["key"] for s in KA.ACCOUNTS])
            merged = split(merged, merged.pop("_all"))
            merged["refreshedCount"] = len(state["rows"])
            merged["results"] = merged["scopeResults"]
            merged["complete"] = merged["coverageComplete"]
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False)
            KA.PROGRESS.check_cancelled(job_id)
            os.replace(tmp, STATE_PATH)
        summary = "；".join("%s %s" % (r["name"], r["count"] if r["ok"] else r["message"]) for r in results)
        _LOG[0]("konka query %s~%s %s" % (start, end, summary))
        if job_id:
            KA.PROGRESS.finish(job_id, ok=state["complete"], message="敏思达获取结果：%s" % summary)
        # 本次响应只报实际取得的数据，GET state 读同日期合并视图。
        return state
    except KA.JobCancelledError as exc:
        if job_id:
            KA.PROGRESS.finish(job_id, ok=False, cancelled=True, message=str(exc))
        raise
    except Exception as exc:
        if job_id:
            KA.PROGRESS.finish(job_id, ok=False, message=str(exc))
        raise
    finally:
        QUERY_LOCK.release()


def read_state():
    if not os.path.isfile(STATE_PATH):
        return {"ok": True, "empty": True}
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        state = json.load(f)
    # v5.0 以前存的结果没有运单明细和待发计划，合不了车，要重新获取
    return state if "plans" in state else {"ok": True, "empty": True}


# ---------------- 纯新飞车的人工确认发车 ----------------
def read_confirmed():
    """{配载单键: 确认时间}。只记在本机，不写回敏思达。"""
    if not os.path.isfile(CONFIRM_PATH):
        return {}
    try:
        with open(CONFIRM_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except ValueError:
        return {}      # 读不出来就当没确认过，车会回到「待确认发车」


def confirm_departed(key, on):
    state = read_state()
    hist = {}
    try:
        hist = load_history().get("rows") or {}
    except Exception:
        pass
    unc = {u.get("unit_key") for u in LEDGER.list_uncertain_attempts("konka")} if LEDGER is not None else set()
    unit = next((u for u in konka_units.records(state, read_confirmed(), history=hist, uncertain=unc) if u["keys"] == [key]), None)
    ok_state = bool(unit) and ((unit["code"] == "confirm") if on else (unit["manualDeparted"] and unit["code"] in ("ready", "signed")))
    if not ok_state:
        raise KA.KonkaError("这辆车的状态已经变了，请刷新后再确认")
    with _CONFIRM_LOCK:
        data = read_confirmed()
        if on:
            data[key] = KA.now_str()
        else:
            data.pop(key, None)
        os.makedirs(os.path.dirname(CONFIRM_PATH), exist_ok=True)
        tmp = CONFIRM_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, CONFIRM_PATH)
    return "已确认发车" if on else "已撤销确认"


# ---------------- 群发 / 发给个人 / 归档 Excel ----------------

def _export_dir():
    fn = _CALLBACKS.get("export_dir")
    if callable(fn):
        d = fn()
        if d:
            return d
    return os.path.join(runtime_env.EXPORT_DIR, "康佳新飞")


def _select_units(state, keys, route_fn=None, hist_rows=None, uncertain=None):
    all_units = konka_units.records(state, read_confirmed(), route=route_fn, history=hist_rows, uncertain=uncertain)
    if keys is None:
        return [u for u in all_units if u["code"] == "ready" and u["canSend"]]
    want = [str(k).strip() for k in keys if str(k).strip()]
    want_set = set(want)
    chosen = [u for u in all_units if want_set & set(u["keys"])]
    if not chosen or {k for u in chosen for k in u["keys"]} != want_set:
        raise KA.KonkaError("部分车辆已变化或未选中整车，请刷新后重选")
    if any(not u["canSend"] or u["stale"] for u in chosen):
        raise KA.KonkaError("包含不可发送的敏思达车辆（未发车、已签收不补发或结果不明），请刷新后重选")
    return chosen


def deliver(state, keys=None, trigger="console", custom_messages=None, route_fn=None):
    """发送敏思达发运记录到企业微信群。keys=None 发送全部可发新车；keys=[...] 按勾选整车发送。"""
    if not SEND_LOCK.acquire(blocking=False):
        return {"ok": False, "sent": 0, "message": "敏思达正在发送中，请稍后再试"}
    try:
        send_one = _CALLBACKS.get("send_one")
        if not send_one:
            return {"ok": False, "sent": 0, "message": "敏思达发送通道未就绪"}
        try:
            if LEDGER is not None:
                LEDGER.ensure_writable([("konka", HISTORY_PATH, "rows")])
            hist = load_history()
        except Exception as exc:
            return {"ok": False, "sent": 0, "ledgerCorrupt": True, "message": "已停止发送：%s" % exc}
        unc = {u.get("unit_key") for u in LEDGER.list_uncertain_attempts("konka")} if LEDGER else set()
        try:
            targets = _select_units(state, keys, route_fn=route_fn, hist_rows=hist.get("rows"), uncertain=unc)
        except KA.KonkaError as exc:
            return {"ok": False, "sent": 0, "message": str(exc)}
        if not targets:
            return {"ok": True, "sent": 0, "skipped": True, "selectedKeys": [],
                    "message": "没有可发送的敏思达发运记录"}
        cm = custom_messages if isinstance(custom_messages, dict) else {}
        sent_keys, sent_units, sent_count, failed = [], [], 0, ""
        for u in targets:
            pk = u["keys"][0]
            edited = cm.get(pk) or cm.get("konka::" + pk)
            md = edited.strip() if isinstance(edited, str) and edited.strip() else (u.get("message") or "")
            aid = LEDGER.record_send_attempt("konka", pk, "sending", plate=u.get("plate") or "",
                                             group_name=(u.get("group") or {}).get("name") or "",
                                             message_preview=md) if LEDGER else 0
            try:
                send_one(md, u)
            except Exception as exc:
                is_to = _is_timeout_error(exc)
                if LEDGER and aid:
                    LEDGER.update_send_attempt(aid, "uncertain" if is_to else "failed", str(exc))
                failed = str(exc) + ("（发送超时，结果不明，请对照企微群核对后再操作）" if is_to else "")
                _LOG[0]("konka send failed %s %s: %s" % (u.get("plate"), pk, exc))
                break
            if LEDGER and aid:
                LEDGER.update_send_attempt(aid, "sent")
            when = KA.now_str()
            with HISTORY_LOCK:
                h2 = load_history()
                mark_unit_sent(h2, u["keys"], when, {"plate": u.get("plate") or "", "driver": u.get("driver") or ""})
                _save_history(h2)
            sent_keys.extend(u["keys"])
            sent_units.append(u)
            sent_count += 1
            if sent_count < len(targets) and SEND_INTERVAL > 0:
                time.sleep(SEND_INTERVAL)
        res = {
            "ok": not failed,
            "sent": sent_count,
            "total": len(targets),
            "selectedKeys": sent_keys,
            "sentUnits": sent_units,
            "message": ("已发送 %d 车敏思达发运记录到企业微信群" % sent_count) if not failed else
                       ("已发送 %d/%d 车后中断：%s（已发送的已记录，稍后重试只补发剩余车辆）" % (sent_count, len(targets), failed)),
        }
        _LOG[0]("konka deliver trigger=%s sent=%d/%d failed=%s" % (trigger, sent_count, len(targets), failed))
        return res
    finally:
        SEND_LOCK.release()


def deliver_personal(units, target, trigger="console", custom_messages=None):
    """把选定敏思达车辆发送到个人企业微信会话（不记已发送、不保存 Excel）。"""
    send_personal = _CALLBACKS.get("send_personal")
    units = list(units or [])
    total = len(units)
    if not send_personal:
        return {"ok": False, "personal": True, "channel": "personal", "sent": 0, "total": total,
                "target": target, "targetLabel": target, "message": "个人发送通道未就绪"}
    cm = custom_messages if isinstance(custom_messages, dict) else {}
    sent, failed, label = 0, "", ""
    for u in units:
        pk = u["keys"][0]
        edited = cm.get(pk) or cm.get("konka::" + pk)
        md = edited.strip() if isinstance(edited, str) and edited.strip() else (u.get("message") or "")
        try:
            lb = send_personal(md, target)
            if lb:
                label = str(lb)
        except Exception as exc:
            failed = str(exc)
            _LOG[0]("konka personal send failed %s %s: %s" % (u.get("plate"), pk, exc))
            break
        sent += 1
        if sent < total and SEND_INTERVAL > 0:
            time.sleep(SEND_INTERVAL)
    label = label or str(target or "")
    ok = not failed and sent == total and total > 0
    msg = ("已把 %d 车敏思达发运记录发送到个人（%s）；不改动已发送状态、不保存 Excel" % (total, label)) if ok else (
          ("已发送 %d/%d 车到个人（%s），失败：%s" % (sent, total, label, failed)) if failed else "没有可发送的敏思达发运记录")
    _LOG[0]("konka deliver personal trigger=%s sent=%d/%d target=%s failed=%s" % (trigger, sent, total, target, failed))
    return {"ok": ok, "personal": True, "channel": "personal", "sent": sent, "total": total,
            "target": str(target or ""), "targetLabel": label, "message": msg,
            "selectedKeys": [k for u in units[:sent] for k in u["keys"]]}


def push_save_after_send(state, res, route_fn=None):
    """群发成功后，把本次实际发出的敏思达车辆归档保存一份本地 Excel 并登记到操作记录。"""
    sent_units = res.get("sentUnits") or []
    if not sent_units or int(res.get("sent") or 0) <= 0:
        return None
    directory = _export_dir()
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = "敏思达_发运记录_%s.xlsx" % stamp
    path = os.path.join(directory, filename)
    if os.path.exists(path):
        filename = "敏思达_发运记录_%s_%d.xlsx" % (stamp, int(time.time() * 1000) % 1000)
        path = os.path.join(directory, filename)
    sheets = konka_units.record_sheets(sent_units)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    os.close(fd)
    try:
        excel_exporter.write_sheets(tmp, sheets)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    summary = "群发归档 %d 车 / %d 张运单" % (len(sent_units), len(sheets[1][2]))
    if LEDGER is not None:
        LEDGER.record_export("konka", path, "", len(sent_units), summary)
    saved = {"ok": True, "path": path, "fileName": filename, "count": len(sent_units), "message": summary}
    res["local"] = saved
    return saved


# ---------------- 页面接口 ----------------
def handle_get(sub):
    if sub == "state":
        # 整理好的车和计划在 /api/v2/overview 的 units.konka 里，这里只给页面要用的查询信息
        state = read_state()
        return 200, dict({k: v for k, v in state.items() if k not in ("nearRows", "plans")}, accounts=KA.public_accounts())
    if sub == "accounts":
        return 200, {"ok": True, "accounts": KA.public_accounts()}
    return 404, {"ok": False, "message": "Not Found"}


def handle_post(sub, body):
    known = [a["key"] for a in KA.ACCOUNTS]
    try:
        if sub == "login":
            return 200, {"ok": True, "message": KA.start_login(str(body.get("account") or ""), _LOG[0]),
                         "accounts": KA.public_accounts()}
        if sub == "confirm":
            return 200, {"ok": True, "message": confirm_departed(str(body.get("key") or ""), body.get("departed") is not False)}
        if sub == "query":
            start, end = str(body.get("start") or KA.today()), str(body.get("end") or KA.today())
            days = (datetime.datetime.strptime(end, "%Y-%m-%d") - datetime.datetime.strptime(start, "%Y-%m-%d")).days
            if not 0 <= days <= MAX_RANGE_DAYS:
                return 400, {"ok": False, "message": "日期范围要在 %d 天以内，开始不能晚于结束" % MAX_RANGE_DAYS}
            keys = body.get("accounts") or known
            if not isinstance(keys, list) or not all(k in known for k in keys):
                return 400, {"ok": False, "message": "所选账号无效"}
            job_id = str(body.get("jobId") or "").strip() or None
            return 200, dict(run_query(start, end, keys, job_id=job_id), accounts=KA.public_accounts())
        return 404, {"ok": False, "message": "Not Found"}
    except KA.JobCancelledError as exc:
        return 200, {"ok": False, "cancelled": True, "message": str(exc)}
    except ValueError:
        return 400, {"ok": False, "message": "日期格式不对"}
    except KA.KonkaError as exc:
        return 409, {"ok": False, "message": str(exc)}


def start(log, send_one=None, send_personal=None, export_dir=None):
    _LOG[0] = log
    if send_one is not None:
        _CALLBACKS["send_one"] = send_one
    if send_personal is not None:
        _CALLBACKS["send_personal"] = send_personal
    if export_dir is not None:
        _CALLBACKS["export_dir"] = export_dir
