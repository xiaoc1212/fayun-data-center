# -*- coding: utf-8 -*-
"""芜湖清水「发过的 CP 混进新单」要拦下；改车牌补发、普通中心都不受影响。全程虚构单据，不联网。"""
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
import test_full_fetch as TF
import workbench_api as W

DAY, QS = TF.DAY, cases.WUHU_QS
SENT = "2030-01-09 10:00:00"


class MixedOrders(TF.Workspace):
    def truck(self, *orders, sent=None):
        """orders：[(CP, 现在的在途车牌)]；sent：{CP: 发群时的在途车牌}。返回取数后的状态。"""
        self.put("main", *[cases.order(cp, QS, plate, "甲", TF.kitchen(50.0), ocr="皖N00009") for cp, plate in orders])
        self.hist = {"vehicles": {"P|" + cp: {"sentAt": SENT, "plate": plate, "sendCount": 1} for cp, plate in (sent or {}).items()}}
        for name, value in (("load_history", self.hist), ("load_history_safe", (self.hist, ""))):
            p = mock.patch.object(S, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        return self.fetch("main")

    def push(self, st):
        """定时推送会发哪些 CP、拦下哪些。"""
        targets = [r for r in st["summaryRows"] if not S.row_has_status(self.hist, r, "S", "sentAt")]
        units, held = S.prepare_auto_rule_units(st, targets, self.hist)
        return [sorted(u["cps"]) for u in units], held

    def unit(self):
        u, = W.build_overview(S)["units"]["annto"]
        return u

    def test_new_orders_mixed_with_sent_ones_are_held(self):
        st = self.truck(("Q1", "皖N00001"), ("Q2", "皖N00002"), ("Q3", "皖N00003"), sent={"Q1": "皖N00001"})
        sends, held = self.push(st)
        self.assertEqual(sends, [])
        self.assertEqual([(d["mixed"], d["sentCps"], sorted(d["newCps"])) for d in held], [(True, ["Q1"], ["Q2", "Q3"])])
        self.assertEqual((st["defaultKeys"], st["heldCount"], st["unverifiedCount"]), ([], 0, 0))
        u = self.unit()
        self.assertEqual((u["code"], u["defaultChecked"], u["ack"], u["reason"]), ("mixed", False, "resend", "01-09 已发 1 张，新单 2 张"))
        self.assertFalse([x for x in W.build_overview(S)["items"] if x["defaultChecked"]])

    def test_a_sent_order_with_a_new_plate_does_not_hide_the_mix(self):
        """旧单改了车牌、又混进新单：不能当成单纯的改车牌补发。"""
        st = self.truck(("Q1", "皖N00005"), ("Q2", "皖N00002"), sent={"Q1": "皖N00001"})
        sends, held = self.push(st)
        self.assertEqual((sends, len(held)), ([], 1))
        self.assertEqual(st["defaultKeys"], [])
        self.assertEqual((self.unit()["code"], self.unit()["defaultChecked"]), ("mixed", False))
        self.assertTrue(self.preview(st, *st["summaryRows"])[1]["groups"][0]["cards"][0]["isResend"])

    def test_plate_change_on_a_fully_sent_truck_still_reposts_once(self):
        """两张都发过、只有一张改了车牌：照常补发一次，不当成混有旧单。"""
        st = self.truck(("Q1", "皖N00005"), ("Q2", "皖N00002"), sent={"Q1": "皖N00001", "Q2": "皖N00002"})
        sends, held = self.push(st)
        self.assertEqual((sends, held), ([["Q1", "Q2"]], []))
        u = self.unit()
        self.assertEqual((u["code"], u["defaultChecked"], u["ack"], u["hasSent"]), ("repost", True, "", False))
        self.assertFalse(self.preview(st, *st["summaryRows"])[1]["groups"][0]["cards"][0]["isResend"])
        self.hist["vehicles"]["P|Q1"].update(plate="皖N00005", plateRepostAt=SENT)
        self.assertEqual(self.push(st), ([], []))

    def test_all_new_and_all_sent_trucks_are_unchanged(self):
        st = self.truck(("Q1", "皖N00001"), ("Q2", "皖N00002"))
        self.assertEqual(self.push(st), ([["Q1", "Q2"]], []))
        self.assertEqual(self.unit()["code"], "ready")
        for cp, plate in (("Q1", "皖N00001"), ("Q2", "皖N00002")):
            self.hist["vehicles"]["P|" + cp] = {"sentAt": SENT, "plate": plate}
        self.assertEqual(self.push(st), ([], []))

    def test_a_person_can_still_send_after_checking(self):
        st = self.truck(("Q1", "皖N00001"), ("Q2", "皖N00002"), sent={"Q1": "皖N00001"})
        code, body = self.preview(st, *st["summaryRows"])
        card = body["groups"][0]["cards"][0]
        self.assertEqual((code, card["isResend"], card["isHeld"]), (200, True, False))
        item = dict(platform="annto", keys=card["keys"], primaryKey=card["primaryKey"], text="x",
                    chatId=body["groups"][0]["chatId"], isResend=True)
        states = {"annto": st, "hengan": {}}
        self.assertEqual(W._check_confirmation(S, {"revision": st["revision"], "items": [item]}, states)[0], 409)
        self.assertIsNone(W._check_confirmation(S, {"revision": st["revision"], "items": [item], "ack": True}, states))

    def test_ordinary_center_still_sends_only_the_new_orders(self):
        self.truck(("Q1", "皖N00001"), sent={"A1": "鲁B00001"})
        self.put("main", cases.order("A1", cases.HEFEI, "鲁B00001", "乙", TF.washer(60.0)),
                 cases.order("A2", cases.HEFEI, "鲁B00001", "乙", TF.washer(40.0)))
        st = self.fetch("main")
        units, held = S.prepare_auto_units(st["summaryRows"], st, self.hist)
        self.assertEqual(([u["cps"] for u in units], held), ([["A2"]], []))

    def test_scheduled_push_holds_and_reports_it(self):
        """走完整的定时推送：先发一单，再来一张新单时拦下并说明；超时后整车不重发。"""
        code = textwrap.dedent('''
            import json, os, sys, tempfile
            import cases, run_scenarios as R
            target, export = R.prepare(sys.argv[1], tempfile.mkdtemp(prefix="console-test-"))
            for name in ("CONSOLE_LIVE", "CONSOLE_DATA_DIR", "CONSOLE_EXPORT_DIR"):
                os.environ.pop(name, None)
            sys.path.insert(0, target)
            import server as S
            dt, tm = R.fake_modules()
            for mod in (S, S.HENGAN_CONSOLE):
                mod.datetime, mod.time = dt, tm
            S.PLATE_HISTORY_TTL = 0
            class WeCom(R.FakeWeCom):
                timeout = False
                def send_markdown(self, chat, text):
                    if self.timeout and "CPQ" in text:
                        self.tried = getattr(self, "tried", 0) + 1
                        raise TimeoutError("等待企业微信回执超时")
                    return super().send_markdown(chat, text)
            S.SERVICE = wecom = WeCom()
            day = cases.NOW[:10]
            def qs(cp, plate, driver, hour):
                return cases.order(cp, cases.WUHU_QS, plate, driver, [(cases.KITCHEN, cases.FIN, cases.YICHUN, 50.0, 100)],
                                   sent="%s %02d:00:00" % (day, hour), created="%s %02d:30:00" % (day, hour - 1), ocr="皖N00009")
            dp = dict(S.DEFAULT_CONFIG["dailyPush"])
            out = []
            def run(*orders, timeout=False):
                R.Clock.now += R.real_dt.timedelta(hours=1)
                S._PLATE_HISTORY_MEM = {}
                S.export_cache_clear()
                S.ANNTO = R.FakeAnnto(list(orders))
                wecom.timeout = timeout
                res = S._run_scheduled_push(dp, "interval-push")
                out.append([res["sent"], res["message"], wecom.take(), getattr(wecom, "tried", 0)])
            a = [qs("CPQ01", "皖N00001", "甲", 6)]
            run(*a)
            a.append(qs("CPQ02", "皖N00002", "甲", 7))
            run(*a)
            a[0]["vehicleCard"] = "皖N00008"
            run(a[0])
            b = [qs("CPQ11", "皖N00011", "乙", 6), qs("CPQ12", "皖N00012", "乙", 7)]
            run(*b, timeout=True)
            run(*b)
            print(json.dumps(out))
        ''')
        p = subprocess.run([sys.executable, "-c", code, sandbox.APP], capture_output=True, text=True, encoding="utf-8",
                           cwd=os.path.dirname(os.path.abspath(__file__)), env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        first, mixed, repost, timeout, after = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual(first[0], 1)
        self.assertEqual(mixed[0], 0)
        self.assertIn("1 车混有已发旧单", mixed[1])
        texts = [m for c, m in mixed[2] if c != "chat-hengan"]
        self.assertFalse([m for m in texts if "CPQ" in m], texts)
        self.assertTrue([m for m in texts if "待人工核对：皖N00009 混有已发旧单（已发 1 张，新单 1 张）" in m], texts)
        self.assertEqual(repost[0], 1, repost)                       # 单纯改车牌：照常补发
        self.assertEqual((timeout[0], timeout[3]), (0, 1))
        self.assertEqual((after[0], after[3]), (0, 1), after)        # 结果不明的整车不能从别的行再发出去
        self.assertFalse([m for _, m in after[2] if "CPQ" in m])


if __name__ == "__main__":
    unittest.main()
