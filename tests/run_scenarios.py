# -*- coding: utf-8 -*-
"""把同一套虚构输入喂给一份程序，记录它发出的消息、去重状态和 Excel 内容。

用法：python run_scenarios.py <程序目录> <输出.json>

程序会被复制到临时目录再运行，不读写原目录的配置、历史和导出文件；
接口、企业微信、时钟全部换成假的，不联网、不真实等待。
"""
import datetime as real_dt
import json
import os
import random
import shutil
import sys
import tempfile
import time as real_time
import types

import cases


class Clock:
    now = real_dt.datetime.strptime(cases.NOW, "%Y-%m-%d %H:%M:%S")

    @classmethod
    def set(cls, text):
        cls.now = real_dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")

    @classmethod
    def sleep(cls, seconds):
        cls.now += real_dt.timedelta(seconds=seconds)


class FakeDateTime(real_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return Clock.now


class FakeDate(real_dt.date):
    @classmethod
    def today(cls):
        return Clock.now.date()


def fake_modules():
    dt = types.SimpleNamespace(datetime=FakeDateTime, date=FakeDate, timedelta=real_dt.timedelta, time=real_dt.time)
    tm = types.SimpleNamespace(**{k: getattr(real_time, k) for k in dir(real_time) if not k.startswith("_")})
    tm.time = lambda: Clock.now.timestamp()
    tm.sleep = Clock.sleep
    return dt, tm


class FakeAnnto:
    def __init__(self, orders):
        self.orders = orders

    def query_by_page(self, start, end, page_size=100, max_pages=200, extra_param=None):
        cards = (extra_param or {}).get("vehicleCardList")
        return [cases.clone(o) for o in self.orders
                if start <= o["createTime"] <= end and (not cards or o["vehicleCard"] in cards)]

    def query_items(self, cp, timeout=30):
        for o in self.orders:
            if o["dispatchNo"] == cp:
                return cases.clone(o["_items"])
        return []


class FakeWeCom:
    def __init__(self):
        self.sent = []

    def status(self):
        return {"state": "connected"}

    def call(self, fn, timeout=30):
        return fn(self)

    def send_markdown(self, chat, text):
        self.sent.append([chat, text])

    def take(self):
        out, self.sent = self.sent, []
        return out


def prepare(app_dir, work):
    target = os.path.join(work, "app")
    os.makedirs(target)
    for name in os.listdir(app_dir):
        if name.endswith(".py") or name in ("index.html", "config.example.json", "warehouse_rules.json"):
            shutil.copy(os.path.join(app_dir, name), target)
    export_dir = os.path.join(work, "export")
    with open(os.path.join(target, "config.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["localExportDir"] = export_dir
    for r in cfg["wecom"]["routes"]:
        r["chatId"] = cases.GROUPS[r["groupName"]]
    with open(os.path.join(target, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    hg = os.path.join(target, ".cache", "hengan")
    os.makedirs(hg)
    with open(os.path.join(hg, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"localExportDir": os.path.join(export_dir, "恒安"), "dailyPush": {"notifyWhenEmpty": True}}, f, ensure_ascii=False)
    return target, export_dir


def new_excels(folder, seen):
    """读出这一步新生成的 Excel（两个 Sheet 的全部单元格）。"""
    from openpyxl import load_workbook
    out = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        if not name.endswith(".xlsx") or path in seen:
            continue
        seen.add(path)
        wb = load_workbook(path, read_only=True)
        out.append({"文件": name, "内容": {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb}})
        wb.close()
    return out


def dest_names(S):
    """仓库简称：规则表逐条展开成地址，再加 cases 里的特殊分支。"""
    out = {}
    tables = [("通用", S.DEST_SHORTNAME_RULES), ("冰洗", S.BINGXI_SHORTNAME_RULES),
              ("芜湖", S.WUHU_SHORTNAME_RULES), ("客户仓", S.CUSTOMER_HUB_RULES)]
    for label, rules in tables:
        for i, rule in enumerate(rules):
            city = rule.get("city") or rule["name"][:3 if rule["name"].startswith("连云港") else 2]
            for kw in rule.get("any") or ("",):
                addr = "%s市%s%s" % (city, "".join(rule.get("all") or ()), kw)
                for site in (cases.WUHU, cases.HEFEI):
                    for recv in [[]] + [[x] for x in rule.get("recv") or ()]:
                        key = "%s%02d|%s|%s|%s" % (label, i, site[:2], addr, "".join(recv))
                        out[key] = S.dest_shortname(addr, city=city, receivers=recv, site=site, cat="空调")
    for i, (addr, recv, site, cat) in enumerate(cases.DEST_CASES):
        out["特殊%02d|%s|%s|%s|%s" % (i, site[:2], addr, "、".join(recv), cat)] = S.dest_shortname(addr, receivers=recv, site=site, cat=cat)
    return out


ROW_FIELDS = ["日期", "服务平台", "车牌号", "司机名字", "台数", "体积", "毛重", "cp单号", "_sent", "_heldReason", "_heldPending", "_repost",
              "_sendable", "_held", "_logiState", "开单体积"]


def brief(rows):
    return [{k: r[k] for k in ROW_FIELDS if k in r} for r in rows]


def run_annto(S, wecom, export_dir):
    orders = cases.annto_orders()
    S.ANNTO = FakeAnnto(orders)
    dp = {"range": "last3d", "includePending": True, "statusCodes": [], "notifyWhenEmpty": True}
    steps, seen = [], set()
    Clock.set(cases.NOW)
    base = Clock.now
    for name, change, hours in cases.ANNTO_STEPS:
        base += real_dt.timedelta(hours=hours)
        Clock.now = base
        change(orders)
        res = S._run_scheduled_push(dp, "interval-push")
        with open(S.STATE_PATH, encoding="utf-8") as f:
            state = json.load(f)
        steps.append({"步骤": name, "结果": {k: res.get(k) for k in ("ok", "sent", "message")}, "群消息": wecom.take(),
                      "行": brief(state["summaryRows"]), "默认勾选": state["defaultKeys"],
                      "Excel": new_excels(export_dir, seen)})
    # 人工勾选：不做齐套检查，也允许重发
    Clock.now = base + real_dt.timedelta(minutes=30)
    day = Clock.now.strftime("%Y-%m-%d")
    state = S.run_export_data(day, day, True, trigger="console", save_local=False)
    keys = [r["_key"] for r in state["summaryRows"] if "CP0021" in r["cp单号"] or "CP0002" in r["cp单号"]]
    res = S.deliver_wecom(state, keys=keys)
    steps.append({"步骤": "人工勾选重发", "结果": {k: res.get(k) for k in ("ok", "sent", "message")}, "群消息": wecom.take()})
    with open(S.HISTORY_PATH, encoding="utf-8") as f:
        history = json.load(f)["vehicles"]
    return {"步骤": steps, "发送记录": history}


class FakeHenganAccounts:
    def __init__(self, data):
        self.data = data

    def load_accounts(self):
        names = {"shandong": "山东基地", "shangyu": "上虞基地", "wuhu": "芜湖基地"}
        return {"accounts": [{"key": k, "name": v, "token": "x"} for k, v in names.items()]}

    def query_dispatch_page(self, acc, size, current, start, end):
        recs = [cases.clone(o) for o in self.data[acc["key"]] if start <= o["createTime"] <= end]
        return 200, {"code": 0, "data": {"records": recs, "total": len(recs)}}

    def query_dispatch_items(self, acc, dispatch_id):
        for o in self.data[acc["key"]]:
            if o["id"] == dispatch_id:
                return 200, {"code": 0, "data": o["_whs"]}
        return 200, {"code": 0, "data": []}

    def parse_expire(self, value):
        return None


def run_hengan(S, wecom, export_dir):
    H = S.HENGAN_CONSOLE
    data = cases.hengan_orders()
    H.HA = FakeHenganAccounts(data)
    H.random = random.Random(0)   # 恒安请求之间的随机等待会推进假时钟，固定种子保证结果可重复
    H.load_config()
    H._CALLBACKS.update(send_one=S.hengan_send_one, notify=lambda md: S.notify_markdown(md, platform="hengan"), log=lambda m: None)
    steps, seen = [], set()
    for name, change, now in cases.HENGAN_STEPS:
        Clock.set(now)
        change(data)
        state, res = H.run_scheduled_push("test", slot=now[11:16])
        steps.append({"步骤": name, "结果": {k: res.get(k) for k in ("ok", "sent", "message")}, "群消息": wecom.take(),
                      "行": brief(state["summaryRows"]), "客户汇总": state["customerRows"], "统计": state["stats"],
                      "Excel": new_excels(os.path.join(export_dir, "恒安"), seen)})
    return {"步骤": steps, "发送记录": H.load_history()["rows"]}


def run(app_dir):
    work = tempfile.mkdtemp(prefix="console-test-")
    try:
        target, export_dir = prepare(os.path.abspath(app_dir), work)
        for name in ("CONSOLE_LIVE", "CONSOLE_DATA_DIR", "CONSOLE_EXPORT_DIR"):
            os.environ.pop(name, None)   # 数据只写进这份临时副本
        sys.path.insert(0, target)
        import server as S
        dt, tm = fake_modules()
        for mod in (S, S.HENGAN_CONSOLE):
            mod.datetime, mod.time = dt, tm
        S.SERVICE = wecom = FakeWeCom()
        result = {"版本": S.VERSION, "恒安版本": S.HENGAN_CONSOLE.VERSION, "仓库简称": dest_names(S),
                  "安得": run_annto(S, wecom, export_dir), "恒安": run_hengan(S, wecom, export_dir)}
        with open(os.path.join(target, ".cache", "service.log"), encoding="utf-8") as f:
            problems = [ln for ln in f if "failed" in ln and "failed=-" not in ln and "failed=\n" not in ln]
        result["运行中报错"] = [ln.split(" ", 2)[-1].strip() for ln in problems]
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    out = run(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
