"""只用虚构订单测试操作台局部查询与手动导出。"""
import os
import tempfile
import unittest
from unittest import mock

from openpyxl import load_workbook

import sandbox  # noqa: E402,F401  必须先于程序模块
import cases
import hengan_console as H
import manual_export
import run_scenarios
import workbench_api as W

DAY = "2030-01-10"


class ScopedWorkspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.site = run_scenarios.FakeHenganAccounts(cases.hengan_orders())
        patch = mock.patch.multiple(
            H, HENGAN_DIR=tmp.name, STATE_PATH=os.path.join(tmp.name, "state.json"),
            ITEMS_CACHE_PATH=os.path.join(tmp.name, "items.json"), HISTORY_PATH=os.path.join(tmp.name, "history.json"),
            HA=self.site, LEDGER=None, BASE_INTERVAL_RANGE=(0, 0), PAGE_INTERVAL_RANGE=(0, 0), log=mock.Mock())
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_wuhu_refresh_keeps_other_trips_and_details(self):
        old = H.run_query(DAY, DAY)
        with mock.patch.object(self.site, "query_dispatch_page", wraps=self.site.query_dispatch_page) as page, \
                mock.patch.object(self.site, "query_dispatch_items", wraps=self.site.query_dispatch_items) as detail, \
                mock.patch.object(H, "_items_cache_load", return_value={}):
            st = H.run_query(DAY, DAY, base_keys=["wuhu"])
        self.assertEqual([c.args[0]["key"] for c in page.call_args_list], ["wuhu"])
        self.assertTrue(all(c.args[0]["key"] == "wuhu" for c in detail.call_args_list))
        self.assertEqual((len(st["summaryRows"]), st["refreshedCount"]), (4, 1))
        self.assertTrue(st["coverageComplete"])
        self.assertNotEqual(old["revision"], st["revision"])
        for field in ("summaryRows", "detailRows", "compositionRows"):
            self.assertCountEqual(st[field], old[field])

    def test_empty_success_removes_only_queried_scope_and_date_change_resets(self):
        H.run_query(DAY, DAY)
        self.site.data["wuhu"] = []
        st = H.run_query(DAY, DAY, base_keys=["wuhu"])
        self.assertTrue(st["coverageComplete"])
        self.assertEqual(st["refreshedCount"], 0)
        for field in ("summaryRows", "detailRows"):
            self.assertEqual({r["_baseKey"] for r in st[field]}, {"shangyu", "shandong"})
        new = H.run_query("2030-01-09", DAY, base_keys=["wuhu"])
        self.assertFalse(new["coverageComplete"])
        self.assertEqual(new["summaryRows"], [])

    def test_missing_page_marks_only_failed_scope_as_stale(self):
        H.run_query(DAY, DAY)
        incomplete = (200, {"code": 0, "data": {"records": [], "total": 1}})
        with mock.patch.object(self.site, "query_dispatch_page", return_value=incomplete):
            with self.assertRaises(H.HenganError):
                H.run_query(DAY, DAY, base_keys=["wuhu"])
        st = H.read_state()
        self.assertFalse(st["coverageComplete"])
        stale = [r for r in st["summaryRows"] if r["_stale"]]
        self.assertEqual([r["_baseKey"] for r in stale], ["wuhu"])
        self.assertFalse(H._is_sendable_row(dict(stale[0], _ready=True, _held=False)))
        with self.assertRaises(ValueError):
            manual_export.export_selection("hengan", st, [stale[0]["_key"]], st["revision"], self.folder)
        self.assertTrue(H.run_query(DAY, DAY, base_keys=["wuhu"])["coverageComplete"])

    def test_cancellation_and_scheduled_run_preserve_manual_query(self):
        H.run_query(DAY, DAY, base_keys=["wuhu"])
        before = H.read_state()
        with mock.patch.object(H, "enrich_warehouses", side_effect=H.JobCancelledError("中止")):
            with self.assertRaises(H.JobCancelledError):
                H.run_query(DAY, DAY)
        self.assertEqual(before, H.read_state())
        H.run_query(DAY, DAY, trigger="auto")
        self.assertEqual(before, H.read_state())

    def test_manual_export_validates_version_and_limits_detail(self):
        st = H.run_query(DAY, DAY)
        key = next(r["_key"] for r in st["summaryRows"] if r["_baseKey"] == "wuhu")
        for keys, stamp in (([key], "old"), ([key, "missing"], st["revision"]), ([], st["revision"])):
            with self.assertRaises(ValueError):
                manual_export.export_selection("hengan", st, keys, stamp, self.folder)
        out = manual_export.export_selection("hengan", st, [key], st["revision"], self.folder)
        wb = load_workbook(out["path"])
        self.assertEqual([s.max_row for s in wb], [2, 2])
        self.assertEqual(wb.worksheets[1]["I2"].value, "P0021")
        wb.close()

    def test_annto_export_separates_trips_and_treats_cell_as_text(self):
        a = {"_key": "a", "车牌号": "同车", "_trip": 1, "司机名字": "=2+2"}
        b = dict(a, _key="b", _trip=2)
        st = {"summaryRows": [a, b], "detailRows": [a, b], "exportedAt": DAY}
        out = manual_export.export_selection("annto", st, ["a"], DAY, self.folder)
        wb = load_workbook(out["path"])
        for sheet in wb:
            self.assertEqual(sheet.max_row, 2)
            self.assertEqual(sheet["D2"].data_type, "s")
        wb.close()

    def test_recheck_version_route_and_held_before_confirm(self):
        service = mock.Mock()
        service.LEDGER.status.return_value = {}
        service.LEDGER.list_uncertain_attempts.return_value = []
        service.route_resolve.return_value = ("group", "模拟群", "")
        row = {"_key": "a", "_sendable": True}
        states = {"annto": {}, "hengan": {"revision": "current", "summaryRows": [row]}}
        item = {"platform": "hengan", "keys": ["a"], "primaryKey": "a", "text": "预览",
                "chatId": "group", "isResend": False}
        body = {"revision": "current", "items": [item]}
        self.assertIsNone(W._check_confirmation(service, body, states))
        self.assertEqual(W._check_confirmation(service, dict(body, revision="old"), states)[0], 409)
        self.assertEqual(W._check_confirmation(service, dict(body, items=[dict(item, chatId="changed")]), states)[0], 409)
        row["_held"] = True
        self.assertEqual(W._check_confirmation(service, body, states)[0], 409)
        early = dict(item, earlyKeys=["a"])
        self.assertEqual(W._check_confirmation(service, dict(body, items=[early], ack=True), states)[0], 409)
        with mock.patch.object(W.runtime_env, "is_live", return_value=False):
            self.assertEqual(W.handle_post(service, "send-confirm", body)[0], 403)
        service.HENGAN_CONSOLE.deliver.assert_not_called()
