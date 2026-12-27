"""操作台安得查询与人工核对，全程使用虚构单据。"""
import os
import tempfile
import unittest
from unittest import mock

import sandbox  # noqa: E402,F401  必须先于程序模块
import cases
from annto_client import AnntoAccountPool, AnntoError
from query_scope import annto_request
import server as S
import workbench_api as W


DAY = "2030-01-10"


class AnntoWorkspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pool = AnntoAccountPool()
        ledger = mock.Mock()
        ledger.list_custom_rules.return_value = []
        ledger.status.return_value = {}
        ledger.list_uncertain_attempts.return_value = []
        ledger.load_namespace.return_value = {}
        patch = mock.patch.multiple(
            S, ANNTO=pool, CACHE_DIR=tmp.name, EXPORT_DIR=tmp.name,
            STATE_PATH=os.path.join(tmp.name, "last.json"),
            CONSOLE_STATE_PATH=os.path.join(tmp.name, "console.json"),
            DRIVER_FIX_PATH=os.path.join(tmp.name, "plates.json"),
            LEDGER=ledger, load_history=lambda: {"vehicles": {}}, _PLATE_HISTORY_MEM={},
            _anto_items_load=lambda: {}, _anto_items_save=mock.Mock(),
            update_meta_from_rows=mock.Mock(), route_resolve=lambda *args: ("group", "模拟群", ""),
            log=mock.Mock())
        patch.start()
        self.addCleanup(patch.stop)
        clock = mock.patch.object(S.time, "sleep")
        clock.start()
        self.addCleanup(clock.stop)
        data = {row["dispatchNo"]: row for row in cases.annto_orders()}
        self.rows = {"main": [data["CP0031"], data["CP0051"]],
                     "zhilian": [data["CP0021"], data["CP0041"], data["CP0042"]]}
        self.clients = {}
        for account in pool.enabled_accounts():
            key = account["id"]
            client = self.clients[key] = account["client"]
            client.query_by_page = mock.Mock(side_effect=lambda *args, key=key, **kw: self.page(key, kw))
            client.query_items = mock.Mock(side_effect=lambda cp, **kw: data[cp]["_items"])

    def page(self, key, kw):
        filters = kw.get("extra_param") or {}
        return [r.copy() for r in self.rows[key]
                if r["dispatchStatus"] in filters.get("dispatchStatus", [r["dispatchStatus"]])
                and r["vehicleCard"] in filters.get("vehicleCardList", [r["vehicleCard"]])]

    def query(self, *keys, status="40"):
        return S.run_export_data(DAY, DAY, save_local=False, account_keys=list(keys),
                                 param_extra={"dispatchStatus": [status]})

    def test_only_selected_account_for_list_items_and_readiness(self):
        state = self.query("zhilian")
        self.clients["main"].query_by_page.assert_not_called()
        self.clients["main"].query_items.assert_not_called()
        self.assertTrue(self.clients["zhilian"].query_items.called)
        self.assertIsNone(annto_request.get())
        self.assertFalse(state["coverageComplete"])
        self.assertTrue(state["dataComplete"])
        held = [r for r in state["summaryRows"] if r.get("_held")]
        self.assertEqual([r["cp单号"] for r in held], ["CP0041"])
        self.assertNotIn(held[0]["_key"], state["defaultKeys"])
        self.assertEqual(len(state["defaultKeys"]), 1)

    def test_unverified_readiness_cannot_release_a_previous_hold(self):
        self.query("zhilian")
        with mock.patch.object(S, "fetch_vehicle_orders_bulk", side_effect=AnntoError("回查失败")):
            state = self.query("zhilian")
        self.assertEqual([r["cp单号"] for r in state["summaryRows"] if r.get("_held")], ["CP0041"])
        self.rows["zhilian"].pop()
        self.assertFalse(self.query("zhilian")["heldCount"])

    def test_driver_history_scoped_and_preview_offline(self):
        self.rows["zhilian"] = [dict(cases.annto_orders()[0], ocrVehicleCard="")]
        client = self.clients["zhilian"]
        with mock.patch.object(S, "driver_plate_sites", return_value=[cases.WUHU_QS]):
            state = self.query("zhilian")
            self.assertTrue(any(c.kwargs.get("page_size") == 1000 for c in client.query_by_page.call_args_list))
            self.assertFalse(S._PLATE_HISTORY_MEM)
            client.query_by_page.reset_mock()
            self.assertTrue(S.build_manual_send_units(state, state["summaryRows"])[0]["msg"])
            self.clients["main"].query_by_page.assert_not_called()
            client.query_by_page.assert_not_called()

    def test_query_cancel_preserves_last_snapshot(self):
        original = self.query("main")
        with mock.patch.object(S.PROGRESS, "check_cancelled", side_effect=S.JobCancelledError("取消")):
            with self.assertRaises(S.JobCancelledError):
                self.query("zhilian")
        self.assertIsNone(annto_request.get())
        self.assertEqual(S._console_snapshot()["revision"], original["revision"])

    def test_merge_refresh_empty_and_changed_filter(self):
        first = self.query("main")
        second = self.query("zhilian")
        self.assertEqual(second["refreshedCount"], 2)
        self.assertEqual(len(second["summaryRows"]), 3)
        self.assertTrue(second["coverageComplete"])
        self.assertNotEqual(first["revision"], second["revision"])
        self.assertEqual(len(second["excelOnlySummaryRows"]), 1)
        self.assertEqual(len(W._load_annto_state(S)["excelOnlySummaryRows"]), 1)
        public = W.handle_get(S, "annto-state")[1]
        self.assertNotIn("excelOnlySummaryRows", public)
        self.assertTrue(public["supportsAccountQuery"])
        self.rows["zhilian"] = []
        empty = self.query("zhilian")
        self.assertEqual([r["cp单号"] for r in empty["detailRows"]], ["CP0031"])
        self.assertEqual(empty["stats"]["orders"], 1)
        self.assertEqual(self.query("zhilian", status="50")["summaryRows"], [])

    def test_failure_marks_only_requested_account_stale_then_recovers(self):
        self.query()
        self.clients["zhilian"].query_by_page.side_effect = AnntoError("模拟失败")
        with self.assertRaises(AnntoError):
            self.query("zhilian")
        self.assertIsNone(annto_request.get())
        st = S._console_snapshot()
        self.assertFalse(st["coverageComplete"])
        self.assertEqual(len(st["summaryRows"]), 3)
        for row in st["summaryRows"] + st["detailRows"]:
            self.assertEqual(row["_stale"], row["_accountId"] == "zhilian")
        self.assertTrue(self.query("main")["summaryRows"])
        self.clients["zhilian"].query_by_page.side_effect = lambda *a, **kw: self.page("zhilian", kw)
        self.assertTrue(self.query("zhilian")["coverageComplete"])

    def test_same_plate_distinct_details_and_conflicting_cp(self):
        source = self.rows["main"][0]
        self.rows["zhilian"] = [dict(self.rows["zhilian"][0], vehicleCard=source["vehicleCard"])]
        self.query("main")
        st = self.query("zhilian")
        self.assertEqual(len({r["_trip"] for r in st["summaryRows"]}), 2)
        for r in st["summaryRows"]:
            self.assertEqual([d["cp单号"] for d in st["detailRows"] if d["_trip"] == r["_trip"]], [r["cp单号"]])
        self.rows["zhilian"] = [source]
        with self.assertRaisesRegex(ValueError, "全部账号"):
            self.query("zhilian")
        self.assertEqual(S._console_snapshot()["revision"], st["revision"])

    def test_early_confirmation_requires_exact_held_keys_and_ack(self):
        st = self.query("zhilian")
        key = next(r["_key"] for r in st["summaryRows"] if r.get("_held"))
        states = {"annto": st, "hengan": {}}
        item = dict(platform="annto", keys=[key], primaryKey=key, text="测试预览", chatId="group", isResend=False)
        body = dict(revision=st["revision"], items=[item], ack=True)
        for missing in (None, [], ["wrong"]):
            item["earlyKeys"] = missing
            self.assertEqual(W._check_confirmation(S, body, states)[0], 409)
        item["earlyKeys"] = [key]
        self.assertEqual(W._check_confirmation(S, dict(body, ack=False), states)[0], 409)
        self.assertIsNone(W._check_confirmation(S, body, states))
        S.LEDGER.list_uncertain_attempts.return_value = [{"unit_key": key}]
        self.assertEqual(W._check_confirmation(S, body, states)[0], 409)

    def test_invalid_accounts_cannot_expand_to_all_or_send(self):
        base = {"start": DAY, "end": DAY}
        for invalid in (["unknown"], ["zhilian", ""], "main", [None], None):
            with self.assertRaises(ValueError):
                S.normalize_export_request(dict(base, accounts=invalid))
        with self.assertRaises(ValueError):
            S.normalize_export_request(dict(base, accounts=["main"], sendToWecom=True))
        self.assertEqual(S.normalize_export_request(dict(base, accounts=["zhilian"]))["account_keys"], ["zhilian"])
