# -*- coding: utf-8 -*-
"""阶段 3/4 防误发底座与十屏工作台后端回归测试：
1. 账本损坏/截断自锁与备份一键恢复；
2. 副账号失效告警 + 数据不完整时改发「本轮数据不完整」；
3. 发送超时标记「结果不明」与人工确认解决；
4. 企微手机端防吞换行保护；
5. 发送前按群核对（重发/扣留标红、康佳禁发、微调文案生效）；
6. 切换初始化（标已发、绝不发群）；
7. 自定义仓库简称规则与路径安全防护。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import ledger_db  # noqa: E402
import server  # noqa: E402
import wecom_bot  # noqa: E402
import workbench_api  # noqa: E402


class WorkbenchSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wb-safety-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cache = os.path.join(self.tmp, ".cache")
        os.makedirs(self.cache, exist_ok=True)
        self.hist_path = os.path.join(self.cache, "sent_history.json")
        self.hg_hist_path = os.path.join(self.cache, "hengan", "history.json")
        self.state_path = os.path.join(self.cache, "last_state.json")
        self.console_state_path = os.path.join(self.cache, "console_state.json")
        self.ledger = ledger_db.LedgerDB(self.cache)
        patches = [
            mock.patch.object(server, "CACHE_DIR", self.cache),
            mock.patch.object(server, "HISTORY_PATH", self.hist_path),
            mock.patch.object(server, "STATE_PATH", self.state_path),
            mock.patch.object(server, "CONSOLE_STATE_PATH", self.console_state_path),
            mock.patch.object(server, "LEDGER", self.ledger),
        ]
        if server.HENGAN_CONSOLE is not None:
            patches.append(mock.patch.object(server.HENGAN_CONSOLE, "HISTORY_PATH", self.hg_hist_path))
            patches.append(mock.patch.object(server.HENGAN_CONSOLE, "LEDGER", self.ledger))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_wecom_hard_newline_protection(self):
        raw = "2026-12-25 10:00\n芜湖清水基干中心  3装\n皖N00001\n\n### 小结\n合计 100方"
        got = wecom_bot.format_wecom_markdown(raw)
        lines = got.split("\n")
        self.assertEqual(lines[0], "2026-12-25 10:00  ")
        self.assertEqual(lines[1], "芜湖清水基干中心  3装  ")
        self.assertEqual(lines[2], "皖N00001")  # 下一行为空行，无需硬换行
        self.assertEqual(lines[3], "")
        self.assertEqual(lines[4], "### 小结")  # 标题不加双空格
        self.assertEqual(lines[5], "合计 100方")  # 末行不加双空格

    def test_corrupt_history_locks_sending_and_restores_from_backup(self):
        # 1) 正常写入并自动形成备份
        server.mark_history(["P|CP9001", "S|合肥|皖A00001|CP9001"], "sentAt", "2026-12-25 09:00:00")
        self.ledger.create_backup()
        self.assertFalse(self.ledger.status(server._ledger_mirrors())["corrupt"])

        # 2) 模拟把历史文件截断一半（旧版会静默返回空导致全部变未发）
        with open(self.hist_path, "w", encoding="utf-8") as f:
            f.write('{"vehicles": {"P|CP9001": {"sentAt": ')

        st_ledger = self.ledger.status(server._ledger_mirrors())
        self.assertTrue(st_ledger["corrupt"])
        self.assertIn("sent_history.json", st_ledger["reason"])

        # 3) annotate_rows 不能把车放进 defaultKeys
        fake_state = {
            "summaryRows": [{
                "日期": "2026-12-25 09:00", "服务平台": "合肥基干中心", "车牌号": "皖A00001",
                "司机名字": "测试甲", "电话": "99999999999", "台数": 10, "体积": 20.0, "毛重": 5.0,
                "cp单号": "CP9001", "收货地址": "某省某市测试路1号", "_trip": 0, "_whNames": [],
            }],
            "detailRows": [],
        }
        server.annotate_rows(fake_state)
        self.assertTrue(fake_state["ledgerCorrupt"])
        self.assertEqual(fake_state["defaultKeys"], [])

        # 4) 发送接口全部硬拦截
        res = server.deliver_wecom(fake_state, keys=[fake_state["summaryRows"][0]["_key"]])
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("ledgerCorrupt"))
        code, pv = workbench_api.build_send_preview(server, {"items": [{"platform": "annto", "key": "x"}]})
        self.assertEqual(code, 409)
        self.assertTrue(pv.get("ledgerCorrupt"))

        # 5) 用备份一键恢复后，历史记录完整回来且解锁
        restored = self.ledger.restore_from_backup(mirrors=server._ledger_mirrors())
        self.assertTrue(restored["ok"])
        self.assertFalse(self.ledger.status(server._ledger_mirrors())["corrupt"])
        hist = server.load_history()
        self.assertIn("P|CP9001", hist["vehicles"])

    def test_incomplete_data_notice_replaces_no_new_reply(self):
        import datetime as dt
        msg = server.incomplete_push_notice(
            dt.date(2026, 12, 23), dt.date(2026, 12, 25),
            {"range": "last3d"}, ["智链：登录凭据已失效"],
        )
        self.assertTrue(msg.startswith("本轮数据不完整"))
        self.assertIn("智链：登录凭据已失效", msg)
        self.assertNotIn("无新发货信息\n", msg)

    def test_uncertain_timeout_attempt_recorded_and_resolved(self):
        aid = self.ledger.record_send_attempt("annto", "K_TEST_1", "sending", plate="皖A00001", group_name="芜湖合肥测试")
        self.ledger.update_send_attempt(aid, "uncertain", "等待企业微信回执超时")
        unc = self.ledger.list_uncertain_attempts("annto")
        self.assertEqual(len(unc), 1)
        self.assertEqual(unc[0]["unit_key"], "K_TEST_1")

        code, resp = workbench_api.handle_post(server, "ledger/resolve-uncertain", {
            "action": "allow_retry", "platform": "annto", "key": "K_TEST_1", "attemptId": aid,
        })
        self.assertEqual(code, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(self.ledger.list_uncertain_attempts("annto"), [])

    def test_send_preview_and_baseline_init_and_custom_rules(self):
        # 准备一条安得已发车（1 条正常、1 条扣留）
        r1 = {
            "日期": "2026-12-25 10:00", "服务平台": "合肥基干中心", "车牌号": "皖A10001", "_ocrPlate": "皖A10001",
            "司机名字": "测试甲", "电话": "99999999999", "台数": 100, "体积": 80.5, "毛重": 12.0,
            "cp单号": "CP8001", "收货地址": "某省某市测试物流园88号", "_trip": 0, "_whNames": ["A仓"],
            "_accountId": "main", "_accountName": "青佳",
        }
        r2 = dict(r1, 车牌号="皖A10002", _ocrPlate="皖A10002", cp单号="CP8002", _held=True,
                  _heldReason="本轮还有 CP 未完成装车", _heldPending=["CP8003（待装车）"])
        st = {"ok": True, "empty": False, "exportedAt": "2026-12-25 10:05:00",
              "start": "2026-12-25", "end": "2026-12-25", "trigger": "console",
              "summaryRows": [r1, r2], "detailRows": [dict(r1), dict(r2)]}
        server.annotate_rows(st)
        server.persist_state(st)

        # 1) 发送前核对：自动剔除康佳，标红扣留车，保留手改文案
        k1 = st["summaryRows"][0]["_key"]
        k2 = st["summaryRows"][1]["_key"]
        code, pv = workbench_api.build_send_preview(server, {
            "items": [
                {"platform": "annto", "key": k1},
                {"platform": "annto", "key": k2},
                {"platform": "konka", "key": "konka|K1"},
            ],
            "customMessages": {"annto::" + k1: "自定义核对文案\n测试通过"},
        })
        self.assertEqual(code, 200)
        self.assertEqual(pv["summary"]["totalMessages"], 2)
        self.assertEqual(pv["summary"]["heldCount"], 1)
        self.assertEqual(pv["summary"]["skippedKonka"], 1)
        cards = [c for g in pv["groups"] for c in g["cards"]]
        c1 = next(c for c in cards if c["primaryKey"] == k1)
        self.assertTrue(c1["edited"])
        self.assertIn("自定义核对文案", c1["text"])

        # 2) 自定义仓库简称规则保存、生效、删除
        self.assertEqual(server.dest_shortname("安徽省某市测试物流园88号", city="某市"), "某市客户")
        rid = self.ledger.save_custom_rule({"name": "测试专属仓", "city": "某市", "any_kw": "测试物流园88号"})
        self.assertEqual(server.dest_shortname("安徽省某市测试物流园88号", city="某市"), "测试专属仓")
        self.ledger.delete_custom_rule(rid)
        self.assertEqual(server.dest_shortname("安徽省某市测试物流园88号", city="某市"), "某市客户")

        # 3) 切换初始化：只标已发，绝不发群
        with mock.patch.object(server, "deliver_wecom") as m_send:
            code, bi = workbench_api.run_baseline_init(server, {"platforms": ["annto"]})
            self.assertEqual(code, 200)
            self.assertEqual(bi["markedAnnto"], 2)
            m_send.assert_not_called()
        st2 = workbench_api._load_annto_state(server)
        self.assertTrue(all(x.get("_sent") for x in st2["summaryRows"]))

    def test_open_local_path_rejects_outside_dirs(self):
        code, resp = workbench_api.open_local_path(server, {"path": r"C:\Windows\System32"})
        self.assertEqual(code, 403)
        self.assertFalse(resp["ok"])

    def test_ledger_db_binary_corruption_and_hengan_truncation_lock(self):
        # 1) 写入数据并备份
        server.mark_history(["P|CP9101"], "sentAt", "2026-12-25 10:00:00")
        self.ledger.save_namespace("hengan", {"H|鲁A00001|P1": {"sentAt": "2026-12-25 10:00:00"}},
                                   mirror_json_path=self.hg_hist_path, mirror_root_key="rows", backup=True)
        self.ledger.create_backup()
        # 2) 直接破坏 SQLite 主文件头部字节
        with open(self.ledger.db_path, "wb") as f:
            f.write(b"CORRUPTED_BINARY_HEADER_NOT_SQLITE")
        st = self.ledger.status(server._ledger_mirrors())
        self.assertTrue(st["corrupt"])
        # 恢复后，再测恒安历史 JSON 被截断一半同样触发停发
        self.ledger.restore_from_backup(mirrors=server._ledger_mirrors())
        self.assertFalse(self.ledger.status(server._ledger_mirrors())["corrupt"])
        with open(self.hg_hist_path, "w", encoding="utf-8") as f:
            f.write('{"rows": {"H|1": ')
        st2 = self.ledger.status(server._ledger_mirrors())
        self.assertTrue(st2["corrupt"])
        self.ledger.restore_from_backup(mirrors=server._ledger_mirrors())
        self.assertIn("H|鲁A00001|P1", server.HENGAN_CONSOLE.load_history()["rows"])

    def test_zhilian_secondary_account_failure_emits_incomplete_notice(self):
        import annto_client
        pool = annto_client.AnntoAccountPool([
            {"id": "main", "name": "青佳", "carriers": ["HC000870"], "enabled": True, "refresh": "edge-cdp"},
            {"id": "zhilian", "name": "智链", "carriers": ["HC2201855847"], "enabled": True, "refresh": "edge-cdp"},
        ])
        pool.get_account("main")["client"].query_by_page = mock.Mock(return_value=[])
        pool.get_account("zhilian")["client"].query_by_page = mock.Mock(
            side_effect=annto_client.AnntoError("智链登录凭据已过期", need_login=True)
        )
        sent = []
        fake_svc = mock.Mock()
        fake_svc.status.return_value = {"state": "connected"}
        fake_svc.call.side_effect = lambda fn, timeout=25: fn(mock.Mock(
            send_markdown=lambda chat, text: sent.append((chat, text))
        ))
        cfg_routes = [
            {"groupName": "无锡测试", "platform": "annto", "sites": ["无锡"], "chatId": "c-wuxi", "isDefault": False},
            {"groupName": "芜湖合肥测试", "platform": "annto", "sites": ["芜湖"], "chatId": "c-wuhu", "isDefault": True},
        ]
        with mock.patch.object(server, "ANNTO", pool), \
                mock.patch.object(server, "SERVICE", fake_svc), \
                mock.patch.object(server, "get_routes", return_value=cfg_routes), \
                mock.patch.object(server, "routes_active", return_value=True), \
                mock.patch.object(server, "BOT_SEND_INTERVAL", 0):
            server._run_scheduled_push({"range": "today", "includePending": True, "notifyWhenEmpty": True}, "test")
        self.assertTrue(len(sent) >= 2)
        for chat, text in sent:
            self.assertTrue(text.startswith("本轮数据不完整"), (chat, text))
            self.assertIn("智链", text)

    def test_hengan_receipt_respects_hengan_own_state(self):
        import datetime as dt
        hg_state_path = os.path.join(self.cache, "hengan", "state.json")
        os.makedirs(os.path.dirname(hg_state_path), exist_ok=True)
        # 情况 1：恒安自己有查询报错 -> 给恒安群发「本轮数据不完整」而不是「无新发货信息」
        with open(hg_state_path, "w", encoding="utf-8") as f:
            json.dump({"empty": False, "errors": ["山东基地：token 已过期"], "summaryRows": []}, f, ensure_ascii=False)
        with mock.patch.object(server.HENGAN_CONSOLE, "STATE_PATH", hg_state_path):
            send, note, reason = server._hengan_receipt_decision(
                dt.date(2026, 12, 25), dt.date(2026, 12, 25), {"range": "today"}, {}
            )
            self.assertTrue(send)
            self.assertEqual(reason, "hengan_incomplete")
            self.assertTrue(note.startswith("本轮数据不完整"))
            self.assertIn("山东基地", note)
            # 情况 2：恒安自己有待发在途车 -> 绝不替恒安群发「无新发货信息」
            with open(hg_state_path, "w", encoding="utf-8") as f:
                json.dump({
                    "empty": False, "errors": [],
                    "summaryRows": [{"_key": "HG|1", "_ready": True, "_departed": True, "_logiState": "在途",
                                     "_sendable": True, "_sent": False, "_held": False,
                                     "车牌号": "鲁A10001", "cp单号": "P10001", "日期": "2026-12-25 14:30",
                                     "服务平台": "山东基地", "_orders": [{"dispatchNo": "P10001", "departureTime": "2026-12-25 14:30:00"}]}],
                }, f, ensure_ascii=False)
            send2, note2, reason2 = server._hengan_receipt_decision(
                dt.date(2026, 12, 25), dt.date(2026, 12, 25), {"range": "today"}, {}
            )
            self.assertFalse(send2)
            self.assertTrue(reason2.startswith("hengan_has_pending_"))

    def test_timeout_records_uncertain_and_blocks_next_auto_push(self):
        r1 = {
            "日期": "2026-12-25 10:00", "服务平台": "合肥基干中心", "车牌号": "皖A20001", "_ocrPlate": "皖A20001",
            "司机名字": "测试乙", "电话": "99999999999", "台数": 50, "体积": 40.0, "毛重": 8.0,
            "cp单号": "CP9201", "收货地址": "安徽省合肥市测试路9号", "_trip": 0, "_whNames": ["A仓"],
        }
        st = {"ok": True, "empty": False, "exportedAt": "2026-12-25 10:05:00",
              "start": "2026-12-25", "end": "2026-12-25", "trigger": "console",
              "summaryRows": [r1], "detailRows": [dict(r1)]}
        server.annotate_rows(st)
        k1 = st["summaryRows"][0]["_key"]
        cfg_routes = [{"groupName": "芜湖合肥测试", "platform": "annto", "sites": ["合肥"], "chatId": "c-hf", "isDefault": True}]
        fake_svc = mock.Mock()
        fake_svc.status.return_value = {"state": "connected"}
        fake_svc.call.side_effect = wecom_bot.WeComTimeoutError("等待企业微信回执超时")
        with mock.patch.object(server, "SERVICE", fake_svc), \
                mock.patch.object(server, "get_routes", return_value=cfg_routes), \
                mock.patch.object(server, "routes_active", return_value=True), \
                mock.patch.object(server, "BOT_SEND_INTERVAL", 0):
            # 第 1 次发送超时 -> 写入 uncertain，且不标为已发
            res1 = server.deliver_wecom(st, keys=[k1])
            self.assertFalse(res1["ok"])
            self.assertEqual(res1["sent"], 0)
            self.assertIn("结果不明", res1["message"])
            unc = self.ledger.list_uncertain_attempts("annto")
            self.assertEqual(len(unc), 1)
            self.assertEqual(unc[0]["unit_key"], k1)
            # 第 2 次定时自动发送（keys=None）-> 必须自动跳过，绝不盲目重发！
            fake_svc.call.reset_mock()
            res2 = server.deliver_wecom(st, keys=None)
            self.assertEqual(res2["sent"], 0)
            self.assertIn(k1, res2.get("uncertainSkipped") or [])
            fake_svc.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
