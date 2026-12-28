# -*- coding: utf-8 -*-
"""敏思达两个分页：康佳和新飞同车合并、取消行、实装数量、待发计划和排车导出。全部是虚构数据。"""
import datetime
import json
import os
import unittest
from unittest import mock

import sandbox  # noqa: F401
import konka_console as KC
import konka_units as KU
import manual_export
import server as S
import workbench_api as W
from openpyxl import load_workbook
import test_konka as TK

DAY = "2030-01-10"


def car(no, created, done="", plate="皖A00001", driver="甲", qty=40, state="212007", **extra):
    return TK.transport(no, created, done, planned=qty, state=state, licensePlate=plate, driverName=driver, mobilePhone=extra.pop("phone", "10000000000"),
                        tranStateName=extra.pop("tranStateName", "运输中" if done else "待提货"), deliWarehouseName="测试仓", totalVolume=qty / 2, totalWeight=qty * 80, **extra)


def bill(no, alloc, city="甲市", qty=40, code="212007", **extra):
    return dict(TK.waybill(no, alloc, city=city), quantity=qty, squareQuantity=qty / 2, weight=qty * 80, waybillNoticeStateCode=code, deliveryCity="滁州市",
                waybillNoticeStateName={"212001": "待配载", "212002": "已配载"}.get(code, "运输中"), createTime="2030-01-08 08:00:00", **extra)


def line(alloc, bill_no, qty, loaded=None, at="2030-01-10 07:00:00", state="已生成运单", **extra):
    loaded = qty if loaded is None else loaded
    return dict({"allocateNumber": alloc, "waybillNoticeNumber": bill_no, "quantity": qty, "squareQuantity": qty / 2, "weight": qty * 80, "saleNumber": loaded,
                 "actualVolume": loaded / 2, "pickUpTime": at if loaded else "", "billStateName": state, "alloStateName": "已取消" if state == "已作废" else "已审核",
                 "remark": "测试冰箱", "billCode": "D" + bill_no, "deliveryBillCode": "J1", "mateCode": "M-1", "intoCarDate": "2030-01-10 08:00:00",
                 "deliWarehouseName": "测试仓"}, **extra)


class Board(TK.Fixture):
    def setUp(self):
        super().setUp()
        import ledger_db
        self.ledger = ledger_db.LedgerDB(self.dir)
        self.hist_path = os.path.join(self.dir, "sent_history.json")
        self.sent_msgs = []
        self.personal_msgs = []
        for p in (
            mock.patch.object(KC, "CONFIRM_PATH", os.path.join(self.dir, "departed.json")),
            mock.patch.object(KC, "HISTORY_PATH", self.hist_path),
            mock.patch.object(KC, "LEDGER", self.ledger),
            mock.patch.object(KC, "SEND_INTERVAL", 0),
            mock.patch.object(S, "LEDGER", self.ledger),
            mock.patch.object(S, "local_export_dir", return_value=self.dir),
            mock.patch.dict(KC._CALLBACKS, {
                "send_one": lambda md, u=None: self.sent_msgs.append((md, u)),
                "send_personal": lambda md, target: (self.personal_msgs.append((md, target)), target)[1],
                "export_dir": lambda: os.path.join(self.dir, "康佳新飞"),
            }),
        ):
            p.start()
            self.addCleanup(p.stop)

    def one(self, konka, xinfei, **kw):
        """各放一张配载单，每张一张运单一个订单行，返回发运记录。"""
        self.login("konka", [konka] if konka else [], [bill("W1", "K1", kw.get("konkaCity", "甲市"))] if konka else [], [line("K1", "W1", 40)] if konka else [])
        self.login("xinfei", [xinfei], [bill("W2", "X1", kw.get("xinfeiCity", "甲市"), 10)], [line("X1", "W2", 10, at=kw.get("load", "2030-01-10 07:00:00"))])
        self.query()
        return self.units("records")

    def units(self, page):
        return [u for u in W.build_overview(S)["units"]["konka"] if u["page"] == page]

    def check(self, unit, rule):
        return next(c for c in unit["checks"] if c["rule"] == rule)


class Merge(Board):
    K = car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00")

    def test_one_truck_from_two_accounts(self):
        """新飞没有发车时间，跟着同车的康佳单算已发车、可发，数量合计，归入默认敏思达群。"""
        u, = self.one(self.K, car("X1", "2030-01-09 13:07:00", qty=10, phone="10000000001"))
        self.assertEqual((u["code"], u["label"], u["account"], u["time"], u["amount"]), ("ready", "可发", KU.MIXED, "2030-01-10 16:00:00", "全部实装"))
        self.assertEqual((u["keys"], u["qty"], u["volume"], u["gross"]), (["konka|K1", "xinfei|X1"], 50, 25, 4.0))
        self.assertEqual((u["readyCount"], u["totalCount"], [(n["cp"], n["account"]) for n in u["lines"]]), (2, 2, [("W1", "康佳"), ("W2", "新飞")]))
        self.assertEqual((u["canSend"], u["defaultChecked"], u["routeSite"], u["group"]["name"]), (True, True, "康佳", "敏思达测试"))
        self.assertIn("康佳 40台 20方\n新飞 10台 5方\n合计 25方", u["message"])
        self.assertEqual(self.check(u, "kk-merge")["state"], "ok")

    def test_wrong_province_character(self):
        """康佳写皖、新飞写鲁，后 6 位、司机、目的地一致：合成一车，写康佳的车牌，并标出来。"""
        u, = self.one(self.K, car("X1", "2030-01-09 13:02:00", plate="鲁A00001", qty=10))
        self.assertEqual((u["account"], u["plate"], u["plateDiff"], u["driverDiff"]), (KU.MIXED, "皖A00001", True, False))
        self.assertIn("后 6 位一致", self.check(u, "kk-merge")["detail"])
        self.assertEqual(self.check(u, "kk-merge")["state"], "warn")

    def test_different_driver_and_phone(self):
        """正副驾：车牌一致、建单相近，司机和电话不同也是同一车，写康佳的司机。"""
        u, = self.one(self.K, car("X1", "2030-01-09 13:06:00", driver="乙", phone="10000000002", qty=10))
        self.assertEqual((u["account"], u["driver"], u["phone"], u["driverDiff"], u["plateDiff"]), (KU.MIXED, "甲", "10000000000", True, False))
        self.assertEqual({n["driver"] for n in u["lines"]}, {"甲", "乙"})

    def test_xinfei_may_be_created_a_day_earlier(self):
        u, = self.one(self.K, car("X1", "2030-01-08 12:50:00", qty=10))
        self.assertEqual(u["account"], KU.MIXED)

    def test_doubtful_matches_are_only_flagged(self):
        """拿不准的不自动合：车牌错了两位、司机也不同；同车牌隔天去了别处；康佳先走了的下一趟。"""
        near = car("X1", "2030-01-09 13:06:00", plate="皖A00099", driver="乙", qty=10)
        elsewhere = car("X1", "2030-01-09 23:00:00", qty=10)
        later = car("X1", "2030-01-10 18:00:00", qty=10)
        for x, city, load, why in ((near, "甲市", "2030-01-10 07:00:00", "车牌对不上"), (elsewhere, "丙市", "2030-01-10 07:00:00", "目的地不同"),
                                   (later, "甲市", "2030-01-10 19:00:00", "下一趟")):
            got = {u["account"]: u for u in self.one(self.K, x, xinfeiCity=city, load=load)}
            self.assertEqual(set(got), {"康佳", "新飞"}, why)
            self.assertTrue(got["新飞"]["suspect"])
            self.assertEqual(got["新飞"]["code"], "confirm")
            self.assertIn(why, self.check(got["新飞"], "kk-merge")["detail"])

    def test_unrelated_trucks_are_not_flagged(self):
        got = {u["account"]: u for u in self.one(self.K, car("X1", "2030-01-09 13:06:00", plate="鲁B77777", driver="乙", qty=10), xinfeiCity="丙市")}
        self.assertFalse(got["新飞"]["suspect"])

    def test_two_trips_of_one_truck_pick_the_one_loaded_together(self):
        """同一辆车连着两趟去同一个地方：新飞单并进装车时间最接近的那一趟。"""
        self.login("konka", [car("K1", "2030-01-09 10:00:00", "2030-01-09 22:00:00"), car("K2", "2030-01-09 10:00:10", "2030-01-10 16:00:00")],
                   [bill("W1", "K1"), bill("W3", "K2")], [line("K1", "W1", 40, at="2030-01-09 19:00:00"), line("K2", "W3", 40, at="2030-01-10 09:30:00")])
        self.login("xinfei", [car("X1", "2030-01-09 10:02:00", qty=10)], [bill("W2", "X1", qty=10)], [line("X1", "W2", 10, at="2030-01-10 09:30:00")])
        self.query("2030-01-09", DAY)
        self.assertEqual({tuple(u["keys"]) for u in self.units("records")}, {("konka|K1",), ("konka|K2", "xinfei|X1")})

    def test_truck_is_merged_before_the_date_filter(self):
        """新飞装车在范围内、康佳发车在范围外：整车算在发车那天，不会在这里剩半车。"""
        k, x = car("K1", "2030-01-09 13:00:00", "2030-01-11 08:00:00"), car("X1", "2030-01-09 13:06:00", qty=10)
        self.assertEqual(self.one(k, x), [])
        self.query("2030-01-11", "2030-01-11")
        self.assertEqual([u["account"] for u in self.units("records")], [KU.MIXED])

    def test_xinfei_only_truck_waits_for_a_person(self):
        self.login("konka")
        u, = self.one(None, car("X1", "2030-01-10 06:00:00", qty=10))
        self.assertEqual((u["code"], u["label"], u["time"], u["message"], u["readyCount"], u["routeSite"]), ("confirm", "待确认发车", "", "", 0, "新飞"))
        self.assertEqual(KC.handle_post("confirm", {"key": "xinfei|X1"})[0], 200)
        u, = self.units("records")             # 过几天才补确认，也还在原来的日期里，变成可发
        self.assertEqual((u["code"], u["manualDeparted"], u["canSend"], u["time"][:10], u["readyCount"]), ("ready", True, True, KC.KA.today(), 1))
        self.assertEqual(KC.handle_post("confirm", {"key": "xinfei|X1"})[0], 409)      # 已经确认过，不能重复点
        self.assertEqual(KC.handle_post("confirm", {"key": "xinfei|X1", "departed": False})[0], 200)
        self.assertEqual(self.units("records")[0]["code"], "confirm")
        self.assertEqual(KC.handle_post("confirm", {"key": "xinfei|没有"})[0], 409)

    def test_konka_truck_cannot_be_confirmed_by_hand(self):
        u, = self.one(car("K1", "2030-01-10 06:00:00"), car("X1", "2030-01-10 06:05:00", qty=10))
        self.assertEqual((u["code"], u["label"]), ("departure", "等发车"))
        self.assertEqual(KC.handle_post("confirm", {"key": "konka|K1"})[0], 409)

    def test_without_konka_data_nothing_is_decided(self):
        """康佳没取到时，不能把新飞说成「没有同车」。"""
        self.site.expired.add("tok-konka")
        u, = self.one(self.K, car("X1", "2030-01-10 06:00:00", qty=10))
        self.assertEqual((u["code"], u["label"]), ("unmatched", "同车未核实"))

    def test_updating_one_account_keeps_the_truck_together(self):
        self.one(self.K, car("X1", "2030-01-09 13:07:00", qty=10))
        self.query(keys=["xinfei"])
        self.assertEqual([u["account"] for u in self.units("records")], [KU.MIXED])


class Quantity(Board):
    def test_short_loading_uses_what_was_loaded(self):
        """一行开单 350 台只装了 192 台：台数、方数、吨数都按实装。"""
        self.login("konka", [car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00", qty=708)], [bill("W1", "K1", qty=428), bill("W2", "K1", "乙市", 280)],
                   [line("K1", "W1", 350, 192), line("K1", "W1", 78), line("K1", "W2", 280)])
        self.login("xinfei")
        self.query()
        u, = self.units("records")
        self.assertEqual((u["qty"], u["openQty"], u["volume"], u["openVolume"], u["gross"], u["amount"]), (550, 708, 275, 354, 44.0, "全部实装"))
        self.assertEqual([n["qty"] for n in u["lines"]], [270, 280])
        self.assertIn("少装 158 台", self.check(u, "kk-real")["detail"])

    def test_cancelled_lines_are_not_counted(self):
        self.login("konka", [car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00")], [bill("W1", "K1")],
                   [line("K1", "W1", 40), line("K1", "W1", 16, 0, state="已作废"), line("K1", "W1", 9, 9, state="已作废")])
        self.login("xinfei")
        self.query()
        u, = self.units("records")
        self.assertEqual((u["qty"], u["volume"], u["amount"]), (40, 20, "全部实装"))
        self.assertIn("2 行已取消", self.check(u, "kk-cancel")["detail"])

    def test_basis_of_a_mixed_truck(self):
        """康佳都有装车记录、新飞一条都没有：新飞按开单量算，整车标「部分实装」。"""
        self.login("konka", [Merge.K], [bill("W1", "K1")], [line("K1", "W1", 40)])
        self.login("xinfei", [car("X1", "2030-01-09 13:06:00", qty=10)], [bill("W2", "X1", qty=10)], [line("X1", "W2", 10, 0)])
        self.query()
        u, = self.units("records")
        self.assertEqual((u["qty"], u["amount"], [n["basis"] for n in u["lines"]]), (50, "部分实装", ["实装", "开单"]))

    def test_category_from_words_then_model(self):
        for want, item in (("冰箱", {"remark": "新飞冰箱X"}), ("空调", {"mateCode": "KFR-35GW"}), ("洗衣机", {"mateCode": "KB100", "remark": "全自动KB100"}),
                           ("冷柜", {"mateCode": "BG200", "remark": "200升冷藏冷冻箱"}), ("洗衣机", {"remark": "10公斤滚筒"}), ("未注明", {"mateCode": "ZZ-1"})):
            self.assertEqual(KC.category(item), want, item)


class Plans(Board):
    def fill(self):
        old = datetime.date.today() - datetime.timedelta(days=5)
        self.login("konka", [car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00")],
                   [bill("W1", "K1"), bill("P1", "", "甲市", 100, "212001"), bill("P2", "", "乙市", 60, "212001"), bill("P5", "", "丁市", 8, "212001"),
                    bill("P6", "K1", "甲市", 5, "212002")],
                   [line("K1", "W1", 40), line("", "P1", 70, 0), line("", "P1", 30, 0, remark="", mateCode="KFR-1"), line("", "P2", 60, 0),
                    line("", "P2", 25, 0, state="已作废"), line("", "P5", 8, 0, state="已作废")])
        self.login("xinfei", [], [bill("P3", "", "甲市", 20, "212001"), bill("P4", "X9", "甲市", 7, "212002")], [line("", "P3", 20, 0, intoCarDate="2030-01-09 08:00:00")])
        self.query()
        self.assertLess(old.isoformat(), "2030")
        return {u["region"]: u for u in self.units("plan")}

    def test_same_place_is_one_row(self):
        plans = self.fill()
        a = plans["某省甲市某区"]
        self.assertEqual((a["account"], a["qty"], a["volume"], a["time"], a["categories"]), (KU.MIXED, 127, 63.5, "2030-01-09", ["冰箱", "空调", "未注明"]))
        self.assertEqual([(n["cp"], n["account"], n["qty"]) for n in a["lines"]], [("P1", "康佳", 100), ("P3", "新飞", 20), ("P4", "新飞", 7)])
        self.assertEqual((a["code"], a["canSend"], a["canExport"]), ("pending", False, True))
        self.assertEqual(list(plans), sorted(plans))

    def test_only_waybills_without_a_truck(self):
        """待配载、已配载才算计划；已经出现在运输单里的不重复列。"""
        numbers = {n["cp"] for u in self.fill().values() for n in u["lines"]}
        self.assertEqual(numbers, {"P1", "P2", "P3", "P4"})
        begins = [b["beginTime"][:10] for *_, b in self.site.calls if "beginTime" in b]
        self.assertTrue(all(x <= (datetime.date.today() - datetime.timedelta(days=KC.PLAN_LOOKBACK_DAYS)).isoformat() for x in begins))

    def test_cancelled_orders_are_left_out(self):
        plans = self.fill()
        self.assertEqual(plans["某省乙市某区"]["qty"], 60)
        self.assertIn("1 行已取消", next(c for c in plans["某省乙市某区"]["checks"] if c["rule"] == "kk-plan-cancel")["detail"])
        self.assertNotIn("某省丁市某区", plans)          # 订单全部取消的运单不算计划

    def test_plans_ignore_the_chosen_dates(self):
        self.fill()
        self.query("2030-02-01", "2030-02-02")
        self.assertEqual(len(self.units("plan")), 2)
        self.assertEqual(self.units("records"), [])


class Export(Board):
    fill = Plans.fill

    def setUp(self):
        super().setUp()
        p = mock.patch.object(S, "local_export_dir", return_value=self.dir)
        p.start()
        self.addCleanup(p.stop)

    def book(self, keys):
        code, out = W.handle_post(S, "export-selected", {"platform": "konka", "keys": keys, "revision": KC.read_state()["revision"]})
        self.assertEqual(code, 200, out)
        wb = load_workbook(out["path"])
        sheets = {ws.title: [[c.value for c in r] for r in ws] for ws in wb}
        wb.close()
        return out, sheets

    def test_plan_workbook(self):
        plans = self.fill()
        out, sheets = self.book([k for u in plans.values() for k in u["keys"]])
        self.assertEqual((out["count"], list(sheets)), (4, ["排车表", "按目的地合计", "订单明细"]))
        self.assertIn("排车表", out["fileName"])
        head = sheets["排车表"][0]
        for name in ("计划日期", "目的地", "账号", "收货客户", "收货地址", "品类", "台数", "体积"):
            self.assertIn(name, head)
        for gone in ("车牌号", "司机名字", "电话", "发车时间"):
            self.assertNotIn(gone, head)
        rows = [dict(zip(head, r)) for r in sheets["排车表"][1:]]
        self.assertEqual([(r["运单号"], r["账号"], r["台数"]) for r in rows if "甲市" in r["目的地"]], [("P1", "康佳", 100), ("P3", "新飞", 20), ("P4", "新飞", 7)])
        total = dict(zip(sheets["按目的地合计"][0], next(r for r in sheets["按目的地合计"][1:] if "甲市" in r[0])))
        self.assertEqual((total["体积"], total["其中康佳体积"], total["其中新飞体积"]), (63.5, 50, 13.5))
        self.assertEqual(len(sheets["订单明细"]) - 1, 4)          # 取消的订单行不导出

    def test_records_workbook_has_one_row_per_truck(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:02:00", plate="鲁A00001", qty=10))
        out, sheets = self.book(u["keys"])
        self.assertEqual((out["count"], [len(x) - 1 for x in sheets.values()]), (1, [1, 2]))
        row = dict(zip(sheets["按车汇总"][0], sheets["按车汇总"][1]))
        self.assertEqual((row["账号"], row["台数"], row["车牌号"], row["配载单号"]), (KU.MIXED, 50, "皖A00001", "K1、X1"))
        self.assertIn("后 6 位一致", row["说明"])
        self.assertEqual([r[14] for r in sheets["运单明细"][1:]], ["皖A00001", "鲁A00001"])

    def test_half_a_truck_or_both_pages_cannot_be_exported(self):
        plans = self.fill()
        one = next(iter(plans.values()))
        car_keys = self.units("records")[0]["keys"]
        for keys in (one["keys"] + car_keys, ["konka|没有"], [], [plans["某省甲市某区"]["keys"][0]]):
            code, _ = W.handle_post(S, "export-selected", {"platform": "konka", "keys": keys, "revision": KC.read_state()["revision"]})
            self.assertEqual(code, 400, keys)
        with self.assertRaises(ValueError):
            manual_export.export_konka(KC.read_state(), {}, one["keys"], "旧", self.dir)

    def test_failed_account_locks_its_rows(self):
        self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        self.site.expired.add("tok-xinfei")
        self.query()
        u, = self.units("records")
        self.assertEqual((u["code"], u["canExport"]), ("stale", False))
        self.assertEqual(W.handle_post(S, "export-selected", {"platform": "konka", "keys": u["keys"], "revision": KC.read_state()["revision"]})[0], 400)


class Sending(Board):
    """敏思达分群、已签收不补发、预览核对、真实群发、去重账本、超时不明、个人发送和首次接管。"""

    def test_signed_truck_is_not_backfilled_and_cannot_send(self):
        signed_k = car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00", tranStateName="已签收")
        u, = self.one(signed_k, car("X1", "2030-01-09 13:07:00", qty=10))
        self.assertEqual((u["code"], u["label"], u["canSend"], u["defaultChecked"]), ("signed", "不补发", False, False))
        self.assertEqual(self.check(u, "kk-signed")["state"], "no")
        code, body = W.handle_post(S, "send-preview", {
            "revision": KC.read_state()["revision"],
            "items": [{"platform": "konka", "key": k} for k in u["keys"]],
        })
        self.assertEqual(code, 409, body)

    def test_already_sent_signed_truck_stays_sent(self):
        with KC.HISTORY_LOCK:
            h = KC.load_history()
            KC.mark_unit_sent(h, ["konka|K1", "xinfei|X1"], "2030-01-10 17:00:00")
            KC._save_history(h)
        signed_k = car("K1", "2030-01-09 13:00:00", "2030-01-10 16:00:00", tranStateName="已签收")
        u, = self.one(signed_k, car("X1", "2030-01-09 13:07:00", qty=10))
        self.assertEqual((u["code"], u["label"], u["canSend"], u["ack"]), ("sent", "已发送", True, "resend"))

    def test_send_preview_confirm_dedupe_and_excel_archive(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        rev = KC.read_state()["revision"]
        code, pv = W.handle_post(S, "send-preview", {
            "revision": rev,
            "items": [{"platform": "konka", "key": k} for k in u["keys"]],
            "customMessages": {"konka::konka|K1": "手改敏思达文案\n测试通过"},
        })
        self.assertEqual(code, 200, pv)
        self.assertEqual(pv["summary"]["totalMessages"], 1)
        self.assertEqual(pv["groups"][0]["groupName"], "敏思达测试")
        card = pv["groups"][0]["cards"][0]
        self.assertEqual((card["platform"], card["keys"], card["isResend"]), ("konka", ["konka|K1", "xinfei|X1"], False))
        self.assertIn("手改敏思达文案", card["text"])

        # 测试模式下 HTTP 入口仍锁死真实发送
        confirm_body = {
            "revision": rev,
            "ack": False,
            "items": [{
                "platform": "konka", "keys": card["keys"], "primaryKey": card["primaryKey"],
                "text": card["text"], "chatId": pv["groups"][0]["chatId"], "isResend": False,
            }],
        }
        self.assertEqual(W.handle_post(S, "send-confirm", confirm_body)[0], 403)
        self.assertEqual(self.sent_msgs, [])

        # 正式发送链路（execute_send_confirm）验证整车群发、去重账本与 Excel 归档
        code, res = W.execute_send_confirm(S, confirm_body)
        self.assertEqual(code, 200, res)
        self.assertEqual(len(self.sent_msgs), 1)
        self.assertIn("手改敏思达文案", self.sent_msgs[0][0])
        # 两张配载单都已进账本，再看变为已发送，且已生成 Excel 归档
        u2, = self.units("records")
        self.assertEqual((u2["code"], u2["label"], u2["defaultChecked"], u2["ack"]), ("sent", "已发送", False, "resend"))
        self.assertEqual(self.check(u2, "kk-dedupe")["state"], "warn")
        exports = [e for e in self.ledger.list_exports(limit=10) if e["platform"] == "konka"]
        self.assertEqual(len(exports), 1)
        self.assertTrue(os.path.isfile(exports[0]["file_path"]))
        # 重发不勾选 ack 会被拦截
        code_no_ack, _ = W.execute_send_confirm(S, {
            "revision": rev,
            "ack": False,
            "items": [{
                "platform": "konka", "keys": card["keys"], "primaryKey": card["primaryKey"],
                "text": card["text"], "chatId": pv["groups"][0]["chatId"], "isResend": True,
            }],
        })
        self.assertEqual(code_no_ack, 409)

    def test_mixed_old_and_new_orders_require_manual_ack(self):
        with KC.HISTORY_LOCK:
            h = KC.load_history()
            KC.mark_unit_sent(h, ["konka|K1"], "2030-01-10 17:00:00")
            KC._save_history(h)
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        self.assertEqual((u["code"], u["label"], u["hasSent"], u["defaultChecked"], u["ack"]), ("mixed", "新旧单混装", True, False, "resend"))
        self.assertEqual(self.check(u, "kk-dedupe")["state"], "no")
        code, pv = W.handle_post(S, "send-preview", {
            "revision": KC.read_state()["revision"],
            "items": [{"platform": "konka", "key": k} for k in u["keys"]],
        })
        self.assertEqual(code, 200, pv)
        self.assertTrue(pv["groups"][0]["cards"][0]["isResend"])

    def test_timeout_marks_uncertain_and_resolve_uncertain_works(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        rev = KC.read_state()["revision"]
        def fail_timeout(md, unit=None):
            raise TimeoutError("等待企业微信回执超时")
        with mock.patch.dict(KC._CALLBACKS, {"send_one": fail_timeout}):
            code, res = W.execute_send_confirm(S, {
                "revision": rev,
                "ack": False,
                "items": [{
                    "platform": "konka", "keys": u["keys"], "primaryKey": u["keys"][0],
                    "text": u["message"], "chatId": "", "isResend": False,
                }],
            })
        self.assertEqual(code, 400)
        u_unk, = self.units("records")
        self.assertEqual((u_unk["code"], u_unk["label"], u_unk["canSend"]), ("uncertain", "结果不明", False))
        # 放回可发
        code, _ = W.handle_post(S, "ledger/resolve-uncertain", {"action": "allow_retry", "platform": "konka", "key": u["keys"][0]})
        self.assertEqual(code, 200)
        self.assertEqual(self.units("records")[0]["code"], "ready")
        # 再次记为不明并人工标为已发 -> 整车两张单都标为已发送
        self.ledger.record_send_attempt("konka", u["keys"][0], "uncertain", plate=u["plate"], group_name="敏思达测试")
        code, _ = W.handle_post(S, "ledger/resolve-uncertain", {"action": "mark_sent", "platform": "konka", "key": u["keys"][0]})
        self.assertEqual(code, 200)
        self.assertEqual(self.units("records")[0]["code"], "sent")

    def test_personal_send_does_not_mark_sent_or_export(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        rev = KC.read_state()["revision"]
        code, res = W.execute_send_confirm(S, {
            "revision": rev,
            "personal": True,
            "personalTarget": "u_demo",
            "items": [{
                "platform": "konka", "keys": u["keys"], "primaryKey": u["keys"][0],
                "text": "个人测试文案", "chatId": "", "isResend": False,
            }],
        })
        self.assertEqual(code, 200, res)
        self.assertEqual(self.personal_msgs, [("个人测试文案", "u_demo")])
        self.assertEqual(self.units("records")[0]["code"], "ready")
        self.assertEqual([e for e in self.ledger.list_exports(limit=10) if e["platform"] == "konka"], [])

    def test_baseline_init_marks_only_ready_konka_trucks(self):
        self.login("konka", [
            Merge.K,
            car("K2", "2030-01-09 12:00:00", "2030-01-10 12:00:00", plate="皖A00002", tranStateName="已签收"),
            car("K3", "2030-01-10 08:00:00", "", plate="皖A00003"),
        ], [bill("W1", "K1"), bill("W2", "K2"), bill("W3", "K3")], [line("K1", "W1", 40), line("K2", "W2", 40), line("K3", "W3", 40)])
        self.login("xinfei")
        self.query()
        code, res = W.handle_post(S, "ledger/baseline-init", {"platforms": ["konka"]})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["markedKonka"], 1)
        self.assertEqual(self.sent_msgs, [])
        by_no = {u["orderNos"][0]: u["code"] for u in self.units("records")}
        self.assertEqual(by_no, {"K1": "sent", "K2": "signed", "K3": "departure"})

    def test_incomplete_konka_query_blocks_send_preview(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        self.site.expired.add("tok-xinfei")
        self.query()
        code, body = W.handle_post(S, "send-preview", {
            "revision": KC.read_state()["revision"],
            "items": [{"platform": "konka", "key": k} for k in u["keys"]],
        })
        self.assertEqual(code, 409, body)

    def test_annto_scheduled_empty_notice_skips_konka_group(self):
        sent = []
        fake_svc = mock.Mock()
        fake_svc.status.return_value = {"state": "connected"}
        fake_svc.call.side_effect = lambda fn, timeout=25: fn(mock.Mock(
            send_markdown=lambda chat, text: sent.append((chat, text))
        ))
        cfg_routes = [
            {"groupName": "无锡测试", "platform": "annto", "sites": ["无锡"], "chatId": "c-wuxi", "isDefault": True},
            {"groupName": "敏思达测试", "platform": "konka", "sites": ["*"], "chatId": "c-konka", "isDefault": False},
        ]
        today = datetime.date.today()
        with mock.patch.object(S, "SERVICE", fake_svc), \
                mock.patch.object(S, "get_routes", return_value=cfg_routes), \
                mock.patch.object(S, "routes_active", return_value=True), \
                mock.patch.object(S, "BOT_SEND_INTERVAL", 0):
            S._dispatch_scheduled_empty_notices(today, today, {"range": "today"}, {"ok": True, "sent": 0}, {"dataComplete": True})
        self.assertEqual([c for c, _ in sent], ["c-wuxi"])


class Safety(Board):
    def test_old_results_are_ignored_and_half_truck_preview_is_rejected(self):
        u, = self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        # 只勾同车一半配载单会被拒绝，避免拆散康佳+新飞混装车
        code, _ = W.handle_post(S, "send-preview", {"revision": KC.read_state()["revision"], "items": [{"platform": "konka", "key": u["keys"][0]}]})
        self.assertEqual(code, 409)
        with open(KC.STATE_PATH, "w", encoding="utf-8") as f:
            json.dump({"ok": True, "rows": [{"_key": "konka|旧", "_account": "konka"}]}, f)
        self.assertEqual(W.build_overview(S)["units"]["konka"], [])

    def test_only_query_interfaces_are_called(self):
        self.one(Merge.K, car("X1", "2030-01-09 13:07:00", qty=10))
        self.assertEqual({url[len(KC.KA.SITE):] for _, url, *_ in self.site.calls}, {KC.KA.API_TRANSPORT, KC.KA.API_WAYBILL, KC.KA.API_ORDER_ITEMS})


if __name__ == "__main__":
    unittest.main()
