# -*- coding: utf-8 -*-
"""用全虚构数据打开操作台页面，供人工验收和截图。

用法：python tests/demo_server.py [--port 8766] [--clock 14:30] [--empty]
打开 http://127.0.0.1:8766/ 查看。

- 数据目录是临时目录，关掉就删除；不读写本机的 config.json、.cache、Cookie、profiles 和导出文件。
- 安得、恒安、康佳的接口全部换成假的，任何真实网络请求都会直接报错。
- 始终是测试模式，不连企业微信，不启动定时推送。
- --clock 只改程序内部的“现在几点”（日期仍是今天），用来看恒安 14:00、22:00 前后的页面。
"""
import argparse
import datetime as real_dt
import json
import os
import random
import sys
import types
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandbox
import cases
import requests

ARGS = argparse.ArgumentParser()
ARGS.add_argument("--port", type=int, default=8766)
ARGS.add_argument("--clock", default="14:30")
ARGS.add_argument("--empty", action="store_true", help="不预先取数，看刚安装时的空页面")

SURNAMES, GIVEN = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨", "一二三四五六七八九十"
TODAY = real_dt.date.today()
WASHER, FRIDGE, KITCHEN, AIRCON, FIN = cases.WASHER, cases.FRIDGE, cases.KITCHEN, cases.AIRCON, cases.FIN
CHONGQING, CHUZHOU, WEIFANG_SITE = "重庆基干中心", "滁州基干中心", "潍坊基干中心"
CHENGDU = "四川省成都市双流区测试物流园1号"
ZHENGZHOU = "河南省郑州市中牟县测试物流园8号"


def block(*args, **kwargs):
    raise RuntimeError("演示环境不允许真实网络请求")


def at(days, hhmm):
    return "%s %s:00" % (TODAY - real_dt.timedelta(days=days), hhmm)


class Seq:
    def __init__(self):
        self.n = 176000

    def cp(self, days=0):
        self.n += 37
        return "CP%s123%06d" % ((TODAY - real_dt.timedelta(days=days)).strftime("%Y%m%d"), self.n)


def person(i):
    return "测" + SURNAMES[i % len(SURNAMES)] + GIVEN[i % len(GIVEN)]


def annto_data():
    rnd, seq, main, zhilian, special = random.Random(7), Seq(), [], [], {}

    def add(site, plate, driver, address, volume, qty, days=0, hhmm="08:00", status="40", item=WASHER, to=main, sent=True, **kw):
        cp = seq.cp(days)
        when = at(days, hhmm)
        to.append(cases.order(cp, site, plate, driver, [(item, FIN, address, volume, qty)], status=status, sent=when if sent else "",
                              created=at(days, "05:10") if sent else when, gross=round(volume * 92), **kw))
        return cp

    # 普通中心：30 多趟可发，另加各种不能直接发的情形
    plan = [(cases.HEFEI, cases.WEIFANG, WASHER), (cases.WUHAN, CHENGDU, AIRCON), (CHONGQING, cases.GUIYANG_AD, AIRCON),
            (CHUZHOU, ZHENGZHOU, FRIDGE), (WEIFANG_SITE, cases.JINAN_CN, WASHER), (cases.WUHU, cases.YICHUN, KITCHEN)]
    for i in range(34):
        site, address, item = plan[i % len(plan)]
        for part in range(1 + (i % 4 == 0)):
            add(site, "鲁B%05d" % (10010 + i), person(i), address, round(rnd.uniform(38, 96), 4), rnd.randint(80, 420), i % 3,
                "%02d:%02d" % (6 + i % 7, 10 + part * 5), item=item, status="50" if i % 9 == 5 else "40")
    special["held"] = add(cases.HEFEI, "鲁B20001", "测未齐", cases.WEIFANG, 100.0, 200, hhmm="09:30")
    add(cases.HEFEI, "鲁B20001", "测未齐", cases.WEIFANG, 50.0, 100, hhmm="09:40", status="20", sent=False)
    special["uncertain"] = add(cases.WUHAN, "鄂A20002", "测不明", CHENGDU, 71.25, 160, hhmm="10:20")
    special["sent"] = add(cases.HEFEI, "鲁B20003", "测已发", cases.WEIFANG, 88.0, 170, days=1, hhmm="16:00")
    special["repost"] = add(cases.WUHU, "皖B20004", "测换牌", cases.YICHUN, 92.5, 300, days=1, hhmm="17:00", item=KITCHEN)
    add(cases.WUHU, "皖B20005", "测识别", cases.YICHUN, 66.0, 210, hhmm="11:00", item=KITCHEN, ocr="皖B2O005")
    add(cases.HEFEI, "鲁B20006", "测无简称", "西藏自治区那曲市测试县虚构路1号", 45.0, 90, hhmm="11:20")
    for i, (site, status) in enumerate([(cases.HEFEI, "10"), (cases.WUHAN, "20"), (CHUZHOU, "10")]):
        add(site, "苏C3000%d" % i, person(i + 40), cases.WEIFANG, 60.0 + i, 120, hhmm="12:0%d" % i, status=status, sent=False)
    for i in range(4):
        add(cases.FOSHAN, "粤A4000%d" % i, person(i + 50), "广西壮族自治区南宁市测试产业园", 120.0 + i, 300, hhmm="08:3%d" % i, item=AIRCON)
    for i in range(7):
        add(cases.WUXI, "苏B5000%d" % i, person(i + 60), "湖北省武汉市测试物流园%d号" % i, 70.0 + i * 3, 150 + i, i % 3, "09:1%d" % i, to=zhilian)

    # 芜湖清水：一个司机一车，跨 2～3 天装车
    qs = cases.WUHU_QS
    for i in range(8):
        real = "皖N%05d" % (60010 + i)
        for part in range(2 + i % 3):
            add(qs, "皖N%05d" % (61000 + i * 10 + part), person(i + 20), cases.YICHUN if i % 2 else cases.GUIYANG_AD, round(rnd.uniform(18, 80), 4),
                rnd.randint(60, 380), max(0, 2 - part) if i % 3 == 0 else 0, "0%d:1%d" % (6 + part, i), item=KITCHEN if part % 2 else AIRCON,
                ocr=real if i % 4 != 3 else "")
    add(qs, "皖N70001", "测没装完", cases.YICHUN, 119.3165, 500, hhmm="08:20", item=KITCHEN)
    add(qs, "皖N70002", "测没装完", cases.YICHUN, 40.5, 160, hhmm="09:05", item=AIRCON)
    add(qs, "皖N70003", "测没装完", cases.YICHUN, 200.0, 800, hhmm="10:00", item=KITCHEN, status="10", sent=False)
    add(qs, "皖N70004", "测没装完", cases.YICHUN, 33.0, 90, hhmm="10:10", item=KITCHEN, status="20", sent=False)
    special["mixed"] = add(qs, "皖N70011", "测旧单", cases.GUIYANG_AD, 58.2, 230, days=1, hhmm="15:00", item=KITCHEN, ocr="皖N70010")
    add(qs, "皖N70012", "测旧单", cases.GUIYANG_AD, 61.7, 240, hhmm="09:45", item=AIRCON, ocr="皖N70010")
    add(qs, "皖N70021", "测未核实", cases.YICHUN, 77.7, 260, hhmm="10:40", item=AIRCON)
    add(qs, "皖N70031", "测待装", cases.YICHUN, 90.0, 260, hhmm="11:40", item=AIRCON, status="10", sent=False)
    return {"main": main, "zhilian": zhilian}, special


def hengan_data():
    seq, out = 178000, {"shandong": [], "shangyu": [], "wuhu": []}
    places = {"shandong": [("合肥成品仓", cases.HF_A), ("郑州成品仓", ZHENGZHOU)], "shangyu": [("上虞成品仓", "浙江省绍兴市上虞区测试路1号"), ("孝感RDC", cases.XIAOGAN)],
              "wuhu": [("南京成品淮安仓", "江苏省淮安市测试路2号"), ("宜昌成品仓", "湖北省宜昌市测试路3号")]}

    def add(base, i, plate, driver, qty=800, days=0, **kw):
        nonlocal seq
        seq += 31
        name, address = places[base][i % 2]
        volume, gross = qty * 88, qty * 9.4
        real = kw.pop("ratio", None)
        raw = cases.hg_order("PC%s%06d" % ((TODAY - real_dt.timedelta(days=days)).strftime("%Y%m%d"), seq), plate, driver, [(name, address, qty, volume, gross)], qty, volume, gross,
                             assign=at(days + 1, "16:30"), pickup=str(TODAY - real_dt.timedelta(days=days)), **kw)
        raw["createTime"] = at(days + 1, "16:20")
        if real:
            raw.update(actualQuantity=round(qty * real), actualVolume=round(volume * real, 1), actualGrossWeight=round(gross * real, 1))
        out[base].append(raw)

    transit, unloaded, loaded = ("IN_TRANSIT", "运输中"), ("UNLOADED", "已卸货"), ("LOADED", "已装车")
    for i in range(15):
        base = ("shandong", "shangyu", "wuhu")[i % 3]
        add(base, i // 3, "鲁U%05d" % (80010 + i), person(i + 5), 520 + i * 33, dep=at(0, "%02d:%02d" % (6 + i % 7, 5 + i)), status=unloaded if i % 5 == 4 else transit, ratio=.93 if i % 2 else None)
    add("shandong", 0, "鲁U81001", "测两单", 900, dep=at(0, "09:00"), status=transit, ratio=.8)
    add("shandong", 1, "鲁U81001", "测两单", 300)
    add("shangyu", 0, "鲁U81002", "测待发", 760, loading=at(0, "11:00"), status=loaded)
    add("shangyu", 1, "鲁U81003", "", 700)
    add("wuhu", 0, "鲁U81004", "测晚车", 640, dep=at(0, "22:30"), status=transit)
    add("wuhu", 1, "鲁U81005", "测昨晚", 610, days=1, dep=at(1, "22:41"), status=transit)
    return out


def konka_data():
    move = {"tranStateCode": "212010", "tranStateName": "在途"}
    rows = [dict({"number": "YS%03d" % i, "createTime": at(0, "07:%02d" % i), "deliveryCompletionTime": at(0, "09:%02d" % i) if i % 3 else "", "totalNumber": 40,
                  "totalVolume": 20.5 + i, "totalWeight": 3200, "licensePlate": "皖A9%04d" % i, "driverName": person(i), "deliWarehouseName": "测试仓"}, **move) for i in range(8)]
    bills = [{"number": "W%03d" % i, "allocateNumber": "YS%03d" % i, "saleCustName": "测试客户%d" % (i % 3), "receiverProvince": "某省", "receiverCity": "甲市",
              "receiverDistrict": "某区", "receiverDetAddress": "测试路%d号" % i} for i in range(8)]
    items = [{"allocateNumber": "YS%03d" % i, "saleNumber": 40 if i % 2 else 25, "actualVolume": 18.0, "pickUpTime": at(0, "08:30"), "remark": "新飞冰箱"} for i in range(8)]
    return rows, bills, items


def set_clock(modules, hhmm):
    """把程序里的“现在”换成今天的指定钟点，之后照常走。"""
    start, real_now = real_dt.datetime.now(), real_dt.datetime.now
    shift = real_dt.datetime.combine(TODAY, real_dt.time(*map(int, hhmm.split(":")))) - start.replace(tzinfo=None)

    class Shifted(real_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return real_now(tz) + shift

    fake = types.SimpleNamespace(datetime=Shifted, date=real_dt.date, timedelta=real_dt.timedelta, time=real_dt.time)
    for module in modules:
        module.datetime = fake


def build(clock="14:30", empty=False):
    """返回接好假接口的 server 模块。"""
    requests.sessions.Session.request = block
    with open(os.path.join(sandbox.DATA_DIR, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    for route in cfg["wecom"]["routes"]:
        route["chatId"] = cases.GROUPS[route["groupName"]]
    cfg["localExportDir"] = os.path.join(sandbox.DATA_DIR, "导出")
    with open(os.path.join(sandbox.DATA_DIR, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)

    import server as S
    import konka_accounts as KA
    import konka_console as KC
    import verdicts
    from annto_client import AnntoAccountPool
    from run_scenarios import FakeHenganAccounts

    S.CONFIG = S.load_config()
    H = S.HENGAN_CONSOLE
    set_clock([S, H, verdicts], clock)
    data, special = annto_data()
    lines = {o["dispatchNo"]: o["_items"] for rows in data.values() for o in rows}

    S.ANNTO = AnntoAccountPool()
    for account in S.ANNTO.enabled_accounts():
        rows, client = data[account["id"]], account["client"]

        def page(start, end, *args, rows=rows, extra_param=None, **kw):
            only = extra_param or {}
            return [cases.clone(o) for o in rows if start <= o["createTime"] <= end + " 23:59:59"
                    and o["dispatchStatus"] in only.get("dispatchStatus", [o["dispatchStatus"]])
                    and (not only.get("vehicleCardList") or o["vehicleCard"] in only["vehicleCardList"])]
        client.query_by_page = page
        client.query_items = lambda cp, **kw: cases.clone(lines[cp])

    checked = S.prepare_auto_rule_units

    def one_unverified(state, targets, hist, **kw):
        """让其中一车停在「装齐未核实」；真实情况是整批回查失败。"""
        lost = [r for r in targets if r["司机名字"] == "测未核实"]
        units, waiting = checked(state, [r for r in targets if r not in lost], hist, **kw)
        return units, waiting + ([S.unverified_unit(lost[0], lost, lost[0]["车牌号"])] if lost else [])
    S.prepare_auto_rule_units = one_unverified

    class Hengan(FakeHenganAccounts):
        def public_accounts(self):
            return [{"key": k, "name": v, "status": "online", "hasToken": True} for k, v in (("shandong", "山东基地"), ("shangyu", "上虞基地"), ("wuhu", "芜湖基地"))]

        def check_account(self, account):
            return {"status": "online"}

        def save_accounts(self, value):
            pass

        def start_login(self, key, log_fn=None):
            return "演示环境不登录"
    H.HA = Hengan(hengan_data())
    H.load_config()
    H._CALLBACKS.update(send_one=S.hengan_send_one, log=lambda m: None)

    transports, bills, items = konka_data()

    def konka_post(url, params=None, headers=None, data=None, timeout=None):
        if not url.startswith(KA.SITE):
            block()
        reply = mock.Mock(status_code=200)
        rows = {KA.API_TRANSPORT: transports, KA.API_WAYBILL: bills, KA.API_ORDER_ITEMS: items}.get(url[len(KA.SITE):], [])
        reply.json.return_value = {"code": 200, "msg": "ok", "total": len(rows), "rows": rows}
        return reply
    requests.post = konka_post
    KA.PAGE_INTERVAL = 0
    KA.update_account("konka", status="online", headers={"Authorization": "demo", "tenantId": "1"}, scope={"siteDataPermissionCode": "demo"})
    S.start_login = block

    old = at(1, "18:20")
    S.mark_history(["P|" + special["sent"], "P|" + special["repost"], "P|" + special["mixed"]], "sentAt", old)
    S.record_cp_sent_plates({special["sent"]: "鲁B20003", special["repost"]: "皖B20000", special["mixed"]: "皖N70011"}, old)
    if not empty:
        first, last = str(TODAY - real_dt.timedelta(days=2)), str(TODAY)
        state = S.run_export_data(first, last, save_local=False, account_keys=[], workspace=True)
        for row in state["summaryRows"]:
            if special["uncertain"] in row["cp单号"]:
                S.LEDGER.record_send_attempt("annto", row["_key"], "uncertain", plate=row["车牌号"], group_name="武汉测试")
        S.annotate_rows(state)
        H.run_query(str(TODAY - real_dt.timedelta(days=1)), last, base_keys=None)
        KC.run_query(last, last, ["konka"])
    return S


def main():
    args = ARGS.parse_args()
    if args.port == 8765:
        raise SystemExit("8765 是正式操作台的端口，请换一个，例如 8766。")
    S = build(args.clock, args.empty)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), S.Handler)
    server.daemon_threads = True
    print("演示页面：http://127.0.0.1:%d/ （全部是虚构数据，按 Ctrl+C 关闭）" % args.port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
