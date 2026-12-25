# -*- coding: utf-8 -*-
"""业务口径对照测试：同一输入下，消息、去重记录和 Excel 必须与 v3.79 完全一致。

golden/v3.79.json 由原始 v3.79 程序跑同一套输入得到。业务规则有意改动时，
先由业务确认新口径，再重新生成对应内容，不能为了让测试通过而直接覆盖。
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)


def run_current():
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "run_scenarios.py"), APP, out],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        if p.returncode:
            raise RuntimeError(p.stderr[-3000:])
        with open(out, encoding="utf-8") as f:
            return json.load(f)
    finally:
        os.remove(out)


def flatten(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from flatten(v, path + "/" + str(k))
    elif isinstance(value, list):
        yield path + "/数量", len(value)
        for i, v in enumerate(value):
            yield from flatten(v, "%s/%d" % (path, i))
    else:
        yield path, value


class Baseline(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.now = run_current()
        with open(os.path.join(HERE, "golden", "v3.79.json"), encoding="utf-8") as f:
            cls.old = json.load(f)
        cls.annto = {s["步骤"]: s for s in cls.now["安得"]["步骤"]}
        cls.hengan = {s["步骤"]: s for s in cls.now["恒安"]["步骤"]}

    def same(self, key):
        old, now = dict(flatten(self.old[key])), dict(flatten(self.now[key]))
        diff = ["%s\n  v3.79：%r\n  现在：%r" % (k, old.get(k, "（无）"), now.get(k, "（无）"))
                for k in list(old) + [k for k in now if k not in old] if old.get(k, "（无）") != now.get(k, "（无）")]
        self.assertFalse(diff, "\n共 %d 处与 v3.79 不同：\n%s" % (len(diff), "\n".join(diff[:20])))

    def message(self, step, cp, source=None):
        found = [m for _, m in (source or self.annto)[step]["群消息"] if cp in m]
        self.assertEqual(len(found), 1, "%s 应该恰好在一条消息里" % cp)
        return found[0]

    def groups_with_receipt(self, step):
        return sorted(c for c, m in self.annto[step]["群消息"] if m.startswith("无新发货信息"))

    # ---- 与 v3.79 逐项对照 ----
    def test_same_as_v379_dest_names(self):
        self.same("仓库简称")

    def test_same_as_v379_annto(self):
        self.same("安得")

    def test_same_as_v379_hengan(self):
        self.same("恒安")

    def test_no_internal_errors(self):
        self.assertEqual(self.now["运行中报错"], [])

    # ---- 不能回退的业务口径，逐条写明 ----
    def test_wuhu_driver_merge_two_plates(self):
        """芜湖清水：同司机合并一条；抬头是装货真实车牌，括号内是订单当前车牌。"""
        m = self.message("首轮推送", "CP0001")
        self.assertEqual(m.split("\n")[2:4], ["皖N00001", "测试甲"])
        self.assertIn("宜春安得 空调 227.7392方（在途车牌：1号 鲁Q00002；2号 皖N00001）", m)
        self.assertIn("宜春菜鸟 厨热 6.5198方", m)
        self.assertIn("合计 291.9429方", m)
        self.assertIn("CP0002", m)
        self.assertIn("CP0003", m)

    def test_plate_change_reposts_once_wuhu_only(self):
        """改车牌后芜湖补发一次；再改不再发；其他基地改车牌不补发。"""
        texts = [m for _, m in self.annto["改车牌"]["群消息"] if not m.startswith("无新")]
        self.assertEqual(len(texts), 1)
        self.assertIn("CP0001", texts[0])
        self.assertEqual(self.annto["再次改车牌"]["结果"]["sent"], 0)

    def test_dedupe_by_cp(self):
        self.assertEqual(self.annto["无变化再推"]["结果"]["sent"], 0)
        m = self.message("同车新增一单", "CP0063")
        self.assertNotIn("CP0062", m)

    def test_hold_until_all_loaded(self):
        """同车或同司机还有没装车的单：整批扣留，装齐后合并发一条。"""
        first = "\n".join(m for _, m in self.annto["首轮推送"]["群消息"] if not m.startswith("无新"))
        for cp in ("CP0011", "CP0012", "CP0041", "CP0042"):
            self.assertNotIn(cp, first)
        self.assertIn("CP0012", self.message("扣留的单已装车", "CP0011"))
        self.assertIn("CP0042", self.message("扣留的单已装车", "CP0041"))

    def test_foshan_excel_only(self):
        for s in self.annto.values():
            self.assertFalse([m for _, m in s["群消息"] if "CP0051" in m])
            self.assertFalse([r for r in s.get("行", []) if "CP0051" in r["cp单号"]])
        rows = self.annto["首轮推送"]["Excel"][0]["内容"]["按车汇总"]
        self.assertTrue([r for r in rows if "CP0051" in r])

    def test_no_other_category_word(self):
        m = self.message("首轮推送", "CP0021")
        self.assertIn("孝感RDC 157.208方", m)
        self.assertIn("孝感电商仓 60.484方", m)
        self.assertNotIn("其他", m)

    def test_warehouse_names(self):
        self.assertIn("潍坊中心仓 冰箱 118.1578方", self.message("首轮推送", "CP0031"))
        m = self.message("首轮推送", "CP0071")
        self.assertIn("德州京东小件 空调 150.5262方", m)
        self.assertIn("济南菜鸟 厨热 19.9973方", m)

    def test_receipts_to_all_bound_groups(self):
        everyone = ["chat-hengan", "chat-wuhan", "chat-wuhu", "chat-wuxi"]
        self.assertEqual(self.groups_with_receipt("无变化再推"), everyone)
        self.assertEqual(self.groups_with_receipt("首轮推送"), ["chat-hengan", "chat-wuhan"])

    def test_hengan_actual_loaded_volume(self):
        """恒安：回填了实装量就用实装量，按开单占比分到各客户；没回填的用开单量。"""
        m = self.message("14点批次", "P0001", self.hengan)
        self.assertIn("合肥成品仓 110方", m)
        self.assertIn("湖里电商成品仓（合肥） 40方", m)
        self.assertIn("合计 150方", m)

    def test_hengan_gates(self):
        """14 点前不发；已装车未发车不发；其他承运商和已取消的单不出现。"""
        self.assertEqual(self.hengan["10点_未到时间"]["结果"]["sent"], 0)
        everything = json.dumps(self.now["恒安"], ensure_ascii=False)
        self.assertNotIn("P0003", everything)
        self.assertNotIn("P0004", everything)
        self.assertFalse([m for _, m in self.hengan["14点批次"]["群消息"] if "P0011" in m])
        self.message("22点批次", "P0011", self.hengan)


if __name__ == "__main__":
    unittest.main()
