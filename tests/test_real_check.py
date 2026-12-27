# -*- coding: utf-8 -*-
"""真实数据核对工具：主目录只读、不登录、只访问四个查询接口、比对结论正确。接口全是假的，不联网。"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

import sandbox

sys.path.insert(0, os.path.join(sandbox.APP, "tools"))
import compare_report as C  # noqa: E402

RUN = textwrap.dedent('''
    import builtins, json, os, shutil, sys, types
    app, source, work, mode = sys.argv[1:5]
    sys.path[:0] = [os.path.join(app, "tests"), os.path.join(app, "tools")]
    import demo_server as D
    import requests, real_check as T
    T.APP = app
    os.environ.pop("CONSOLE_DATA_DIR", None)
    data, _ = D.annto_data()
    items = {o["dispatchNo"]: o["_items"] for v in data.values() for o in v}
    bases = D.hengan_data()
    seen, touched = [], []

    def answer(self, method, url, **kw):
        seen.append(url)
        body = json.loads(kw["data"].decode()) if kw.get("data") else {}
        reply = {"code": "0", "data": []}
        if url.endswith("queryByPage"):
            p = body["param"]
            if mode == "expired":
                return types.SimpleNamespace(status_code=401, text="", json=lambda: {})
            who = "zhilian" if "HC24113552" in p["carrierCodeList"] else "main"
            hit = [o for o in data[who] if p["createTimeStart"] <= o["createTime"] <= p["createTimeEnd"]
                   and (not p.get("vehicleCardList") or o["vehicleCard"] in p["vehicleCardList"])]
            i = (body["pageNo"] - 1) * body["pageSize"]
            reply["data"] = {"list": hit[i:i + body["pageSize"]]}
        elif url.endswith("queryItemList"):
            reply["data"] = items[body["dispatchNo"]]
        else:
            key = kw["headers"]["token"]
            if mode == "expired" or key == "wuhu":
                reply = {"code": 40001, "msg": "未登录"}
            elif url.endswith("getDispatchPage"):
                a, b = body["model"]["createTimeRange"]
                hit = [o for o in bases[key] if a <= o["createTime"] <= b]
                i = (body["current"] - 1) * body["size"]
                reply = {"code": 0, "data": {"records": hit[i:i + body["size"]], "total": len(hit)}}
            else:
                reply = {"code": 0, "data": next(o["_whs"] for o in bases[key] if o["id"] == kw["params"]["id"])}
        return types.SimpleNamespace(status_code=200, text="{}", json=lambda: json.loads(json.dumps(reply)))
    requests.sessions.Session.request = answer
    root = os.path.realpath(source)
    real_open = builtins.open
    def spy(path, *a, **kw):
        if isinstance(path, (str, os.PathLike)) and os.path.realpath(path).startswith(root + os.sep):
            touched.append([os.path.relpath(os.path.realpath(path), root), (a[0] if a else kw.get("mode", "r"))])
        return real_open(path, *a, **kw)
    builtins.open = spy
    import time
    time.sleep = lambda s: None
    try:
        code = T.main(["--source", source, "--v379", app, "--work", work, "--yes", "--no-page"])
        message = ""
    except T.Stop as exc:
        code, message = 1, str(exc)
    blocked = []
    if code == 0:
        import annto_client
        import server as S
        for act in (lambda: S.ANNTO.start_login("main"), lambda: S.HENGAN_CONSOLE.HA.start_login("shandong"),
                    lambda: requests.post("https://qyapi.weixin.qq.com/x"), lambda: requests.post(annto_client.API_URL, data=b"{}")):
            try:
                act()
                blocked.append("")
            except RuntimeError as exc:
                blocked.append(str(exc))
    print("RESULT" + json.dumps({"code": code, "message": message, "seen": sorted(set(seen)), "touched": touched, "blocked": blocked}))
''')


class RealCheck(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="console-test-")
        self.source, self.work = os.path.join(self.root, "主目录"), os.path.join(self.root, "真实核对")
        os.makedirs(os.path.join(self.source, ".cache"))
        cookie = {"cookies": [{"name": "midea_auth", "value": "SECRET-COOKIE", "domain": ".annto.com"}]}
        accounts = {"accounts": [{"key": k, "name": n, "token": k, "refreshToken": "SECRET-REFRESH", "tenant": "T1", "profileDir": os.path.join(self.source, "profiles", k)}
                                 for k, n in (("shandong", "山东基地"), ("shangyu", "上虞基地"), ("wuhu", "芜湖基地"))]}
        for name, value in (("cookies.json", cookie), ("cookies.b.json", cookie), ("accounts.json", accounts), ("config.json", {"wecom": {"note": "SECRET-WECOM"}}),
                            (os.path.join(".cache", "sent_history.json"), {"vehicles": {}})):
            with open(os.path.join(self.source, name), "w", encoding="utf-8") as f:
                json.dump(value, f)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def snapshot(self):
        out = {}
        for folder, _, files in os.walk(self.source):
            for name in files:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    out[path] = (f.read(), os.stat(path).st_mtime_ns)
        return out

    def run_tool(self, mode="ok"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("CONSOLE_")}
        p = subprocess.run([sys.executable, "-c", RUN, sandbox.APP, self.source, self.work, mode], capture_output=True, text=True, encoding="utf-8",
                           env=dict(env, PYTHONIOENCODING="utf-8"), timeout=180)
        line = [x for x in p.stdout.splitlines() if x.startswith("RESULT")]
        self.assertTrue(line, p.stdout[-1500:] + p.stderr[-2500:])
        return json.loads(line[0][6:]), p.stdout

    def test_reads_only_three_login_files_and_never_logs_in(self):
        before = self.snapshot()
        out, text = self.run_tool()
        self.assertEqual(out["code"], 0, text[-2000:])
        self.assertEqual(self.snapshot(), before)                                   # 主目录一个字节都没变
        self.assertLessEqual({name for name, _ in out["touched"]}, {"cookies.json", "cookies.b.json", "accounts.json"})
        self.assertFalse([x for x in out["touched"] if "r" not in x[1]])
        self.assertEqual({u.rsplit("/", 1)[-1] for u in out["seen"]}, {"queryByPage", "queryItemList", "getDispatchPage", "dispatchItemList"})
        self.assertIn("不登录", out["blocked"][0])
        self.assertIn("不登录", out["blocked"][1])
        self.assertTrue(all("只能看" in x for x in out["blocked"][2:]))
        left = []                                                                   # 登录信息和企微密钥不留在核对目录
        for folder, _, files in os.walk(self.work):
            for name in files:
                with open(os.path.join(folder, name), "rb") as f:
                    if b"SECRET" in f.read():
                        left.append(name)
        self.assertEqual(left, [])
        from openpyxl import load_workbook
        result, = os.listdir(os.path.join(self.work, "结果"))
        wb = load_workbook(os.path.join(self.work, "结果", result, "逐车比对表.xlsx"))
        self.assertEqual(wb.sheetnames, ["汇总", "安得逐车", "清水混单推演", "拍照识别", "恒安逐趟"])
        self.assertLessEqual({r[0] for r in wb["安得逐车"].iter_rows(min_row=3, values_only=True)}, {"一致", "都扣住"})
        self.assertEqual({r[0] for r in wb["恒安逐趟"].iter_rows(min_row=3, values_only=True)}, {"一致"})
        self.assertIn("芜湖基地：没有取成", "\n".join(str(r[0]) for r in wb["汇总"].values))

    def test_colleague_history_and_recheck_without_network(self):
        """带上同事的发送历史：发过的不再发；重新比对不联网，也不需要登录文件。"""
        helper = os.path.join(self.work, "同事资料")
        os.makedirs(helper)
        self.run_tool()
        first, = os.listdir(os.path.join(self.work, "结果"))
        with open(os.path.join(self.work, "结果", first, "原始单据.json"), encoding="utf-8") as f:
            orders = [o for o in json.load(f)["annto"]["main"]["orders"] if o["driver"] == "测旧单"]
        orders.sort(key=lambda o: o["dispatchTime"])
        with open(os.path.join(helper, "sent_history.json"), "w", encoding="utf-8") as f:
            json.dump({"vehicles": {"P|" + orders[0]["dispatchNo"]: {"sentAt": orders[0]["dispatchTime"], "plate": orders[0]["vehicleCard"]}}}, f)
        env = {k: v for k, v in os.environ.items() if not k.startswith("CONSOLE_")}
        p = subprocess.run([sys.executable, os.path.join(sandbox.APP, "tools", "real_check.py"), "--again", os.path.join(self.work, "结果", first), "--v379", sandbox.APP,
                            "--work", self.work], capture_output=True, text=True, encoding="utf-8", env=dict(env, PYTHONIOENCODING="utf-8"), timeout=180)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr[-1500:])
        from openpyxl import load_workbook
        again, = [x for x in os.listdir(os.path.join(self.work, "结果")) if x.endswith("_重新比对")]
        wb = load_workbook(os.path.join(self.work, "结果", again, "逐车比对表_带同事发送历史.xlsx"))
        row, = [r for r in wb["安得逐车"].iter_rows(min_row=3, values_only=True) if r[2] == "测旧单"]
        self.assertIn("混有已发旧单", row[10])

    def test_expired_annto_cookie_is_reported_and_hengan_still_compared(self):
        """2026-12-27 真实发生过：登录 Cookie 过期，接口返回空列表，工具误报「凭据有效」、取到 0 单。"""
        past = {"cookies": [{"name": "midea_auth", "value": "x", "domain": ".annto.com", "expires": 1000000000},
                            {"name": "MAS_TGC", "value": "x", "domain": ".annto.com"}, {"name": "JSESSIONID", "value": "x", "domain": "anapi.annto.com"}]}
        for name in ("cookies.json", "cookies.b.json"):
            with open(os.path.join(self.source, name), "w", encoding="utf-8") as f:
                json.dump(past, f)
        out, text = self.run_tool()
        self.assertEqual(out["code"], 0, text[-1500:])
        self.assertIn("× 青佳：安得登录已过期", text)
        self.assertIn("× 智链：安得登录已过期", text)
        self.assertFalse([u for u in out["seen"] if "annto.com" in u])
        self.assertNotIn("安得 0 车", text)
        self.assertIn("恒安 ", text)

    def test_expired_logins_stop_without_logging_in(self):
        out, text = self.run_tool("expired")
        self.assertEqual(out["code"], 1)
        self.assertIn("先不要重新登录", out["message"])
        self.assertFalse(os.listdir(os.path.join(self.work, "结果")))

    def test_refuses_unsafe_places(self):
        import real_check as T
        for args in (["--port", "8765"], ["--source", self.source, "--v379", sandbox.APP, "--work", os.path.join(self.source, "核对"), "--yes"]):
            with self.assertRaises(T.Stop):
                T.main(args)
        self.assertFalse(os.path.exists(os.path.join(self.source, "核对")))


def order(cp, driver, created, sent, card="皖N00001", ocr=""):
    return {"dispatchNo": cp, "siteName": "芜湖清水基干中心", "driver": driver, "createTime": created, "dispatchTime": sent, "vehicleCard": card, "ocrVehicleCard": ocr,
            "dispatchStatus": "40" if sent else "10", "receiverCityName": "宜春市"}


class Report(unittest.TestCase):
    NOW = "2030-01-10 14:00:00"

    def side(self, sends=(), holds=(), rows=()):
        return {"sends": [{"cps": c, "text": t, "group": "g"} for c, t in sends], "holds": [{"cps": c, "reason": r, "pending": [], "kind": k} for c, r, k in holds],
                "rows": [{"cps": c, "site": "合肥基干中心", "driver": "甲", "plate": "鲁B00001", "time": "", "address": "", "sent": False, "sentAt": ""} for c in rows],
                "volume": {}, "qty": {}, "driverSites": ["芜湖清水基干中心"]}

    def results(self, old, new):
        return {tuple(sorted(x["cps"])): (x["result"], x["why"]) for x in C.compare_annto(old, new)}

    def test_every_kind_of_difference_is_named(self):
        old = self.side(sends=[(["A1"], "x"), (["B1"], "甲\n60方"), (["C1"], "x"), (["D1", "D2"], "x"), (["F1"], "x")], holds=[(["E1"], "没装齐", "held")])
        new = self.side(sends=[(["A1"], "x"), (["B1"], "甲\n70方"), (["D1"], "x"), (["D2"], "y"), (["G1"], "z")],
                        holds=[(["C1"], "混有已发旧单", "mixed"), (["E1"], "没装齐", "held"), (["F1"], "没装齐", "held")])
        got = self.results(old, new)
        self.assertEqual({k: v[0] for k, v in got.items()}, {("A1",): "一致", ("B1",): "消息不同", ("C1",): "按新规则拦下", ("D1", "D2"): "消息不同",
                                                             ("E1",): "都扣住", ("F1",): "只有旧版发", ("G1",): "只有新版发"})
        self.assertEqual(got[("B1",)][1], "- 60方\n+ 70方")

    def test_rehearsal_counts_only_new_orders_added_after_a_send(self):
        rows = [order("Q1", "甲", "2030-01-08 07:00:00", "2030-01-08 08:10:00"), order("Q2", "甲", "2030-01-09 07:00:00", "2030-01-09 09:20:00"),     # 发完又来新单
                order("Q3", "乙", "2030-01-08 07:00:00", "2030-01-08 08:10:00"), order("Q4", "乙", "2030-01-08 07:30:00", "2030-01-09 09:20:00"),     # 一直没装齐，一起发
                order("Q5", "丙", "2030-01-02 07:00:00", "2030-01-02 08:10:00"), order("Q6", "丙", "2030-01-07 07:00:00", "2030-01-07 09:20:00")]     # 隔了 5 天，旧单已不在范围
        sends, held = C.rehearse_mixed(rows, self.NOW)
        self.assertEqual(sends, 4)
        self.assertEqual([(x["driver"], [o["dispatchNo"] for o in x["old"]], [o["dispatchNo"] for o in x["new"]], x["gap"]) for x in held], [("甲", ["Q1"], ["Q2"], 25.2)])

    def test_plate_recognition_flags(self):
        rows = [order("Q1", "甲", self.NOW, "2030-01-09 08:00:00", ocr="皖N00001"), order("Q2", "乙", self.NOW, "2030-01-09 08:00:00"),
                order("Q3", "丙", self.NOW, "2030-01-09 08:00:00", ocr="N123"), order("Q4", "丁", self.NOW, "2030-01-09 08:00:00", ocr="皖N88888"),
                order("Q5", "戊", self.NOW, "")]
        got = {r[1]: r[6] for r in C.plate_quality(rows, "2029-12-11")}
        self.assertEqual(got, {"Q1": "", "Q2": "没有识别", "Q3": "格式不像车牌", "Q4": "和在途车牌、近30天常用都不同"})


if __name__ == "__main__":
    unittest.main()
