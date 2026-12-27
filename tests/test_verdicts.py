# -*- coding: utf-8 -*-
"""页面上的「能不能发」：每种状态的结论、原因、默认勾选，以及恒安的时间门槛和晚车提醒。"""
import datetime
import unittest
from unittest import mock

import sandbox  # noqa: F401
import cases
import hengan_console as H
import server as S
import test_full_fetch as TF
import verdicts
import workbench_api as W

DAY, QS = TF.DAY, cases.WUHU_QS


class Annto(TF.Workspace):
    def units(self):
        return {(u["kind"], u["driver"]): u for u in W.build_overview(S)["units"]["annto"]}

    def test_ordinary_center_states(self):
        self.put("main",
                 cases.order("A1", cases.HEFEI, "鲁B00001", "可发", TF.washer(60.0)),
                 cases.order("B1", cases.HEFEI, "鲁B00002", "未齐", TF.washer(60.0)),
                 cases.order("B2", cases.HEFEI, "鲁B00002", "未齐", TF.washer(40.0), status="20", sent=""),
                 cases.order("C1", cases.HEFEI, "鲁B00003", "未发车", TF.washer(20.0), status="10", sent="", created=DAY + " 06:00:00"))
        self.fetch("main")
        u = self.units()
        ready, held, pending = u[("car", "可发")], u[("car", "未齐")], u[("pending", "未发车")]
        self.assertEqual((ready["code"], ready["defaultChecked"], ready["ack"], ready["readyCount"], ready["totalCount"]),
                         ("ready", True, "", 1, 1))
        self.assertEqual((held["code"], held["defaultChecked"], held["ack"], held["canSend"]), ("held", False, "early", True))
        self.assertEqual((held["reason"], held["readyCount"], held["totalCount"]), ("差 B2 待装车", 1, 2))
        self.assertEqual((pending["code"], pending["canSend"], pending["canExport"], pending["defaultChecked"]),
                         ("pending", False, True, False))
        self.assertTrue(all(x["page"] == "normal" for x in u.values()))
        self.assertEqual(held["checks"][0]["state"], "no")

    def test_one_row_per_driver_and_undeparted_orders_are_not_added_up(self):
        self.put("main",
                 cases.order("Q1", QS, "皖N00001", "甲", TF.kitchen(50.0), ocr="皖N00009"),
                 cases.order("Q2", QS, "皖N00002", "甲", TF.kitchen(70.0), ocr="皖N00009"),
                 cases.order("Q3", QS, "皖N00003", "甲", TF.kitchen(200.0), status="10", sent="", created=DAY + " 06:00:00"),
                 cases.order("Q4", QS, "皖N00004", "乙", TF.kitchen(30.0), status="10", sent="", created=DAY + " 06:00:00"))
        self.fetch("main")
        u = self.units()
        truck, waiting = u[("truck", "甲")], u[("truck", "乙")]
        self.assertEqual((truck["code"], truck["label"], truck["volume"], len(truck["keys"])), ("held", "未齐套", 120, 2))
        self.assertEqual((truck["plate"], truck["plateSource"], truck["page"]), ("皖N00009", "拍照识别", "qingshui"))
        self.assertEqual([(x["cp"], x["counted"]) for x in truck["lines"]], [("Q1", True), ("Q2", True), ("Q3", False)])
        self.assertIn("120方", truck["message"])
        self.assertEqual((waiting["code"], waiting["keys"], len(waiting["pendingKeys"]), waiting["canSend"]), ("pending", [], 1, False))
        self.assertEqual([c["rule"] for c in truck["checks"][:5]], ["qs-driver", "qs-ready", "qs-plate", "qs-repost", "qs-mixed"])

    def test_driver_with_an_unloaded_order_is_held_with_the_count(self):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        today = now[:10]
        self.put("main", cases.order("Q1", QS, "皖N00001", "甲", TF.kitchen(50.0), sent=now, created=now),
                 cases.order("Q3", QS, "皖N00003", "甲", TF.kitchen(200.0), status="10", sent="", created=now))
        self.fetch("main", start=today, end=today)
        truck = self.units()[("truck", "甲")]
        self.assertEqual((truck["code"], truck["label"], truck["readyCount"], truck["totalCount"]), ("held", "未齐套", 1, 2))
        self.assertEqual(truck["reason"], "差 Q3 待到车")
        self.assertFalse(truck["defaultChecked"])

    def test_truck_containing_already_sent_orders_is_flagged(self):
        self.put("main", cases.order("Q1", QS, "皖N00001", "甲", TF.kitchen(50.0), sent="2030-01-08 08:00:00", created="2030-01-08 07:00:00"),
                 cases.order("Q2", QS, "皖N00002", "甲", TF.kitchen(50.0)))
        hist = {"vehicles": {"P|Q1": {"sentAt": "2030-01-08 10:00:00", "plate": "皖N00001"}}}
        with mock.patch.object(S, "load_history", return_value=hist), \
                mock.patch.object(S, "load_history_safe", return_value=(hist, "")):
            self.fetch("main", start="2030-01-08")
            truck = self.units()[("truck", "甲")]
        self.assertEqual((truck["code"], truck["label"], truck["reason"]), ("mixed", "新旧单混装", "01-08 已发 1 张，新单 1 张"))
        self.assertEqual((truck["defaultChecked"], truck["ack"], truck["hasSent"]), (False, "resend", True))
        self.assertEqual([x["cp"] for x in truck["lines"] if x["sentAt"]], ["Q1"])

    def test_unified_readiness_and_dedupe_terminology_across_normal_and_qingshui(self):
        self.put("main",
                 cases.order("N1", cases.HEFEI, "鲁B00001", "普通甲", TF.washer(60.0)),
                 cases.order("Q1", QS, "皖N00001", "清水甲", TF.kitchen(60.0)))
        with mock.patch.object(S, "fetch_vehicle_orders_bulk", side_effect=S.AnntoError("offline")), \
                mock.patch.object(S, "_build_plate_history", side_effect=S.AnntoError("offline")):
            self.fetch("main")
        u = self.units()
        normal, qs = u[("car", "普通甲")], u[("truck", "清水甲")]
        self.assertEqual((normal["code"], normal["label"]), ("unverified", "齐套未核实"))
        self.assertEqual((qs["code"], qs["label"]), ("unverified", "齐套未核实"))
        for unit in (normal, qs):
            titles = [c["title"] for c in unit["checks"]]
            self.assertIn("整车齐套", titles)
            self.assertIn("发送去重", titles)
            self.assertNotIn("没发过", titles)
            self.assertNotIn("去重", titles)

    def test_ordinary_truck_says_where_its_plate_comes_from(self):
        self.put("main", cases.order("P1", cases.HEFEI, "鲁B00011", "有拍照", TF.washer(60.0), ocr="鲁B00012"),
                 cases.order("P2", cases.HEFEI, "鲁B00013", "没拍照", TF.washer(60.0), ocr=""))
        self.fetch("main")
        u = self.units()
        self.assertEqual([(x["plate"], x["transitPlate"], x["plateSource"]) for x in (u[("car", "有拍照")], u[("car", "没拍照")])],
                         [("鲁B00012", "鲁B00011", "拍照识别"), ("鲁B00013", "鲁B00013", "平台登记")])

    def test_fallback_warehouse_check_avoids_jargon(self):
        self.put("main", cases.order("F1", cases.HEFEI, "鲁B00009", "兜底甲",
                                     [(cases.WASHER, cases.FIN, "湖北省襄阳市某无名小巷88号", 50.0, 100)]))
        self.fetch("main")
        u = self.units()[("car", "兜底甲")]
        self.assertTrue(u["fallbackName"])
        wh = next(c for c in u["checks"] if c["title"] == "仓库简称")
        self.assertNotIn("命中", wh["detail"])
        self.assertIn("未匹配", wh["detail"])


class Hengan(unittest.TestCase):
    ACC = {"key": "shandong", "name": "山东基地"}
    GOODS = [("合肥成品仓", "某路", 100, 10000, 1000)]

    def setUp(self):
        for target, name, value in ((S, "route_resolve", mock.Mock(return_value=("c", "恒安群", ""))),
                                    (H, "get_config", mock.Mock(return_value={"dailyPush": {"times": ["14:00", "22:00"]}}))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def unit(self, now, *raws, queried=None, sent=False):
        now = datetime.datetime.fromisoformat(now)
        orders = []
        for raw in raws:
            o = H.normalize_order(raw, self.ACC)
            o["track"] = raw
            orders.append(o)
        row, = H.build_rows(H.cluster_trips(orders), "2030-01-01", "2030-01-31",
                            now=datetime.datetime.fromisoformat(queried) if queried else now)[0]
        H.annotate({"summaryRows": [row]}, {"rows": {}, "x": 1})
        row["_sent"] = sent
        return verdicts.hengan_unit(S, row, {}, False, now)

    def order(self, no="P1", driver="甲", **kw):
        return cases.hg_order(no, "鲁U00001", driver, self.GOODS, 100, 10000, 1000, **kw)

    def test_gate_times(self):
        gone = self.order(dep=DAY + " 09:00:00")
        loaded = self.order(loading=DAY + " 11:00:00")
        nobody = self.order(driver="")
        for clock, a, b, c in (("13:59", "before14", "before14", "before14"), ("14:00", "ready", "departure", "wait22"),
                               ("21:59", "ready", "departure", "wait22"), ("22:00", "ready", "departure", "expired")):
            now = "%s %s:00" % (DAY, clock)
            self.assertEqual([self.unit(now, x)["code"] for x in (gone, loaded, nobody)], [a, b, c], clock)
        u = self.unit(DAY + " 14:00:00", gone)
        self.assertTrue(u["canSend"] and u["defaultChecked"])
        for x in (loaded, nobody):
            self.assertFalse(self.unit(DAY + " 22:00:00", x)["canSend"])

    def test_data_from_before_the_gate_asks_for_a_new_fetch(self):
        gone = self.order(dep=DAY + " 09:00:00")
        u = self.unit(DAY + " 14:05:00", gone, queried=DAY + " 13:50:00")
        self.assertEqual((u["code"], u["canSend"], u["refetch"]), ("before14", False, True))
        self.assertIn("重新获取", u["reason"])
        self.assertFalse(self.unit(DAY + " 13:55:00", gone, queried=DAY + " 13:50:00")["refetch"])

    def test_late_departure_needs_a_person(self):
        late = self.order(dep=DAY + " 22:30:00")
        self.assertIn("22:00 后才发车", self.unit(DAY + " 22:40:00", late)["manual"])
        self.assertIn("要人工发", self.unit("2030-01-11 08:00:00", late)["manual"])
        self.assertEqual(self.unit(DAY + " 22:40:00", late, sent=True)["manual"], "")
        self.assertEqual(self.unit(DAY + " 21:00:00", self.order(dep=DAY + " 20:00:00"))["manual"], "")
        self.assertIn("仍未发车", self.unit(DAY + " 22:05:00", self.order(loading=DAY + " 11:00:00"))["manual"])

    def test_partial_departure_and_amount_source(self):
        u = self.unit(DAY + " 14:05:00", self.order(dep=DAY + " 09:00:00", real=(80, 8000, 800)), self.order("P2"))
        self.assertEqual((u["code"], u["partial"], u["reason"], u["amount"]), ("ready", True, "发车 1 / 2 单", "部分实装"))
        self.assertEqual((u["volume"], u["openVolume"]), (18, 20))
        self.assertEqual(self.unit(DAY + " 14:05:00", self.order(dep=DAY + " 09:00:00"))["amount"], "暂用开单")
        titles = [c["title"] for c in u["checks"]]
        self.assertIn("数量依据", titles)
        self.assertNotIn("数量来源", titles)

    def test_customers_can_be_found_by_original_or_grouped_name(self):
        raw = cases.hg_order("P1", "鲁U00001", "甲", [("湖里电商成品仓（合肥）", "某路", 100, 10000, 1000)], 100, 10000, 1000, dep=DAY + " 09:00:00")
        names = self.unit(DAY + " 14:05:00", raw)["customers"]
        self.assertIn(H.customer_group("湖里电商成品仓（合肥）"), names)

    def test_hengan_dedupe_check_uses_unified_title(self):
        u = self.unit(DAY + " 14:05:00", self.order(dep=DAY + " 09:00:00"), sent=True)
        titles = [c["title"] for c in u["checks"]]
        self.assertIn("发送去重", titles)
        self.assertNotIn("没发过", titles)


if __name__ == "__main__":
    unittest.main()
