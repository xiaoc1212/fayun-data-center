# -*- coding: utf-8 -*-
"""把后端已有的判定整理成页面直接能用的「能不能发」结论。

只读取 server / hengan_console 算好的结果，不重新判断业务：能否真正发送仍由
workbench_api.build_send_preview / _check_confirmation 和两个平台的 deliver 决定。
每个单元（unit）对应群里的一条消息：普通中心一趟一条，芜湖清水一个司机一条，恒安一趟一条。
"""
import datetime

import hengan_console as H

GATE = "%02d:%02d" % H.PUSH_GATE_TIME
CUTOFF = "%02d:%02d" % H.PUSH_CUTOFF_TIME
LABELS = {
    "corrupt": "记录异常", "stale": "数据过期", "uncertain": "结果不明", "sent": "已发送", "pending": "未发车",
    "unverified": "齐套未核实", "held": "未齐套", "mixed": "新旧单混装", "repost": "待补发", "ready": "可发",
    "before14": "等 " + GATE, "expired": "当日不发", "wait22": "等 " + CUTOFF, "departure": "等发车",
}


def _check(rule, state, title, detail):
    return {"rule": rule, "state": state, "title": title, "detail": detail}


def _join(items, limit=4):
    items = list(items)
    return "、".join(items[:limit]) + (" 等 %d 张" % len(items) if len(items) > limit else "")


def _md(text):
    return str(text or "")[5:16]


# ==================== 安得 ====================

class _Annto:
    def __init__(self, S, st, items, corrupt):
        self.S, self.st, self.corrupt = S, st, corrupt
        self.items = {x["key"]: x for x in items if x["platform"] == "annto"}
        self.hist = S.load_history_safe()[0] or {}
        self.history = self.hist.get("vehicles") or {}
        self.ready_names = {S.STATUS_MAP[c] for c in S.VEHICLE_READY_STATUS_CODES}
        self.details = {}
        for d in (st.get("detailRows") or []) + (st.get("pendingDetailRows") or []):
            self.details.setdefault((d.get("车牌号"), d.get("_trip")), []).append(d)

    def dest(self, row, details):
        S = self.S
        labels = []
        for g in S.vehicle_addresses(row, S.vehicle_detail_index({"detailRows": details})):
            parts = S.anto_volume_segments(g, full=True) or [g]
            for part in parts:
                name = S.dest_shortname(part.get("addr"), part.get("city"), part.get("receivers"),
                                        site=row.get("服务平台"), cat=part.get("cat"))
                if name and name not in labels:
                    labels.append(name)
        return labels

    def cp_lines(self, rows, counted=True):
        """一车的 CP 子行。counted=False 的数量没有计入主行合计。"""
        S, out = self.S, []
        for r in rows:
            for d in self.details.get((r.get("车牌号"), r.get("_trip"))) or []:
                cp = S.clean(d.get("cp单号"))
                rec, _ = S._cp_sent_record(self.history, cp)
                out.append({
                    "cp": cp, "status": d.get("_status") or "", "ready": d.get("_status") in self.ready_names,
                    "time": d.get("日期") or "", "createdAt": d.get("_createdAt") or "",
                    "plate": d.get("车牌号") or "", "ocr": d.get("_ocrPlate") or "", "account": d.get("_accountName") or "",
                    "qty": d.get("台数") or 0, "volume": d.get("体积") or 0, "gross": d.get("毛重") or 0,
                    "address": d.get("收货地址") or "", "dest": "、".join(self.dest(d, [d])),
                    "counted": counted, "sentAt": S.clean(rec.get("sentAt")),
                })
        return out

    def base(self, kind, uid, rows, lines):
        S, first = self.S, rows[0]
        item = next((self.items[r["_key"]] for r in rows if r.get("_key") in self.items), {})
        chat, group, warn = S.route_resolve("annto", S.clean(first.get("服务平台")))
        dests = self.dest_of(rows)
        times = sorted(r.get("日期") for r in rows if r.get("日期"))
        return {
            "id": uid, "platform": "annto", "kind": kind, "keys": [r["_key"] for r in rows],
            "account": S.clean(first.get("_accountName")) or "青佳", "accountId": S.clean(first.get("_accountId")) or "main",
            "site": S.clean(first.get("服务平台")), "driver": S.clean(first.get("司机名字")),
            "phone": next((S.clean(r.get("电话")) for r in rows if S.clean(r.get("电话"))), ""),
            "time": times[-1] if times else "", "since": times[0] if times else "",
            "createdAt": max((r.get("_createdAt") or "" for r in rows), default=""),
            "destination": "、".join(dests), "address": "；".join(dict.fromkeys(S.clean(r.get("收货地址")) for r in rows)),
            "qty": sum(r.get("台数") or 0 for r in rows), "volume": round(sum(r.get("体积") or 0 for r in rows), 4),
            "gross": round(sum(r.get("毛重") or 0 for r in rows), 3),
            "orderNos": [x["cp"] for x in lines], "statuses": list(dict.fromkeys(x["status"] for x in lines if x["status"])),
            "lines": lines, "message": item.get("messageText") or "",
            "group": {"name": group or "默认推送群", "bound": bool(chat), "warn": warn or ""},
            "sentAt": max((S.clean(r.get("_sentAt")) for r in rows), default=""),
            "stale": any(r.get("_stale") for r in rows), "autoBlocked": any(r.get("_autoSendBlocked") for r in rows),
            "fallbackName": any(n.endswith("客户") for n in dests),
        }

    def dest_of(self, rows):
        labels = []
        for r in rows:
            for n in self.dest(r, self.details.get((r.get("车牌号"), r.get("_trip"))) or []):
                if n not in labels:
                    labels.append(n)
        return labels

    def judge(self, u, rows):
        """取表中最靠上的一项。未齐套、未核实、重发都要人工二次确认，结果不明和数据过期不能发。"""
        # 清水：发过的 CP 和从没发过的 CP 混在一车才拦；全车都发过、只改了车牌的仍是「待补发」
        old, new = self.S.truck_sent_split(self.hist, rows) if u["kind"] == "truck" and u["driver"] else ([], [])
        unsent = [r for r in rows if not r.get("_sent")]
        pending = list(dict.fromkeys(p for r in unsent for p in r.get("_heldPending") or []))
        u["pendingList"] = pending
        ack = ""
        if self.corrupt:
            code, reason = "corrupt", "发送记录读不出来，不知道发没发过"
        elif u["stale"]:
            code, reason = "stale", "这个账号上次没有查成功，请重新获取"
        elif any(r.get("_sendUncertain") for r in rows):
            code, reason = "uncertain", "上次发送超时，请先到群里核对"
        elif rows and not unsent:
            code, reason, ack = "sent", _md(u["sentAt"]), "resend"
        elif u["kind"] == "pending" or not rows:
            code, reason = "pending", "%s，只可导出" % ("、".join(u["statuses"]) or "还没发车")
        elif any(r.get("_unverified") for r in unsent):
            code, reason, ack = "unverified", "没查到结果，齐套未核实，等下一轮", "early"
        elif any(r.get("_held") for r in unsent):
            code, ack = "held", "early"
            reason = "差 %s%s" % (pending[0].replace("（", " ").replace("）", ""), " 等 %d 张" % len(pending) if len(pending) > 1 else "") \
                if pending else "还有单未齐套"
        elif old and new:
            code, ack = "mixed", "resend"
            when = u["sentAt"] or max((x["sentAt"] for x in u["lines"]), default="")
            reason = "%s已发 %d 张，新单 %d 张" % (_md(when)[:5] + " " if when else "", len(old), len(new))
        elif any(r.get("_repost") for r in rows):
            code, reason = "repost", "发过之后在途车牌变了"
        else:
            code, reason = "ready", ""
        u.update(code=code, label=LABELS[code], reason=reason, ack=ack,
                 canSend=code not in ("corrupt", "stale", "uncertain", "pending"),
                 canExport=code != "stale",
                 defaultChecked=code in ("ready", "repost") and not u["autoBlocked"])
        return u

    def readiness(self, u, rule):
        lines, missing = u["lines"], []
        known = {x["cp"] for x in lines}
        for text in u["pendingList"]:            # 回查发现、但不在本次取回范围里的单
            cp = text.split("（")[0]
            if cp not in known:
                missing.append(cp)
                known.add(cp)
        joined = [x for x in lines if x["counted"] or x["cp"] in {t.split("（")[0] for t in u["pendingList"]}
                  or u["code"] == "pending"]
        u["readyCount"] = sum(1 for x in joined if x["ready"])
        u["totalCount"] = len(joined) + len(missing)
        if u["code"] == "unverified":
            return _check(rule, "warn", "整车齐套", "没查到结果，暂时没法核实是否齐套")
        if u["pendingList"]:
            return _check(rule, "no", "整车齐套", "还差 %s" % _join(u["pendingList"]))
        if u["code"] == "pending":
            return _check(rule, "no", "整车齐套", "尚未发车")
        return _check(rule, "ok", "整车齐套", "%d / %d 张均已在途或更后" % (u["readyCount"], u["totalCount"]))

    def common_checks(self, u):
        out = [_check("annto-dedupe", *{
            "sent": ("no", "发送去重", "%s 已发到%s" % (_md(u["sentAt"]), u["group"]["name"])),
            "mixed": ("warn", "发送去重", "这一车里有 %d 张已发过，请先核对是不是同一车货" % sum(1 for x in u["lines"] if x["sentAt"])),
            "repost": ("ok", "发送去重", "均已发过，因改车牌补发一次"),
            "uncertain": ("warn", "发送去重", "上次发送超时，群里可能已收到"),
            "corrupt": ("warn", "发送去重", "发送记录读取失败"),
        }.get(u["code"], ("ok", "发送去重", "这些 CP 均未发过")))]
        old = [x for x in u["lines"] if x["sentAt"]]
        u["hasSent"] = bool(old) and u["code"] not in ("sent", "repost")
        if u["hasSent"] and u["code"] != "mixed":
            out[0] = _check("annto-dedupe", "warn", "发送去重", "其中 %d 张已发过（%s），人工发送会带上整车" % (len(old), _join(x["cp"] for x in old)))
        if u["fallbackName"]:
            out.append(_check("", "warn", "仓库简称", "未匹配到仓库简称，目前写成「%s」" % u["destination"]))
        if not u["group"]["bound"]:
            out.append(_check("", "warn", "目标群", "%s还没绑定，正式发送前要绑定" % u["group"]["name"]))
        return out

    def car(self, row):
        u = self.base("car", "annto::" + row["_key"], [row], self.cp_lines([row]))
        u.update(page="normal", plate=self.S.clean(row.get("_ocrPlate")) or self.S.clean(row.get("车牌号")),
                 transitPlate=self.S.clean(row.get("车牌号")),
                 plateSource=self.S.PLATE_SOURCES[0] if self.S.clean(row.get("_ocrPlate")) else self.S.PLATE_FROM_ORDER)
        self.judge(u, [row])
        checks = [self.readiness(u, "annto-ready")]
        if row.get("_repost"):
            checks.append(_check("annto-repost", "warn", "改车牌补发", "；".join(
                "%s：%s → %s" % (x.get("cp"), x.get("from"), x.get("to")) for x in row["_repost"])))
        u["checks"] = checks + self.common_checks(u)
        return u

    def undeparted(self, row):
        u = self.base("pending", "annto::" + row["_key"], [row], self.cp_lines([row], counted=True))
        u.update(page="normal", plate=self.S.clean(row.get("车牌号")), transitPlate=self.S.clean(row.get("车牌号")),
                 plateSource=self.S.PLATE_FROM_ORDER)
        self.judge(u, [row])
        u["checks"], u["hasSent"] = [self.readiness(u, "annto-ready")], False
        return u

    def truck(self, key, rows, pending_rows):
        """芜湖清水：同中心同司机的已发车行就是一车；没发车的单列出来，但不计入合计。"""
        S = self.S
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=S.VEHICLE_WAIT_LOOKBACK_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        waiting = [r for r in pending_rows if r["_inRange"] or r["_createdAt"] >= cutoff]
        lines = self.cp_lines(rows) + self.cp_lines(waiting, counted=False)
        lines.sort(key=lambda x: (not x["counted"], x["time"] or x["createdAt"], x["cp"]))
        u = self.base("truck", "truck::" + key, rows or waiting, lines)
        if not rows:
            u.update(keys=[], pendingKeys=[r["_key"] for r in waiting], qty=0, volume=0, gross=0, message="")
        else:
            u["pendingKeys"] = []
        plate, source = S.resolve_real_plate(self.st, rows) if rows else ("", "")
        fix = S.driver_fix_get(u["site"], u["driver"])
        u.update(page="qingshui", plate=plate, plateSource=source, transitPlate="",
                 fixedPlate=S.clean(fix.get("plate")), fixedAt=S.clean(fix.get("manualAt")))
        self.judge(u, rows)
        checks = [_check("qs-driver", "ok" if u["driver"] else "warn", "同一司机",
                         "%d 张 CP 都是%s" % (len(u["orderNos"]), u["driver"]) if u["driver"] else "没有司机姓名，按单独一车处理"),
                  self.readiness(u, "qs-ready")]
        if rows:
            plates = [x["ocr"] for x in lines if x["counted"] and x["ocr"]]
            detail = "%s：%s" % (source or "没有依据", plate or "-")
            if source == S.PLATE_SOURCES[0] and len(set(plates)) > 1:
                detail += "，%d 张里有不同的识别结果，取次数最多的" % len(plates)
            checks.append(_check("qs-plate", "ok" if source in S.PLATE_SOURCES[:2] else "warn", "真实车牌", detail))
            repost = [x for r in rows for x in r.get("_repost") or []]
            checks.append(_check("qs-repost", "warn" if repost else "ok", "补发", "；".join(
                "%s：%s → %s" % (x.get("cp"), x.get("from"), x.get("to")) for x in repost) or "发群后车牌没有变过，不涉及"))
            old, new = S.truck_sent_split(self.hist, rows)
            mix = bool(u["driver"] and old and new)
            checks.append(_check("qs-mixed", "no" if mix else "ok", "混有旧单",
                                 "发过 %s；没发过 %s" % (_join(old), _join(new)) if mix else "没有新旧混在一起"))
        u["checks"] = checks + self.common_checks(u)
        return u

    def units(self):
        S = self.S
        rows = self.st.get("summaryRows") or []
        pending = self.st.get("pendingRows") or []
        special = [r for r in rows if S.site_driver_plate_rule(r)]
        trucks = dict(S._driver_rule_clusters(special))
        for i, r in enumerate(special):
            if not S.clean(r.get("司机名字")):
                trucks["%s||%s" % (r.get("服务平台"), r["_key"])] = [r]
        waiting = {}
        for r in pending:
            if S.site_driver_plate_rule(r):
                driver = S.clean(r.get("司机名字"))
                waiting.setdefault("%s|%s" % (r.get("服务平台"), driver) if driver else "%s||%s" % (r.get("服务平台"), r["_key"]), []).append(r)
        out = [self.car(r) for r in rows if not S.site_driver_plate_rule(r)]
        out += [self.undeparted(r) for r in pending if not S.site_driver_plate_rule(r) and r["_inRange"]]
        for key in list(trucks) + [k for k in waiting if k not in trucks]:
            if key in trucks or any(r["_inRange"] for r in waiting[key]):
                out.append(self.truck(key, trucks.get(key, []), waiting.get(key, [])))
        return out


def annto_units(S, st, items, corrupt):
    return _Annto(S, st, items, corrupt).units() if st and not st.get("empty") else []


# ==================== 恒安 ====================

def hengan_unit(S, r, item, corrupt, now=None):
    now = now or datetime.datetime.now()
    clean, orders = H.clean, r.get("_orders") or []
    last_slot = max(H.normalize_push_times((H.get_config().get("dailyPush") or {}).get("times")))
    departed = [o for o in orders if clean(o.get("dep"))]
    dep_last = max((clean(o["dep"]) for o in departed), default="")
    real = [o for o in orders if H._real_of_order(o) is not None]
    anchor = clean(r.get("_anchorDate")) or H.date_part(r.get("日期"))
    today = now.strftime("%Y-%m-%d")
    clock = now.strftime("%Y-%m-%d %H:%M")
    passed = clock >= "%s %s" % (anchor, GATE)
    ack = manual = ""
    if corrupt:
        code, reason = "corrupt", "发送记录读不出来，不知道发没发过"
    elif r.get("_stale"):
        code, reason = "stale", "这个基地上次没有查成功，请重新获取"
    elif item.get("isUncertain"):
        code, reason = "uncertain", "上次发送超时，请先到群里核对"
    elif r.get("_sent"):
        code, reason, ack = "sent", _md(r.get("_sentAt")), "resend"
    elif r.get("_heldKind") == "before14":
        code = "before14"
        reason = "已过 %s，请重新获取" % GATE if passed else "%s %s 后再看" % (anchor[5:], GATE)
    elif r.get("_heldKind") == "expired":
        code, reason = "expired", "%s 仍无司机且未发车" % CUTOFF
    elif r.get("_heldKind") == "wait22":
        code, reason = "wait22", "无司机且未发车"
    elif not r.get("_sendable"):
        code = "departure"
        reason = "%s，未离场" % (r.get("_logiState") or "未发车")
        if clock >= "%s %s" % (anchor, last_slot):
            manual = "已过 %s 仍未发车，发车后自动推送不会再发，要人工发" % last_slot
    else:
        code, reason = "ready", "发车 %d / %d 单" % (len(departed), len(orders))
        if anchor < today:
            manual = "自动推送只查当天，%s 的车要人工发" % anchor[5:]
        elif dep_last[:16] >= "%s %s" % (anchor, last_slot):
            manual = "%s 后才发车，自动推送不会再发，要人工发" % last_slot
    chat, group, warn = S.route_resolve("hengan", clean(r.get("服务平台")))
    customers = r.get("_customers") or []
    unit = {
        "id": "hengan::" + r["_key"], "platform": "hengan", "kind": "trip", "page": "hengan", "keys": [r["_key"]],
        "site": clean(r.get("服务平台")), "base": clean(r.get("_baseKey")), "driver": clean(r.get("司机名字")),
        "phone": clean(r.get("电话")), "plate": clean(r.get("车牌号")), "transitPlate": "",
        "time": dep_last, "planned": clean(r.get("_pickupDate")) or anchor, "anchor": anchor,
        "destination": "、".join("%s %g" % (c.get("name"), c.get("vol") or 0) for c in customers), "address": clean(r.get("收货地址")),
        # 原名和归并后的客户简称都能搜到（客户汇总按简称列）
        "customers": list(dict.fromkeys([c.get("name") for c in customers] + [H.customer_group(c.get("name")) for c in customers])),
        "warehouses": list(r.get("_whNames") or []),
        "qty": r.get("台数") or 0, "volume": r.get("体积") or 0, "gross": r.get("毛重") or 0,
        "openQty": r.get("开单台数"), "openVolume": r.get("开单体积"),
        "amount": "全部实装" if orders and len(real) == len(orders) else "部分实装" if real else "暂用开单",
        "orderNos": [clean(o.get("no")) for o in orders], "statuses": [clean(r.get("_logiState")) or "未知"],
        "lines": [{"cp": clean(o.get("no")), "status": clean(o.get("logi")), "time": clean(o.get("dep")),
                   "qty": o.get("qty") or 0, "volume": o.get("vol") or 0, "realVolume": o.get("realVol"),
                   "realQty": o.get("realQty"), "ready": bool(clean(o.get("dep"))), "counted": True} for o in orders],
        "readyCount": len(departed), "totalCount": len(orders), "message": item.get("messageText") or "",
        "group": {"name": group or "恒安群", "bound": bool(chat), "warn": warn or ""}, "sentAt": clean(r.get("_sentAt")),
        "stale": bool(r.get("_stale")), "updatedAt": clean(r.get("_updatedAt")), "manual": manual,
        "partial": bool(departed) and len(departed) < len(orders),
        "refetch": code == "before14" and passed, "pendingList": [],
        "code": code, "label": LABELS[code], "reason": reason, "ack": ack,
        "canSend": code == "ready" or (code == "sent" and bool(r.get("_sendable"))), "canExport": code != "stale",
        "defaultChecked": code == "ready",
    }
    checks = [
        _check("hg-gate", "no" if code == "before14" else "ok", "过了 %s" % GATE,
               reason if code == "before14" else "%s %s 已过" % (anchor[5:], GATE)),
        _check("hg-departed", "ok" if departed and not unit["partial"] else "warn" if departed else "no", "已实际发车",
               "%d / %d 单有发车时间%s" % (len(departed), len(orders), "，请确认另外的单是不是同车" if unit["partial"] else "")),
        _check("", "no" if code == "sent" else "warn" if code == "uncertain" else "ok", "发送去重",
               "%s 已发到%s" % (_md(unit["sentAt"]), unit["group"]["name"]) if code == "sent"
               else reason if code == "uncertain" else "这趟未发过"),
        _check("hg-real", "ok" if unit["amount"] == "全部实装" else "warn", "数量依据",
               {"全部实装": "订单员均已回填实装量", "部分实装": "%d / %d 单已回填实装量，其余暂用开单" % (len(real), len(orders)),
                "暂用开单": "尚未回填实装量，暂用开单"}[unit["amount"]]),
    ]
    if manual:
        checks.append(_check("hg-manual", "warn", "要人工发", manual))
    if not unit["group"]["bound"]:
        checks.append(_check("", "warn", "目标群", "%s还没绑定，正式发送前要绑定" % unit["group"]["name"]))
    unit["checks"] = checks
    return unit


def hengan_units(S, st, items, corrupt, now=None):
    if not st or st.get("empty"):
        return []
    by = {x["key"]: x for x in items if x["platform"] == "hengan"}
    return [hengan_unit(S, r, by.get(r.get("_key"), {}), corrupt, now) for r in st.get("summaryRows") or []]
