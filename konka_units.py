# -*- coding: utf-8 -*-
"""敏思达（康佳 / 新飞）：把两个账号取回的单整理成页面、群发和 Excel 用的「一车一行」「一个目的地一行」。

- 发运记录：康佳单和同车的新飞单合成一车，借康佳主单的装车完成时间确认发车；已签收且此前未发过的暂不补发；
- 待发计划：两个账号还没排车的运单，按省市区放在一起。

只读取 konka_console 存下的查询结果与发送记录，不联网。合并范围取自 2026-08 至 12 月的真实数据
（新飞 107 车，见 docs/康佳接口记录.md 第 9 节）。
"""
import datetime

SAME_PLATE_HOURS = 48       # 车牌一致时，两边建单最多差这么久；实测新飞最早比康佳早 24 小时建单
NEAR_MINUTES = 120          # 车牌对不上时，建单要挨得这么近才考虑是同一车；实测隔几分钟
DEPART_GRACE_MINUTES = 60   # 新飞在康佳发车之后才建单或装车，就不是这一趟；留一点补录时间
MIXED = "康佳+新飞"
AMOUNTS = ("全部实装", "部分实装", "暂用开单")
DEFAULT_GROUP = "敏思达测试"
GROUP_PENDING = DEFAULT_GROUP
LABELS = {
    "corrupt": "记录异常",
    "stale": "数据过期",
    "uncertain": "结果不明",
    "sent": "已发送",
    "mixed": "新旧单混装",
    "signed": "不补发",
    "ready": "可发",
    "departed": "已发车",
    "departure": "等发车",
    "confirm": "待确认发车",
    "unmatched": "同车未核实",
    "pending": "未发车",
}


def _time(text):
    for size, fmt in ((19, "%Y-%m-%d %H:%M:%S"), (16, "%Y-%m-%d %H:%M")):
        try:
            return datetime.datetime.strptime(str(text or "")[:size], fmt)
        except ValueError:
            continue
    return None


def _minutes(a, b):
    a, b = _time(a), _time(b)
    return abs((a - b).total_seconds()) / 60 if a and b else None


def _plate(row):
    return "".join(ch for ch in str(row.get("车牌号") or "").upper() if ch.isalnum())


def _uniq(values):
    return list(dict.fromkeys(v for v in values if v))


def _sum(rows, key, digits=4):
    return round(sum(r.get(key) or 0 for r in rows), digits)


def _md(text):
    return str(text or "")[5:16]


def _check(rule, state, title, detail):
    return {"rule": rule, "state": state, "title": title, "detail": detail}


# ==================== 同车合并 ====================

def compare(k, x):
    """一张康佳配载单和一张新飞配载单像不像同一车。返回 None（不相干）或比对结果，sure 为真才自动合并。"""
    gap = _minutes(k.get("_created"), x.get("_created"))
    if gap is None or gap > SAME_PLATE_HOURS * 60:
        return None
    pk, px = _plate(k), _plate(x)
    same = bool(pk) and pk == px
    tail = len(pk) >= 7 and pk[1:] == px[1:]
    driver = bool(k.get("司机名字")) and k.get("司机名字") == x.get("司机名字")
    place = bool(set(k.get("_regions") or []) & set(x.get("_regions") or []))
    near = gap <= NEAR_MINUTES
    left = _time(k.get("_departed"))
    last = max(filter(None, (_time(x.get("_created")), _time((x.get("_loads") or [""])[0]))), default=None)
    late = bool(left and last and last > left + datetime.timedelta(minutes=DEPART_GRACE_MINUTES))
    sure = not late and ((same and (place or near)) or (tail and driver and place and near))
    if not sure and not same and not (near and place):
        return None
    loads = [_minutes(a, b) for a in k.get("_loads") or [] for b in x.get("_loads") or []]
    return {"main": k, "sure": sure, "gap": gap, "samePlate": same, "sameTail": tail, "sameDriver": driver,
            "samePlace": place, "late": late, "loadGap": min((v for v in loads if v is not None), default=1e9)}


def group(rows):
    """康佳单各自一车，新飞单并进同车的康佳单；对不上的新飞单自己一车，并列出疑似同车。"""
    mains = [r for r in rows if r["_account"] == "konka"]
    cars = {r["_key"]: {"main": r, "mixed": [], "suspects": []} for r in mains}
    alone = []
    for x in (r for r in rows if r["_account"] != "konka"):
        found = [c for c in (compare(k, x) for k in mains) if c]
        sure = [c for c in found if c["sure"]]
        if sure:
            # 同一辆车两天跑两趟时，取目的地相同、装车时间最接近的那一趟
            best = min(sure, key=lambda c: (not c["samePlace"], c["loadGap"], c["gap"]))
            cars[best["main"]["_key"]]["mixed"].append((x, best))
        else:
            alone.append({"main": None, "mixed": [(x, None)], "suspects": sorted(found, key=lambda c: (not c["samePlate"], c["gap"]))})
    return list(cars.values()) + alone


# ==================== 发运记录 ====================

def _amount(rows):
    kinds = {r.get("数量依据") for r in rows}
    return kinds.pop() if len(kinds) == 1 and kinds <= set(AMOUNTS) else AMOUNTS[1]


def _lines(rows, departed):
    out = []
    for r in rows:
        for n in r.get("_lines") or []:
            out.append({"cp": n["运单号"], "status": n["平台状态"], "ready": bool(departed), "time": departed, "counted": True,
                        "account": r["账号"], "plate": r["车牌号"], "driver": r["司机名字"], "phone": r["电话"], "allocate": r["单号"],
                        "qty": n["台数"], "volume": n["体积"], "gross": n["重量"], "openQty": n["开单台数"], "openVolume": n["开单体积"],
                        "basis": n["依据"], "dest": n["客户"], "address": n["地址"], "category": n["品类"]})
    return out


def _places(rows):
    """收货客户和地址：同一区县两边都有时只写康佳的，两个账号的写法不一样。"""
    names, addresses, seen = [], [], set()
    for r in rows:
        mine = set()
        for n in r.get("_lines") or []:
            if n["区域"] in seen:
                continue
            mine.add(n["区域"])
            names.append(n["客户"])
            addresses.append(n["地址"])
        seen |= mine
    return _uniq(names), _uniq(addresses)


def message(u):
    """群消息预览。正式格式和仓库简称还在等客户确认，先用和安得、恒安一样的分行写法。"""
    n = lambda v, d: "%.0f" % (v or 0) if d == 0 else ("%.*f" % (d, v or 0)).rstrip("0").rstrip(".")
    out = [u["time"][:16], "%s  %s" % (u["account"], u["site"]), u["plate"] or "-", u["driver"] or "-", u["phone"] or "-",
           "%s台" % n(u["qty"], 0)]
    if len(u["parts"]) > 1:
        out += ["%s %s台 %s方" % (p["account"], n(p["qty"], 0), n(p["volume"], 4)) for p in u["parts"]]
        out.append("合计 %s方" % n(u["volume"], 4))
    else:
        out.append("%s方" % n(u["volume"], 4))
    out.append("毛重 %s吨" % n(u["gross"], 3))
    return "\n".join(out + u["orderNos"] + ["地址：" + a for a in u["addresses"]])


def _merge_check(car):
    main = car["main"]
    if main and not car["mixed"]:
        return _check("kk-merge", "ok", "同车合并", "没有新飞单和它同车")
    if not main:
        if not car["suspects"]:
            return _check("kk-merge", "warn", "同车合并", "没有找到同车的康佳单")
        s = car["suspects"][0]
        why = "康佳先发车了，可能是下一趟" if s["late"] else "目的地不同" if s["samePlate"] else "车牌对不上"
        return _check("kk-merge", "warn", "同车合并", "可能和康佳 %s（%s）同车，但%s，没有自动合并，请人工核对" % (
            s["main"]["车牌号"] or "没有车牌", s["main"]["司机名字"] or "没有司机", why))
    odd, parts = False, []
    for x, c in car["mixed"]:
        text = "车牌一致" if c["samePlate"] else "车牌省字不同（新飞写 %s），后 6 位一致" % x["车牌号"]
        text += "，司机一致" if c["sameDriver"] else "，司机不同（新飞写 %s）" % (x["司机名字"] or "空")
        text += "，建单隔 %s，%s" % ("%d 分钟" % round(c["gap"]) if c["gap"] < 120 else "%.0f 小时" % (c["gap"] / 60),
                                 "同去%s" % "、".join(sorted(set(main["_regions"]) & set(x["_regions"]))) if c["samePlace"] else "目的地不同")
        odd = odd or not (c["samePlate"] and c["sameDriver"] and c["samePlace"])
        parts.append("新飞 %s：%s" % (x["单号"], text))
    return _check("kk-merge", "warn" if odd else "ok", "同车合并", "；".join(parts))


def _record(car, konka_ok, confirmed, route, history=None, uncertain=None, corrupt=False):
    history, uncertain = history or {}, uncertain or set()
    main, xs = car["main"], [x for x, _ in car["mixed"]]
    rows = ([main] if main else []) + xs
    head = main or xs[0]
    keys = [r["_key"] for r in rows]
    accounts = _uniq(r["账号"] for r in rows)
    manual = "" if main else str(confirmed.get(head["_key"]) or "")
    departed = head.get("_departed") or manual
    stale = any(r.get("_stale") for r in rows)
    open_qty, open_volume = _sum(rows, "计划台数"), _sum(rows, "计划体积")
    names, addresses = _places(rows)
    statuses = _uniq(r["系统状态"] for r in rows)
    sent_keys = [k for k in keys if (history.get(k) or {}).get("sentAt")]
    sent_at = max(((history.get(k) or {}).get("sentAt") or "" for k in sent_keys), default="")
    is_uncertain = any(k in uncertain for k in keys)
    is_signed = "已签收" in statuses
    has_sent = bool(sent_keys and len(sent_keys) < len(keys))
    can_send, default_checked, ack = False, False, ""
    if corrupt:
        code, reason = "corrupt", "发送记录读不出来，先停止发送"
    elif stale:
        code, reason = "stale", "这个账号上次没有获取成功，请重新获取"
    elif is_uncertain:
        code, reason = "uncertain", "上次发送超时结果不明，请对照企微群核对"
    elif sent_keys and len(sent_keys) == len(keys):
        code, reason = "sent", _md(sent_at)
        can_send, ack = True, "resend"
    elif has_sent:
        code, reason = "mixed", "同车部分配载单已发过，先核对再发"
        can_send, ack = bool(departed), "resend"
    elif departed and is_signed:
        code, reason = "signed", "平台已签收，暂不补发"
    elif departed:
        code = "ready"
        reason = "%s 人工确认发车" % _md(manual) if manual and not head.get("_departed") else ""
        can_send, default_checked = True, True
    elif main:
        code, reason = "departure", "康佳单还没有装车完成时间（%s）" % (head["系统状态"] or "没有状态")
    elif not konka_ok:
        code, reason = "unmatched", "康佳账号没有获取成功，暂时没法核对有没有同车的康佳单"
    else:
        code, reason = "confirm", "可能和康佳单同车，先核对" if car["suspects"] else "没有康佳同车，平台看不到发车时间，要人工确认"
    route_site = "康佳" if main else head["账号"]
    name, bound, warn = route(route_site)
    amount = _amount(rows)
    u = {
        "id": "konka::car|" + head["_key"], "platform": "konka", "kind": "mixed" if main and xs else "trip", "page": "records",
        "keys": keys, "code": code, "label": LABELS[code], "reason": reason, "ack": ack,
        "canSend": can_send, "canExport": not stale, "defaultChecked": default_checked, "stale": stale,
        "account": "+".join(accounts), "site": head.get("发货城市") or head.get("发货仓库") or "未知", "routeSite": route_site,
        "warehouses": _uniq(w for r in rows for w in r.get("_warehouses") or []),
        "plate": head["车牌号"], "transitPlate": "", "beforePlate": head.get("换车前车牌") or "", "driver": head["司机名字"], "phone": head["电话"],
        "time": departed, "createdAt": head.get("_created") or head.get("建单时间") or "", "loadedAt": max((t for r in rows for t in r.get("_loads") or []), default=""),
        "manualDeparted": bool(manual and not head.get("_departed")), "hasSent": has_sent,
        "destination": "、".join(names), "address": "；".join(addresses), "addresses": addresses, "customers": _uniq(n["客户"] for r in rows for n in r.get("_lines") or []),
        "qty": _sum(rows, "台数"), "volume": _sum(rows, "体积"), "gross": _sum(rows, "重量", 3), "openQty": open_qty, "openVolume": open_volume,
        "amount": amount, "statuses": statuses, "orderNos": [r["单号"] for r in rows], "lines": _lines(rows, departed),
        "parts": [{"account": r["账号"], "qty": r["台数"], "volume": r["体积"]} for r in rows],
        "categories": _uniq(c for r in rows for c in r.get("品类") or []),
        "plateDiff": any(c and not c["samePlate"] for _, c in car["mixed"]), "driverDiff": any(c and not c["sameDriver"] for _, c in car["mixed"]),
        "suspect": bool(not main and car["suspects"]), "pendingList": [], "sentAt": sent_at, "message": "",
        "group": {"name": name, "bound": bound, "warn": warn},
    }
    u["totalCount"] = len(u["lines"]) or len(rows)
    u["readyCount"] = u["totalCount"] if departed else 0
    if departed:
        u["message"] = message(u)
    checks = [_merge_check(car)]
    if departed:
        checks.append(_check("kk-manual", "ok", "已发车", "%s 人工确认" % _md(manual)) if u["manualDeparted"] else
                      _check("kk-depart", "ok", "已发车", "%s，取自康佳单的装车完成时间%s" % (_md(departed), "，同车新飞单跟着算" if main and xs else "") if main
                             else "%s，取自装车完成时间" % _md(departed)))
    else:
        checks.append(_check("kk-depart" if main else "kk-manual", "no", "已发车", reason))
    if code == "signed":
        checks.append(_check("kk-signed", "no", "不补发", "平台状态已是已签收且此前未发过群，按约定暂不补发"))
    if code == "uncertain":
        checks.append(_check("kk-dedupe", "no", "发送记录", "上次发送超时结果不明，先对照企微群核对"))
    elif code == "sent":
        checks.append(_check("kk-dedupe", "warn", "发送记录", "%s 已发送" % _md(sent_at) if sent_at else "已经发过"))
    elif code == "mixed":
        checks.append(_check("kk-dedupe", "no", "发送记录", "同车有 %d 张配载单已发过、%d 张没发过，先核对再发" % (len(sent_keys), len(keys) - len(sent_keys))))
    else:
        checks.append(_check("kk-dedupe", "ok", "发送记录", "这车还没发过"))
    short = open_qty - u["qty"]
    detail = {AMOUNTS[0]: "每个订单行都有装车记录", AMOUNTS[1]: "部分订单行没有装车记录", AMOUNTS[2]: "还没有装车记录，暂用开单量"}[amount]
    if short > 0:
        detail += "；开单 %g 台，实装 %g 台，少装 %g 台" % (open_qty, u["qty"], short)
    checks.append(_check("kk-real", "ok" if amount == AMOUNTS[0] and short <= 0 else "warn", "数量依据", detail))
    dropped = sum(r.get("_cancelled") or 0 for r in rows)
    if dropped:
        checks.append(_check("kk-cancel", "ok", "已取消的行", "有 %d 行已取消，没有计入" % dropped))
    if u["beforePlate"]:
        checks.append(_check("", "warn", "换过车", "原车牌 %s，现在是 %s" % (u["beforePlate"], u["plate"])))
    if any(not r.get("_lines") for r in rows):
        checks.append(_check("", "warn", "收货信息", "没有找到对应的运单，缺客户和地址"))
    checks.append(_check("", "ok" if bound else "warn", "目标群",
                         ("发到 %s" % name) if bound else ("%s还没绑定，正式发送前要在「分群与模拟」里绑定" % name)))
    u["checks"] = checks
    return u


def records(state, confirmed=None, route=None, history=None, uncertain=None, corrupt=False):
    """日期范围内的车。先用前后几天的单合好车，再按发车日期筛，免得把同一车切开。"""
    confirmed, route = confirmed or {}, route or (lambda name: (DEFAULT_GROUP, False, ""))
    ok = {r["key"] for r in state.get("scopeResults") or state.get("results") or [] if r.get("ok")}
    out = []
    for car in group((state.get("rows") or []) + (state.get("nearRows") or [])):
        head = car["main"] or car["mixed"][0][0]
        # 人工确认的车仍按装车或建单那天归属，免得补确认以后从当前范围里消失
        if (state.get("start") or "") <= head["_day"] <= (state.get("end") or "9999"):
            out.append(_record(car, "konka" in ok, confirmed, route, history=history, uncertain=uncertain, corrupt=corrupt))
    out.sort(key=lambda u: (u["time"] or u["loadedAt"] or u["createdAt"], u["id"]), reverse=True)
    return out


# ==================== 待发计划 ====================

def plans(state):
    """同一个省市区的待发运单放在一行，展开看每个账号的运单。"""
    places = {}
    for p in state.get("plans") or []:
        places.setdefault(p["区域"] or "没有收货地址", []).append(p)
    out = []
    for region in sorted(places):
        rows = sorted(places[region], key=lambda p: (p["_account"] != "konka", p["建单时间"], p["运单号"]))
        stale = any(p.get("_stale") for p in rows)
        code = "stale" if stale else "pending"
        orders = sum(len(p["_orders"]) for p in rows)
        dropped = sum(p.get("_cancelled") or 0 for p in rows)
        parts = {}
        for p in rows:
            parts.setdefault(p["账号"], []).append(p)
        detail = "；".join("%s %d 张运单 %g 台 %g 方" % (name, len(ps), _sum(ps, "台数"), _sum(ps, "体积")) for name, ps in parts.items())
        out.append({
            "id": "konka::plan|" + region, "platform": "konka", "kind": "plan", "page": "plan", "keys": [p["_key"] for p in rows],
            "code": code, "label": LABELS[code], "reason": "这个账号上次没有获取成功，请重新获取" if stale else "还没排车，只可导出", "ack": "",
            "canSend": False, "canExport": not stale, "defaultChecked": False, "stale": stale,
            "account": "+".join(parts), "site": "、".join(_uniq(p["发货城市"] for p in rows)) or "未知", "warehouses": _uniq(w for p in rows for w in p["_warehouses"]),
            "plate": "", "transitPlate": "", "driver": "", "phone": "", "time": min((p["计划日期"] for p in rows if p["计划日期"]), default=""),
            "createdAt": min(p["建单时间"] for p in rows), "region": region,
            "destination": region, "address": rows[0]["地址"], "addresses": _uniq(p["地址"] for p in rows), "customers": _uniq(p["客户"] for p in rows),
            "qty": _sum(rows, "台数"), "volume": _sum(rows, "体积"), "gross": _sum(rows, "重量", 3), "statuses": _uniq(p["平台状态"] for p in rows),
            "categories": _uniq(c for p in rows for c in p["品类"]), "orderNos": [p["运单号"] for p in rows],
            "readyCount": 0, "totalCount": len(rows), "pendingList": [], "message": "", "sentAt": "", "group": {"name": "", "bound": False, "warn": ""},
            "lines": [{"cp": p["运单号"], "status": p["平台状态"], "ready": False, "time": p["计划日期"], "createdAt": p["建单时间"], "counted": True, "account": p["账号"],
                       "qty": p["台数"], "volume": p["体积"], "gross": p["重量"], "dest": p["客户"], "address": p["地址"], "category": p["品类"],
                       "warehouses": p["_warehouses"], "orders": len(p["_orders"])} for p in rows],
            "checks": [
                _check("kk-place", "ok", "同一目的地", detail),
                _check("kk-plan", "ok", "还没排车", "平台状态：%s" % "、".join(_uniq(p["平台状态"] for p in rows))),
                _check("kk-plan-cancel", "ok", "订单", "%d 个订单%s" % (orders, "，另有 %d 行已取消，没有计入" % dropped if dropped else "")),
            ],
        })
    return out


# ==================== 导出 ====================

PLAN_COLUMNS = [("计划日期", 12), ("目的地", 24), ("账号", 8), ("收货客户", 24), ("收货地址", 48), ("品类", 16), ("台数", 9), ("体积", 11), ("重量(吨)", 10),
                ("发货城市", 10), ("发货仓库", 26), ("平台状态", 10), ("建单时间", 18), ("运单号", 19), ("订单数", 8)]
PLACE_COLUMNS = [("目的地", 24), ("账号", 12), ("运单数", 8), ("台数", 9), ("体积", 11), ("重量(吨)", 10), ("其中康佳体积", 13), ("其中新飞体积", 13), ("最早计划日期", 13), ("品类", 18)]
ORDER_COLUMNS = [("目的地", 24), ("账号", 8), ("运单号", 19), ("订单号", 19), ("交货单号", 14), ("品类", 9), ("机型", 26), ("描述", 34), ("台数", 9), ("体积", 11), ("重量(吨)", 10),
                 ("发货仓库", 18), ("计划日期", 12)]
CAR_COLUMNS = [("发车时间", 18), ("状态", 12), ("账号", 12), ("发货城市", 10), ("车牌号", 12), ("司机名字", 10), ("电话", 14), ("收货客户", 28), ("收货地址", 48),
               ("台数", 9), ("体积", 11), ("重量(吨)", 10), ("数量依据", 11), ("开单台数", 9), ("开单体积", 11), ("品类", 16), ("平台状态", 14), ("配载单号", 34), ("说明", 40)]
WAYBILL_COLUMNS = [("车牌号", 12), ("账号", 8), ("配载单号", 18), ("运单号", 19), ("平台状态", 10), ("收货客户", 24), ("收货地址", 48), ("品类", 14), ("台数", 9), ("体积", 11), ("重量(吨)", 10),
                   ("数量依据", 10), ("开单台数", 9), ("开单体积", 11), ("本账号填的车牌", 14), ("本账号填的司机", 14), ("本账号填的电话", 14)]


def plan_sheets(units, state):
    by, table, places, orders = {p["_key"]: p for p in state.get("plans") or []}, [], [], []
    for u in units:
        rows = [by[k] for k in u["keys"]]
        side = lambda key: _sum([p for p in rows if p["_account"] == key], "体积")
        places.append([u["region"], u["account"], len(rows), u["qty"], u["volume"], u["gross"], side("konka"), side("xinfei"), u["time"], "、".join(u["categories"])])
        for p in rows:
            table.append([p["计划日期"], u["region"], p["账号"], p["客户"], p["地址"], "、".join(p["品类"]), p["台数"], p["体积"], p["重量"], p["发货城市"],
                          "、".join(p["_warehouses"]), p["平台状态"], p["建单时间"][:16], p["运单号"], len(p["_orders"])])
            orders += [[u["region"], p["账号"], p["运单号"], o["订单号"], o["交货单号"], o["品类"], o["机型"], o["描述"], o["台数"], o["体积"], o["重量"], o["仓库"], o["计划日期"]]
                       for o in p["_orders"]]
    return [("排车表", PLAN_COLUMNS, table), ("按目的地合计", PLACE_COLUMNS, places), ("订单明细", ORDER_COLUMNS, orders)]


def record_sheets(units):
    cars, bills = [], []
    for u in units:
        notes = "；".join(c["detail"] for c in u["checks"] if c["state"] != "ok" and c["title"] != "目标群")
        cars.append([u["time"][:16], u["label"], u["account"], u["site"], u["plate"], u["driver"], u["phone"], u["destination"], "；".join(u["addresses"]), u["qty"], u["volume"], u["gross"],
                     u["amount"], u["openQty"], u["openVolume"], "、".join(u["categories"]), "、".join(u["statuses"]), "、".join(u["orderNos"]), notes])
        bills += [[u["plate"], n["account"], n["allocate"], n["cp"], n["status"], n["dest"], n["address"], "、".join(n["category"]), n["qty"], n["volume"], n["gross"], n["basis"],
                   n["openQty"], n["openVolume"], n["plate"], n["driver"], n["phone"]] for n in u["lines"]]
    return [("按车汇总", CAR_COLUMNS, cars), ("运单明细", WAYBILL_COLUMNS, bills)]


def pick(units, keys):
    """按键挑出整行。同车的康佳单和新飞单、同一目的地的运单必须一起选，不能只导出一半。"""
    if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
        raise ValueError("请选择要导出的行")
    want = set(keys)
    chosen = [u for u in units if want & set(u["keys"])]
    if len({u["page"] for u in chosen}) > 1:
        raise ValueError("待发计划和发运记录请分开导出")
    if {k for u in chosen for k in u["keys"]} != want:
        raise ValueError("部分行已变化，请刷新后重新选择")
    if any(u["stale"] for u in chosen):
        raise ValueError("包含获取失败的旧数据，请重新获取或取消勾选")
    return chosen
