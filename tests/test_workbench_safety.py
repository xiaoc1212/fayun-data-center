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

import sandbox  # noqa: E402,F401  必须先于程序模块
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
        self.export_dir = os.path.join(self.tmp, "exports")
        os.makedirs(self.export_dir, exist_ok=True)
        self.ledger = ledger_db.LedgerDB(self.cache)
        patches = [
            mock.patch.object(server, "CACHE_DIR", self.cache),
            mock.patch.object(server, "HISTORY_PATH", self.hist_path),
            mock.patch.object(server, "STATE_PATH", self.state_path),
            mock.patch.object(server, "CONSOLE_STATE_PATH", self.console_state_path),
            mock.patch.object(server, "EXPORT_DIR", self.export_dir),
            mock.patch.object(server, "local_export_dir", return_value=self.export_dir),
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

    def test_overview_and_rule_preview_with_annto_rows_no_500(self):
        """回归测试：有安得车辆数据时 /api/v2/overview 与 /api/v2/rules/preview 正常返回（修复 vehicle_addresses 参数顺序）。"""
        r1 = {
            "日期": "2026-12-25 09:00", "服务平台": "合肥基干中心", "车牌号": "皖A30001", "_ocrPlate": "皖A30001",
            "司机名字": "测试丙", "电话": "99999999999", "台数": 80, "体积": 55.0, "毛重": 9.0,
            "cp单号": "CP9301", "收货地址": "安徽省合肥市瑶海区虚拟测试路99号", "_trip": 0, "_whNames": ["A仓"],
        }
        d1 = dict(r1, 收货客户="测试客户A")
        st = {"ok": True, "empty": False, "exportedAt": "2026-12-25 09:05:00",
              "start": "2026-12-25", "end": "2026-12-25", "trigger": "console",
              "summaryRows": [r1], "detailRows": [d1]}
        server.annotate_rows(st)
        server.persist_state(st)

        ov = workbench_api.build_overview(server)
        self.assertTrue(ov["ok"])
        annto_items = [x for x in ov["items"] if x["platform"] == "annto"]
        self.assertEqual(len(annto_items), 1)
        self.assertEqual(annto_items[0]["plate"], "皖A30001")
        self.assertTrue(annto_items[0]["destination"])
        self.assertTrue(any(e["title"] == "仓库简称" for e in annto_items[0]["explain"]))

        code, prev = workbench_api.preview_custom_rule_impact(
            server, {"name": "虚拟测试仓", "city": "合肥", "any_kw": "虚拟测试路99号"}
        )
        self.assertEqual(code, 200)
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["affectedCount"], 1)
        self.assertEqual(prev["affected"][0]["after"], "虚拟测试仓")

    def test_manual_send_preserves_held_mark_on_other_unready_vehicles(self):
        """回归测试：手动发一辆车后，其他未齐套的扣留车辆必须保持等待中，不能变成可发送。"""
        r_ready = {
            "日期": "2026-12-25 09:00", "服务平台": "合肥基干中心", "车牌号": "皖A40001", "_ocrPlate": "皖A40001",
            "司机名字": "司机甲", "电话": "99999999999", "台数": 60, "体积": 40.0, "毛重": 6.0,
            "cp单号": "CP9401", "收货地址": "安徽省合肥市测试路1号", "_trip": 0, "_whNames": ["A仓"],
        }
        r_held = {
            "日期": "2026-12-25 09:10", "服务平台": "合肥基干中心", "车牌号": "皖A40002", "_ocrPlate": "皖A40002",
            "司机名字": "司机乙", "电话": "99999999998", "台数": 50, "体积": 35.0, "毛重": 5.0,
            "cp单号": "CP9402", "收货地址": "安徽省合肥市测试路2号", "_trip": 0, "_whNames": ["B仓"],
            "_held": True, "_heldReason": "本轮还有 CP 未完成装车/在途", "_heldPending": ["CP9403（待装车）"], "_heldCar": "皖A40002",
        }
        st = {"ok": True, "empty": False, "exportedAt": "2026-12-25 09:15:00",
              "start": "2026-12-25", "end": "2026-12-25", "trigger": "console",
              "summaryRows": [r_ready, r_held], "detailRows": [dict(r_ready), dict(r_held)]}
        server.annotate_rows(st)
        server.persist_state(st)
        k_ready = st["summaryRows"][0]["_key"]
        k_held = st["summaryRows"][1]["_key"]

        sent = []
        fake_svc = mock.Mock()
        fake_svc.status.return_value = {"state": "connected"}
        fake_svc.call.side_effect = lambda fn, timeout=25: fn(mock.Mock(
            send_markdown=lambda chat, text: sent.append((chat, text))
        ))
        cfg_routes = [{"groupName": "芜湖合肥测试", "platform": "annto", "sites": ["合肥"], "chatId": "c-hf", "isDefault": True}]
        # 情况 1：安得在线回查返回 B 仍有待装车 CP（40=在途，20=待装车，属同一趟）
        bulk_orders = {
            "皖A40002": [
                {"dispatchNo": "CP9402", "vehicleCard": "皖A40002", "dispatchStatus": "40", "createTime": "2026-12-25 09:00:00"},
                {"dispatchNo": "CP9403", "vehicleCard": "皖A40002", "dispatchStatus": "20", "createTime": "2026-12-25 09:05:00"},
            ]
        }
        with mock.patch.object(server, "SERVICE", fake_svc), \
                mock.patch.object(server, "get_routes", return_value=cfg_routes), \
                mock.patch.object(server, "routes_active", return_value=True), \
                mock.patch.object(server, "BOT_SEND_INTERVAL", 0), \
                mock.patch.object(server, "fetch_vehicle_orders_bulk", return_value=bulk_orders):
            code, res = workbench_api.execute_send_confirm(
                server, {"items": [{"platform": "annto", "keys": [k_ready], "primaryKey": k_ready}]}
            )
            self.assertEqual(code, 200, res)
            self.assertTrue(res["ok"])

        ov = workbench_api.build_overview(server)
        by_key = {x["key"]: x for x in ov["items"] if x["platform"] == "annto"}
        self.assertEqual(by_key[k_ready]["bucket"], "sent")
        self.assertEqual(by_key[k_held]["bucket"], "waiting")
        self.assertTrue(by_key[k_held]["isHeld"])

        # 情况 2：即使离线/回查报错，手动发其他车也不能把扣留车的 _held 清掉
        r_ready2 = dict(r_ready, 车牌号="皖A40003", _ocrPlate="皖A40003", cp单号="CP9404")
        st2 = workbench_api._load_annto_state(server, prefer_console=True)
        st2["summaryRows"].append(r_ready2)
        st2["detailRows"].append(dict(r_ready2))
        server.annotate_rows(st2)
        server.persist_state(st2)
        k_ready2 = st2["summaryRows"][-1]["_key"]
        with mock.patch.object(server, "SERVICE", fake_svc), \
                mock.patch.object(server, "get_routes", return_value=cfg_routes), \
                mock.patch.object(server, "routes_active", return_value=True), \
                mock.patch.object(server, "BOT_SEND_INTERVAL", 0), \
                mock.patch.object(server, "fetch_vehicle_orders_bulk", side_effect=RuntimeError("offline")):
            code2, res2 = workbench_api.execute_send_confirm(
                server, {"items": [{"platform": "annto", "keys": [k_ready2], "primaryKey": k_ready2}]}
            )
            self.assertEqual(code2, 200, res2)
        ov2 = workbench_api.build_overview(server)
        by_key2 = {x["key"]: x for x in ov2["items"] if x["platform"] == "annto"}
        self.assertEqual(by_key2[k_held]["bucket"], "waiting")
        self.assertTrue(by_key2[k_held]["isHeld"])

    def test_personal_send_supports_custom_messages_for_annto_and_hengan(self):
        """回归测试：安得与恒安发送到个人时支持手改文案且不报错、不标已发。"""
        r1 = {
            "日期": "2026-12-25 10:00", "服务平台": "合肥基干中心", "车牌号": "皖A50001", "_ocrPlate": "皖A50001",
            "司机名字": "测试丁", "电话": "99999999999", "台数": 40, "体积": 30.0, "毛重": 5.0,
            "cp单号": "CP9501", "收货地址": "安徽省合肥市测试路5号", "_trip": 0, "_whNames": ["A仓"],
        }
        st = {"ok": True, "empty": False, "exportedAt": "2026-12-25 10:05:00",
              "start": "2026-12-25", "end": "2026-12-25", "trigger": "console",
              "summaryRows": [r1], "detailRows": [dict(r1)]}
        server.annotate_rows(st)
        server.persist_state(st)
        k1 = st["summaryRows"][0]["_key"]

        hg_state_path = os.path.join(self.cache, "hengan", "state.json")
        os.makedirs(os.path.dirname(hg_state_path), exist_ok=True)
        hg_row = {
            "_key": "HG|P9501", "_ready": True, "_departed": True, "_logiState": "在途",
            "_sendable": True, "_sent": False, "_held": False,
            "车牌号": "鲁A95001", "cp单号": "P9501", "日期": "2026-12-25 14:30",
            "服务平台": "山东基地", "司机名字": "恒安司机", "电话": "99999999997",
            "台数": 100, "体积": 60.0, "毛重": 10.0,
            "_orders": [{"dispatchNo": "P9501", "departureTime": "2026-12-25 14:30:00"}],
        }
        with open(hg_state_path, "w", encoding="utf-8") as f:
            json.dump({"empty": False, "errors": [], "summaryRows": [hg_row]}, f, ensure_ascii=False)

        annto_sent = []
        hg_sent = []
        fake_svc = mock.Mock()
        fake_svc.status.return_value = {"state": "connected"}
        fake_svc.call.side_effect = lambda fn, timeout=25: fn(mock.Mock(
            send_markdown=lambda chat, text: annto_sent.append((chat, text))
        ))
        with mock.patch.object(server, "SERVICE", fake_svc), \
                mock.patch.object(server, "BOT_SEND_INTERVAL", 0), \
                mock.patch.object(server, "resolve_personal_target", return_value="u_demo"), \
                mock.patch.object(server.HENGAN_CONSOLE, "STATE_PATH", hg_state_path), \
                mock.patch.dict(server.HENGAN_CONSOLE._CALLBACKS, {
                    "send_personal": lambda md, target: (hg_sent.append((target, md)), "测试个人")[1]
                }):
            code, res = workbench_api.execute_send_confirm(server, {
                "personal": True,
                "personalTarget": "u_demo",
                "items": [
                    {"platform": "annto", "keys": [k1], "primaryKey": k1, "text": "安得手改个人文案"},
                    {"platform": "hengan", "keys": ["HG|P9501"], "primaryKey": "HG|P9501", "text": "恒安手改个人文案"},
                ],
            })
            self.assertEqual(code, 200, res)
            self.assertTrue(res["ok"])
            self.assertEqual(annto_sent, [("u_demo", "安得手改个人文案")])
            self.assertEqual(hg_sent, [("u_demo", "恒安手改个人文案")])
            # 发送到个人绝不能把车辆标为已发
            self.assertEqual(self.ledger.load_namespace("annto"), {})
            self.assertEqual(self.ledger.load_namespace("hengan"), {})

    def test_account_login_user_display_duplicate_detection_and_remark(self):
        """回归测试：账号表展示真实登录用户名、识别同平台重复登录、并支持自定义备注名。"""
        fake_annto = mock.Mock()
        fake_annto.account_statuses.return_value = [
            {"id": "main", "name": "青佳主号", "carriers": ["C1"], "sites": [], "destCities": [],
             "refresh": "edge-cdp", "savedAt": "2026-12-25 10:00:00", "loginUser": "user_same",
             "earliestExpiresInSec": 86400, "ok": True, "message": "凭据有效"},
            {"id": "zhilian", "name": "智链副号", "carriers": ["C2"], "sites": ["无锡"], "destCities": [],
             "refresh": "edge-cdp", "savedAt": "2026-12-25 10:05:00", "loginUser": "user_same",
             "earliestExpiresInSec": 86400, "ok": True, "message": "凭据有效"},
        ]
        with mock.patch.object(server, "ANNTO", fake_annto):
            # 1) 重命名备注并持久化
            code, r1 = workbench_api.handle_post(server, "accounts/rename", {
                "platform": "annto", "key": "zhilian", "remark": "无锡智链专号",
            })
            self.assertEqual(code, 200, r1)
            self.assertTrue(r1["ok"])
            accs = [a for a in r1["accounts"] if a["platform"] == "annto"]
            by_k = {a["key"]: a for a in accs}
            self.assertEqual(by_k["zhilian"]["name"], "无锡智链专号")
            self.assertEqual(by_k["zhilian"]["defaultName"], "智链")
            # 2) 显示真实登录用户名并识别出两槽位登录了同一账号
            self.assertEqual(by_k["main"]["loginUser"], "user_same")
            self.assertIn("已登录：user_same", by_k["main"]["detail"])
            self.assertEqual(by_k["zhilian"]["duplicateOf"], "青佳")
            self.assertIn("重复登录同一账号", by_k["zhilian"]["detail"])
            # 3) 清空备注恢复默认名
            code2, r2 = workbench_api.handle_post(server, "accounts/rename", {
                "platform": "annto", "key": "zhilian", "remark": "",
            })
            self.assertEqual(code2, 200)
            by_k2 = {a["key"]: a for a in r2["accounts"] if a["platform"] == "annto"}
            self.assertEqual(by_k2["zhilian"]["name"], "智链")

    def test_progress_bus_sse_cancel_and_annto_summary_doc_status(self):
        """回归测试：进度流按需 SSE、0.15s 快速中止、以及安得汇总行带单据状态 _status。"""
        import time
        import progress_bus
        bus = progress_bus.ProgressBus()
        jid = bus.start("annto", "测试联网查询", job_id="job-test-1")
        bus.emit(jid, "青佳第 1 页已拉 50 单", pct=35)
        snap = bus.snapshot(job_id=jid)
        self.assertEqual(len(snap["active"]), 1)
        self.assertEqual(snap["active"][0]["pct"], 35)
        # 中止信号能立刻打断 sleep
        cancelled_ids = bus.cancel(job_id=jid)
        self.assertEqual(cancelled_ids, [jid])
        t0 = time.time()
        with self.assertRaises(progress_bus.JobCancelledError):
            bus.sleep(jid, 5.0)
        self.assertLess(time.time() - t0, 1.0)
        bus.finish(jid, ok=False, cancelled=True, message="用户已中止")
        frames = list(bus.iter_sse(job_id=jid, wait_register=0.5, max_duration=2.0))
        self.assertTrue(frames)
        self.assertIn('"status": "cancelled"', frames[-1])
        self.assertIn('"done": true', frames[-1])

        # 验证 process_rows 在 summaryRows 挂出单据状态 _status 与 _statuses
        raw = [
            {"id": "1", "dispatchNo": "CP7001", "vehicleCard": "皖A70001", "siteName": "合肥基干中心",
             "driver": "甲", "driverContactWay": "99999999999", "loadedEa": 10, "loadedVolume": 8.5,
             "totalGrossWeight": 1200, "receiverDetailAddr": "安徽省合肥市测试路1号",
             "dispatchStatus": "40", "dispatchTime": "2026-12-25 10:00:00", "createTime": "2026-12-25 09:00:00"},
            {"id": "2", "dispatchNo": "CP7002", "vehicleCard": "皖A70001", "siteName": "合肥基干中心",
             "driver": "甲", "driverContactWay": "99999999999", "loadedEa": 5, "loadedVolume": 4.0,
             "totalGrossWeight": 600, "receiverDetailAddr": "安徽省合肥市测试路1号",
             "dispatchStatus": "20", "dispatchTime": "", "createTime": "2026-12-25 09:10:00"},
        ]
        proc = server.process_rows(raw, include_pending=True, confirm_start="2026-12-25", confirm_end="2026-12-25")
        self.assertEqual(len(proc["summaryRows"]), 1)
        self.assertEqual(proc["summaryRows"][0]["_statuses"], ["待装车", "在途"])
        self.assertEqual(proc["summaryRows"][0]["_status"], "待装车 / 在途")

    def test_clear_view_only_clears_display_cache_preserves_ledger(self):
        """回归测试：清空当前数据只清展示缓存，绝不删除 SQLite 发送历史账本。"""
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump({"empty": False, "summaryRows": [{"车牌号": "皖A1"}]}, f)
        with open(self.console_state_path, "w", encoding="utf-8") as f:
            json.dump({"empty": False, "summaryRows": [{"车牌号": "皖A1"}]}, f)
        self.ledger.save_namespace("annto", {"P|CP1": {"sentAt": "2026-12-25 10:00:00"}},
                                   mirror_json_path=self.hist_path, mirror_root_key="vehicles")
        code, res = workbench_api.handle_post(server, "clear-view", {"platforms": ["annto"]})
        self.assertEqual(code, 200, res)
        self.assertTrue(res["ok"])
        self.assertFalse(os.path.exists(self.state_path))
        self.assertFalse(os.path.exists(self.console_state_path))
        # 发送历史必须完好无损
        self.assertIn("P|CP1", self.ledger.load_namespace("annto"))

    def test_hengan_rejects_empty_0000_tenant(self):
        """回归测试：恒安不接受 tenant 与 subTenant 均为 0000（MDAwMA==），但必须接受集团管理端切基地后的有效 subTenant。"""
        import hengan_accounts as HA
        acc = {"key": "wuhu", "name": "芜湖基地"}
        self.assertFalse(HA.apply_cred(acc, {"token": "tok1", "userInfo": {"name": "甲", "account": "u1"}, "tenant": "MDAwMA==", "subTenant": "MDAwMA=="}))
        # 集团管理端登录后选「安徽基地」：tenant 保持 MDAwMA==，subTenant 变为 MDA5OQ== -> 必须接受
        self.assertTrue(HA.apply_cred(acc, {"token": "tok1", "userInfo": {"name": "甲", "account": "u1"}, "tenant": "MDAwMA==", "subTenant": "MDA5OQ=="}))
        self.assertEqual(acc["tenant"], "MDAwMA==")
        self.assertEqual(acc["subTenant"], "MDA5OQ==")
        self.assertTrue(HA.has_valid_base_tenant(acc))
        # 重新登录若瞬间两个都读到 MDAwMA==，沿用已保存的真实基地 MDA5OQ==
        self.assertTrue(HA.apply_cred(acc, {"token": "tok2", "userInfo": {"name": "甲", "account": "u1"}, "tenant": "MDAwMA==", "subTenant": "MDAwMA=="}))
        self.assertEqual(HA.effective_base_tenant(acc), "MDA5OQ==")
        # 若账号只存了两个 MDAwMA==，check_account 必须标为 expired 而非 online
        bad_acc = {"key": "wuhu", "name": "芜湖基地", "token": "Bearer x", "tenant": "MDAwMA==", "subTenant": "MDAwMA=="}
        r = HA.check_account(bad_acc)
        self.assertFalse(r["ok"])
        self.assertEqual(bad_acc["status"], "expired")
        self.assertIn("0000", bad_acc["lastMsg"])
        # 拉单接口：跳过两个均为 0000 的账号，但放行集团管理端有效 subTenant 账号
        from unittest import mock
        import hengan_console as H
        good_acc = {"key": "wuhu_ok", "name": "安徽基地", "token": "Bearer y", "tenant": "MDAwMA==", "subTenant": "MDA5OQ=="}
        with mock.patch.object(H.HA, "load_accounts", return_value={"accounts": [good_acc, bad_acc]}), \
             mock.patch.object(H.HA, "query_dispatch_page", return_value=(200, {"code": 0, "data": {"records": [], "total": 0}})) as m_q:
            orders, errors = H.pull_orders("2026-12-25", "2026-12-25")
        self.assertEqual(orders, [])
        self.assertEqual(m_q.call_count, 1)
        self.assertTrue(any("芜湖基地" in e and "0000" in e for e in errors))

    def test_route_match_empty_default_does_not_hijack_explicit_routes(self):
        """回归测试：空关键词的兜底群放在前面时，不得抢走后面明确指定中心的群；拆分芜湖基干/芜湖清水须精确命中。"""
        cfg_routes = [
            {"groupName": "兜底群", "platform": "annto", "sites": [], "chatId": "c-def", "isDefault": True},
            {"groupName": "芜湖基干群", "platform": "annto", "sites": ["芜湖基干"], "chatId": "c-wh", "isDefault": False},
            {"groupName": "清水专群", "platform": "annto", "sites": ["芜湖清水"], "chatId": "c-qs", "isDefault": False},
            {"groupName": "空非兜底", "platform": "annto", "sites": [], "chatId": "c-none", "isDefault": False},
        ]
        with mock.patch.object(server, "get_routes", return_value=cfg_routes):
            self.assertEqual(server.route_match("annto", "芜湖基干中心")["groupName"], "芜湖基干群")
            self.assertEqual(server.route_match("annto", "芜湖清水基干中心")["groupName"], "清水专群")
            self.assertEqual(server.route_match("annto", "临沂配送中心")["groupName"], "兜底群")

    def test_hengan_start_login_rejects_stale_expired_localstorage_token(self):
        """回归测试：恒安浏览器刚弹出时若 localStorage 残留已过期旧 token，不得误报成功并关窗，需等新 token 校验通过。"""
        import time as _t
        import hengan_accounts as HA
        base_acc = {"key": "shandong", "name": "山东基地", "port": 9336, "status": "expired"}
        creds = [
            {"token": "Bearer old-expired", "userInfo": {"name": "甲", "account": "u1"}, "tenant": "T_SD", "subTenant": "T_SD"},
            {"token": "Bearer fresh-valid", "userInfo": {"name": "甲", "account": "u1"}, "tenant": "T_SD", "subTenant": "T_SD"},
        ]
        check_calls = []

        def fake_check(a):
            tok = a.get("token") or ""
            check_calls.append(tok)
            if "old-expired" in tok:
                a["status"] = "expired"
                return {"ok": False, "status": "expired", "msg": "token过期"}
            a["status"] = "online"
            return {"ok": True, "status": "online", "msg": "在线"}

        saved = []
        with mock.patch.object(HA, "load_accounts", side_effect=lambda: {"accounts": [dict(base_acc)]}), \
                mock.patch.object(HA, "save_accounts", side_effect=lambda d: saved.append(d["accounts"][0]["token"])), \
                mock.patch.object(HA, "chrome_alive", return_value=True), \
                mock.patch.object(HA, "read_cred_from_port", side_effect=lambda p: creds.pop(0) if len(creds) > 1 else creds[0]), \
                mock.patch.object(HA, "check_account", side_effect=fake_check), \
                mock.patch.object(HA, "cdp_base_url", return_value=""), \
                mock.patch.object(HA.time, "sleep"):
            HA._LOGIN.pop("shandong", None)
            HA.start_login("shandong")
            dl = _t.time() + 5
            while _t.time() < dl and (HA._LOGIN.get("shandong") or {}).get("state") == "waiting":
                _t.sleep(0.01)
        self.assertEqual(HA._LOGIN["shandong"]["state"], "ok")
        self.assertEqual(check_calls, ["Bearer old-expired", "Bearer fresh-valid"])
        self.assertEqual(saved, ["Bearer fresh-valid"])


if __name__ == "__main__":
    unittest.main()
