# -*- coding: utf-8 -*-
"""测试不依赖、也不改动本机的配置和运行数据。"""
import os
import subprocess
import sys
import unittest

import sandbox  # noqa: F401  必须先于程序模块
import runtime_env
import server
import workbench_api


class Isolation(unittest.TestCase):
    def test_data_lives_outside_the_program(self):
        self.assertEqual(runtime_env.DATA_DIR, os.path.abspath(sandbox.DATA_DIR))
        for path in (server.CONFIG_PATH, server.CACHE_DIR, server.HENGAN_CONSOLE.STATE_PATH,
                     runtime_env.PROFILES_DIR, runtime_env.EXPORT_DIR):
            self.assertTrue(os.path.abspath(path).startswith(os.path.abspath(sandbox.DATA_DIR) + os.sep), path)

    def test_config_comes_from_the_example(self):
        self.assertEqual(server.excel_only_sites(), ["佛山基干中心"])
        self.assertEqual(server.driver_plate_sites(), ["芜湖清水基干中心"])
        self.assertFalse(runtime_env.is_live())

    def test_open_path_rejects_outside_dirs_on_any_system(self):
        code, resp = workbench_api.open_local_path(server, {"path": os.path.abspath(os.sep)})
        self.assertEqual(code, 403, resp)

    def test_demo_server_refuses_the_real_port(self):
        demo = os.path.join(sandbox.APP, "tests", "demo_server.py")
        p = subprocess.run([sys.executable, demo, "--port", "8765"], capture_output=True, timeout=60)
        self.assertNotEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()
