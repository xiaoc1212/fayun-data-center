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


class DisplayName(unittest.TestCase):
    def test_extract_and_format_annto_display_name(self):
        self.assertEqual(AC.extract_annto_display_name("张佐明"), "张佐明")
        self.assertEqual(AC.extract_annto_display_name('{"name":"张佐明"}'), "张佐明")
        self.assertEqual(AC.extract_annto_display_name("https://el.annto.com/#/home"), "")
        self.assertEqual(AC.extract_annto_display_name("首页"), "")
        self.assertEqual(AC.extract_annto_display_name("工作台"), "")
        self.assertEqual(AC.format_annto_login_user("张佐明", "hc000870"), "张佐明（hc000870）")
        self.assertEqual(AC.format_annto_login_user("", "hc000870"), "hc000870")
        self.assertEqual(AC.format_annto_login_user("张佐明", ""), "张佐明")

    def test_save_preserves_display_name_for_same_user_and_clears_on_switch(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "cookies.json")
            c = AC.AnntoClient(cookies_path=p)
            c.save(VALID, source="edge-cdp", display_name="张佐明")
            cs = c.cookie_summary()
            self.assertEqual(cs["displayName"], "张佐明")
            self.assertEqual(cs["loginAccount"], "hc000870")
            self.assertEqual(cs["loginUser"], "张佐明（hc000870）")
            # 同账号刷新未传 display_name 时保留已存中文名
            c.save(VALID, source="chrome-cdp")
            self.assertEqual(c.cookie_summary()["displayName"], "张佐明")
            # 换成另一个账号登录且未传 display_name 时清空旧中文名，避免张冠李戴
            other = LEFTOVER + [cookie("midea_auth", NOW + 3600), cookie("apmUser", NOW + 3600, value="hc2201855847_0090")]
            c.save(other, source="edge-cdp")
            cs2 = c.cookie_summary()
            self.assertEqual(cs2["displayName"], "")
            self.assertEqual(cs2["loginUser"], "hc2201855847_0090")

    def test_cdp_reads_display_name_and_unified_accounts_shows_it_without_false_duplicate(self):
        box = {}

        def send(text):
            box.update(json.loads(text))

        def recv():
            if box["method"] == "Runtime.evaluate":
                expr = (box.get("params") or {}).get("expression") or ""
                val = AC.PAGE_URL if expr == "location.href" else json.dumps({"name": "张佐明"}, ensure_ascii=False)
                return json.dumps({"id": box["id"], "result": {"result": {"value": val}}})
            return json.dumps({"id": box["id"], "result": {"cookies": VALID}})

        ws = types.SimpleNamespace(send=send, recv=recv, close=lambda: None)
        with mock.patch.dict(sys.modules, websocket=types.SimpleNamespace(create_connection=lambda *a, **k: ws)), \
                mock.patch.object(AC, "_cdp_alive", return_value=True), \
                mock.patch.object(AC, "_pick_annto_target", return_value={"webSocketDebuggerUrl": "ws://x"}):
            res = AC.read_cookies_via_cdp(reload_page=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["displayName"], "张佐明")

        # 两个不同承运商账号同名（同一人管理两号）不应被误判成重复登录同一账号
        pool = AC.AnntoAccountPool()
        accs = pool.enabled_accounts()
        accs[0]["client"]._cookies = VALID
        accs[0]["client"]._meta = {"savedAt": "2030-01-01 00:00:00", "displayName": "张佐明"}
        accs[1]["client"]._cookies = LEFTOVER + [cookie("midea_auth", NOW + 3600), cookie("apmUser", NOW + 3600, value="hc2201855847_0090")]
        accs[1]["client"]._meta = {"savedAt": "2030-01-01 00:00:00", "displayName": "张佐明"}
        with mock.patch.object(S, "ANNTO", pool):
            main, zhilian = [a for a in W.unified_accounts(S) if a["platform"] == "annto"]
        self.assertEqual(main["loginUser"], "张佐明（hc000870）")
        self.assertEqual(zhilian["loginUser"], "张佐明（hc2201855847_0090）")
        self.assertEqual(main["duplicateOf"], "")
        self.assertEqual(zhilian["duplicateOf"], "")

    def test_login_browser_launch_args_bypass_proxy_and_slim_cold_start(self):
        import os
        import tempfile
        import hengan_accounts as HA
        import konka_accounts as KA
        seen = []

        def fake_popen(args, **kw):
            seen.append(list(args))
            return mock.Mock()

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(AC.subprocess, "Popen", side_effect=fake_popen), \
                    mock.patch.object(AC, "find_chrome", return_value="msedge.exe"), \
                    mock.patch.object(AC, "_cdp_alive", side_effect=[False, True]), \
                    mock.patch.object(AC.time, "sleep"):
                self.assertTrue(AC.ensure_cdp_browser(os.path.join(tmp, "prof-a"), port=9331, wait=2))
            with mock.patch.object(HA.subprocess, "Popen", side_effect=fake_popen), \
                    mock.patch.object(HA, "find_chrome", return_value="msedge.exe"), \
                    mock.patch.object(HA, "chrome_alive", return_value=True), \
                    mock.patch.object(HA.time, "sleep"):
                self.assertTrue(HA.launch_chrome(os.path.join(tmp, "prof-h"), 9336, HA.DISPATCH_URL))
            with mock.patch.object(KA.subprocess, "Popen", side_effect=fake_popen), \
                    mock.patch.object(KA, "_find_browser", return_value="msedge.exe"), \
                    mock.patch.object(KA, "PROFILES_DIR", tmp), \
                    mock.patch.object(KA.HA, "chrome_alive", side_effect=[False, True]), \
                    mock.patch.object(KA.HA, "pick_free_port", return_value=9341), \
                    mock.patch.object(KA.time, "sleep"):
                self.assertEqual(KA._open_browser({"key": "konka", "port": 9341}), 9341)

        self.assertEqual(len(seen), 3)
        for args in seen:
            self.assertIn("--disable-extensions", args)
            self.assertIn("--disable-sync", args)
            self.assertIn("--disable-component-update", args)
            bypass = [x for x in args if x.startswith("--proxy-bypass-list=")]
            self.assertTrue(bypass, args)
            for domain in ("*.annto.com", "*.hengan.com", "*.konka.com", "127.0.0.1"):
                self.assertIn(domain, bypass[0])

    def test_start_login_waits_briefly_for_display_name_instead_of_closing_blank_page(self):
        """安得自动登录时页面还没把右上角中文名渲染出来，不能 0.5s 秒关窗丢掉中文名。"""
        pool = AC.AnntoAccountPool()
        acc = pool.get_account("main")
        polls = [
            {"ok": True, "needLogin": False, "cookies": VALID, "pageUrl": AC.PAGE_URL, "displayName": ""},
            {"ok": True, "needLogin": False, "cookies": VALID, "pageUrl": AC.PAGE_URL, "displayName": "张佐明"},
        ]
        saved = []
        closed = []

        def fake_read(*a, **k):
            return polls.pop(0) if len(polls) > 1 else polls[0]

        with mock.patch.object(AC, "_cdp_alive", return_value=True), \
                mock.patch.object(AC, "read_cookies_via_cdp", side_effect=fake_read), \
                mock.patch.object(AC, "_close_cdp_browser", side_effect=lambda p: closed.append(p)), \
                mock.patch.object(acc["client"], "save", side_effect=lambda c, source="", display_name=None: saved.append(display_name)), \
                mock.patch.object(acc["client"], "probe", return_value=(True, "凭据有效")), \
                mock.patch.object(AC.time, "sleep"):
            pool.start_login("main")
            deadline = time.time() + 5
            while time.time() < deadline and (pool._login.get("main") or {}).get("state") == "waiting":
                time.sleep(0.01)
        self.assertEqual(pool._login["main"]["state"], "ok")
        self.assertIn("张佐明", pool._login["main"]["message"])
        self.assertEqual(saved, ["张佐明"])
        self.assertEqual(len(closed), 1)

    def test_unified_accounts_normalizes_online_status_text_across_all_platforms(self):
        """安得/恒安/敏思达在线状态文案必须统一为「在线」，快到期统一为「即将过期」，不能混用凭据有效/在线有效。"""
        fresh_long = LEFTOVER + [cookie("midea_auth", NOW + 86400), cookie("apmUser", NOW + 86400, value="hc000870")]
        pool = AC.AnntoAccountPool()
        accs = pool.enabled_accounts()
        accs[0]["client"]._cookies = fresh_long
        accs[0]["client"]._meta = {"savedAt": "2030-01-01 00:00:00", "displayName": "张佐明"}
        pool._status[accs[0]["id"]] = {"ok": True, "message": "凭据有效", "checkedAt": "2030-01-01 00:00:00"}
        accs[1]["client"]._cookies = VALID                               # 1 小时后到期 -> expiring
        accs[1]["client"]._meta = {"savedAt": "2030-01-01 00:00:00", "displayName": "张佐明"}
        pool._status[accs[1]["id"]] = {"ok": True, "message": "凭据有效", "checkedAt": "2030-01-01 00:00:00"}
        fake_ha = mock.Mock()
        fake_ha.public_accounts.return_value = [
            {"key": "shandong", "name": "山东基地", "status": "online", "userName": "测甲", "loginAccount": "u1",
             "tenant": "T1", "tenantName": "山东基地", "leftDays": 5.0, "lastMsg": "登录成功"},
        ]
        fake_ka = mock.Mock()
        fake_ka.public_accounts.return_value = [
            {"key": "konka", "name": "康佳", "status": "online", "scopeName": "同创", "scopeCode": "100002",
             "loginUser": "测乙", "loginAccount": "u2", "lastMsg": "在线有效"},
        ]
        with mock.patch.object(S, "ANNTO", pool), \
                mock.patch.object(S.HENGAN_CONSOLE, "HA", fake_ha), \
                mock.patch.object(S.KONKA_CONSOLE, "KA", fake_ka):
            rows = W.unified_accounts(S)
        by_plat = {}
        for r in rows:
            by_plat.setdefault(r["platform"], []).append(r)
        self.assertEqual(by_plat["annto"][0]["statusText"], "在线")
        self.assertEqual(by_plat["annto"][1]["statusText"], "即将过期")
        self.assertEqual(by_plat["hengan"][0]["statusText"], "在线")
        self.assertEqual(by_plat["konka"][0]["statusText"], "在线")
        for r in rows:
            for bad in ("凭据有效", "在线有效", "已存凭据"):
                self.assertNotIn(bad, r["detail"])
        self.assertEqual(by_plat["konka"][0]["platformLabel"], "敏思达")


if __name__ == "__main__":
    unittest.main()
