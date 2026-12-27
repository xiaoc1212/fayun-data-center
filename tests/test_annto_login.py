# -*- coding: utf-8 -*-
"""安得登录失效时必须报出来：接口缺登录 Cookie 时返回 code=0、空列表，不能当成「没有单」。全程不联网。"""
import json
import sys
import time
import types
import unittest
from unittest import mock

import sandbox  # noqa: F401
import annto_client as AC
import server as S
import test_full_fetch as TF
import workbench_api as W

NOW = time.time()


def cookie(name, expires=0, domain=".annto.com", value="x"):
    return {"name": name, "value": value, "domain": domain, "expires": expires}


LEFTOVER = [cookie("MAS_TGC"), cookie("JSESSIONID", domain="anapi.annto.com")]          # 没有到期时间，过期后仍会留着
VALID = LEFTOVER + [cookie("midea_auth", NOW + 3600), cookie("apmUser", NOW + 3600, value="hc000870")]
EXPIRED = LEFTOVER + [cookie("midea_auth", NOW - 60), cookie("apmUser", NOW - 60, value="hc000870")]


class Login(unittest.TestCase):
    def client(self, cookies, rows=None):
        """rows(param) 返回这次请求该给的单据；不给时模拟「没登录但返回 code=0 空列表」。"""
        c = AC.AnntoClient(cookies_path="不存在的文件")
        c._cookies, c.min_interval, c.max_interval = cookies, 0, 0
        self.asked = []

        def post(url, data=None, **kw):
            param = json.loads(data.decode())["param"]
            self.asked.append(param)
            got = rows(param) if rows else []
            return types.SimpleNamespace(status_code=200, text="{}", json=lambda: {"code": "0", "data": {"list": got}})
        p = mock.patch.object(AC, "requests", types.SimpleNamespace(post=post))
        p.start()
        self.addCleanup(p.stop)
        return c

    def test_which_cookies_count_as_logged_in(self):
        self.assertEqual(AC.auth_problem(VALID), "")
        self.assertEqual(AC.auth_problem(LEFTOVER + [cookie("midea_auth")]), "")                      # 会话 Cookie，没有到期时间
        self.assertEqual(AC.auth_problem([cookie("midea_auth", NOW + 60), cookie("apmUser", NOW - 60)]), "")   # 用户名过期不影响
        self.assertEqual(AC.auth_problem([cookie("midea_auth", NOW - 60), cookie("midea_auth", NOW + 60)]), "")
        self.assertIn("已过期", AC.auth_problem(EXPIRED))
        self.assertIn("缺少 midea_auth", AC.auth_problem(LEFTOVER))
        self.assertIn("缺少 midea_auth", AC.auth_problem(LEFTOVER + [cookie("midea_auth", value="")]))
        self.assertIn("缺少 midea_auth", AC.auth_problem([cookie("midea_auth", domain="other.com")]))
        self.assertIn("尚未登录", AC.auth_problem([]))

    def test_expired_login_never_reaches_the_network(self):
        for cookies in (EXPIRED, LEFTOVER, []):
            c = self.client(cookies)
            self.assertFalse(c.probe()[0])
            for call in (lambda: c.query_by_page("a", "b"), lambda: c.query_items("CP1")):
                with self.assertRaises(AC.AnntoError) as e:
                    call()
                self.assertTrue(e.exception.need_login)
            self.assertEqual(self.asked, [])

    def test_empty_answer_is_only_trusted_when_the_account_has_recent_orders(self):
        c = self.client(VALID)                                           # 平台那边已经失效：什么都查不到
        ok, message = c.probe()
        self.assertFalse(ok)
        self.assertIn("登录多半已经失效", message)
        for extra in (None, {"vehicleCardList": ["鲁B00001"]}):          # 后一种是装齐回查
            with self.assertRaises(AC.AnntoError) as e:
                c.query_by_page("2030-01-10 00:00:00", "2030-01-10 23:59:59", extra_param=extra)
            self.assertTrue(e.exception.need_login)
        month = AC.datetime.date.today() - AC.datetime.timedelta(days=AC.EMPTY_CHECK_DAYS)
        c = self.client(VALID, lambda p: [{"id": 1, "dispatchNo": "CP1"}] if p["createTimeStart"].startswith(str(month)) else [])
        self.assertEqual(c.probe(), (True, "凭据有效"))                   # 今天确实还没有单
        self.assertEqual(c.query_by_page("2030-01-10 00:00:00", "2030-01-10 23:59:59"), [])

    def test_page_shows_login_needed_without_waiting_for_a_check(self):
        pool = AC.AnntoAccountPool()
        for acc, cookies in zip(pool.enabled_accounts(), (EXPIRED, VALID)):
            acc["client"]._cookies, acc["client"]._meta = cookies, {"savedAt": "2030-01-01 00:00:00"}
            pool._status[acc["id"]] = {"ok": True, "message": "凭据有效", "checkedAt": "-"}      # 过期前检测过一次
        with mock.patch.object(S, "ANNTO", pool):
            main, zhilian = [a for a in W.unified_accounts(S) if a["platform"] == "annto"]
        self.assertEqual((main["status"], main["badge"]), ("expired", "需登录"))
        self.assertIn("已过期", main["detail"])
        self.assertNotEqual(zhilian["status"], "expired")
        self.assertEqual(zhilian["expireAt"], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW + 3600)))

    def test_login_window_is_not_accepted_before_the_user_signs_in(self):
        """窗口刚打开、还没跳到登录页时，不能凭残留 Cookie 判成登录成功。"""
        for cookies, ok in ((LEFTOVER, False), (EXPIRED, False), (VALID, True)):
            box = {}

            def send(text, box=box):
                box.update(json.loads(text))

            def recv(box=box, cookies=cookies):
                result = {"result": {"value": AC.PAGE_URL}} if box["method"] == "Runtime.evaluate" else {"cookies": cookies}
                return json.dumps({"id": box["id"], "result": result})
            ws = types.SimpleNamespace(send=send, recv=recv, close=lambda: None)
            with mock.patch.dict(sys.modules, websocket=types.SimpleNamespace(create_connection=lambda *a, **k: ws)), \
                    mock.patch.object(AC, "_cdp_alive", return_value=True), \
                    mock.patch.object(AC, "_pick_annto_target", return_value={"webSocketDebuggerUrl": "ws://x"}):
                self.assertEqual(AC.read_cookies_via_cdp(reload_page=False)["ok"], ok)
                c = AC.AnntoClient(cookies_path="不存在的文件")
                with mock.patch.object(c, "save") as save, mock.patch.object(AC.time, "sleep"):
                    res = AC.refresh_cookies_via_cdp(c)
                self.assertEqual((res["ok"], res["needLogin"], save.called), (ok, not ok, ok))


class Push(TF.Workspace):
    def test_expired_login_is_not_reported_as_no_new_orders(self):
        pool = AC.AnntoAccountPool()
        for acc in pool.enabled_accounts():
            acc["client"]._cookies = EXPIRED
        service, network = mock.Mock(), mock.Mock()                      # 网络也换成假的：判断失灵时不会真的发请求
        with mock.patch.object(S, "ANNTO", pool), mock.patch.object(S, "SERVICE", service), mock.patch.object(AC, "requests", network):
            with self.assertRaises(AC.AnntoError) as e:
                S._run_scheduled_push({"range": "last3d", "includePending": True, "notifyWhenEmpty": True}, "test")
        self.assertTrue(e.exception.need_login)
        service.call.assert_not_called()
        network.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
