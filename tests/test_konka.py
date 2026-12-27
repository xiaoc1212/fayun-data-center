# -*- coding: utf-8 -*-
"""康佳 / 新飞：用虚构的接口数据检查取数、归日、装车情况、账号隔离和登录信息识别。"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandbox  # noqa: E402,F401  必须先于程序模块
import konka_accounts as KA  # noqa: E402
import konka_console as KC  # noqa: E402
import server  # noqa: E402


def transport(no, created, done="", planned=40, state="212007", **extra):
    return dict({"number": no, "createTime": created, "deliveryCompletionTime": done, "totalNumber": planned,
                 "totalVolume": 20.5, "totalWeight": 3200, "licensePlate": "皖A00001", "driverName": "测试司机",
                 "tranStateCode": state, "tranStateName": "测试状态"}, **extra)


def waybill(no, alloc, city="甲市", customer="测试客户"):
    return {"number": no, "allocateNumber": alloc, "saleCustName": customer, "receiverProvince": "某省",
            "receiverCity": city, "receiverDistrict": "某区", "receiverDetAddress": "测试路1号"}


def item(alloc, loaded, at="2030-01-10 09:00:00", volume=10.0):
    return {"allocateNumber": alloc, "saleNumber": loaded, "actualVolume": volume, "pickUpTime": at, "remark": "新飞冰箱"}


class FakeSite:
    """按账号的令牌返回各自的数据，并像真实接口一样按 pageSize 分页。"""

    def __init__(self):
        self.data = {}
        self.calls = []
        self.expired = set()
        self.total_offset = 0

    def post(self, url, params, headers, data, timeout):
        token = headers["Authorization"]
        self.calls.append((token, url, params, json.loads(data.decode("utf-8"))))
        reply = mock.Mock(status_code=200)
        if token in self.expired:
            reply.json.return_value = {"code": 401, "msg": "登录状态已过期"}
            return reply
        path = url[len(KA.SITE):]
        rows = self.data.get(token, {}).get(path, [])
        begin = (params["pageNum"] - 1) * params["pageSize"]
        reply.json.return_value = {"code": 200, "msg": "ok", "total": len(rows) + self.total_offset,
                                   "rows": rows[begin:begin + params["pageSize"]]}
        return reply


class Fixture(unittest.TestCase):
    """两个账号、假接口和独立数据目录。test_konka_board.py 也用它。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="konka-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.site = FakeSite()
        for p in (mock.patch.object(KA, "ACCOUNTS_FILE", os.path.join(self.dir, "konka_accounts.json")),
                  mock.patch.object(KC, "STATE_PATH", os.path.join(self.dir, "state.json")),
                  mock.patch.object(KA, "PAGE_INTERVAL", 0),
                  mock.patch("requests.post", self.site.post)):
            p.start()
            self.addCleanup(p.stop)

    def login(self, key, transports=(), waybills=(), items=()):
        KA.update_account(key, status="online", headers={"Authorization": "tok-" + key, "tenantId": "1"},
                          scope={"siteDataPermissionCode": "site-" + key})
        self.site.data["tok-" + key] = {KA.API_TRANSPORT: list(transports), KA.API_WAYBILL: list(waybills),
                                        KA.API_ORDER_ITEMS: list(items)}

    def query(self, start="2030-01-10", end="2030-01-10", keys=("konka", "xinfei")):
        return KC.run_query(start, end, list(keys))


class KonkaCase(Fixture):
    def test_accounts_stay_separate(self):
        """取数时两个账号各存各的，各用各的令牌和站点范围；同车合并在 test_konka_board.py。"""
        self.login("konka", [transport("K1", "2030-01-09 08:00:00", "2030-01-10 10:00:00")], [waybill("W1", "K1")])
        self.login("xinfei", [transport("X1", "2030-01-10 08:00:00")], [waybill("W2", "X1")], [item("X1", 40)])
        got = self.query()
        self.assertEqual([(r["账号"], r["_stage"]) for r in got["rows"]], [("康佳", "departed"), ("新飞", "confirm")])
        self.assertTrue(all(b["siteDataPermissionCode"] == "site-" + t[4:] for t, _, _, b in self.site.calls))

    def test_load_state_without_departure(self):
        self.login("xinfei",
                   [transport(n, "2030-01-10 08:00:00") for n in ("FULL", "SHORT", "NONE")] +
                   [transport("GONE", "2030-01-10 08:00:00", state="212012")],
                   [waybill("W" + n, n) for n in ("FULL", "SHORT", "NONE")],
                   [item("FULL", 25), item("FULL", 15), item("SHORT", 30), item("NONE", 0, at="")])
        rows = {r["单号"]: r for r in self.query(keys=["xinfei"])["rows"]}
        self.assertEqual(set(rows), {"FULL", "SHORT", "NONE"})
        self.assertTrue(all(r["_stage"] == "confirm" and not r["发车时间"] for r in rows.values()))
        self.assertIn("已装齐", rows["FULL"]["_note"])
        self.assertIn("计划 40 台，已装 30 台", rows["SHORT"]["_note"])
        self.assertEqual((rows["SHORT"]["台数"], rows["SHORT"]["计划台数"], rows["SHORT"]["品类"]), (30, 40, ["冰箱"]))
        self.assertIn("也没有装车记录", rows["NONE"]["_note"])

    def test_late_departure_counts_on_departure_day(self):
        """创建 4 天后才发车：算在发车那天，不算在创建那天。"""
        self.login("konka", [transport("K1", "2030-01-06 08:00:00", "2030-01-10 10:00:00")], [waybill("W1", "K1")])
        self.assertEqual(len(self.query(keys=["konka"])["rows"]), 1)
        self.assertLessEqual(self.site.calls[0][3]["createBeginTime"], "2030-01-06")
        self.assertEqual(self.query("2030-01-06", "2030-01-06", ["konka"])["rows"], [])

    def test_customers(self):
        self.login("konka", [transport("K1", "2030-01-10 08:00:00", "2030-01-10 10:00:00"),
                             transport("K2", "2030-01-10 08:00:00", "2030-01-10 11:00:00")],
                   [waybill("W1", "K1"), waybill("W2", "K1"), waybill("W3", "K1", city="乙市")])
        rows = {r["单号"]: r for r in self.query(keys=["konka"])["rows"]}
        self.assertEqual([(c["地址"], c["运单号"]) for c in rows["K1"]["客户"]],
                         [("某省甲市某区测试路1号", ["W1", "W2"]), ("某省乙市某区测试路1号", ["W3"])])
        self.assertIn("没有找到对应的运单", rows["K2"]["_note"])

    def test_one_account_failing_is_reported(self):
        self.login("konka", [transport("K1", "2030-01-10 08:00:00", "2030-01-10 10:00:00")], [waybill("W1", "K1")])
        self.login("xinfei")
        self.site.expired.add("tok-xinfei")
        got = self.query()
        self.assertFalse(got["complete"])
        self.assertEqual([(r["name"], r["ok"]) for r in got["results"]], [("康佳", True), ("新飞", False)])
        self.assertEqual({a["key"]: a["status"] for a in KA.public_accounts()}, {"konka": "online", "xinfei": "expired"})

    def test_paging_and_incomplete_data(self):
        many = [transport("K%03d" % i, "2030-01-10 08:00:00", "2030-01-10 10:00:00") for i in range(450)]
        self.login("konka", many)
        self.assertEqual(len(self.query(keys=["konka"])["rows"]), 450)
        self.site.total_offset = 1
        got = self.query(keys=["konka"])
        self.assertFalse(got["results"][0]["ok"])
        self.assertIn("没有取完整", got["results"][0]["message"])
        self.assertEqual(got["rows"], [])

    def test_page_never_receives_token(self):
        self.login("konka")
        self.query(keys=["konka"])
        for sub in ("state", "accounts"):
            self.assertNotIn("tok-", json.dumps(KC.handle_get(sub)[1]))

    def test_date_range_checked(self):
        for start, end in (("2030-01-10", "2030-01-09"), ("2030-01-01", "2030-06-01"), ("bad", "2030-01-01")):
            self.assertEqual(KC.handle_post("query", {"start": start, "end": end})[0], 400)

    def test_session_only_from_list_request(self):
        req = {"url": KA.SITE + KA.API_TRANSPORT + "?pageNum=1", "headers": {"authorization": "Bearer x", "tenantId": "2", "User-Agent": "UA"},
               "postData": json.dumps({"createBeginTime": "a", "siteDataPermissionCode": "000001", "siteDataPermissionName": "站点"})}
        got = KA.session_from_request(req)
        self.assertEqual(got["headers"], {"Authorization": "Bearer x", "tenantId": "2"})
        self.assertEqual(got["scope"], {"siteDataPermissionCode": "000001", "siteDataPermissionName": "站点"})
        # 运单管理列表请求同样可直接完成登录捕获
        got_wb = KA.session_from_request(dict(req, url=KA.SITE + KA.API_WAYBILL + "?pageNum=1"))
        self.assertIsNotNone(got_wb)
        self.assertEqual(got_wb["scope"]["siteDataPermissionCode"], "000001")
        self.assertIsNone(KA.session_from_request(dict(req, url=KA.SITE + "/api/other")))
        self.assertIsNone(KA.session_from_request(dict(req, headers={"tenantId": "2"})))
        # 被动提取真实姓名 + 工号/用户名
        nm, ac = KA.extract_user_identity({"code": 200, "data": {"user": {"realName": "测试甲", "userName": "YG00001"}}})
        self.assertEqual((nm, ac), ("测试甲", "YG00001"))
        self.assertEqual(KA.format_login_user(nm, ac), "测试甲（YG00001）")

    def run_login(self, key, scope):
        session = {"headers": {"Authorization": "tok-new", "tenantId": "1"}, "userAgent": "UA", "scope": scope}
        with mock.patch.object(KA, "_open_browser"), mock.patch.object(KA, "_close_browser"), \
                mock.patch.object(KA.HA, "chrome_alive", return_value=True), \
                mock.patch.object(KA, "_site_page", return_value="ws://x"), \
                mock.patch.object(KA, "EventCDP"), mock.patch.object(KA, "wait_for_session", return_value=session):
            KA._login_worker(key, lambda m: None)
        return KA._LOGIN.pop(key)

    def test_wrong_account_in_window_rejected(self):
        self.login("konka")
        got = self.run_login("xinfei", {"siteDataPermissionCode": "site-konka"})
        self.assertEqual(got["state"], "failed")
        self.assertIn("另一个账号", got["message"])
        self.assertNotIn("headers", KA.load_account("xinfei"))
        self.assertEqual(self.run_login("xinfei", {"siteDataPermissionCode": "site-xinfei"})["state"], "ok")
        self.assertEqual(KA.load_account("xinfei")["status"], "online")

    def test_scoped_refresh_export_and_empty_result(self):
        import manual_export
        from openpyxl import load_workbook

        for key in ("konka", "xinfei"):
            self.login(key, [transport(key, "2030-01-10 08:00:00")], [waybill("W", key)])
        self.query()
        self.site.calls.clear()
        self.query(keys=["xinfei"])
        self.assertTrue(self.site.calls)
        expected = KA.load_account("xinfei")["headers"]["Authorization"]
        self.assertEqual({t for t, *_ in self.site.calls}, {expected})
        state = KC.read_state()
        self.assertEqual(len(state["rows"]), 2)
        # 两张配载单车牌、司机、目的地都一致，是同一车，要一起导出
        out = manual_export.export_konka(state, {}, [r["_key"] for r in state["rows"]], state["revision"], self.dir)
        wb = load_workbook(out["path"])
        self.assertEqual(wb.sheetnames, ["按车汇总", "运单明细"])
        self.assertEqual((wb["按车汇总"].max_row, wb["运单明细"].max_row), (2, 3))
        headings = [cell.value for cell in wb["运单明细"][1]]
        self.assertEqual(wb["运单明细"].cell(3, headings.index("配载单号") + 1).value, "xinfei")
        wb.close()
        self.login("xinfei")
        self.query(keys=["xinfei"])
        self.assertEqual([r["_account"] for r in KC.read_state()["rows"]], ["konka"])

    def test_route_platform_kept(self):
        got = server.sanitize_routes([{"groupName": "a", "platform": "konka"}, {"groupName": "b", "platform": "新飞"}])
        self.assertEqual([r["platform"] for r in got], ["konka", "konka"])

    def test_cookie_token_capture_auto_completes_on_homepage_and_skips_expired_cookie(self):
        """康佳/新飞重新登录：自动进首页即可直接从 Cookie 取令牌并实测通过，过期的旧 Cookie 会跳过继续等。"""
        saved_scope = {"siteDataPermissionCode": "100002", "siteDataPermissionName": "同创"}
        self.assertIsNone(KA.session_from_cookies([], saved_scope=saved_scope))
        sess = KA.session_from_cookies([
            {"name": "TOKEN_MSD_E3_msd", "value": "uuid-fresh", "domain": "tms.konka.com"},
            {"name": "TENANT_MSD_E3_msd", "value": "1", "domain": "tms.konka.com"},
        ], saved_scope=saved_scope)
        self.assertEqual(sess["headers"]["Authorization"], "Bearer uuid-fresh")
        self.assertEqual(sess["headers"]["tenantId"], "1")
        self.assertEqual(sess["scope"], saved_scope)

        # 模拟第 1 次读到旧过期 Cookie（校验报 LoginExpired），第 2 次用户登完拿到新 Cookie（校验通过）
        cookie_seq = [
            [{"name": "TOKEN_MSD_E3_msd", "value": "uuid-old", "domain": "tms.konka.com"},
             {"name": "TENANT_MSD_E3_msd", "value": "1", "domain": "tms.konka.com"}],
            [{"name": "TOKEN_MSD_E3_msd", "value": "uuid-fresh", "domain": "tms.konka.com"},
             {"name": "TENANT_MSD_E3_msd", "value": "1", "domain": "tms.konka.com"}],
        ]
        idx = {"n": 0}

        class FakeCDP:
            def send(self, method, params=None):
                if method == "Network.getAllCookies":
                    i = min(idx["n"], len(cookie_seq) - 1)
                    idx["n"] += 1
                    return {"cookies": cookie_seq[i]}
                return {}

            def eval(self, expr):
                if expr == KA.SIGNED_IN_JS:
                    return True
                if expr == KA.IS_404_JS:
                    return False
                if expr == KA.READ_HEADER_USER_JS:
                    return json.dumps({"name": "王测试", "acct": "YG001"}, ensure_ascii=False)
                return ""

            def next_event(self, wait):
                return None

        checked = []

        def validate(cand):
            tok = cand["headers"]["Authorization"]
            checked.append(tok)
            if "uuid-old" in tok:
                raise KA.LoginExpired("登录已过期")

        with mock.patch.object(KA.time, "sleep"):
            got = KA.wait_for_session(FakeCDP(), KA.time.time() + 10, saved_scope=saved_scope, validate_fn=validate)
        self.assertIsNotNone(got)
        self.assertEqual(got["headers"]["Authorization"], "Bearer uuid-fresh")
        self.assertEqual(got.get("loginUser"), "王测试（YG001）")
        self.assertEqual(checked, ["Bearer uuid-old", "Bearer uuid-fresh"])


if __name__ == "__main__":
    unittest.main()
