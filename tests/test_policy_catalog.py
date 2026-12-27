# -*- coding: utf-8 -*-
"""规则清单与代码保持一致；真实车牌四级、固定车牌校准、恒安推送时间防呆、佛山与未发车单独导出。"""
import datetime
import importlib
import json
import os
import re
import tempfile
import unittest
from unittest import mock

import sandbox
import cases
import hengan_console as H
import policy_catalog
import server as S
import workbench_api as W
from openpyxl import load_workbook
from test_full_fetch import DAY, QS, Workspace, kitchen, washer

del globals()["Workspace"]          # 只借用夹具，避免在这里重复运行
import test_full_fetch as TF        # noqa: E402


class Catalog(unittest.TestCase):
    def setUp(self):
        self.rules = {r["id"]: r for r in policy_catalog.build(S)}

    def test_every_rule_is_complete_and_guarded_by_a_real_test(self):
        self.assertEqual(len(self.rules), len(policy_catalog.build(S)))
        for rid, r in self.rules.items():
            for field in ("title", "short", "scope", "why", "tests"):
                self.assertTrue(r[field], "%s 缺少 %s" % (rid, field))
            self.assertIn(r["page"], ("normal", "qingshui", "hengan", "plan", "records"))
            for name in r["tests"]:
                module, cls, method = name.split(".")
                self.assertTrue(callable(getattr(getattr(importlib.import_module(module), cls), method, None)), name)

    def test_parameters_match_the_program(self):
        p = {k: r["params"] for k, r in self.rules.items()}
        self.assertEqual(p["annto-ready"]["readyStatus"], ["40", "50", "60", "100"])
        self.assertEqual(p["annto-full"]["lookbackDays"], S.CONFIRM_LOOKBACK_DAYS)
        self.assertEqual(p["qs-ready"]["days"], S.VEHICLE_WAIT_LOOKBACK_DAYS)
        self.assertEqual(p["qs-driver"]["sites"], S.driver_plate_sites())
        self.assertEqual(p["annto-excel-only"]["sites"], S.excel_only_sites())
        self.assertEqual((p["annto-zhilian"]["sites"], len(p["annto-zhilian"]["cities"])), (["无锡基干中心"], 16))
        self.assertEqual((p["hg-gate"]["gate"], p["hg-late"]["cutoff"]), ("14:00", "22:00"))
        self.assertEqual((p["kk-merge"]["hours"], p["kk-merge"]["nearMinutes"], p["kk-plan"]["lookbackDays"]), (48, 120, 45))
        self.assertEqual((p["hg-push"]["perDay"], p["hg-push"]["latest"]), (2, H.PUSH_LATEST))

    def test_text_follows_the_configuration(self):
        with mock.patch.object(S, "CONFIRM_LOOKBACK_DAYS", 9), mock.patch.object(S, "driver_plate_sites", return_value=["测试中心"]):
            rules = {r["id"]: r for r in policy_catalog.build(S)}
        self.assertIn("前 9 天", rules["annto-full"]["short"])
        self.assertEqual(rules["qs-driver"]["scope"], "测试中心")

    def test_checks_and_pages_only_refer_to_known_rules(self):
        used = set()
        for name in ("verdicts.py", os.path.join("static", "page_annto.js"), os.path.join("static", "page_hengan.js"),
                     "konka_units.py", os.path.join("static", "page_konka.js")):
            path = os.path.join(sandbox.APP, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    used |= set(re.findall(r'"((?:annto|qs|hg|kk)-[a-z-]+)"', f.read()))
        self.assertTrue(used)
        self.assertLessEqual(used, set(self.rules))

    def test_interface(self):
        code, body = W.handle_get(S, "policy")
        self.assertEqual((code, body["driverSites"], body["excelOnlySites"]), (200, [QS], [cases.FOSHAN]))
        self.assertEqual([a["name"] for a in body["anntoAccounts"]], ["青佳", "智链"])
        json.dumps(body, ensure_ascii=False)


class RealPlate(TF.Workspace):
    def state(self, ocr=""):
        self.put("main", cases.order("Q1", QS, "皖N00001", "甲", kitchen(50.0), ocr=ocr),
                 cases.order("Q2", QS, "皖N00002", "甲", kitchen(80.0), ocr=ocr))
        return self.fetch("main")

    def resolve(self, st):
        return S.resolve_real_plate(st, st["summaryRows"])

    def test_four_levels_in_order(self):
        history = {"fetchedAt": "", "counts": {}, "pending": []}
        with mock.patch.object(S, "_build_plate_history", return_value=history):
            st = self.state()
            self.assertEqual(self.resolve(st), ("皖N00002", "最大一单"))
        history["counts"] = {QS: {"甲": {"皖N00003": 5, "皖N00001": 2}}}
        with mock.patch.object(S, "_build_plate_history", return_value=history):
            st = self.state()
            self.assertEqual(self.resolve(st), ("皖N00003", "近30天常用"))
            S.driver_fix_set(QS, "甲", "皖N00004")
            self.assertEqual(self.resolve(st), ("皖N00004", "固定车牌"))
            self.assertEqual(self.resolve(self.state(ocr="皖N00005")), ("皖N00005", "拍照识别"))

    def test_old_source_names_in_saved_results_are_shown_in_new_words(self):
        """v4.9 存下的页面缓存带着旧叫法，不重新获取也要显示成新叫法。"""
        for old, new in zip(("装货识别", "已固定车号", "30 天最多", "最大体积"), S.PLATE_SOURCES):
            st = self.state()
            st["summaryRows"][0].update(_historyPlate="皖N00003", _historySource=old)
            self.assertEqual(self.resolve(st), ("皖N00003", new))

    def test_calibrated_plate_takes_effect_at_once(self):
        st = self.state()
        code, body = W.handle_post(S, "driver-plate", {"site": QS, "driver": "甲", "plate": " 皖n·88888 "})
        self.assertEqual((code, body["plate"], body["source"]), (200, "皖N88888", "固定车牌"))
        self.assertIn("皖N88888", S.build_manual_send_units(st, st["summaryRows"])[0]["msg"])
        unit, = W.build_overview(S)["units"]["annto"]
        self.assertEqual((unit["plate"], unit["fixedPlate"]), ("皖N88888", "皖N88888"))
        self.assertIn("皖N88888", unit["message"])
        with open(S.DRIVER_FIX_PATH, encoding="utf-8") as f:
            rec = json.load(f)["units"]["%s|甲" % QS]
        self.assertNotIn("lastSentAt", rec)                    # 校准不等于发过

    def test_calibration_keeps_loading_scan_first_and_says_so(self):
        self.state(ocr="皖N00005")
        code, body = W.handle_post(S, "driver-plate", {"site": QS, "driver": "甲", "plate": "皖N88888"})
        self.assertEqual((code, body["plate"], body["source"]), (200, "皖N00005", "拍照识别"))
        self.assertIn("拍照识别 皖N00005", body["message"])
        self.assertNotIn("装货识别", body["message"])

    def test_bad_calibration_is_refused(self):
        self.state()
        for bad in ({"plate": "N88888"}, {"plate": ""}, {"driver": "不在结果里"}, {"site": cases.HEFEI}):
            code, body = W.handle_post(S, "driver-plate", dict({"site": QS, "driver": "甲", "plate": "皖N88888"}, **bad))
            self.assertEqual(code, 400, body)
        self.assertFalse(os.path.exists(S.DRIVER_FIX_PATH))


class PushTimes(unittest.TestCase):
    def test_two_times_and_never_past_midnight(self):
        self.assertEqual(H.DEFAULT_PUSH_TIMES, ["14:00", "22:00"])
        self.assertEqual(H.check_push_times(["22:00", "14:00"]), ["14:00", "22:00"])
        self.assertEqual(H.check_push_times(["14:00", H.PUSH_LATEST])[1], "23:54")
        for bad in (["14:00", "23:55"], ["14:00", "23:59"], ["14:00"], ["14:00", "14:00"], ["14:00", "18:00", "22:00"],
                    ["14:00", "x"], ["14:00", "24:00"], [], None):
            with self.assertRaises(ValueError, msg=bad):
                H.check_push_times(bad)
        first = datetime.date(2026, 1, 1)
        for slot in ("22:00", "23:54", "23:55", "23:59"):       # 旧配置里的晚时间也不能跨零点
            for i in range(1500):
                day = first + datetime.timedelta(days=i)
                due = H.push_slot_due_at(day.isoformat(), slot)
                self.assertEqual(due.date(), day)
                self.assertGreaterEqual(due.strftime("%H:%M"), slot)

    def test_settings_refuse_late_times_and_warn_about_old_ones(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
                H, CONFIG=None, HENGAN_DIR=tmp, CONFIG_PATH=os.path.join(tmp, "config.json"),
                PUSH_STATE_PATH=os.path.join(tmp, "push.json")):
            code, body = H.handle_post("config", {"dailyPush": {"times": ["14:00", "23:59"]}})
            self.assertEqual(code, 400)
            self.assertIn("23:54", body["message"])
            self.assertEqual(H.public_config()["dailyPush"]["times"], ["14:00", "22:00"])
            self.assertEqual(H.public_config()["dailyPush"]["timesWarning"], "")
            with open(H.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({"dailyPush": {"times": ["13:57", "23:59"]}}, f)
            H.load_config()
            self.assertEqual(H.public_config()["dailyPush"]["times"], ["13:57", "23:59"])
            self.assertIn("23:54", H.public_config()["dailyPush"]["timesWarning"])


class Export(TF.Workspace):
    def setUp(self):
        super().setUp()
        folder = mock.patch.object(S, "local_export_dir", return_value=S.CACHE_DIR)
        folder.start()
        self.addCleanup(folder.stop)

    def book(self, body):
        code, out = W.handle_post(S, "export-selected", body)
        self.assertEqual(code, 200, out)
        wb = load_workbook(out["path"])
        rows = [[[c.value for c in r] for r in ws] for ws in wb]
        wb.close()
        return out, rows

    def test_excel_only_sites_have_their_own_export(self):
        self.put("main", cases.order("F1", cases.FOSHAN, "粤A00051", "己", washer(30.0)),
                 cases.order("H1", cases.HEFEI, "鲁B00100", "乙", washer(60.0)))
        st = self.fetch("main")
        public = W.handle_get(S, "annto-state")[1]
        self.assertEqual(public["excelOnlyCount"], 1)
        self.assertNotIn("F1", json.dumps(public, ensure_ascii=False))
        self.assertNotIn("F1", json.dumps(W.build_overview(S)["units"], ensure_ascii=False))
        out, (summary, detail) = self.book({"platform": "annto", "scope": "excelOnly", "revision": st["revision"]})
        self.assertIn("佛山", out["fileName"])
        self.assertEqual((len(summary), len(detail)), (2, 2))
        self.assertIn("F1", summary[1])
        self.assertEqual(W.handle_post(S, "export-selected", {"platform": "annto", "scope": "excelOnly", "revision": "旧"})[0], 400)

    def test_undeparted_and_departed_trucks_export_together(self):
        self.put("main", cases.order("N1", cases.HEFEI, "鲁B00200", "乙", washer(70.0), status="10", sent="", created=DAY + " 07:00:00"),
                 cases.order("H1", cases.HEFEI, "鲁B00100", "乙", washer(60.0)))
        st = self.fetch("main")
        keys = [r["_key"] for r in st["summaryRows"] + st["pendingRows"]]
        out, (summary, detail) = self.book({"platform": "annto", "keys": keys, "revision": st["revision"]})
        self.assertEqual((out["count"], len(summary), len(detail)), (2, 3, 3))
        self.assertEqual(summary[0][-1], "建单时间")
        self.assertEqual(summary[2][-1], DAY + " 07:00:00")
        self.assertEqual(detail[2][8], "N1")


if __name__ == "__main__":
    unittest.main()
