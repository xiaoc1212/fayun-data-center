# -*- coding: utf-8 -*-
"""前端纯计算（筛选、计数、勾选、整行点击）与脚本语法。电脑上没有 node 时跳过，不影响其他测试。"""
import os
import re
import shutil
import subprocess
import unittest

import sandbox

NODE = shutil.which("node")
STATIC = os.path.join(sandbox.APP, "static")


def run(*args):
    return subprocess.run([NODE] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace")


class ViewModel(unittest.TestCase):
    @unittest.skipUnless(NODE, "没有安装 node")
    def test_view_model(self):
        p = run(os.path.join(sandbox.APP, "tests", "view_model.test.js"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    @unittest.skipUnless(NODE, "没有安装 node")
    def test_scripts_have_no_syntax_errors(self):
        for name in sorted(os.listdir(STATIC)):
            if name.endswith(".js"):
                p = run("--check", os.path.join(STATIC, name))
                self.assertEqual(p.returncode, 0, name + "\n" + p.stderr)

    def test_page_loads_every_script_in_order(self):
        with open(os.path.join(sandbox.APP, "index.html"), encoding="utf-8") as f:
            loaded = re.findall(r'src="/static/([\w.]+)"', f.read())
        self.assertCountEqual(loaded, [n for n in os.listdir(STATIC) if n.endswith(".js")])
        self.assertEqual((loaded[0], loaded[-1]), ("view_model.js", "workbench.js"))


if __name__ == "__main__":
    unittest.main()
