# -*- coding: utf-8 -*-
"""跨电脑运行、数据与程序分离、以及同事旧发送历史迁移端到端验收测试。

对应原计划第 5 步验收标准：
1. 设置 CONSOLE_DATA_DIR 后，运行数据（.cache/ledger.db/config.json/导出）与程序目录完全分离；
2. 导出迁移包绝不含任何 Cookie、Token、账号密码或企业微信密钥；
3. 在全新目录导入同事旧 .cache 或迁移 zip 后，已发过的安得与恒安车辆 100% 识别为「已发送」，
   绝不会变成「未发送」。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import sandbox  # noqa: E402,F401  必须先于程序模块
import ledger_db  # noqa: E402
import ledger_migration  # noqa: E402
import server  # noqa: E402


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="migrate-test-")
        self.addCleanup(shutil.rmtree, self.work, True)

    def test_import_colleague_legacy_cache_keeps_sent_vehicles_marked(self):
        # 1) 构造模拟的「同事旧电脑 .cache 目录」（只有 JSON，没有 SQLite）
        old_cache = os.path.join(self.work, "colleague_cache")
        os.makedirs(os.path.join(old_cache, "hengan"), exist_ok=True)
        with open(os.path.join(old_cache, "sent_history.json"), "w", encoding="utf-8") as f:
            json.dump({
                "vehicles": {
                    "P|CP77001": {"sentAt": "2026-12-24 18:00:00", "sendCount": 1, "plate": "皖A77001"},
                    "S|合肥基干中心|皖A77001|CP77001": {"sentAt": "2026-12-24 18:00:00", "sendCount": 1},
                }
            }, f, ensure_ascii=False)
        with open(os.path.join(old_cache, "hengan", "history.json"), "w", encoding="utf-8") as f:
            json.dump({
                "rows": {
                    "HG|山东基地|鲁A88001|2026-12-24": {"sentAt": "2026-12-24 14:10:00", "sendCount": 1},
                    "C|P88001": {"sentAt": "2026-12-24 14:10:00"},
                }
            }, f, ensure_ascii=False)
        with open(os.path.join(old_cache, "driver_plate_fix.json"), "w", encoding="utf-8") as f:
            json.dump({
                "units": {
                    "芜湖清水|测试司机": {"site": "芜湖清水", "driver": "测试司机", "plate": "皖N99999", "cps": ["CP77001"]}
                }
            }, f, ensure_ascii=False)

        # 2) 在全新电脑的数据目录 B 上执行导入（先 dry-run 预检，再正式导入）
        new_data = os.path.join(self.work, "machine_b_data")
        preview = ledger_migration.import_history_source(old_cache, data_dir=new_data, dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["annto"]["added"], 2)
        self.assertEqual(preview["hengan"]["added"], 2)
        self.assertEqual(preview["driverFix"]["added"], 1)

        res = ledger_migration.import_history_source(old_cache, data_dir=new_data, dry_run=False)
        self.assertTrue(res["ok"])

        # 3) 在全新子进程中以 CONSOLE_DATA_DIR=new_data 启动并校验：
        #    - 程序与数据彻底分离；
        #    - CP77001 和 P88001 必须判定为「已发送」，不会变成未发送！
        check_code = """
import json, os, sys
sys.path.insert(0, %r)
import runtime_env, server
assert os.path.normcase(runtime_env.DATA_DIR) == os.path.normcase(%r), runtime_env.DATA_DIR
assert os.path.normcase(server.CACHE_DIR).startswith(os.path.normcase(%r))
st = {
    "summaryRows": [{
        "日期": "2026-12-24 18:00", "服务平台": "合肥基干中心", "车牌号": "皖A77001",
        "司机名字": "测试甲", "电话": "99999999999", "台数": 10, "体积": 20.0, "毛重": 5.0,
        "cp单号": "CP77001", "收货地址": "安徽省合肥市测试路1号", "_trip": 0, "_whNames": [],
    }],
    "detailRows": [],
}
server.annotate_rows(st)
assert st["summaryRows"][0]["_sent"] is True, st["summaryRows"][0]
assert st["defaultKeys"] == [], st["defaultKeys"]
hg_hist = server.HENGAN_CONSOLE.load_history()
assert "C|P88001" in hg_hist["rows"], hg_hist
print("MIGRATION_VERIFIED_OK")
""" % (APP, new_data, new_data)
        env = dict(os.environ, CONSOLE_DATA_DIR=new_data, PYTHONIOENCODING="utf-8")
        env.pop("CONSOLE_LIVE", None)
        p = subprocess.run([sys.executable, "-c", check_code], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("MIGRATION_VERIFIED_OK", p.stdout)

    def test_export_bundle_excludes_secrets_and_roundtrips_to_machine_c(self):
        # 1) 电脑 B 目录里故意放进敏感文件（cookies.json、accounts.json、config.json 密钥）
        data_b = os.path.join(self.work, "machine_b")
        os.makedirs(os.path.join(data_b, ".cache"), exist_ok=True)
        with open(os.path.join(data_b, "cookies.json"), "w", encoding="utf-8") as f:
            f.write('{"cookie": "SECRET_COOKIE_SHOULD_NOT_EXPORT"}')
        with open(os.path.join(data_b, "accounts.json"), "w", encoding="utf-8") as f:
            f.write('{"token": "SECRET_TOKEN"}')
        with open(os.path.join(data_b, "config.json"), "w", encoding="utf-8") as f:
            f.write('{"wecom": {"note": "local-only-config"}}')

        db_b = ledger_db.LedgerDB(os.path.join(data_b, ".cache"))
        db_b.save_namespace("annto", {"P|CP55001": {"sentAt": "2026-12-25 08:00:00", "plate": "皖B55001"}},
                            mirror_json_path=os.path.join(data_b, ".cache", "sent_history.json"),
                            mirror_root_key="vehicles")
        db_b.save_namespace("konka", {"konka|K55001": {"sentAt": "2026-12-25 09:00:00", "plate": "皖M55001"}},
                            mirror_json_path=os.path.join(data_b, ".cache", "konka", "sent_history.json"),
                            mirror_root_key="rows")
        db_b.save_custom_rule({"name": "迁移测试仓", "city": "合肥", "any_kw": "迁移路88号"})

        # 2) 打包迁移 zip，校验绝不包含任何凭证文件
        zip_path = os.path.join(self.work, "bundle.zip")
        exp = ledger_migration.export_migration_bundle(data_dir=data_b, out_path=zip_path)
        self.assertTrue(exp["ok"])
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("ledger.db", names)
            self.assertIn("sent_history.json", names)
            self.assertIn("konka/sent_history.json", names)
            for forbidden in ("cookies.json", "accounts.json", "config.json", "konka_accounts.json"):
                self.assertNotIn(forbidden, names)

        # 3) 导入到全新电脑 C，确认已发记录和自定义规则全部保留
        data_c = os.path.join(self.work, "machine_c")
        imp = ledger_migration.import_history_source(zip_path, data_dir=data_c, dry_run=False)
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["annto"]["added"], 1)
        self.assertEqual(imp["konka"]["added"], 1)
        self.assertEqual(imp["customRules"]["added"], 1)
        db_c = ledger_db.LedgerDB(os.path.join(data_c, ".cache"))
        self.assertIn("P|CP55001", db_c.load_namespace("annto"))
        self.assertIn("konka|K55001", db_c.load_namespace("konka"))
        self.assertEqual(db_c.list_custom_rules()[0]["name"], "迁移测试仓")


if __name__ == "__main__":
    unittest.main()
