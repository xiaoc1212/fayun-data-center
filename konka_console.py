# -*- coding: utf-8 -*-
"""康佳 / 新飞：取数、按车整理和页面接口。目前只展示，没有任何发送功能。

两个账号像恒安各基地一样各取各的，不跨账号合并。

是否发车：
- 有「装车完成时间」→ 已发车（该时间作为发车时间）；
- 没有该时间 → 「待人工确认」。新飞的单一直停在待提货，系统不给出任何发车时间，
  只能从订单明细报表看装了多少（装齐 / 少装 / 未装），装齐不等于已经出发。
"""
import datetime
import json
import os
import re
import threading

import runtime_env
import konka_accounts as KA
from query_scope import merge_scopes

BASE_DIR = runtime_env.BASE_DIR
STATE_PATH = os.path.join(runtime_env.CACHE_DIR, "konka", "state.json")

LOOKBACK_DAYS = 7      # 接口只能按创建时间查；见过创建约 4 天后才发车的单，所以往前多取 7 天再按归属日期筛
MAX_RANGE_DAYS = 60
CANCELLED_CODES = {"212012"}
CATEGORIES = ("冰箱", "洗衣机", "冷柜", "冰柜", "空调", "电视", "彩电", "洗碗机", "热水器")

QUERY_LOCK = threading.Lock()
_LOG = [lambda m: None]


def clean(v):
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def uniq(values):
    return list(dict.fromkeys(v for v in values if v))


def category(text):
    return next((c for c in CATEGORIES if c in clean(text)), "")


def build_customers(waybills):
    """一车多张运单，每张运单一个收货地址；同一客户同一地址合并。"""
    merged = {}
    for w in waybills:
        addr = "".join(clean(w.get(k)) for k in ("receiverProvince", "receiverCity", "receiverDistrict"))
        detail = clean(w.get("receiverDetAddress"))
        addr = detail if detail.startswith(clean(w.get("receiverProvince")) or "\0") else addr + detail
        merged.setdefault((clean(w.get("saleCustName")) or clean(w.get("receiverName")), addr), []).append(clean(w.get("number")))
    return [{"客户": name, "地址": addr, "运单号": uniq(nos)} for (name, addr), nos in merged.items()]


def load_summary(items):
    """订单明细报表里的实际装车情况。没有装车记录时返回 None。"""
    loaded = [i for i in items if clean(i.get("pickUpTime"))]
    if not loaded:
        return None
    return {"台数": round(sum(num(i.get("saleNumber")) for i in loaded), 4),
            "体积": round(sum(num(i.get("actualVolume")) for i in loaded), 4),
            "时间": max(clean(i.get("pickUpTime")) for i in loaded)}


def build_row(acc, transport, waybills, items):
    planned = num(transport.get("totalNumber"))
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
    customers = build_customers(waybills)
    use = loaded or {"台数": planned, "体积": num(transport.get("totalVolume"))}
    return {
        "_key": "%s|%s" % (acc["key"], clean(transport.get("number"))), "_account": acc["key"],
        "_stage": stage, "_note": note, "_day": anchor[:10],
        "账号": acc["name"], "发车时间": departed[:16], "装车时间": ((loaded or {}).get("时间") or "")[:16],
        "建单时间": clean(transport.get("createTime"))[:16], "系统状态": clean(transport.get("tranStateName")),
        "车牌号": clean(transport.get("licensePlate")), "换车前车牌": clean(transport.get("beforeLicensePlate")),
        "司机名字": clean(transport.get("driverName")), "电话": clean(transport.get("mobilePhone")),
        "台数": round(use["台数"], 4), "体积": round(use["体积"], 4),
        "计划台数": round(planned, 4), "计划体积": round(num(transport.get("totalVolume")), 4),
        "重量": round(num(transport.get("totalWeight")) / 1000.0, 3),
        "品类": uniq(category(i.get("remark")) for i in items),
        "发货仓库": clean(transport.get("deliWarehouseName")), "承运商": clean(transport.get("supplierName")),
        "单号": clean(transport.get("number")), "客户": customers,
    }


def fetch_account(key, start, end, job_id=None, pct_base=10, pct_span=40):
    """取一个账号的数据。三个列表缺一不可：任何一个失败，这个账号就整体报错，不展示残缺结果。"""
    acc = KA.load_account(key)
    if not acc.get("headers"):
        raise KA.LoginExpired("还没有登录")
    def back(days):
        return (datetime.datetime.strptime(start, "%Y-%m-%d") - datetime.timedelta(days=days)).strftime("%Y-%m-%d")

    first = back(LOOKBACK_DAYS)
    orders_first = back(LOOKBACK_DAYS * 2)   # 运单和订单比配载单建得早
    KA.PROGRESS.check_cancelled(job_id)
    KA.PROGRESS.emit(job_id, "%s · 正在拉取运输单…" % acc["name"], pct=pct_base)
    transports = KA.query_all(acc, KA.API_TRANSPORT, KA.query_body(acc, first, end), job_id=job_id, stage_label="运输单")
    waybills, items = {}, {}
    if transports:
        KA.PROGRESS.emit(job_id, "%s · 运输单 %d 车，正在拉取运单…" % (acc["name"], len(transports)), pct=pct_base + int(pct_span * 0.35))
        for w in KA.query_all(acc, KA.API_WAYBILL, KA.query_body(acc, orders_first, end, prefix=""), job_id=job_id, stage_label="运单"):
            waybills.setdefault(clean(w.get("allocateNumber")), []).append(w)
        KA.PROGRESS.emit(job_id, "%s · 正在拉取订单明细报表…" % acc["name"], pct=pct_base + int(pct_span * 0.7))
        for i in KA.query_all(acc, KA.API_ORDER_ITEMS, KA.query_body(acc, orders_first, end, prefix=""), job_id=job_id, stage_label="明细报表"):
            items.setdefault(clean(i.get("allocateNumber")), []).append(i)
    rows = []
    for t in transports:
        if clean(t.get("tranStateCode")) in CANCELLED_CODES:
            continue
        no = clean(t.get("number"))
        row = build_row(acc, t, waybills.get(no) or [], items.get(no) or [])
        if start <= row["_day"] <= end:
            rows.append(row)
    KA.PROGRESS.emit(
        job_id,
        "%s · 窗口内拉回 %d 车，落在 %s ~ %s 共 %d 辆" % (acc["name"], len(transports), start, end, len(rows)),
        pct=pct_base + pct_span,
    )
    return rows


def run_query(start, end, keys, job_id=None):
    if not QUERY_LOCK.acquire(blocking=False):
        raise KA.KonkaError("正在查询，请稍等")
    if job_id:
        KA.PROGRESS.start("konka", "正在联网查询康佳/新飞（%s ~ %s）" % (start, end), job_id=job_id)
    try:
        rows, results = [], []
        active_specs = [s for s in KA.ACCOUNTS if s["key"] in keys]
        span = int(84 / max(1, len(active_specs)))
        for idx_s, spec in enumerate(active_specs):
            KA.PROGRESS.check_cancelled(job_id)
            key = spec["key"]
            try:
                got = fetch_account(key, start, end, job_id=job_id, pct_base=10 + idx_s * span, pct_span=span)
                rows.extend(got)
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
                results.append({"key": key, "name": spec["name"], "ok": False, "count": 0, "message": "查询失败：%s" % exc})
                KA.PROGRESS.emit(job_id, "%s · 查询失败：%s" % (spec["name"], exc))
                KA.update_account(key, lastMsg=str(exc))
        rows.sort(key=lambda r: (r["发车时间"] or r["装车时间"] or r["建单时间"], r["_key"]), reverse=True)
        state = {"ok": True, "empty": False, "start": start, "end": end, "queriedAt": KA.now_str(),
                 "results": results, "complete": all(r["ok"] for r in results), "rows": rows}
        KA.PROGRESS.check_cancelled(job_id)
        old = read_state()
        if any(r["ok"] for r in results) or (old.get("start"), old.get("end")) == (start, end):
            merged, _ = merge_scopes(old, state, results, "rows", "_account", "queriedAt",
                                     [s["key"] for s in KA.ACCOUNTS])
            merged["rows"].sort(key=lambda r: (r["发车时间"] or r["装车时间"] or r["建单时间"], r["_key"]), reverse=True)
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
            KA.PROGRESS.finish(job_id, ok=state["complete"], message="康佳/新飞查询结果：%s" % summary)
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
        return json.load(f)


# ---------------- 页面接口 ----------------
def handle_get(sub):
    if sub == "state":
        return 200, dict(read_state(), accounts=KA.public_accounts())
    if sub == "accounts":
        return 200, {"ok": True, "accounts": KA.public_accounts()}
    return 404, {"ok": False, "message": "Not Found"}


def handle_post(sub, body):
    known = [a["key"] for a in KA.ACCOUNTS]
    try:
        if sub == "login":
            return 200, {"ok": True, "message": KA.start_login(str(body.get("account") or ""), _LOG[0]),
                         "accounts": KA.public_accounts()}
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


def start(log):
    _LOG[0] = log
