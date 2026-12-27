# -*- coding: utf-8 -*-
"""安得取全单据、未发车单列、齐套查不到先扣住、近 3 天。全程虚构单据，不联网。"""
import json
import os
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

import sandbox
import cases
import server as S
import test_annto_workspace as TA
import workbench_api as W
from annto_client import AnntoError

DAY = "2030-01-10"
QS = cases.WUHU_QS


def washer(volume, qty=100):
    return [(cases.WASHER, cases.FIN, cases.WEIFANG, volume, qty)]


def kitchen(volume, qty=100):
    return [(cases.KITCHEN, cases.FIN, cases.YICHUN, volume, qty)]


class Workspace(unittest.TestCase):
    page = TA.AnntoWorkspace.page

    def setUp(self):
        TA.AnntoWorkspace.setUp(self)
        accounts = mock.patch.object(W, "unified_accounts", return_value=[])
        accounts.start()
        self.addCleanup(accounts.stop)
        self.rows["main"], self.rows["zhilian"] = [], []

    def put(self, account, *orders):
        self.rows[account] = list(orders)
        items = {o["dispatchNo"]: o["_items"] for rows in self.rows.values() for o in rows}
        for client in self.clients.values():
            client.query_items.side_effect = lambda cp, **kw: items[cp]

    def fetch(self, *accounts, start=DAY, end=DAY):
        return S.run_export_data(start, end, save_local=False, account_keys=list(accounts), workspace=True)

    def messages(self, st):
        return [u["msg"] for u in S.build_manual_send_units(st, st["summaryRows"])]

    def preview(self, st, *rows):
        body = {"revision": st["revision"], "items": [{"platform": "annto", "key": r["_key"]} for r in rows]}
        return W.build_send_preview(S, body, {"annto": st, "hengan": {}})


class FullFetch(Workspace):
    def test_arrived_and_in_transit_orders_of_one_trip_stay_together(self):
        """同一趟一张已抵达、一张在途：整车 160 方，两张 CP 都在消息里。"""
        self.put("main",
                 cases.order("CPA1", cases.HEFEI, "鲁B00100", "甲", washer(100.0), status="50", arrival=DAY + " 09:50:00"),
                 cases.order("CPA2", cases.HEFEI, "鲁B00100", "甲", washer(60.0), sent=DAY + " 08:10:00"))
        st = self.fetch("main")
        row, = st["summaryRows"]
        self.assertEqual(row["体积"], 160)
        msg, = self.messages(st)
        self.assertIn("160方", msg)
        self.assertIn("CPA1", msg)
        self.assertIn("CPA2", msg)
        for call in self.clients["main"].query_by_page.call_args_list:
            self.assertNotIn("dispatchStatus", call.kwargs.get("extra_param") or {})

    def test_arrived_order_decides_the_day_of_the_trip(self):
        self.put("main",
                 cases.order("CPA1", cases.HEFEI, "鲁B00100", "甲", washer(100.0), status="50", sent=DAY + " 01:00:00", arrival=DAY + " 09:50:00"),
                 cases.order("CPA2", cases.HEFEI, "鲁B00100", "甲", washer(60.0), sent="2030-01-09 23:30:00"))
        self.assertEqual(len(self.fetch("main")["summaryRows"]), 1)

    def test_undeparted_trucks_are_listed_but_can_never_be_sent(self):
        self.put("main",
                 cases.order("CPN1", cases.HEFEI, "鲁B00200", "乙", washer(70.0), status="10", sent="", created=DAY + " 07:00:00"),
                 cases.order("CPN2", cases.HEFEI, "鲁B00200", "乙", washer(30.0), status="20", sent="", created=DAY + " 07:30:00"),
                 cases.order("CPN3", cases.HEFEI, "", "", washer(10.0), status="10", sent="", created=DAY + " 07:30:00"),
                 cases.order("CPN4", cases.HEFEI, "", "", washer(20.0), status="10", sent="", created="2030-01-05 07:30:00"),
                 cases.order("CPS1", cases.HEFEI, "鲁B00300", "丙", washer(90.0)))
        st = self.fetch("main")
        self.assertEqual([r["cp单号"] for r in st["summaryRows"]], ["CPS1"])
        pending = {r["cp单号"]: r for r in st["pendingRows"]}
        self.assertEqual(len(pending), 3)                       # 没有车牌的单不会并成一车
        truck = next(r for cp, r in pending.items() if "CPN1" in cp)
        self.assertEqual((truck["体积"], truck["_inRange"]), (100, True))
        self.assertFalse(pending["CPN4"]["_inRange"])
        self.assertEqual(len([d for d in st["pendingDetailRows"] if d["_trip"] == truck["_trip"]]), 2)
        self.assertNotIn(truck["_key"], st["defaultKeys"])
        self.assertEqual(self.preview(st, truck)[0], 409)
        self.assertNotIn("CPN1", "".join(self.messages(st)))
        with mock.patch.object(S, "mark_history") as mark, mock.patch.object(S, "record_cp_sent_plates"):
            W.run_baseline_init(S, {"platforms": ["annto"]})
            self.assertNotIn("CPN1", str(mark.call_args_list))

    def test_partial_refresh_keeps_the_other_accounts_undeparted_trucks(self):
        self.put("main", cases.order("CPN1", cases.HEFEI, "鲁B00200", "乙", washer(70.0), status="10", sent="", created=DAY + " 07:00:00"))
        self.put("zhilian", cases.order("CPW1", cases.WUXI, "苏B00300", "丙", washer(90.0)))
        self.fetch("main")
        st = self.fetch("zhilian")
        self.assertEqual([r["cp单号"] for r in st["pendingRows"]], ["CPN1"])
        self.clients["main"].query_by_page.side_effect = AnntoError("模拟失败")
        with self.assertRaises(AnntoError):
            self.fetch("main")
        st = S._console_snapshot()
        self.assertTrue(st["pendingRows"][0]["_stale"])
        self.assertTrue(st["pendingDetailRows"][0]["_stale"])
        self.assertFalse(st["summaryRows"][0]["_stale"])
        self.clients["main"].query_by_page.side_effect = lambda *a, **kw: []
        self.assertEqual(self.fetch("main")["pendingRows"], [])

    def test_workspace_refuses_remote_filters_and_narrow_data_cannot_be_previewed(self):
        base = {"start": DAY, "end": DAY, "accounts": [], "workspace": True}
        self.assertTrue(S.normalize_export_request(base)["workspace"])
        for extra in ({"dispatchStatus": ["40"]}, {"vehicleCards": "鲁B00100"}, {"includePending": False}):
            with self.assertRaises(ValueError):
                S.normalize_export_request(dict(base, **extra))
        self.put("main", cases.order("CPA2", cases.HEFEI, "鲁B00100", "甲", washer(60.0)))
        st = S.run_export_data(DAY, DAY, save_local=False, account_keys=["main"], param_extra={"dispatchStatus": ["40"]})
        body = {"revision": st["revision"], "items": [{"platform": "annto", "key": st["summaryRows"][0]["_key"]}]}
        self.assertEqual(W.handle_post(S, "send-preview", body)[0], 409)
        self.assertTrue(W.handle_get(S, "annto-state")[1]["narrow"])
        st = self.fetch("main")
        body["revision"] = st["revision"]
        self.assertEqual(W.handle_post(S, "send-preview", body)[0], 200)


class QingShui(Workspace):
    def test_truck_loaded_over_three_days_is_one_message_of_150(self):
        plates = [("L1", "皖NA", "08"), ("L2", "皖NB", "09"), ("L3", "皖NC", "10")]
        self.put("main", *[cases.order(cp, QS, plate, "甲", kitchen(50.0), ocr="皖NE", sent="2030-01-%s 08:00:00" % d,
                                       created="2030-01-%s 07:00:00" % d) for cp, plate, d in plates])
        st = self.fetch("main", start="2030-01-08")
        units, held = S.prepare_auto_rule_units(st, st["summaryRows"], {"vehicles": {}})
        self.assertFalse(held)
        self.assertEqual([(u["cps"], u["plate"]) for u in units], [(["L1", "L2", "L3"], "皖NE")])
        self.assertIn("150方", units[0]["msg"])

    def test_zhilian_outage_blocks_ordinary_trucks_only(self):
        self.put("main", cases.order("Q1", QS, "皖NA", "甲", kitchen(50.0)),
                 cases.order("H1", cases.HEFEI, "鲁B00100", "乙", washer(60.0)))
        self.clients["zhilian"].query_by_page.side_effect = AnntoError("模拟掉线")
        st = self.fetch()
        self.assertFalse(st["dataComplete"])
        qs, = [r for r in st["summaryRows"] if r["服务平台"] == QS]
        hf, = [r for r in st["summaryRows"] if r["服务平台"] == cases.HEFEI]
        self.assertEqual(self.preview(st, qs)[0], 200)
        for rows in ([hf], [qs, hf]):
            code, body = self.preview(st, *rows)
            self.assertEqual(code, 409)
            self.assertIn("智链", body["message"])
        st["scopeResults"] = [dict(r, ok=r["key"] != "main") for r in st["scopeResults"]]
        self.assertEqual(self.preview(st, qs)[0], 409)


class FailClosed(Workspace):
    """回查接口失败：不自动发、不默认勾选，人工确认后可以发。"""

    def load(self):
        self.put("main", cases.order("H1", cases.HEFEI, "鲁B00100", "乙", washer(60.0)),
                 cases.order("Q1", QS, "皖NA", "甲", kitchen(50.0)))

    def check_all_unverified(self, st):
        self.assertEqual(st["defaultKeys"], [])
        self.assertEqual((st["unverifiedCount"], st["heldCount"]), (2, 0))
        for item in W.build_overview(S)["items"]:
            self.assertTrue(item["isUnverified"])
            self.assertFalse(item["defaultChecked"])
            self.assertEqual(item["statusTag"], "齐套未核实")

    def test_console_marks_unverified_then_recovers(self):
        self.load()
        with mock.patch.object(S, "fetch_vehicle_orders_bulk", side_effect=AnntoError("回查失败")), \
                mock.patch.object(S, "_build_plate_history", side_effect=AnntoError("回查失败")):
            st = self.fetch("main")
        self.check_all_unverified(st)
        code, body = self.preview(st, st["summaryRows"][0])
        self.assertEqual(code, 200)
        card = body["groups"][0]["cards"][0]
        self.assertTrue(card["isHeld"] and card["isUnverified"])
        item = dict(platform="annto", keys=card["keys"], primaryKey=card["primaryKey"], text="x", chatId="group", isResend=False)
        states = {"annto": st, "hengan": {}}
        self.assertEqual(W._check_confirmation(S, {"revision": st["revision"], "items": [item], "ack": True}, states)[0], 409)
        item["earlyKeys"] = card["heldKeys"]
        self.assertEqual(W._check_confirmation(S, {"revision": st["revision"], "items": [item]}, states)[0], 409)
        self.assertIsNone(W._check_confirmation(S, {"revision": st["revision"], "items": [item], "ack": True}, states))
        st = self.fetch("main")
        self.assertEqual((len(st["defaultKeys"]), st["unverifiedCount"]), (2, 0))

    def test_unexpected_error_in_the_check_is_also_held(self):
        self.load()
        with mock.patch.object(S, "prepare_auto_units", side_effect=RuntimeError("x")), \
                mock.patch.object(S, "prepare_auto_rule_units", side_effect=RuntimeError("x")):
            self.check_all_unverified(self.fetch("main"))

    def test_stale_driver_history_cannot_release_a_truck(self):
        """清水回查失败时会沿用旧的司机记录，旧记录不能证明已经装完。"""
        self.load()
        st = self.fetch("main")
        rows = [r for r in st["summaryRows"] if r["服务平台"] == QS]
        old = {"fetchedAt": "2020-01-01 00:00:00", "counts": {}, "pending": []}
        with open(S._plate_history_path(), "w", encoding="utf-8") as f:
            json.dump(old, f)
        S._PLATE_HISTORY_MEM = {}
        with mock.patch.object(S, "_build_plate_history", side_effect=AnntoError("回查失败")) as build:
            for _ in range(2):                                  # 第二次读的是内存里的失败结果
                units, held = S.prepare_auto_rule_units(st, rows, {"vehicles": {}})
                self.assertEqual((units, [d["unverified"] for d in held]), ([], [True]))
            build.assert_called_once()
        for data in ({}, {"counts": {}}):
            with mock.patch.object(S, "plate_history", return_value=data):
                self.assertEqual(S.prepare_auto_rule_units(st, rows, {"vehicles": {}})[0], [])
        with mock.patch.object(S, "plate_history", return_value=old):
            self.assertEqual(len(S.prepare_auto_rule_units(st, rows, {"vehicles": {}})[0]), 1)

    def test_working_check_that_does_not_know_the_truck_still_sends(self):
        """接口正常、只是窗口里没有这辆车，不算失败，沿用 v3.79 放行。"""
        self.load()
        st = self.fetch("main")
        row, = [r for r in st["summaryRows"] if r["服务平台"] == cases.HEFEI]
        with mock.patch.object(S, "fetch_vehicle_orders_bulk", return_value={}):
            units, held = S.prepare_auto_units([row], st, {"vehicles": {}})
        self.assertEqual((len(units), held), (1, []))

    def test_scheduled_push_waits_for_the_next_round(self):
        """走完整的定时推送：第一轮回查失败一条不发并说明原因，第二轮恢复后照常发。"""
        code = textwrap.dedent('''
            import json, os, sys, tempfile
            import cases, run_scenarios as R
            target, export = R.prepare(sys.argv[1], tempfile.mkdtemp(prefix="console-test-"))
            for name in ("CONSOLE_LIVE", "CONSOLE_DATA_DIR", "CONSOLE_EXPORT_DIR"):
                os.environ.pop(name, None)
            sys.path.insert(0, target)
            import server as S
            from annto_client import AnntoError
            dt, tm = R.fake_modules()
            for mod in (S, S.HENGAN_CONSOLE):
                mod.datetime, mod.time = dt, tm
            S.SERVICE = wecom = R.FakeWeCom()
            class Broken(R.FakeAnnto):
                down = True
                def query_by_page(self, start, end, page_size=100, max_pages=200, extra_param=None):
                    if self.down and (page_size == 1000 or (extra_param or {}).get("vehicleCardList")):
                        raise AnntoError("回查失败")
                    return super().query_by_page(start, end, page_size, max_pages, extra_param)
            S.ANNTO = site = Broken(cases.annto_orders())
            dp = dict(S.DEFAULT_CONFIG["dailyPush"])
            out = []
            for site.down in (True, False):
                R.Clock.now += R.real_dt.timedelta(hours=1)
                res = S._run_scheduled_push(dp, "interval-push")
                out.append([res["sent"], res["message"], wecom.take()])
            print(json.dumps(out))
        ''')
        p = subprocess.run([sys.executable, "-c", code, sandbox.APP], capture_output=True, text=True, encoding="utf-8",
                           cwd=os.path.dirname(os.path.abspath(__file__)), env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        first, second = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual(first[0], 0)
        self.assertIn("齐套未核实", first[1])
        texts = [m for _, m in first[2]]
        self.assertTrue(texts)
        self.assertFalse([m for m in texts if "CP0" in m], texts)
        annto = [m for c, m in first[2] if c != "chat-hengan"]
        self.assertTrue(all(m.startswith("本轮数据不完整") and "齐套未核实" in m for m in annto), annto)
        self.assertGreater(second[0], 0)
        self.assertTrue([m for _, m in second[2] if "CP0001" in m and "291.9429方" in m])
        self.assertFalse([m for _, m in second[2] if "CP0041" in m])


class PushRange(unittest.TestCase):
    def test_default_range_is_last_three_days(self):
        self.assertEqual(S.DEFAULT_CONFIG["dailyPush"]["range"], "last3d")
        with open(os.path.join(sandbox.APP, "config.example.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["dailyPush"]["range"], "last3d")
        start, end = S.range_to_dates("last3d")
        self.assertEqual((end - start).days, 2)


if __name__ == "__main__":
    unittest.main()
