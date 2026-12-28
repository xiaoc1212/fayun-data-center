# -*- coding: utf-8 -*-
"""全新十屏工作台的独立后端接口模块（/api/v2/*）。

保持 server.py 精简不继续膨胀，把聚合总览、规则可解释、发送前按群核对、7 账号统一管理、
账本恢复/切换初始化、导出记录与一键打开 Excel、自定义仓库简称规则表全部收口在本模块。
"""
import datetime
import json
import os
import subprocess
import sys
import threading

import runtime_env
import verdicts
from ledger_db import LedgerCorruptError
from progress_bus import PROGRESS, JobCancelledError
import konka_units
import ledger_migration
import manual_export
import policy_catalog


def _clean(v):
    return str(v or "").strip()


def _safe_read_json(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _load_annto_state(S, prefer_console=True):
    st = {}
    if prefer_console and os.path.isfile(S.CONSOLE_STATE_PATH):
        st = _safe_read_json(S.CONSOLE_STATE_PATH)
    if not st or st.get("empty"):
        st = _safe_read_json(S.STATE_PATH)
    if not st or st.get("empty"):
        return {"empty": True, "summaryRows": [], "detailRows": []}
    # 正式归档仍需保留仅入 Excel 的单据。对外返回时再由 annto-state 过滤。
    S.annotate_rows(st)
    return st


def _load_hengan_state(S):
    H = S.HENGAN_CONSOLE
    if H is None:
        return {"empty": True, "summaryRows": []}
    st = H.read_state()
    if not st or st.get("empty"):
        return {"empty": True, "summaryRows": []}
    try:
        H.ensure_derived(st)
        H.annotate(st)
    except LedgerCorruptError as exc:
        st["ledgerCorrupt"] = True
        st["ledgerError"] = str(exc)
    except Exception:
        pass
    return st


def _load_konka_state(S):
    K = S.KONKA_CONSOLE
    if K is None:
        return {"empty": True, "rows": []}
    st = K.read_state()
    if not st or st.get("empty"):
        return {"empty": True, "rows": []}
    return st


# ---------------- 7 账号统一健康矩阵 ----------------

_HEALTHY_ACC_MSGS = {"", "凭据有效", "已存凭据", "在线有效", "在线", "登录成功"}


def _norm_account_msg(status, raw_msg):
    """三平台账号状态文案统一口径，避免出现有的写「凭据有效」、有的写「在线有效」的歧义。"""
    m = _clean(raw_msg)
    if status == "online":
        return "在线" if m in _HEALTHY_ACC_MSGS else m
    if status == "expiring":
        return "即将过期" if m in _HEALTHY_ACC_MSGS else m
    if status == "nologin":
        return m or "尚未登录"
    return m or "登录已失效，请重新登录"


def unified_accounts(S):
    """汇总安得(青佳/智链)、恒安(山东/上虞/芜湖)、康佳/新飞 共 7 个账号状态（不含任何密钥/令牌）。"""
    remarks = S.LEDGER.get_account_remarks() if hasattr(S.LEDGER, "get_account_remarks") else {}
    out = []
    # 1) 安得账号池
    for a in S.ANNTO.account_statuses():
        ok = a.get("ok")
        has_cookie = bool(a.get("savedAt"))
        exp_sec = int(a.get("earliestExpiresInSec", -1))
        if ok is True:
            status = "expiring" if (0 <= exp_sec < 43200) else "online"
        elif ok is False:
            status = "expired"
        elif has_cookie:
            status = "online"
        else:
            status = "nologin"
        badge = ""
        if status in ("nologin", "expired"):
            badge = "需登录"
        elif status == "expiring":
            badge = "快到期"
        scope_parts = []
        if a.get("sites"):
            scope_parts.append("平台：" + "、".join(a["sites"]))
        if a.get("destCities"):
            scope_parts.append("报价 %d 城" % len(a["destCities"]))
        default_name = "青佳" if a["id"] == "main" and "青佳" in a["name"] else ("智链" if a["id"] == "zhilian" and "智链" in a["name"] else a["name"])
        remark = remarks.get(("annto", a["id"])) or ""
        login_user = _clean(a.get("loginUser"))
        login_acct = _clean(a.get("loginAccount")) or login_user
        status_msg = _norm_account_msg(status, a.get("message"))
        detail = ("已登录：%s · %s" % (login_user, status_msg)) if login_user else status_msg
        out.append({
            "platform": "annto",
            "platformLabel": "安得",
            "key": a["id"],
            "name": remark or default_name,
            "defaultName": default_name,
            "remark": remark,
            "fullName": a["name"],
            "loginUser": login_user,
            "loginAccount": login_acct,
            "displayName": _clean(a.get("displayName")),
            "identityKey": login_acct.lower(),
            "carriers": a.get("carriers") or [],
            "scopeText": "；".join(scope_parts) if scope_parts else "全部平台（不含佛山发群）",
            "status": status,
            "statusText": status_msg,
            "badge": badge,
            "detail": detail,
            "expireAt": a.get("earliestExpiresAt") or "",
            "checkedAt": a.get("checkedAt") or a.get("savedAt") or "",
            "loginState": a.get("loginState") or "",
            "loginMessage": a.get("loginMessage") or "",
            "refreshMode": a.get("refresh") or "edge-cdp",
            "duplicateOf": "",
        })

    # 2) 恒安三基地
    H = S.HENGAN_CONSOLE
    if H is not None and hasattr(H.HA, "public_accounts"):
        for a in H.HA.public_accounts():
            raw_st = a.get("status") or "nologin"
            left_days = a.get("leftDays")
            if raw_st == "online" and left_days is not None and left_days <= 1.0:
                status = "expiring"
            elif raw_st == "online":
                status = "online"
            elif raw_st in ("expired", "error"):
                status = "expired"
            else:
                status = "nologin"
            badge = "需登录" if status in ("nologin", "expired") else ("快到期" if status == "expiring" else "")
            default_name = a["name"]
            remark = remarks.get(("hengan", a["key"])) or ""
            uname = _clean(a.get("userName"))
            uacc = _clean(a.get("loginAccount"))
            tenant = _clean(a.get("tenant"))
            if uname and uacc:
                login_user = "%s（%s）" % (uname, uacc)
            else:
                login_user = uname or uacc
            status_msg = _norm_account_msg(status, a.get("lastMsg"))
            detail = ("已登录：%s · %s" % (login_user, status_msg)) if login_user else status_msg
            id_key = ("%s|%s" % (uacc.lower(), tenant)) if uacc else ""
            out.append({
                "platform": "hengan",
                "platformLabel": "恒安",
                "key": a["key"],
                "name": remark or default_name,
                "defaultName": default_name,
                "remark": remark,
                "fullName": "恒安 · " + (remark or default_name),
                "loginUser": login_user,
                "loginAccount": uacc,
                "identityKey": id_key,
                "scopeText": a.get("tenantName") or a["name"],
                "status": status,
                "statusText": status_msg,
                "badge": badge,
                "detail": detail,
                "expireAt": a.get("expireAt") or "",
                "checkedAt": a.get("lastCheckAt") or a.get("lastOkAt") or "",
                "loginState": a.get("loginState") or "",
                "loginMessage": a.get("loginMessage") or "",
                "refreshMode": "edge-cdp",
                "duplicateOf": "",
            })

    # 3) 康佳 / 新飞
    K = S.KONKA_CONSOLE
    if K is not None:
        for a in K.KA.public_accounts():
            raw_st = a.get("status") or "nologin"
            status = "online" if raw_st == "online" else ("expired" if raw_st in ("expired", "error") else "nologin")
            badge = "需登录" if status in ("nologin", "expired") else ""
            default_name = a["name"]
            remark = remarks.get(("konka", a["key"])) or ""
            sname = _clean(a.get("scopeName"))
            scode = _clean(a.get("scopeCode"))
            luser = _clean(a.get("loginUser"))
            lacct = _clean(a.get("loginAccount"))
            scope_lbl = ("%s（%s）" % (sname, scode)) if (sname and scode) else (sname or scode)
            login_user = ("%s / %s" % (luser, scope_lbl)) if (luser and scope_lbl) else (luser or scope_lbl)
            status_msg = _norm_account_msg(status, a.get("lastMsg"))
            detail = ("已登录：%s · %s" % (login_user, status_msg)) if (login_user and status != "nologin") else status_msg
            out.append({
                "platform": "konka",
                "platformLabel": "敏思达",
                "key": a["key"],
                "name": remark or default_name,
                "defaultName": default_name,
                "remark": remark,
                "fullName": "敏思达 · " + (remark or default_name),
                "loginUser": login_user if status != "nologin" else "",
                "loginAccount": lacct or scode or luser,
                "identityKey": (scode or lacct or luser).lower() if status != "nologin" else "",
                "scopeText": "独立账号 · 只读",
                "status": status,
                "statusText": status_msg,
                "badge": badge,
                "detail": detail,
                "expireAt": "",
                "checkedAt": a.get("lastOkAt") or a.get("loginAt") or "",
                "loginState": a.get("loginState") or "",
                "loginMessage": a.get("loginMessage") or "",
                "refreshMode": "edge-cdp",
                "duplicateOf": "",
            })

    # 检测同平台重复登录同一账号（标出 duplicateOf 提醒人工换号）
    seen_ident = {}
    for item in out:
        ik = item.pop("identityKey", "")
        if not ik:
            continue
        sig = (item["platform"], ik)
        if sig in seen_ident:
            first = seen_ident[sig]
            item["duplicateOf"] = first["name"]
            if not first.get("duplicateOf"):
                first["duplicateOf"] = item["name"]
            item["detail"] = "⚠️ 与「%s」重复登录同一账号 · %s" % (first["name"], item["detail"])
        else:
            seen_ident[sig] = item
    return out


# ---------------- 规则可解释（「为什么这样算」） ----------------

def explain_annto_dest(S, addr, city=None, receivers=None, site=None, cat=None):
    """返回简称结果以及命中的具体规则说明，供右侧「为什么这样算」直接呈现。"""
    label = S.dest_shortname(addr, city=city, receivers=receivers, site=site, cat=cat)
    s = S._norm_dest_text(addr)
    rtext = S._norm_dest_text(" ".join(_clean(x) for x in (receivers or []) if _clean(x)))
    c = _clean(city) or S.delivery_city(addr)
    reason = "没有匹配的规则，按地址写"
    is_fallback = False
    if not s:
        reason = "缺少收货地址，按城市写"
        is_fallback = True
    else:
        ch = S._match_custom_warehouse_rule(s, rtext, c, site)
        if ch is not None:
            reason = "匹配自定义仓库规则「%s」" % ch.get("name")
        elif c and S._is_external_hengan_cat(cat) and any(k in s for k in S.HENGAN_ADDR_KEYWORDS):
            reason = "恒安外部非家电业务，按收货仓库名显示"
        elif c == "潍坊" and _clean(cat) and any(k in _clean(cat) for k in S.BINGXI_CAT_KEYWORDS) and any(k in s for k in S.WEIFANG_CHUANHUA_ADDR_KW):
            reason = "冰洗发潍坊规则：传化地址统一归入潍坊中心仓"
        elif label.endswith("客户"):
            reason = "未匹配到仓库对照表，已模糊为「城市+客户」防暴露小客户地址"
            is_fallback = True
        else:
            wuhu = "芜湖" in _clean(site)
            rules = (S.WUHU_SHORTNAME_RULES if wuhu else []) + S.CUSTOMER_HUB_RULES + S.DEST_SHORTNAME_RULES + S.BINGXI_SHORTNAME_RULES
            hit_name = ""
            for rule in rules:
                if rule.get("city") and c != rule["city"]:
                    continue
                if any(k not in s for k in (rule.get("all") or ())):
                    continue
                if any(k not in rtext for k in (rule.get("recvAll") or ())):
                    continue
                ak = rule.get("any") or ()
                if ak and not any(k in s for k in ak):
                    continue
                rk = rule.get("recv") or ()
                if rk and not any(k in rtext for k in rk):
                    continue
                if any(k in s for k in (rule.get("none") or ())):
                    continue
                hit_name = rule["name"]
                break
            if hit_name and hit_name == label:
                reason = "匹配内置仓库对照表「%s」" % hit_name
            elif hit_name and hit_name != label:
                reason = "同址按收货客户渠道细分（原仓 %s → %s）" % (hit_name, label)
            elif "中心仓" in label:
                reason = "按地址含安得/美安/中心仓关键词归类"
            else:
                reason = "按客户渠道/品牌关键词识别为「%s」" % label
    return {"label": label, "reason": reason, "fallback": is_fallback}


def _explain_annto_row(S, st, r, didx=None):
    reasons = []
    site = _clean(r.get("服务平台"))
    plate = _clean(r.get("车牌号"))
    ocr = _clean(r.get("_ocrPlate"))
    acc = _clean(r.get("_accountName")) or ("智链" if r.get("_accountId") == "zhilian" else "青佳")
    reasons.append({"title": "数据来源", "detail": "安得 · %s（%s）" % (acc, site or "-")})
    if ocr and plate and ocr != plate:
        reasons.append({"title": "群消息车牌", "detail": "拍照识别 %s；订单当前在途车牌 %s" % (ocr, plate)})
    elif ocr:
        reasons.append({"title": "群消息车牌", "detail": "拍照识别 %s" % ocr})
    else:
        reasons.append({"title": "群消息车牌", "detail": "取订单当前车牌 %s" % (plate or "-")})

    # 简称来源
    groups = S.vehicle_addresses(r, didx if didx is not None else S.vehicle_detail_index(st))
    dest_notes = []
    has_fallback = False
    for g in groups[:3]:
        segs = S.anto_volume_segments(g, full=True)
        if segs:
            for sg in segs[:2]:
                ex = explain_annto_dest(S, sg.get("addr"), sg.get("city"), sg.get("receivers"), site=site, cat=sg.get("cat"))
                if ex["fallback"]:
                    has_fallback = True
                dest_notes.append("%s（%s）" % (ex["label"], ex["reason"]))
        else:
            ex = explain_annto_dest(S, g.get("addr"), g.get("city"), None, site=site)
            if ex["fallback"]:
                has_fallback = True
            dest_notes.append("%s（%s）" % (ex["label"], ex["reason"]))
    if dest_notes:
        reasons.append({"title": "仓库简称", "detail": "；".join(dict.fromkeys(dest_notes))})

    cps = S.cp_tokens(r)
    if r.get("_held"):
        pend = "、".join((r.get("_heldPending") or [])[:4])
        reasons.append({"title": "未齐套，先不发", "detail": "%s%s" % (r.get("_heldReason") or "有未装车单据", ("：" + pend) if pend else "")})
    elif r.get("_unverified"):
        reasons.append({"title": "齐套未核实", "detail": "%s。人工确认装齐后也可以发送" % S.UNVERIFIED_REASON})
    elif r.get("_mixed"):
        reasons.append({"title": "新旧单混装", "detail": "同一司机这一车里有发过的 CP，已拦下，核对后可以人工发送"})
    elif r.get("_repost"):
        rp_txt = "；".join("%s：%s → %s" % (x.get("cp"), x.get("from"), x.get("to")) for x in r["_repost"])
        reasons.append({"title": "车牌改动待补发", "detail": "在途车牌已变更（最多补发 1 次）：%s" % rp_txt})
    elif r.get("_sendUncertain"):
        reasons.append({"title": "上次发送超时", "detail": "未能确认企微群是否已收到，请先对照群记录后再处理"})
    elif r.get("_sent"):
        reasons.append({"title": "齐套与状态", "detail": "%d 张 CP 已发送（%s）" % (len(cps), r.get("_sentAt") or "-")})
    else:
        reasons.append({"title": "齐套与状态", "detail": "%d 张 CP 均已就绪，可发送" % len(cps)})
    return reasons, has_fallback


def _explain_hengan_row(r):
    reasons = [
        {"title": "数据来源", "detail": "恒安 · %s（%s）" % (r.get("服务平台") or "-", r.get("_logiState") or "-")},
    ]
    if r.get("_hasReal"):
        reasons.append({
            "title": "数量依据",
            "detail": "采用订单员回填实装量：%s 件 / %s 方（开单 %s 件 / %s 方）" % (
                r.get("台数"), r.get("体积"), r.get("开单台数"), r.get("开单体积")),
        })
    else:
        reasons.append({"title": "数量依据", "detail": "尚未回填实装量，暂用开单"})
    if r.get("_held"):
        reasons.append({"title": "等待原因", "detail": r.get("_heldReason") or "未满足发车/14:00 发送条件"})
    elif not r.get("_sendable"):
        reasons.append({"title": "等待原因", "detail": "当前未实际发车（仅在途趟次可发送）"})
    elif r.get("_sent"):
        reasons.append({"title": "发送状态", "detail": "已发送（%s）" % (r.get("_sentAt") or "-")})
    else:
        reasons.append({"title": "发送状态", "detail": "已在途且满足发送条件"})
    return reasons


def _annto_message_for_row(S, st, r):
    try:
        units = S.build_manual_send_units(st, [r])
        if units:
            return units[0].get("msg") or ""
    except Exception:
        pass
    try:
        msgs = S.build_vehicle_messages(st, rows=[r])
        if msgs:
            return msgs[0]
    except Exception:
        pass
    return ""


def _destination_brief_annto(S, st, r, didx=None):
    groups = S.vehicle_addresses(r, didx if didx is not None else S.vehicle_detail_index(st))
    site = _clean(r.get("服务平台"))
    labs = []
    for g in groups:
        segs = S.anto_volume_segments(g, full=True)
        if segs:
            for sg in segs:
                lab = S.dest_shortname(sg.get("addr"), sg.get("city"), sg.get("receivers"), site=site, cat=sg.get("cat"))
                if lab and lab not in labs:
                    labs.append(lab)
        else:
            lab = S.dest_shortname(g.get("addr"), g.get("city"), None, site=site)
            if lab and lab not in labs:
                labs.append(lab)
    return " / ".join(labs[:3]) if labs else (_clean(r.get("收货地址"))[:18] or "-")


def _konka_route_fn(S):
    def route(name):
        chat, group, warn = S.route_resolve("konka", name)
        return group or konka_units.DEFAULT_GROUP, bool(chat), warn
    return route


def konka_page_units(S, st, corrupt=False):
    """敏思达的待发计划和发运记录（带去重发送记录、结果不明与分群路由）。"""
    if st.get("empty"):
        return []
    hist_rows = {}
    if not corrupt and S.KONKA_CONSOLE is not None:
        try:
            hist_rows = S.KONKA_CONSOLE.load_history().get("rows") or {}
        except LedgerCorruptError:
            corrupt = True
    uncertain_kk = {u.get("unit_key") for u in S.LEDGER.list_uncertain_attempts("konka")} if not corrupt else set()
    return konka_units.plans(st) + konka_units.records(
        st, S.KONKA_CONSOLE.read_confirmed(), _konka_route_fn(S),
        history=hist_rows, uncertain=uncertain_kk, corrupt=corrupt,
    )


# ---------------- 总览聚合 ----------------

def build_overview(S):
    ledger_st = S.LEDGER.status(S._ledger_mirrors())
    corrupt = bool(ledger_st.get("corrupt"))
    accounts = unified_accounts(S)
    annto_st = _load_annto_state(S, prefer_console=True)
    hengan_st = _load_hengan_state(S)
    konka_st = _load_konka_state(S)
    uncertain_hg = {u.get("unit_key") for u in S.LEDGER.list_uncertain_attempts("hengan")}

    items = []
    # 1) 安得车辆
    annto_didx = S.vehicle_detail_index(annto_st)
    for r in annto_st.get("summaryRows") or []:
        rk = r.get("_key") or S.summary_row_key(r)
        site = _clean(r.get("服务平台"))
        cid, gname, rwarn = S.route_resolve("annto", site)
        reasons, has_fallback = _explain_annto_row(S, annto_st, r, didx=annto_didx)
        msg_text = _annto_message_for_row(S, annto_st, r)
        acc_label = _clean(r.get("_accountName")) or ("智链" if r.get("_accountId") == "zhilian" else "青佳")
        is_sent = bool(r.get("_sent"))
        is_held = bool(r.get("_held"))
        is_unverified = bool(r.get("_unverified")) and not is_held
        is_mixed = bool(r.get("_mixed"))
        is_repost = bool(r.get("_repost")) and not is_mixed
        is_uncertain = bool(r.get("_sendUncertain"))

        if corrupt:
            bucket, tag = "review", "发送记录异常·禁止发送"
        elif is_uncertain:
            bucket, tag = "review", "发送超时·结果不明"
        elif r.get("_stale") or (is_held and not is_sent):
            bucket, tag = "waiting", "账号获取失败" if r.get("_stale") else "未齐套"
        elif is_unverified and not is_sent:
            bucket, tag = "waiting", "齐套未核实"
        elif is_mixed:
            bucket, tag = "review", "新旧单混装·请核对"
        elif is_repost:
            bucket, tag = "review", "车牌改动·待补发"
        elif is_sent:
            bucket, tag = "sent", "已发送"
        elif has_fallback:
            bucket, tag = "review", "未匹配仓库·建议核对"
        else:
            bucket, tag = "ready", "可发"

        items.append({
            "id": "annto::" + rk,
            "platform": "annto",
            "platformLabel": "安得",
            "accountName": acc_label,
            "key": rk,
            "bucket": bucket,
            "statusTag": tag,
            "canSend": not corrupt and not r.get("_stale") and not is_uncertain,
            "defaultChecked": (not corrupt and not r.get("_autoSendBlocked") and not r.get("_stale")
                               and not is_held and not is_unverified and not is_mixed and not is_sent and not is_uncertain),
            "isResend": is_sent,
            "isHeld": is_held,
            "isUnverified": is_unverified,
            "isRepost": is_repost,
            "isUncertain": is_uncertain,
            "plate": _clean(r.get("_ocrPlate")) or _clean(r.get("车牌号")),
            "inTransitPlate": _clean(r.get("车牌号")),
            "driver": _clean(r.get("司机名字")),
            "phone": _clean(r.get("电话")),
            "site": site,
            "destination": _destination_brief_annto(S, annto_st, r, didx=annto_didx),
            "qty": r.get("台数") or 0,
            "volume": r.get("体积") or 0,
            "gross": r.get("毛重") or 0,
            "time": _clean(r.get("日期")),
            "docStatus": _clean(r.get("_status")),
            "orderNo": _clean(r.get("cp单号")),
            "address": _clean(r.get("收货地址")),
            "sentAt": _clean(r.get("_sentAt")),
            "savedAt": _clean(r.get("_savedAt")),
            "targetGroup": gname or "默认推送群",
            "targetChatId": cid or "",
            "routeWarn": rwarn or "",
            "messageText": msg_text,
            "explain": reasons,
            "heldReason": "账号查询失败，请重新查询" if r.get("_stale")
                           else S.UNVERIFIED_REASON if is_unverified else _clean(r.get("_heldReason")),
            "heldPending": list(r.get("_heldPending") or []),
        })

    # 2) 恒安车辆
    H = S.HENGAN_CONSOLE
    if H is not None:
        for r in hengan_st.get("summaryRows") or []:
            rk = r.get("_key") or ""
            base_name = _clean(r.get("服务平台"))
            cid, gname, rwarn = S.route_resolve("hengan", base_name)
            is_sent = bool(r.get("_sent"))
            is_held = bool(r.get("_held"))
            sendable = bool(r.get("_sendable"))
            if r.get("_stale"):
                r["_heldReason"] = "上次查询失败，请重新查询"
            is_uncertain = rk in uncertain_hg
            if corrupt:
                bucket, tag = "review", "发送记录异常·禁止发送"
            elif is_uncertain:
                bucket, tag = "review", "发送超时·结果不明"
            elif is_sent:
                bucket, tag = "sent", "已发送"
            elif is_held or not sendable:
                bucket, tag = "waiting", (r.get("_heldReason") or "未实际发车")[:14]
            else:
                bucket, tag = "ready", "可发"
            custs = [c.get("name") for c in (r.get("_customers") or []) if c.get("name")]
            items.append({
                "id": "hengan::" + rk,
                "platform": "hengan",
                "platformLabel": "恒安",
                "accountName": base_name,
                "key": rk,
                "bucket": bucket,
                "statusTag": tag,
                "canSend": (not corrupt) and sendable,
                "defaultChecked": (not corrupt) and (bucket == "ready"),
                "isResend": is_sent,
                "isHeld": is_held or (not sendable),
                "isRepost": False,
                "isUncertain": is_uncertain,
                "plate": _clean(r.get("车牌号")),
                "inTransitPlate": _clean(r.get("车牌号")),
                "driver": _clean(r.get("司机名字")),
                "phone": _clean(r.get("电话")),
                "site": base_name,
                "destination": " / ".join(custs[:3]) if custs else (_clean(r.get("收货地址"))[:18] or "-"),
                "qty": r.get("台数") or 0,
                "volume": r.get("体积") or 0,
                "gross": r.get("毛重") or 0,
                "plannedVolume": r.get("开单体积"),
                "hasReal": bool(r.get("_hasReal")),
                "time": _clean(r.get("日期")),
                "orderNo": _clean(r.get("cp单号")),
                "address": _clean(r.get("收货地址")),
                "sentAt": _clean(r.get("_sentAt")),
                "savedAt": _clean(r.get("_savedAt")),
                "targetGroup": gname or "恒安测试",
                "targetChatId": cid or "",
                "routeWarn": rwarn or "",
                "messageText": H.build_trip_message(r),
                "explain": _explain_hengan_row(r),
                "heldReason": _clean(r.get("_heldReason")),
                "heldPending": [],
            })

    counts = {
        "ready": sum(1 for x in items if x["bucket"] == "ready"),
        "review": sum(1 for x in items if x["bucket"] == "review"),
        "waiting": sum(1 for x in items if x["bucket"] == "waiting"),
        "sent": sum(1 for x in items if x["bucket"] == "sent"),
        "total": len(items),
    }

    # 后台定时推送是否比手动视图更新
    bg_state = _safe_read_json(S.STATE_PATH)
    has_bg_update = bool(
        bg_state.get("exportedAt")
        and annto_st.get("exportedAt")
        and bg_state.get("exportedAt") > annto_st.get("exportedAt")
    )

    issue_accounts = [a for a in accounts if a["status"] != "online"]
    return {
        "ok": True,
        "testMode": not runtime_env.is_live(),
        "version": S.VERSION,
        "ledger": ledger_st,
        "accounts": accounts,
        "accountSummary": {
            "total": len(accounts),
            "online": sum(1 for a in accounts if a["status"] == "online"),
            "expiring": sum(1 for a in accounts if a["status"] == "expiring"),
            "needLogin": sum(1 for a in accounts if a["status"] in ("nologin", "expired")),
            "issues": [{"platform": a["platform"], "name": a["name"], "status": a["status"],
                        "badge": a["badge"], "detail": a["detail"]} for a in issue_accounts],
        },
        "wecom": {
            "service": S.SERVICE.status(),
            "personalTargets": S.personal_targets(),
            "routes": S.get_routes(),
        },
        "counts": counts,
        "items": items,
        "units": {"annto": verdicts.annto_units(S, annto_st, items, corrupt),
                  "hengan": verdicts.hengan_units(S, hengan_st, items, corrupt),
                  "konka": konka_page_units(S, konka_st, corrupt=corrupt)},
        "now": S.state_now(),
        "platformMeta": {
            "annto": {
                "empty": bool(annto_st.get("empty")),
                "exportedAt": annto_st.get("exportedAt") or "",
                "start": annto_st.get("start") or "",
                "end": annto_st.get("end") or "",
                "dataComplete": annto_st.get("dataComplete", True),
                "accountErrors": annto_st.get("accountErrors") or [],
                "hasBackgroundUpdate": has_bg_update,
            },
            "hengan": {
                "empty": bool(hengan_st.get("empty")),
                "exportedAt": hengan_st.get("exportedAt") or "",
                "start": hengan_st.get("start") or "",
                "end": hengan_st.get("end") or "",
                "dataComplete": hengan_st.get("coverageComplete", not bool(hengan_st.get("errors"))),
                "errors": hengan_st.get("errors") or [],
            },
            "konka": {
                "empty": bool(konka_st.get("empty")),
                "queriedAt": konka_st.get("queriedAt") or "",
                "start": konka_st.get("start") or "",
                "end": konka_st.get("end") or "",
                "dataComplete": konka_st.get("complete", True),
                "results": konka_st.get("results") or [],
            },
        },
        "uncertainAttempts": S.LEDGER.list_uncertain_attempts(),
    }


# ---------------- 发送前核对（按目标群分组 + 标红重发/扣留/超时不明） ----------------

def missing_accounts(S, state, rows):
    """发送这些车之前必须查成功、但目前没有成功的账号名。

    芜湖清水只看能取到它的账号（智链的取数范围只有无锡，它掉线不影响清水）；
    其他中心沿用原规则，所有账号都要查成功，因为无锡的一车可能由两个账号的单拼成。
    """
    if state.get("dataComplete") is not False:
        return []
    results = state.get("scopeResults") or [dict(r, key=r.get("id")) for r in state.get("accountResults") or []]
    failed = {r.get("key"): r.get("name") or r.get("key") for r in results if not r.get("ok")}
    if not failed:
        return ["部分账号"]
    if rows and all(S.site_driver_plate_rule(r) for r in rows):
        covering = {a["id"] for a in S.ANNTO.enabled_accounts()
                    if not a["client"].sites or any(a["client"].row_in_scope(
                        {"siteName": r.get("服务平台"), "receiverDetailAddr": r.get("收货地址")}) for r in rows)}
        failed = {k: v for k, v in failed.items() if k in covering}
    return list(failed.values())


def build_send_preview(S, body, states=None):
    ledger_st = S.LEDGER.status(S._ledger_mirrors())
    if ledger_st.get("corrupt"):
        return 409, {"ok": False, "ledgerCorrupt": True,
                     "message": "发送记录损坏，已停止发送：%s" % ledger_st.get("reason")}
    selected = body.get("items") or []
    custom_map = body.get("customMessages") if isinstance(body.get("customMessages"), dict) else {}
    if not selected:
        return 400, {"ok": False, "message": "请先勾选要发送的车辆"}

    if states is None:
        states = {
            "annto": _load_annto_state(S, prefer_console=True),
            "hengan": _load_hengan_state(S),
            "konka": _load_konka_state(S),
        }
    elif "konka" not in states:
        states = dict(states, konka=_load_konka_state(S))
    annto_st, hengan_st, konka_st = states["annto"], states["hengan"], states["konka"]
    if "revision" in body:
        platforms = {it.get("platform") for it in selected}
        if len(platforms) != 1 or not platforms.issubset(states):
            return 400, {"ok": False, "message": "请在同一个可发送平台中选择车辆"}
        plat_one = next(iter(platforms))
        st = states[plat_one]
        rev = st.get("revision") or st.get("exportedAt") or st.get("queriedAt")
        if not body["revision"] or body["revision"] != rev:
            return 409, {"ok": False, "message": "查询结果已更新，请刷新后重新选择"}
        if plat_one == "annto":
            keys = {_clean(it.get("key")) for it in selected}
            missing = missing_accounts(S, st, [r for r in st.get("summaryRows") or [] if r.get("_key") in keys])
            if missing:
                return 409, {"ok": False, "message": "安得数据不完整（%s没有查成功），请重新获取数据" % "、".join(missing)}
        elif plat_one == "konka" and st.get("complete") is False:
            bad = [r.get("name") or r.get("key") for r in (st.get("scopeResults") or st.get("results") or []) if not r.get("ok")]
            return 409, {"ok": False, "message": "敏思达数据不完整（%s没有查成功），请重新获取数据" % ("、".join(bad) or "部分账号")}
    annto_by_key = {r.get("_key") or S.summary_row_key(r): r for r in (annto_st.get("summaryRows") or [])}
    hengan_by_key = {r.get("_key"): r for r in (hengan_st.get("summaryRows") or [])}
    konka_records = [u for u in konka_page_units(S, konka_st, corrupt=False) if u.get("page") == "records"]
    konka_by_key = {k: u for u in konka_records for k in u["keys"]}
    uncertain_annto = {u.get("unit_key") for u in S.LEDGER.list_uncertain_attempts("annto")}
    uncertain_hengan = {u.get("unit_key") for u in S.LEDGER.list_uncertain_attempts("hengan")}

    groups = {}
    group_order = []
    resend_count = held_count = uncertain_count = total_msgs = 0

    def add_card(gname, chat_id, warn, card):
        nonlocal total_msgs
        gid = chat_id or ("unbound:" + (gname or "默认推送群"))
        if gid not in groups:
            groups[gid] = {"groupName": gname or "默认推送群", "chatId": chat_id or "",
                           "routeWarn": warn or "", "cards": []}
            group_order.append(gid)
        groups[gid]["cards"].append(card)
        total_msgs += 1

    # 按平台分组计算实际要发出的消息单元（安得芜湖清水同司机、敏思达康佳+新飞同车均按真实规则合并）
    annto_rows = []
    hengan_rows = []
    konka_keys = []
    for item in selected:
        plat = _clean(item.get("platform"))
        key = _clean(item.get("key"))
        if plat == "konka" and key in konka_by_key:
            if key not in konka_keys:
                konka_keys.append(key)
        elif plat == "annto" and key in annto_by_key:
            annto_rows.append(annto_by_key[key])
        elif plat == "hengan" and key in hengan_by_key:
            if hengan_by_key[key].get("_stale"):
                return 409, {"ok": False, "message": "该基地查询失败，请重新查询"}
            hengan_rows.append(hengan_by_key[key])
        else:
            return 409, {"ok": False, "message": "车辆已变化，请刷新后重新选择"}

    if annto_rows:
        units = S.build_manual_send_units(annto_st, annto_rows)
        annto_hist = S.load_history_safe()[0]
        for u in units:
            rows_u = u.get("rows") or [u["row"]]
            if any(rx.get("_stale") for rx in rows_u):
                return 409, {"ok": False, "message": "整车含查询失败的旧单据，请先重新查询"}
            r0 = rows_u[0]
            uk = r0.get("_key") or S.summary_row_key(r0)
            cid, gname, rwarn = S.route_resolve("annto", _clean(r0.get("服务平台")))
            is_resend = any(bool(rx.get("_sent")) for rx in rows_u)
            if u.get("mergedByDriver") or S.site_driver_plate_rule(r0):
                # 混有旧单要按重发确认；全车都发过、只是改了车牌的，是正常补发，不用当重发确认
                old, new = S.truck_sent_split(annto_hist, rows_u)
                is_resend = bool(old) and (bool(new) or not any(rx.get("_repost") for rx in rows_u))
            unready = [rx for rx in rows_u if not rx.get("_sent") and (rx.get("_held") or rx.get("_unverified"))]
            is_held = bool(unready)
            is_uncertain = any((rx.get("_key") or S.summary_row_key(rx)) in uncertain_annto for rx in rows_u)
            if is_resend:
                resend_count += 1
            if is_held:
                held_count += 1
            if is_uncertain:
                uncertain_count += 1
            edited = custom_map.get("annto::" + uk) or custom_map.get(uk)
            text = edited.strip() if isinstance(edited, str) and edited.strip() else (u.get("msg") or "")
            add_card(gname, cid, rwarn, {
                "id": "annto::" + uk,
                "platform": "annto",
                "platformLabel": "安得",
                "keys": [rx.get("_key") or S.summary_row_key(rx) for rx in rows_u],
                "primaryKey": uk,
                "plate": _clean(u.get("plate")) or _clean(r0.get("_ocrPlate")) or _clean(r0.get("车牌号")),
                "driver": _clean(r0.get("司机名字")),
                "site": _clean(r0.get("服务平台")),
                "isResend": is_resend,
                "isHeld": is_held,
                "isUnverified": any(rx.get("_unverified") for rx in unready),
                "heldKeys": [rx.get("_key") or S.summary_row_key(rx) for rx in unready],
                "isUncertain": is_uncertain,
                "edited": bool(isinstance(edited, str) and edited.strip()),
                "text": text,
                "heldReason": next((_clean(rx.get("_heldReason")) or S.UNVERIFIED_REASON for rx in unready), ""),
            })

    H = S.HENGAN_CONSOLE
    if hengan_rows and H is not None:
        for r in hengan_rows:
            rk = r.get("_key") or ""
            cid, gname, rwarn = S.route_resolve("hengan", _clean(r.get("服务平台")))
            is_resend = bool(r.get("_sent"))
            is_held = bool(r.get("_held")) or (not bool(r.get("_sendable")))
            is_uncertain = rk in uncertain_hengan
            if is_resend:
                resend_count += 1
            if is_held:
                held_count += 1
            if is_uncertain:
                uncertain_count += 1
            edited = custom_map.get("hengan::" + rk) or custom_map.get(rk)
            text = edited.strip() if isinstance(edited, str) and edited.strip() else H.build_trip_message(r)
            add_card(gname, cid, rwarn, {
                "id": "hengan::" + rk,
                "platform": "hengan",
                "platformLabel": "恒安",
                "keys": [rk],
                "primaryKey": rk,
                "plate": _clean(r.get("车牌号")),
                "driver": _clean(r.get("司机名字")),
                "site": _clean(r.get("服务平台")),
                "isResend": is_resend,
                "isHeld": is_held,
                "isUncertain": is_uncertain,
                "edited": bool(isinstance(edited, str) and edited.strip()),
                "text": text,
                "heldReason": _clean(r.get("_heldReason")),
            })

    if konka_keys:
        want_k = set(konka_keys)
        chosen_k = [u for u in konka_records if want_k & set(u["keys"])]
        if {k for u in chosen_k for k in u["keys"]} != want_k:
            return 409, {"ok": False, "message": "同车的康佳和新飞配载单不能拆开发送，请刷新后重选"}
        for u in chosen_k:
            if u.get("stale"):
                return 409, {"ok": False, "message": "包含获取失败的旧数据，请先重新获取"}
            if not u.get("canSend") and u.get("code") != "uncertain":
                return 409, {"ok": False, "message": "这辆车当前不可发送（%s）" % (u.get("reason") or u.get("label"))}
            pk = u["keys"][0]
            cid, gname, rwarn = S.route_resolve("konka", u.get("routeSite") or u.get("account") or "")
            is_resend = u["code"] in ("sent", "mixed")
            is_uncertain = u["code"] == "uncertain"
            if is_resend:
                resend_count += 1
            if is_uncertain:
                uncertain_count += 1
            edited = custom_map.get("konka::" + pk) or custom_map.get(pk)
            text = edited.strip() if isinstance(edited, str) and edited.strip() else (u.get("message") or "")
            add_card(gname or konka_units.DEFAULT_GROUP, cid, rwarn, {
                "id": "konka::" + pk,
                "platform": "konka",
                "platformLabel": "敏思达",
                "keys": list(u["keys"]),
                "primaryKey": pk,
                "plate": _clean(u.get("plate")) or "没有车牌",
                "driver": _clean(u.get("driver")),
                "site": _clean(u.get("site")),
                "isResend": is_resend,
                "isHeld": False,
                "isUncertain": is_uncertain,
                "edited": bool(isinstance(edited, str) and edited.strip()),
                "text": text,
                "heldReason": "",
            })

    if total_msgs == 0:
        return 400, {"ok": False, "message": "没有匹配到可核对的车辆，请刷新后重选"}

    return 200, {
        "ok": True,
        "testMode": not runtime_env.is_live(),
        "summary": {
            "totalMessages": total_msgs,
            "groupCount": len(group_order),
            "resendCount": resend_count,
            "heldCount": held_count,
            "uncertainCount": uncertain_count,
        },
        "groups": [groups[gid] for gid in group_order],
    }


def _check_confirmation(S, body, states):
    """沿用同一份快照复算分组，避免预览后车辆、去重状态或目的群发生变化。"""
    selected, expected = [], {}
    for item in body.get("items") or []:
        keys = item.get("keys")
        primary = item.get("primaryKey")
        if not isinstance(keys, list) or primary not in keys or primary in expected or not _clean(item.get("text")):
            return 400, {"ok": False, "message": "请重新核对车辆和消息内容"}
        expected[primary] = item
        selected.extend({"platform": item.get("platform"), "key": k} for k in keys)
    status, preview = build_send_preview(S, {"items": selected, "revision": body.get("revision")}, states)
    if status != 200:
        return status, preview
    for group in preview["groups"]:
        for card in group["cards"]:
            item = expected.pop(card["primaryKey"], None)
            if not item or set(item["keys"]) != set(card["keys"]) or card["isUncertain"]:
                return 409, {"ok": False, "message": "车辆或发送记录已变化，请重新核对"}
            if card["isHeld"]:
                # v3.79 允许人工提前发安得，恒安仍必须满足时间和实际发车条件。
                if (card["platform"] != "annto" or body.get("ack") is not True
                        or item.get("earlyKeys") != card["heldKeys"]):
                    return 409, {"ok": False, "message": "请逐车核对尚未齐套的安得订单并确认提前发送"}
            elif item.get("earlyKeys"):
                return 409, {"ok": False, "message": "齐套情况已变化，请重新核对"}
            if not body.get("personal") and (
                    item.get("chatId") != group["chatId"] or card["isResend"] != item.get("isResend")
                    or (card["isResend"] and body.get("ack") is not True)):
                return 409, {"ok": False, "message": "发送记录或目标群需要重新核对"}
    if expected:
        return 409, {"ok": False, "message": "车辆已变化，请重新核对"}


def execute_send_confirm(S, body):
    """在用户完成「3 发送前核对」后执行真实发送（或发个人单聊）。"""
    ledger_st = S.LEDGER.status(S._ledger_mirrors())
    if ledger_st.get("corrupt"):
        return 409, {"ok": False, "ledgerCorrupt": True,
                     "message": "发送记录已损坏，禁止发送：%s" % ledger_st.get("reason")}
    items = body.get("items") or []
    personal = bool(body.get("personal"))
    personal_target = _clean(body.get("personalTarget"))
    custom_raw = body.get("customMessages") if isinstance(body.get("customMessages"), dict) else {}

    annto_keys = []
    hengan_keys = []
    konka_keys = []
    annto_custom = {}
    hengan_custom = {}
    konka_custom = {}
    for it in items:
        plat = _clean(it.get("platform"))
        ks = it.get("keys") or ([it.get("key")] if it.get("key") else [])
        for k in ks:
            k = _clean(k)
            if not k:
                continue
            if plat == "annto" and k not in annto_keys:
                annto_keys.append(k)
            elif plat == "hengan" and k not in hengan_keys:
                hengan_keys.append(k)
            elif plat == "konka" and k not in konka_keys:
                konka_keys.append(k)
        pk = _clean(it.get("primaryKey") or it.get("key"))
        txt = it.get("text")
        if isinstance(txt, str) and txt.strip() and pk:
            if plat == "annto":
                annto_custom[pk] = txt.strip()
            elif plat == "hengan":
                hengan_custom[pk] = txt.strip()
            elif plat == "konka":
                konka_custom[pk] = txt.strip()
    for k, v in custom_raw.items():
        if not isinstance(v, str) or not v.strip():
            continue
        if k.startswith("annto::"):
            annto_custom[k[len("annto::"):]] = v.strip()
        elif k.startswith("hengan::"):
            hengan_custom[k[len("hengan::"):]] = v.strip()
        elif k.startswith("konka::"):
            konka_custom[k[len("konka::"):]] = v.strip()

    if not annto_keys and not hengan_keys and not konka_keys:
        return 400, {"ok": False, "message": "没有可发送的车辆"}
    states = {}
    if "revision" in body:
        states = {
            "annto": _load_annto_state(S, prefer_console=True),
            "hengan": _load_hengan_state(S),
            "konka": _load_konka_state(S),
        }
        rejected = _check_confirmation(S, body, states)
        if rejected:
            return rejected

    job_id = _clean(body.get("jobId")) or None
    total_units = len(annto_keys) + len(hengan_keys) + len(konka_keys)
    if job_id:
        PROGRESS.start("send", "正在%s %d 辆车…" % ("发送到个人" if personal else "发送到企业微信群", total_units),
                       job_id=job_id, cancellable=False)

    results = []
    all_ok = True
    try:
        if annto_keys:
            if job_id:
                PROGRESS.emit(job_id, "安得 · 正在发送 %d 辆车（每车间隔约 3 秒）…" % len(annto_keys), pct=20)
            st = states.get("annto") or _load_annto_state(S, prefer_console=True)
            if personal:
                r = S.send_selected_personal(st, annto_keys, personal_target, annto_custom)
            else:
                r = S.deliver_wecom(st, keys=annto_keys, custom_messages=annto_custom)
                S.push_save_after_send(st, r)
                try:
                    S.persist_state(st)
                except Exception as exc:
                    S.log("persist annto state after send-confirm failed: %s" % exc)
            results.append({"platform": "annto", "result": r})
            if job_id:
                PROGRESS.emit(job_id, "安得 · %s" % (r.get("message") or ("发送成功" if r.get("ok") else "发送失败")),
                              pct=60 if hengan_keys else 95)
            if not r.get("ok"):
                all_ok = False
        if hengan_keys and S.HENGAN_CONSOLE is not None:
            if job_id:
                PROGRESS.emit(job_id, "恒安 · 正在发送 %d 辆车…" % len(hengan_keys), pct=65 if annto_keys else 25)
            H = S.HENGAN_CONSOLE
            hst = states.get("hengan") or _load_hengan_state(S)
            if personal:
                ks = set(hengan_keys)
                rows = [rx for rx in (hst.get("summaryRows") or []) if rx.get("_key") in ks and rx.get("_sendable")]
                r = H.deliver_personal(rows, personal_target, trigger="console", custom_messages=hengan_custom)
            else:
                r = H.deliver(hst, keys=hengan_keys, trigger="console", custom_messages=hengan_custom)
                H.push_save_after_send(hst, r)
                H.annotate(hst)
                H.persist_state(hst)
            results.append({"platform": "hengan", "result": r})
            if job_id:
                PROGRESS.emit(job_id, "恒安 · %s" % (r.get("message") or ("发送成功" if r.get("ok") else "发送失败")), pct=95)
            if not r.get("ok"):
                all_ok = False
        if konka_keys and S.KONKA_CONSOLE is not None:
            if job_id:
                PROGRESS.emit(job_id, "敏思达 · 正在发送车辆…", pct=75 if (annto_keys or hengan_keys) else 30)
            KC = S.KONKA_CONSOLE
            kst = states.get("konka") or _load_konka_state(S)
            rfn = _konka_route_fn(S)
            if personal:
                ks = set(konka_keys)
                units_k = [u for u in konka_page_units(S, kst, corrupt=False) if u.get("page") == "records" and (ks & set(u["keys"])) and u.get("canSend")]
                r = KC.deliver_personal(units_k, personal_target, trigger="console", custom_messages=konka_custom)
            else:
                r = KC.deliver(kst, keys=konka_keys, trigger="console", custom_messages=konka_custom, route_fn=rfn)
                KC.push_save_after_send(kst, r, route_fn=rfn)
            r.pop("sentUnits", None)
            results.append({"platform": "konka", "result": r})
            if job_id:
                PROGRESS.emit(job_id, "敏思达 · %s" % (r.get("message") or ("发送成功" if r.get("ok") else "发送失败")), pct=95)
            if not r.get("ok"):
                all_ok = False
    except Exception as exc:
        if job_id:
            PROGRESS.finish(job_id, ok=False, message="发送异常：%s" % exc)
        raise
    msg = "；".join((x["result"].get("message") or "") for x in results if x["result"].get("message"))
    if job_id:
        PROGRESS.finish(job_id, ok=all_ok, message=msg or "发送流程结束")
    return (200 if all_ok else 400), {"ok": all_ok, "results": results, "message": msg or "发送流程结束"}


# ---------------- 切换初始化（一键标历史车为已发、不发群） ----------------

def run_baseline_init(S, body):
    """正式接管同事电脑前，把当前已查到的安得/恒安/敏思达车辆一键标为已发且已保存，绝不向企微发送任何消息。"""
    S.LEDGER.ensure_writable(S._ledger_mirrors())
    platforms = body.get("platforms") or ["annto", "hengan"]
    if "hengan" in platforms:
        cached = _load_hengan_state(S)
        if cached.get("errors") or not cached.get("coverageComplete", not cached.get("baseKeys")):
            return 409, {"ok": False, "message": "请完整查询全部恒安基地后再初始化"}
    if "konka" in platforms and S.KONKA_CONSOLE is not None:
        kc_st = _load_konka_state(S)
        if not kc_st.get("empty") and kc_st.get("complete") is False:
            return 409, {"ok": False, "message": "请完整查询康佳和新飞两个账号后再初始化"}
    when = S.state_now()
    marked_annto = 0
    marked_hengan = 0
    marked_konka = 0

    if "annto" in platforms:
        st = _load_annto_state(S, prefer_console=True)
        if st.get("coverageComplete") is False or st.get("dataComplete") is False:
            return 409, {"ok": False, "message": "请完整查询全部安得账号后再初始化"}
        rows = st.get("summaryRows") or []
        sent_keys = []
        cp_plates = {}
        for r in rows:
            if not S.row_is_dispatched(r):
                continue
            sk = S.summary_row_key(r)
            if sk and sk not in sent_keys:
                sent_keys.append(sk)
            rp = _clean(r.get("车牌号"))
            for cp in S.cp_tokens(r):
                pk = "P|" + cp
                ck = S.cp_key(r, cp)
                if pk not in sent_keys:
                    sent_keys.append(pk)
                if ck not in sent_keys:
                    sent_keys.append(ck)
                if rp:
                    cp_plates[cp] = rp
            marked_annto += 1
        if sent_keys:
            S.mark_history(sent_keys, "sentAt", when, {"initBaseline": True})
            S.mark_history(sent_keys, "savedAt", when, {"initBaseline": True})
            S.record_cp_sent_plates(cp_plates, when)
        S.annotate_rows(st)
        S.persist_state(st)

    if "hengan" in platforms and S.HENGAN_CONSOLE is not None:
        H = S.HENGAN_CONSOLE
        hst = _load_hengan_state(S)
        rows = hst.get("summaryRows") or []
        if rows:
            with H.HISTORY_LOCK:
                hist = H.load_history()
                for r in rows:
                    if not r.get("_sendable"):
                        continue
                    H.mark_trip_sent(hist, r, when)
                    rec = hist["rows"].setdefault(r["_key"], {})
                    rec["savedAt"] = rec.get("savedAt") or when
                    rec["initBaseline"] = True
                    marked_hengan += 1
                H._save_history(hist)
            H.annotate(hst)
            H.persist_state(hst)

    if "konka" in platforms and S.KONKA_CONSOLE is not None:
        KC = S.KONKA_CONSOLE
        kst = _load_konka_state(S)
        if not kst.get("empty"):
            units_k = [u for u in konka_page_units(S, kst, corrupt=False) if u.get("page") == "records" and u.get("code") == "ready"]
            if units_k:
                with KC.HISTORY_LOCK:
                    hist = KC.load_history()
                    for u in units_k:
                        KC.mark_unit_sent(hist, u["keys"], when, {"initBaseline": True, "plate": u.get("plate") or ""})
                        marked_konka += 1
                    KC._save_history(hist)

    parts = ["安得 %d 车" % marked_annto, "恒安 %d 趟" % marked_hengan]
    if "konka" in platforms:
        parts.append("敏思达 %d 车" % marked_konka)
    return 200, {
        "ok": True,
        "markedAnnto": marked_annto,
        "markedHengan": marked_hengan,
        "markedKonka": marked_konka,
        "message": "首次接管完成：已标记%s为「已发送」（没有向企微群发任何消息）" % "、".join(parts),
    }


# ---------------- 记录与 Excel（扫描历史文件 + 一键打开本地文件/目录） ----------------

def export_dirs(S):
    return {"annto": S.local_export_dir(),
            "hengan": S.HENGAN_CONSOLE.local_export_dir() if S.HENGAN_CONSOLE else runtime_env.HENGAN_EXPORT_DIR,
            "konka": os.path.join(S.local_export_dir(), "康佳新飞")}


def export_selected(S, body):
    platform = body.get("platform")
    if platform == "annto" and body.get("scope") == "excelOnly":
        state = _safe_read_json(S.CONSOLE_STATE_PATH) or _safe_read_json(S.STATE_PATH)
        return 200, manual_export.export_excel_only(state, body.get("revision"), export_dirs(S)["annto"])
    if platform == "annto":
        state = _safe_read_json(S.CONSOLE_STATE_PATH) or _safe_read_json(S.STATE_PATH)
    elif platform == "hengan":
        state = S.HENGAN_CONSOLE.read_state()
    elif platform == "konka":
        return 200, manual_export.export_konka(S.KONKA_CONSOLE.read_state(), S.KONKA_CONSOLE.read_confirmed(), body.get("keys"),
                                               body.get("revision"), export_dirs(S)[platform])
    else:
        raise ValueError("请选择有效平台")
    return 200, manual_export.export_selection(platform, state, body.get("keys"), body.get("revision"),
                                                export_dirs(S)[platform])


def list_records_and_exports(S):
    exports = S.LEDGER.list_exports(limit=60)
    seen_paths = {os.path.normcase(os.path.abspath(x["file_path"])) for x in exports}
    # 补充扫描本地导出目录，确保切换前的历史 Excel 也能一键打开
    for plat, d in export_dirs(S).items():
        if not d or not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d), reverse=True):
            if not name.lower().endswith(".xlsx"):
                continue
            full = os.path.abspath(os.path.join(d, name))
            norm = os.path.normcase(full)
            if norm in seen_paths:
                continue
            seen_paths.add(norm)
            st = os.stat(full)
            exports.append({
                "id": 0, "platform": plat, "file_path": full, "txt_path": "",
                "fileName": name, "dirPath": d, "exists": True, "txtExists": False,
                "row_count": 0, "summary": "手动导出" if "_手动导出_" in name else "本地目录归档文件",
                "created_at": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "size": st.st_size,
            })
    exports.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return {
        "ok": True,
        "exportDirs": export_dirs(S),
        "exports": exports[:80],
        "attempts": S.LEDGER.list_recent_attempts(limit=80),
    }


def open_local_path(S, body):
    """安全打开本机 Excel 文件或导出目录（仅允许项目目录和配置的导出目录内路径）。"""
    raw = _clean(body.get("path"))
    open_dir = bool(body.get("dirOnly"))
    if not raw:
        raw = S.local_export_dir()
    target = os.path.abspath(raw)
    allowed_roots = [
        os.path.abspath(S.BASE_DIR),
        os.path.abspath(S.local_export_dir()),
        os.path.abspath(runtime_env.EXPORT_DIR),
    ]
    if S.HENGAN_CONSOLE is not None:
        allowed_roots.append(os.path.abspath(S.HENGAN_CONSOLE.local_export_dir()))
    norm_t = os.path.normcase(target)
    if not any(norm_t == os.path.normcase(r) or norm_t.startswith(os.path.normcase(r) + os.sep) for r in allowed_roots):
        return 403, {"ok": False, "message": "安全限制：仅允许打开项目与导出目录内的文件或文件夹"}
    if open_dir and os.path.isfile(target):
        target = os.path.dirname(target)
    if not os.path.exists(target):
        if os.path.splitext(target)[1]:
            return 404, {"ok": False, "message": "文件不存在：%s" % target}
        os.makedirs(target, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(target)
        else:
            subprocess.Popen(["xdg-open", target])
        return 200, {"ok": True, "path": target, "message": "已打开：%s" % target}
    except Exception as exc:
        return 500, {"ok": False, "message": "打开失败：%s" % exc}


# ---------------- 自定义仓库简称规则表 + 影响预览 ----------------

def preview_custom_rule_impact(S, rule):
    """在保存一条自定义仓库简称规则前，先模拟它会影响当前已查询安得车辆里的哪些简称。"""
    st = _load_annto_state(S, prefer_console=True)
    name = _clean(rule.get("name"))
    if not name:
        return 400, {"ok": False, "message": "请填写目标简称"}
    rcity = _clean(rule.get("city"))
    scope = _clean(rule.get("scope")) or "all"
    import re as _re
    all_kws = [S._norm_dest_text(k) for k in _re.split(r"[,，;；\s]+", str(rule.get("all_kw") or "")) if k.strip()]
    any_kws = [S._norm_dest_text(k) for k in _re.split(r"[,，;；\s]+", str(rule.get("any_kw") or "")) if k.strip()]
    recv_kws = [S._norm_dest_text(k) for k in _re.split(r"[,，;；\s]+", str(rule.get("recv_kw") or "")) if k.strip()]
    if not (all_kws or any_kws or recv_kws or rcity):
        return 400, {"ok": False, "message": "请至少填写城市、地址关键词或客户关键词中的一项"}

    affected = []
    didx = S.vehicle_detail_index(st)
    for r in st.get("summaryRows") or []:
        site = _clean(r.get("服务平台"))
        if scope == "wuhu" and "芜湖" not in site:
            continue
        if scope not in ("all", "wuhu") and scope not in site:
            continue
        for g in S.vehicle_addresses(r, didx):
            addr = g.get("addr") or ""
            c = _clean(g.get("city")) or S.delivery_city(addr)
            if rcity and c != rcity:
                continue
            s = S._norm_dest_text(addr)
            if all_kws and any(k not in s for k in all_kws):
                continue
            if any_kws and not any(k in s for k in any_kws):
                continue
            segs = S.anto_volume_segments(g, full=True) or [{"addr": addr, "city": c, "receivers": [], "cat": ""}]
            for sg in segs:
                rtext = S._norm_dest_text(" ".join(_clean(x) for x in (sg.get("receivers") or []) if _clean(x)))
                if recv_kws and not any(k in rtext for k in recv_kws):
                    continue
                before = S.dest_shortname(sg.get("addr"), sg.get("city"), sg.get("receivers"), site=site, cat=sg.get("cat"))
                if before != name:
                    affected.append({
                        "plate": _clean(r.get("_ocrPlate")) or _clean(r.get("车牌号")),
                        "driver": _clean(r.get("司机名字")),
                        "site": site,
                        "addr": addr,
                        "before": before,
                        "after": name,
                    })
                    break
    return 200, {"ok": True, "affectedCount": len(affected), "affected": affected[:30]}


# ---------------- HTTP 路由分发 ----------------

def is_narrow(state):
    """旧版页面按状态、车牌等条件取回的数据。整车可能缺单，只能看，不能预览或发送。"""
    return bool(state.get("paramExtra")) or state.get("includePending") is False


def _reject_narrow(S, body):
    if any(_clean(it.get("platform")) == "annto" for it in body.get("items") or []) \
            and is_narrow(_load_annto_state(S, prefer_console=True)):
        return 409, {"ok": False, "message": "这批安得数据是按条件取的，整车可能缺单。请重新获取数据后再预览。"}


def set_driver_plate(S, body):
    """详情里的「修改固定车牌」：只允许给用司机规则的中心、当前结果里出现过的司机改。"""
    site, driver = _clean(body.get("site")), _clean(body.get("driver"))
    if not S.site_driver_plate_rule({"服务平台": site}):
        raise ValueError("只有%s按司机固定车牌" % "、".join(S.driver_plate_sites()))
    st = _load_annto_state(S, prefer_console=True)
    rows = [r for r in (st.get("summaryRows") or []) + (st.get("pendingRows") or [])
            if _clean(r.get("服务平台")) == site and _clean(r.get("司机名字")) == driver]
    if not driver or not rows:
        raise ValueError("当前结果里没有这位司机，请重新获取数据")
    rec = S.driver_fix_set(site, driver, body.get("plate"))
    plate, source = S.resolve_real_plate(st, [r for r in rows if not r.get("_pendingOnly")] or rows)
    message = "%s的固定车牌已改为 %s。" % (driver, rec["plate"])
    if source == S.PLATE_SOURCES[0] and plate != rec["plate"]:
        message += "这一车有拍照识别 %s，群消息仍用它；没有识别时才用固定车牌。" % plate
    return 200, {"ok": True, "plate": plate, "source": source, "fixedPlate": rec["plate"], "message": message}


def handle_get(S, sub, qs=None):
    sub = (sub or "").strip("/")
    qs = qs or {}
    if sub == "overview":
        return 200, build_overview(S)
    if sub == "annto-state":
        state = _safe_read_json(S.CONSOLE_STATE_PATH) or _safe_read_json(S.STATE_PATH) or {"empty": True}
        state["excelOnlyCount"] = len(state.get("excelOnlySummaryRows") or [])
        for key in ("excelOnlySummaryRows", "excelOnlyDetailRows"):
            state.pop(key, None)
        state["supportsAccountQuery"] = True
        state["supportsWorkspace"] = True
        state["narrow"] = is_narrow(state)
        return 200, state
    if sub == "progress":
        return 200, PROGRESS.snapshot(job_id=_clean(qs.get("jobId")) or None, scope=_clean(qs.get("scope")) or None)
    if sub == "policy":
        return 200, {"ok": True, "rules": policy_catalog.build(S), "anntoAccounts": [
            {"key": a["id"], "name": a["name"], "sites": list(a["client"].sites), "cities": list(a["client"].dest_cities)}
            for a in S.ANNTO.enabled_accounts()],
            "driverSites": S.driver_plate_sites(), "excelOnlySites": S.excel_only_sites()}
    if sub == "accounts":
        return 200, {"ok": True, "accounts": unified_accounts(S)}
    if sub == "ledger/status":
        return 200, {"ok": True, "ledger": S.LEDGER.status(S._ledger_mirrors())}
    if sub == "records":
        return 200, list_records_and_exports(S)
    if sub == "rules":
        builtin_counts = {
            "wuhu": len(S.WUHU_SHORTNAME_RULES),
            "hub": len(S.CUSTOMER_HUB_RULES),
            "ac": len(S.DEST_SHORTNAME_RULES),
            "bingxi": len(S.BINGXI_SHORTNAME_RULES),
        }
        return 200, {"ok": True, "custom": S.LEDGER.list_custom_rules(include_disabled=True),
                     "builtinCounts": builtin_counts,
                     "builtinSample": [{"name": x["name"], "city": x.get("city", ""), "any": list(x.get("any") or [])}
                                       for x in (S.WUHU_SHORTNAME_RULES + S.CUSTOMER_HUB_RULES + S.DEST_SHORTNAME_RULES)[:40]]}
    return 404, {"ok": False, "message": "Not Found"}


def handle_post(S, sub, body):
    sub = (sub or "").strip("/")
    body = body or {}
    try:
        if sub == "export-selected":
            return export_selected(S, body)
        if sub == "driver-plate":
            return set_driver_plate(S, body)
        if sub == "send-preview":
            return _reject_narrow(S, body) or build_send_preview(S, body)
        if sub == "send-confirm":
            if not runtime_env.is_live():
                return 403, {"ok": False, "message": runtime_env.TEST_MODE_MESSAGE}
            if not body.get("revision"):
                return 409, {"ok": False, "message": "请刷新并重新核对消息"}
            return _reject_narrow(S, body) or execute_send_confirm(S, body)
        if sub == "accounts/login":
            plat = _clean(body.get("platform"))
            key = _clean(body.get("key") or body.get("account"))
            fresh = bool(body.get("fresh"))
            if plat == "annto":
                msg = S.ANNTO.start_login(key, log=S.log, fresh=fresh)
            elif plat == "hengan":
                msg = S.HENGAN_CONSOLE.HA.start_login(key, log_fn=S.log, fresh=fresh)
            elif plat == "konka":
                msg = S.KONKA_CONSOLE.KA.start_login(key, log=S.log, fresh=fresh)
            else:
                return 400, {"ok": False, "message": "未知平台：%s" % plat}
            return 200, {"ok": True, "message": msg, "accounts": unified_accounts(S)}
        if sub == "accounts/rename":
            plat = _clean(body.get("platform"))
            key = _clean(body.get("key") or body.get("account"))
            remark = _clean(body.get("remark"))
            if plat not in ("annto", "hengan", "konka") or not key:
                return 400, {"ok": False, "message": "请提供有效的平台和账号标识"}
            saved = S.LEDGER.set_account_remark(plat, key, remark)
            return 200, {
                "ok": True,
                "remark": saved,
                "accounts": unified_accounts(S),
                "message": ("已将备注修改为「%s」" % saved) if saved else "已恢复默认名称",
            }
        if sub == "progress/cancel":
            jid = _clean(body.get("jobId")) or None
            sc = _clean(body.get("scope")) or None
            ids = PROGRESS.cancel(job_id=jid, scope=sc)
            return 200, {"ok": True, "cancelled": ids,
                         "message": ("已发送中止指令（%d 个任务）" % len(ids)) if ids else "当前没有正在运行的任务"}
        if sub == "clear-view":
            # 仅清空当前页面展示的查询缓存，绝不触碰 SQLite 发送记录账本、历史、登录态和已导出 Excel
            plats = body.get("platforms") or ["annto", "hengan", "konka"]
            if isinstance(plats, str):
                plats = [plats]
            cleared = []
            if "annto" in plats:
                for pth in (S.STATE_PATH, S.CONSOLE_STATE_PATH):
                    try:
                        if pth and os.path.isfile(pth):
                            os.remove(pth)
                    except OSError:
                        pass
                try:
                    S.export_cache_clear()
                except Exception:
                    pass
                cleared.append("安得")
            if "hengan" in plats and S.HENGAN_CONSOLE is not None:
                try:
                    if os.path.isfile(S.HENGAN_CONSOLE.STATE_PATH):
                        os.remove(S.HENGAN_CONSOLE.STATE_PATH)
                except OSError:
                    pass
                cleared.append("恒安")
            if "konka" in plats and S.KONKA_CONSOLE is not None:
                try:
                    if os.path.isfile(S.KONKA_CONSOLE.STATE_PATH):
                        os.remove(S.KONKA_CONSOLE.STATE_PATH)
                except OSError:
                    pass
                cleared.append("敏思达")
            return 200, {
                "ok": True,
                "cleared": cleared,
                "message": "已清空 %s 的当前展示数据（发送记录、Excel 与登录状态不受影响）" % ("、".join(cleared) or "当前"),
            }
        if sub == "accounts/check":
            plat = _clean(body.get("platform"))
            key = _clean(body.get("key") or body.get("account"))
            job_id = _clean(body.get("jobId")) or None
            # 跨网站并行、同网站内部严格串行：既提速 4~5 倍，又保证每家网站同一时刻最多 1 个探测请求
            planned = []
            if not plat or plat == "annto":
                an_ids = [key] if (key and plat == "annto") else [a["id"] for a in S.ANNTO.enabled_accounts()]
                if an_ids:
                    planned.append(("annto", an_ids))
            if (not plat or plat == "hengan") and S.HENGAN_CONSOLE is not None:
                data_hg = S.HENGAN_CONSOLE.HA.load_accounts()
                hg_keys = [a.get("key") for a in (data_hg.get("accounts") or [])
                           if not (key and plat == "hengan" and a.get("key") != key)]
                if hg_keys:
                    planned.append(("hengan", hg_keys))
            if (not plat or plat == "konka") and S.KONKA_CONSOLE is not None:
                kk_keys = [a["key"] for a in S.KONKA_CONSOLE.KA.ACCOUNTS
                           if not (key and plat == "konka" and a["key"] != key)]
                if kk_keys:
                    planned.append(("konka", kk_keys))

            total_n = max(1, sum(len(ks) for _, ks in planned))
            if job_id:
                PROGRESS.start("accounts", "正在检测 %d 个账号登录状态（跨平台并行、同站串行）…" % total_n, job_id=job_id)

            res_lock = threading.Lock()
            results = []
            done_cnt = [0]

            def _emit_acc(label, ok_flag, msg_txt):
                with res_lock:
                    done_cnt[0] += 1
                    cur = done_cnt[0]
                if job_id:
                    st_txt = "正常" if ok_flag else ("需登录：" + (msg_txt or "已失效"))
                    PROGRESS.emit(
                        job_id,
                        "账号检测 %d/%d · %s：%s" % (cur, total_n, label, st_txt),
                        pct=int(95.0 * cur / total_n),
                        extra={"accounts": unified_accounts(S)},
                    )

            def _run_annto(ids):
                for aid in ids:
                    if PROGRESS.is_cancelled(job_id):
                        break
                    r = S.ANNTO.probe_account(aid)
                    with res_lock:
                        results.append(r)
                    _emit_acc("安得 · %s" % (r.get("name") or aid), bool(r.get("ok")), r.get("message") or "")

            def _run_hengan(keys):
                data = S.HENGAN_CONSOLE.HA.load_accounts()
                changed = False
                for a in data.get("accounts") or []:
                    if a.get("key") not in keys:
                        continue
                    if PROGRESS.is_cancelled(job_id):
                        break
                    r = S.HENGAN_CONSOLE.HA.check_account(a)
                    changed = True
                    S.HENGAN_CONSOLE.HA.save_accounts(data)
                    with res_lock:
                        results.append(r)
                    _emit_acc("恒安 · %s" % (a.get("name") or a.get("key")), bool(r.get("ok")), r.get("msg") or "")
                if changed:
                    S.HENGAN_CONSOLE.HA.save_accounts(data)

            def _run_konka(keys):
                for kk in keys:
                    if PROGRESS.is_cancelled(job_id):
                        break
                    r = S.KONKA_CONSOLE.KA.check_account(kk)
                    with res_lock:
                        results.append(r)
                    nm = "康佳" if kk == "konka" else "新飞"
                    _emit_acc("敏思达 · %s" % nm, bool(r.get("ok")), r.get("message") or "")

            runners = {"annto": _run_annto, "hengan": _run_hengan, "konka": _run_konka}
            threads = []
            for p_name, ks in planned:
                t = threading.Thread(target=runners[p_name], args=(ks,), daemon=True)
                t.start()
                threads.append(t)
            for t in threads:
                t.join()

            cancelled = PROGRESS.is_cancelled(job_id)
            if job_id:
                PROGRESS.finish(
                    job_id,
                    ok=not cancelled,
                    cancelled=cancelled,
                    message=("已中止账号检测" if cancelled else ("账号检测完成（%d/%d）" % (done_cnt[0], total_n))),
                    extra={"accounts": unified_accounts(S)},
                )
            return 200, {"ok": not cancelled, "cancelled": cancelled, "results": results, "accounts": unified_accounts(S)}
        if sub == "ledger/restore":
            res = S.LEDGER.restore_from_backup(backup_name=_clean(body.get("backup")) or None,
                                               mirrors=S._ledger_mirrors())
            return 200, dict(res, ledger=S.LEDGER.status(S._ledger_mirrors()))
        if sub == "ledger/backup":
            p = S.LEDGER.create_backup()
            return 200, {"ok": bool(p), "path": p, "ledger": S.LEDGER.status(S._ledger_mirrors()),
                         "message": "已创建手动备份" if p else "当前无法创建备份"}
        if sub == "ledger/baseline-init":
            return run_baseline_init(S, body)
        if sub == "ledger/export-bundle":
            res = ledger_migration.export_migration_bundle(data_dir=runtime_env.DATA_DIR)
            return 200, res
        if sub == "ledger/import-history":
            src_path = _clean(body.get("sourcePath"))
            dry_run = bool(body.get("dryRun"))
            res = ledger_migration.import_history_source(
                src_path, data_dir=runtime_env.DATA_DIR, ledger=S.LEDGER, dry_run=dry_run
            )
            return 200, dict(res, ledger=S.LEDGER.status(S._ledger_mirrors()))
        if sub == "rules/reload":
            counts = S.WAREHOUSE_RULES.reload_rules()
            return 200, {"ok": True, "counts": counts, "message": "已重新加载 warehouse_rules.json"}
        if sub == "ledger/resolve-uncertain":
            action = _clean(body.get("action"))  # mark_sent | allow_retry
            plat = _clean(body.get("platform"))
            ukey = _clean(body.get("key"))
            aid = body.get("attemptId")
            if action == "mark_sent":
                when = S.state_now()
                if plat == "annto":
                    st = _load_annto_state(S, prefer_console=True)
                    target = next((r for r in (st.get("summaryRows") or []) if (r.get("_key") or S.summary_row_key(r)) == ukey), None)
                    if target:
                        keys_to_mark = [ukey] + ["P|" + cp for cp in S.cp_tokens(target)] + [S.cp_key(target, cp) for cp in S.cp_tokens(target)]
                        S.mark_history(keys_to_mark, "sentAt", when, {"resolvedUncertain": True})
                        S.annotate_rows(st)
                        S.persist_state(st)
                elif plat == "hengan" and S.HENGAN_CONSOLE is not None:
                    H = S.HENGAN_CONSOLE
                    hst = _load_hengan_state(S)
                    target = next((r for r in (hst.get("summaryRows") or []) if r.get("_key") == ukey), None)
                    if target:
                        with H.HISTORY_LOCK:
                            h = H.load_history()
                            H.mark_trip_sent(h, target, when)
                            H._save_history(h)
                        H.annotate(hst)
                        H.persist_state(hst)
                elif plat == "konka" and S.KONKA_CONSOLE is not None:
                    KC = S.KONKA_CONSOLE
                    kst = _load_konka_state(S)
                    unit = next((u for u in konka_page_units(S, kst, corrupt=False) if u.get("page") == "records" and ukey in u["keys"]), None)
                    keys_to_mark = unit["keys"] if unit else [ukey]
                    with KC.HISTORY_LOCK:
                        h = KC.load_history()
                        KC.mark_unit_sent(h, keys_to_mark, when, {"resolvedUncertain": True})
                        KC._save_history(h)
                S.LEDGER.resolve_uncertain(attempt_id=aid, unit_key=ukey, resolution="confirmed_sent")
                return 200, {"ok": True, "message": "已确认为企微群已收到并记为「已发送」"}
            S.LEDGER.resolve_uncertain(attempt_id=aid, unit_key=ukey, resolution="confirmed_retry")
            return 200, {"ok": True, "message": "已解除「结果不明」标记，现可核对后重新发送"}
        if sub == "open-path":
            return open_local_path(S, body)
        if sub == "rules/preview":
            return preview_custom_rule_impact(S, body)
        if sub == "rules/save":
            rid = S.LEDGER.save_custom_rule(body)
            return 200, {"ok": True, "id": rid, "custom": S.LEDGER.list_custom_rules(include_disabled=True),
                         "message": "自定义仓库简称规则已保存"}
        if sub == "rules/delete":
            n = S.LEDGER.delete_custom_rule(body.get("id"))
            return 200, {"ok": bool(n), "custom": S.LEDGER.list_custom_rules(include_disabled=True),
                         "message": "已删除规则" if n else "未找到该规则"}
        if sub == "sync-bg-state":
            # 把后台定时推送结果同步覆盖到手动展示视图
            bg = _safe_read_json(S.STATE_PATH)
            if bg and not bg.get("empty"):
                bg["trigger"] = "console"
                S.persist_state(bg)
            return 200, {"ok": True, "overview": build_overview(S)}
        return 404, {"ok": False, "message": "Not Found"}
    except LedgerCorruptError as exc:
        return 409, {"ok": False, "ledgerCorrupt": True, "message": str(exc)}
    except ValueError as exc:
        return 400, {"ok": False, "message": str(exc)}
    except Exception as exc:
        S.log("workbench_api POST %s error: %s" % (sub, exc))
        return 500, {"ok": False, "message": "操作失败：%s" % exc}
