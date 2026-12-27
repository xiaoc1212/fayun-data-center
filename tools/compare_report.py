# -*- coding: utf-8 -*-
"""把两个版本的离线重放结果整理成逐车比对表（xlsx）。只读输入，不联网。"""
import collections
import datetime
import difflib
import os
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

READY = ("40", "50", "60", "100")
PLATE = re.compile(r"^[\u4e00-\u9fff][A-Z][A-Z0-9]{4,6}[\u4e00-\u9fff]?$")
LOOK = {"一致": "E3F2E8", "都扣住": "EEF1F3", "按新规则拦下": "FFF1D6"}
BAD = "FBE0DD"
THIN = Border(bottom=Side(style="thin", color="D9DEE2"))


def clean(v):
    return str(v or "").strip()


def confirm_time(o):
    return clean(o.get("dispatchTime")) or clean(o.get("finalDispatchTime"))


def text_diff(old, new):
    """只列出不同的行：- 旧版，+ 新版。"""
    out = [x for x in difflib.ndiff(old.splitlines(), new.splitlines()) if x[:2] in ("- ", "+ ")]
    return "\n".join(x[0] + " " + x[2:].strip() for x in out)


# ---------- 安得 ----------
def annto_groups(old, new):
    """把两个版本里有共同 CP 的消息、扣留和行归成一车，清水再按司机归。返回每车的 CP 列表。"""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(items):
        items = list(items)
        for x in items[1:]:
            parent[find(x)] = find(items[0])
        if items:
            find(items[0])
    for side in (old, new):
        for r in side["rows"]:
            special = r["driver"] and any(s in r["site"] or r["site"] in s for s in side["driverSites"])
            join(r["cps"] + (["司机|%s|%s" % (r["site"], r["driver"])] if special else []))
        for u in side["sends"] + side["holds"]:
            join(u["cps"])
    out = collections.OrderedDict()
    for x in list(parent):
        if not x.startswith("司机|"):
            out.setdefault(find(x), []).append(x)
    return list(out.values())


def annto_side(side, cps):
    want = set(cps)
    sends = [u for u in side["sends"] if want & set(u["cps"])]
    holds = [u for u in side["holds"] if want & set(u["cps"])]
    rows = [r for r in side["rows"] if want & set(r["cps"])]
    sent = [cp for u in sends for cp in u["cps"]]
    plate = "、".join(dict.fromkeys(next((ln for ln in u["text"].splitlines() if PLATE.match(ln.strip())), "") for u in sends)) \
        or "、".join(dict.fromkeys(r["plate"] for r in rows))
    if sends:
        state = "发 %d 条" % len(sends) + ("，另扣住 %d 组" % len(holds) if holds else "")
    elif holds:
        state = "扣住：" + "；".join(dict.fromkeys(u["reason"] + ("（%s）" % "、".join(u["pending"]) if u["pending"] else "") for u in holds))
    elif rows and all(r["sent"] for r in rows):
        state = "已发过，不再发"
    elif rows:
        state = "没有发，也没有扣住说明"
    else:
        state = "没有这车"
    return {"sends": sends, "holds": holds, "rows": rows, "cps": sent, "plate": plate, "state": state,
            "volume": round(sum(side["volume"].get(cp, 0) for cp in sent or [cp for r in rows for cp in r["cps"]]), 4), "text": "\n\n".join(u["text"] for u in sends)}


def compare_annto(old, new):
    out = []
    for cps in annto_groups(old, new):
        a, b = annto_side(old, cps), annto_side(new, cps)
        row = (b["rows"] or a["rows"] or [{}])[0]
        why = ""
        if a["sends"] and b["sends"]:
            if a["text"] == b["text"]:
                result = "一致"
            else:
                result = "消息不同"
                why = text_diff(a["text"], b["text"])
        elif not a["sends"] and not b["sends"]:
            result = "都扣住" if a["holds"] or b["holds"] else "一致"
            if bool(a["holds"]) != bool(b["holds"]):
                result, why = "扣留判断不同", "旧版 %s；新版 %s" % (a["state"], b["state"])
        elif a["sends"]:
            if b["holds"] and all(u["kind"] in ("mixed", "unverified") for u in b["holds"]):
                result, why = "按新规则拦下", b["state"]
            else:
                result, why = "只有旧版发", b["state"]
        else:
            result, why = "只有新版发", "旧版：" + a["state"]
        out.append({"result": result, "site": row.get("site", ""), "driver": row.get("driver", ""), "time": max((r["time"] for r in b["rows"] + a["rows"]), default=""),
                    "cps": cps, "old": a, "new": b, "why": why})
    return sorted(out, key=lambda x: (order(x["result"]), x["site"], x["time"]))


def order(result):
    return {"一致": 9, "都扣住": 8, "按新规则拦下": 5}.get(result, 1)


# ---------- 恒安 ----------
def compare_hengan(old, new):
    left = {tuple(sorted(r["cps"])): r for r in old["rows"]}
    right = {tuple(sorted(r["cps"])): r for r in new["rows"]}
    out = []
    for key in dict.fromkeys(list(right) + list(left)):
        a, b = left.get(key), right.get(key)
        if not a or not b:
            result, why = ("只有旧版有" if a else "只有新版有"), "合并的单号不一样，或只有一边取到"
        else:
            why = "；".join("%s 旧 %s / 新 %s" % (name, a[f], b[f]) for f, name in (("plate", "车牌"), ("qty", "件数"), ("volume", "方数"), ("gross", "吨"), ("sendable", "能否发"))
                           if a[f] != b[f])
            if a["text"] != b["text"]:
                why = "\n".join(x for x in (why, text_diff(a["text"], b["text"])) if x)
            result = "不同" if why else "一致"
        out.append({"result": result, "old": a, "new": b, "why": why, "row": b or a})
    return sorted(out, key=lambda x: (order(x["result"]), x["row"]["site"], x["row"]["time"]))


# ---------- 清水：混单推演、装货识别 ----------
def qingshui_orders(raw, sites):
    seen = {}
    for a in raw["annto"].values():
        for o in a["orders"]:
            if any(s in clean(o.get("siteName")) for s in sites) and clean(o.get("driver")):
                seen[clean(o.get("dispatchNo"))] = o
    return list(seen.values())


def rehearse_mixed(orders, now, days=30, range_days=3, wait_days=7):
    """按「每小时推一次、每次看近 3 天」推演过去 30 天：新规则会拦下哪些车。
    单据只有现在的状态，没有当时的改动记录，结果只用来估计次数。"""
    end = datetime.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
    by = collections.OrderedDict()
    for o in orders:
        by.setdefault((clean(o.get("siteName")), clean(o.get("driver"))), []).append(o)
    sends, held = 0, []
    for (site, driver), rows in by.items():
        events = sorted({t for o in rows for t in (confirm_time(o), clean(o.get("createTime"))) if t})
        done = {}
        tick = None
        for t in events:
            at = datetime.datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S").replace(minute=0, second=0) + datetime.timedelta(hours=1)
            if at == tick or at < end - datetime.timedelta(days=days) or at > end:
                continue
            tick, stamp = at, at.strftime("%Y-%m-%d %H:%M:%S")
            first = (at - datetime.timedelta(days=range_days - 1)).strftime("%Y-%m-%d")
            since = (at - datetime.timedelta(days=wait_days)).strftime("%Y-%m-%d %H:%M:%S")
            loaded = [o for o in rows if confirm_time(o) and first <= confirm_time(o) <= stamp]
            waiting = [o for o in rows if since <= clean(o.get("createTime")) <= stamp and not (confirm_time(o) and confirm_time(o) <= stamp)]
            fresh = [o for o in loaded if clean(o.get("dispatchNo")) not in done]
            if waiting or not fresh:
                continue
            old = [o for o in loaded if clean(o.get("dispatchNo")) in done]
            if old:
                last, new = max(confirm_time(o) for o in old), min(confirm_time(o) for o in fresh)
                gap = (datetime.datetime.strptime(new[:19], "%Y-%m-%d %H:%M:%S") - datetime.datetime.strptime(last[:19], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
                held.append({"site": site, "driver": driver, "at": stamp, "gap": round(gap, 1), "old": old, "new": fresh})
            else:
                sends += 1
            for o in fresh:                          # 拦下后由人工处理完，下一轮按已发算
                done[clean(o.get("dispatchNo"))] = stamp
    return sends, held


def plate_quality(orders, start):
    """装货识别：覆盖率，以及能自动看出来的可疑情况。准不准要人来判断。"""
    dispatched = [o for o in orders if confirm_time(o)]
    usual = collections.defaultdict(collections.Counter)
    for o in dispatched:
        if clean(o.get("vehicleCard")):
            usual[(clean(o.get("siteName")), clean(o.get("driver")))][clean(o.get("vehicleCard"))] += 1
    seen = collections.defaultdict(set)
    for o in dispatched:
        if clean(o.get("ocrVehicleCard")) and confirm_time(o) >= start:
            seen[(clean(o.get("siteName")), clean(o.get("driver")))].add(clean(o.get("ocrVehicleCard")))
    rows = []
    for o in sorted(dispatched, key=lambda o: (clean(o.get("driver")), confirm_time(o))):
        if confirm_time(o) < start:
            continue
        who = (clean(o.get("siteName")), clean(o.get("driver")))
        ocr, now = clean(o.get("ocrVehicleCard")), clean(o.get("vehicleCard"))
        top = usual[who].most_common(1)[0][0] if usual[who] else ""
        note = "没有识别" if not ocr else "格式不像车牌" if not PLATE.match(ocr) else "同一司机识别出多个车牌" if len(seen[who]) > 1 else \
            "" if ocr in (now, top) else "和在途车牌、30 天最多都不同"
        rows.append([who[1], clean(o.get("dispatchNo")), confirm_time(o), now, ocr, top, note, ""])
    return rows


# ---------- 同事实际导出的 Excel ----------
def read_exports(folder):
    """读同事 v3.79 导出的 Excel，返回 {CP: {车牌, 方数, 文件}}。"""
    out, files = {}, []
    for name in sorted(os.listdir(folder)) if folder and os.path.isdir(folder) else []:
        if not name.lower().endswith(".xlsx") or name.startswith("~$"):
            continue
        wb = load_workbook(os.path.join(folder, name), read_only=True, data_only=True)
        for ws in wb:
            if "明细" not in ws.title:
                continue
            rows = ws.iter_rows(values_only=True)
            head = [clean(x) for x in next(rows, [])]
            if not {"cp单号", "车牌号", "体积"} <= set(head):
                continue
            files.append(name)
            box = {}
            for r in rows:
                rec = dict(zip(head, r))
                cp = clean(rec.get("cp单号"))
                if cp:
                    x = box.setdefault(cp, {"plate": clean(rec["车牌号"]), "volume": 0.0, "file": name})
                    x["volume"] += float(rec["体积"] or 0)
            out.update(box)                          # 同一单导出过多次时，以文件名靠后的为准
        wb.close()
    return out, list(dict.fromkeys(files))


# ---------- 写表 ----------
def sheet(wb, title, heads, rows, colour=None, note=""):
    ws = wb.create_sheet(title)
    top = 1
    if note:
        ws.append([note])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(heads))
        ws.cell(1, 1).alignment = Alignment(wrap_text=True, vertical="center")
        ws.cell(1, 1).font = Font(color="56626A")
        ws.row_dimensions[1].height = 34
        top = 2
    ws.append([h[0] for h in heads])
    for i, h in enumerate(heads, 1):
        c = ws.cell(top, i)
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="24506E")
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = h[1]
    for r in rows:
        ws.append(r)
        n = ws.max_row
        for i, h in enumerate(heads, 1):
            c = ws.cell(n, i)
            c.alignment = Alignment(vertical="top", wrap_text=True)
            c.border = THIN
            if h[0].startswith("人工"):
                c.fill = PatternFill("solid", fgColor="FFFBE6")
        if colour:
            shade = colour(r)
            if r[0] == "一致":
                ws.row_dimensions[n].height = 32     # 一致的压矮，方便往下扫；要看全文就拉高这一行
            if shade:
                ws.cell(n, 1).fill = PatternFill("solid", fgColor=shade)
                ws.cell(n, 1).font = Font(bold=True)
    ws.freeze_panes = ws.cell(top + 1, 3 if len(heads) > 3 else 1)
    if rows:
        ws.auto_filter.ref = "A%d:%s%d" % (top, get_column_letter(len(heads)), ws.max_row)
    return ws


def tone(result):
    return LOOK.get(result, BAD)


def build(raw, old, new, path, exports=None):
    """写出比对表，返回给人看的几行汇总。"""
    actual, files = exports or ({}, [])
    wb = Workbook()
    wb.remove(wb.active)
    lines = ["取数时间：%s，范围：%s 至 %s" % (raw["at"], raw["start"], raw["end"])]
    for x in raw["accounts"]:
        lines.append("%s：%s" % (x["name"], "取到 %d 单" % x["count"] if x["ok"] else "没有取成（%s），不参与比对" % x["message"]))
    if raw["annto"]:
        rows = compare_annto(old["annto"], new["annto"])
        count = collections.Counter(x["result"] for x in rows)
        lines.append("安得 %d 车：%s" % (len(rows), "，".join("%s %d" % (k, v) for k, v in sorted(count.items(), key=lambda kv: order(kv[0])))))

        def real(x):
            if not files:
                return "未提供"
            hit = [cp for cp in x["cps"] if cp in actual]
            if not hit:
                return "没有导出过"
            return "%d / %d 张，%s 方，车牌 %s" % (len(hit), len(x["cps"]), round(sum(actual[c]["volume"] for c in hit), 4), "、".join(dict.fromkeys(actual[c]["plate"] for c in hit)))
        sheet(wb, "安得逐车", [("结论", 13), ("中心", 14), ("司机", 9), ("确认时间", 17), ("CP 单号", 23), ("旧版车牌", 11), ("新版车牌", 11), ("旧版方数", 10), ("新版方数", 10),
                             ("旧版怎么处理", 26), ("新版怎么处理", 26), ("差在哪里（- 旧版，+ 新版）", 46), ("同事实际导出", 26), ("新版群消息", 46), ("旧版群消息", 46), ("人工结论", 18)],
              [[x["result"], x["site"], x["driver"], x["time"], "\n".join(x["cps"]), x["old"]["plate"], x["new"]["plate"], x["old"]["volume"], x["new"]["volume"],
                x["old"]["state"], x["new"]["state"], x["why"], real(x), x["new"]["text"], x["old"]["text"], ""] for x in rows], lambda r: tone(r[0]),
              "两个版本用同一份真实单据、同一个时间，各自模拟一轮定时推送。没有真的发群。")
        qs = qingshui_orders(raw, new["annto"]["driverSites"])
        sends, held = rehearse_mixed(qs, raw["at"])
        lines.append("清水近 30 天推演：正常发 %d 车次，「新旧混在一车」会拦下 %d 车次" % (sends, len(held)))
        brief = lambda os_: "\n".join("%s  %s  %s" % (clean(o.get("dispatchNo")), confirm_time(o)[5:16], clean(o.get("receiverCityName"))) for o in os_)  # noqa: E731
        sheet(wb, "清水混单推演", [("司机", 10), ("拦下时间", 17), ("新旧相隔小时", 11), ("已发旧单", 40), ("后来的新单", 40), ("人工判断：同一车 / 下一趟", 22)],
              [[x["driver"], x["at"], x["gap"], brief(x["old"]), brief(x["new"]), ""] for x in held], None,
              "按每小时推一次、每次看近 3 天，推演过去 30 天新规则会拦下哪些车。单据只有现在的状态，结果只用来估计次数。")
        start30 = (datetime.datetime.strptime(raw["at"], "%Y-%m-%d %H:%M:%S") - datetime.timedelta(days=30)).strftime("%Y-%m-%d")
        ocr = plate_quality(qs, start30)
        total, have = len(ocr), sum(1 for r in ocr if r[4])
        near = [r for r in ocr if r[2][:10] >= raw["start"]]
        lines.append("清水装货识别覆盖率：近 30 天 %d / %d 张（%s），本次范围 %d / %d 张" % (
            have, total, "%.0f%%" % (have * 100.0 / total) if total else "-", sum(1 for r in near if r[4]), len(near)))
        doubt = [r for r in ocr if r[6]]
        kinds = collections.Counter(r[6] for r in doubt)
        lines.append("需要人工看的识别 %d 张：%s" % (len(doubt), "，".join("%s %d" % kv for kv in kinds.most_common()) or "没有"))
        sheet(wb, "装货识别", [("司机", 10), ("CP 单号", 23), ("确认时间", 18), ("现在的在途车牌", 14), ("装货识别", 13), ("该司机 30 天最多", 15), ("可疑情况", 26), ("人工判断：真实车牌", 20)],
              sorted(ocr, key=lambda r: not r[6]), lambda r: "FFF1D6" if r[6] else None, "近 30 天已发车的清水单。有可疑情况的排在前面。")
        if files:
            ours = {cp: x for x in rows for cp in x["cps"]}
            day = raw["start"]
            rec = [[cp, v["plate"], round(v["volume"], 4), v["file"], "新版没有这张单"] for cp, v in actual.items() if cp not in ours]
            for cp, v in actual.items():
                if cp in ours and abs(new["annto"]["volume"].get(cp, 0) - v["volume"]) > 0.0005:
                    rec.append([cp, v["plate"], round(v["volume"], 4), v["file"], "方数不同，新版 %s" % round(new["annto"]["volume"].get(cp, 0), 4)])
            lines.append("同事实际导出 %d 个文件、%d 张 CP；与新版对不上的 %d 张（含 %s 之前或佛山、恒安的单）" % (len(files), len(actual), len(rec), day))
            sheet(wb, "同事实际对不上的", [("CP / 派车单号", 24), ("同事车牌", 12), ("同事方数", 11), ("来自文件", 40), ("情况", 36), ("人工结论", 18)], [r + [""] for r in rec])
    if raw["hengan"]:
        rows = compare_hengan(old["hengan"], new["hengan"])
        count = collections.Counter(x["result"] for x in rows)
        lines.append("恒安 %d 趟：%s" % (len(rows), "，".join("%s %d" % (k, v) for k, v in sorted(count.items(), key=lambda kv: order(kv[0])))))
        say = lambda r: "没有" if not r else "可发" if r["sendable"] else "不发：" + (r["reason"] or "-")  # noqa: E731
        sheet(wb, "恒安逐趟", [("结论", 11), ("基地", 11), ("车牌", 11), ("司机", 9), ("发车时间", 17), ("派车单号", 24), ("旧版方数", 10), ("新版方数", 10), ("旧版能否发", 24), ("新版能否发", 24),
                             ("差在哪里（- 旧版，+ 新版）", 46), ("新版群消息", 46), ("人工结论", 18)],
              [[x["result"], x["row"]["site"], x["row"]["plate"], x["row"]["driver"], x["row"]["time"], "\n".join(x["row"]["cps"]), (x["old"] or {}).get("volume"), (x["new"] or {}).get("volume"),
                say(x["old"]), say(x["new"]), x["why"], (x["new"] or x["old"])["text"], ""] for x in rows], lambda r: tone(r[0]),
              "近 3 天的趟次。能否发按取数那一刻判断，14:00 前全部显示等待是正常的。")
    ws = wb.create_sheet("汇总", 0)
    for x in ["真实数据核对：新版 与 v3.79"] + lines + ["", "颜色：绿 = 一致，灰 = 两边都扣住，黄 = 按已拍板的新规则拦下，红 = 要逐条看。",
                                                 "黄底的「人工」列留给你和同事填。表里有真实司机和电话，请不要外传。"]:
        ws.append([x])
        ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=True, vertical="top")
    ws.cell(1, 1).font = Font(bold=True, size=14)
    ws.column_dimensions["A"].width = 110
    wb.save(path)
    return lines
