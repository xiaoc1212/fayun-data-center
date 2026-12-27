# -*- coding: utf-8 -*-
"""离线重放：把一份已经取好的真实单据喂给某个版本的程序，看它会发什么、扣住什么。

用法：python tools/replay.py <程序目录> <原始数据.json> <输出.json>

程序先复制到临时目录再运行，不改原目录；接口和企业微信都是假的，任何真实网络请求直接报错。
v3.79 和新版用同一个脚本、同一份数据、同一个「现在」，差异只可能来自程序本身。
"""
import datetime as real_dt
import json
import os
import re
import shutil
import socket
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tests"))
import run_scenarios as R  # noqa: E402

HISTORY_FILES = ("sent_history.json", "driver_plate_fix.json")


def _clean(v):
    return str(v or "").strip()


class AnntoReplay:
    """顶替 AnntoClient._post：按请求里的条件，从已取好的单据里筛。"""

    def __init__(self, orders, items, missing):
        self.orders, self.items, self.missing = orders, items, missing

    def __call__(self, payload, timeout=30, url=None):
        if "dispatchNo" in payload:
            cp = _clean(payload["dispatchNo"])
            if cp not in self.items:
                self.missing.add(cp)
            return {"code": "0", "data": R.cases.clone(self.items.get(cp) or [])}
        p = payload["param"]
        known = {"createTimeStart", "createTimeEnd", "carrierCodeList", "dispatchStatus", "vehicleCardList"}
        extra = set(p) - known
        if extra:
            raise RuntimeError("重放不支持这个查询条件：%s" % "、".join(sorted(extra)))
        status, cards = p.get("dispatchStatus"), p.get("vehicleCardList")
        status = [status] if isinstance(status, str) else status
        hit = [o for o in self.orders
               if p["createTimeStart"] <= _clean(o.get("createTime")) <= p["createTimeEnd"]
               and (not status or _clean(o.get("dispatchStatus")) in status)
               and (not cards or _clean(o.get("vehicleCard")) in cards)]
        i = (payload["pageNo"] - 1) * payload["pageSize"]
        return {"code": "0", "data": {"list": R.cases.clone(hit[i:i + payload["pageSize"]]), "total": len(hit)}}


class HenganReplay:
    def __init__(self, raw):
        self.raw = raw

    def load_accounts(self):
        return {"accounts": [{"key": k, "name": v["name"], "token": "replay", "tenant": "replay", "subTenant": ""} for k, v in self.raw.items()]}

    def query_dispatch_page(self, acc, size=1, current=1, start=None, end=None):
        hit = [o for o in self.raw[acc["key"]]["orders"] if (start or "") <= _clean(o.get("createTime")) <= (end or "9")]
        i = (current - 1) * size
        return 200, {"code": 0, "data": {"records": R.cases.clone(hit[i:i + size]), "total": len(hit)}}

    def query_dispatch_items(self, acc, dispatch_id):
        return 200, {"code": 0, "data": R.cases.clone(self.raw[acc["key"]]["items"].get(str(dispatch_id)) or [])}

    def parse_expire(self, value):
        return None


def prepare(app_dir, work, seed):
    target = os.path.join(work, "app")
    os.makedirs(os.path.join(target, ".cache", "hengan"))
    for name in os.listdir(app_dir):
        if name.endswith(".py") or name in ("index.html", "config.example.json", "warehouse_rules.json"):
            shutil.copy(os.path.join(app_dir, name), target)
    with open(os.path.join(target, "config.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    export_dir = os.path.join(work, "export")
    cfg["localExportDir"] = export_dir
    for r in cfg["wecom"]["routes"]:
        r["chatId"] = r["groupName"]
    with open(os.path.join(target, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    with open(os.path.join(target, ".cache", "hengan", "config.json"), "w", encoding="utf-8") as f:
        json.dump({"localExportDir": os.path.join(export_dir, "恒安")}, f, ensure_ascii=False)
    for name in HISTORY_FILES:
        path = os.path.join(seed, name) if seed else ""
        if path and os.path.isfile(path):
            shutil.copy(path, os.path.join(target, ".cache", name))
    return target


def run_annto(S, wecom, raw):
    missing = set()
    for acc in S.ANNTO.enabled_accounts():
        got = raw["annto"].get(acc["id"])
        if got is None:                      # 这个账号本次没取成：两个版本都不查它
            acc["enabled"] = False
            continue
        acc["client"]._post = AnntoReplay(got["orders"], raw["anntoItems"], missing)
    dp = {"range": "last3d", "includePending": True, "statusCodes": [], "notifyWhenEmpty": False}
    res = S._run_scheduled_push(dp, "interval-push")
    with open(S.STATE_PATH, encoding="utf-8") as f:
        state = json.load(f)
    known = {_clean(o.get("dispatchNo")) for a in raw["annto"].values() for o in a["orders"]}
    volume, qty = {}, {}
    for d in state.get("detailRows") or []:
        cp = _clean(d.get("cp单号"))
        volume[cp] = volume.get(cp, 0) + float(d.get("体积") or 0)
        qty[cp] = qty.get(cp, 0) + float(d.get("台数") or 0)
    rows = [{"cps": S.cp_tokens(r), "site": _clean(r.get("服务平台")), "driver": _clean(r.get("司机名字")), "plate": _clean(r.get("车牌号")),
             "time": _clean(r.get("日期")), "address": _clean(r.get("收货地址")), "sent": bool(r.get("_sent")), "sentAt": _clean(r.get("_sentAt"))}
            for r in state.get("summaryRows") or [] if _clean(r.get("日期"))]
    sends = [{"group": chat, "text": text, "cps": [cp for cp in dict.fromkeys(re.findall(r"[A-Za-z]+\d[\w-]*", text)) if cp in known]}
             for chat, text in wecom.take()]
    holds = [{"cps": [cp for r in (d.get("rows") or [d["row"]]) for cp in S.cp_tokens(r)], "reason": _clean(d.get("reason")),
              "pending": list(d.get("pending") or []), "kind": "unverified" if d.get("unverified") else "mixed" if d.get("mixed") else "held"}
             for d in res.get("deferred") or [] if d.get("waiting")]
    return {"message": _clean(res.get("message")), "sent": res.get("sent"), "rows": rows, "sends": [s for s in sends if s["cps"]],
            "holds": holds, "volume": volume, "qty": qty, "missingItems": sorted(missing), "driverSites": S.driver_plate_sites()}


def run_hengan(S, raw):
    H = S.HENGAN_CONSOLE
    H.HA = HenganReplay(raw["hengan"])
    H.load_config()
    H._CALLBACKS.update(log=lambda m: None)
    today = R.Clock.now.date()
    state = H.run_query(str(today - real_dt.timedelta(days=2)), str(today))
    H.annotate(state)
    out = []
    for r in state.get("summaryRows") or []:
        out.append({"cps": H.cp_tokens(r), "site": _clean(r.get("服务平台")), "driver": _clean(r.get("司机名字")), "plate": _clean(r.get("车牌号")),
                    "time": _clean(r.get("日期")), "qty": r.get("台数") or 0, "volume": r.get("体积") or 0, "gross": r.get("毛重") or 0,
                    "status": _clean(r.get("_logiState")), "sendable": bool(r.get("_sendable")) and not r.get("_held"),
                    "reason": _clean(r.get("_heldReason")), "text": H.build_trip_message(r)})
    return {"rows": out, "errors": list(state.get("errors") or [])}


def run(app_dir, raw_path):
    with open(raw_path, encoding="utf-8") as f:
        raw = json.load(f)
    work = tempfile.mkdtemp(prefix="console-replay-")
    try:
        target = prepare(os.path.abspath(app_dir), work, raw.get("seed") or "")
        for name in ("CONSOLE_LIVE", "CONSOLE_DATA_DIR", "CONSOLE_EXPORT_DIR"):
            os.environ.pop(name, None)
        os.environ["CONSOLE_PYLIBS"] = os.path.join(work, "none")
        sys.path.insert(0, target)

        def block(*args, **kwargs):
            raise RuntimeError("离线重放不允许联网")
        socket.create_connection = block
        import requests
        requests.sessions.Session.request = block
        R.Clock.set(raw["at"])
        import server as S
        dt, tm = R.fake_modules()
        for mod in (S, S.HENGAN_CONSOLE):
            mod.datetime, mod.time = dt, tm
        S.SERVICE = wecom = R.FakeWeCom()
        out = {"version": S.VERSION, "annto": run_annto(S, wecom, raw) if raw["annto"] else None}
        R.Clock.set(raw["at"])
        out["hengan"] = run_hengan(S, raw) if raw["hengan"] else None
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    result = run(sys.argv[1], sys.argv[2])
    with open(sys.argv[3], "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False)
