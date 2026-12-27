# -*- coding: utf-8 -*-
"""测试模式代码热重载监视器测试：只监听根目录 .py、绝不放行正式模式、二次重启不重复弹浏览器。"""
import os
import tempfile
import unittest
from unittest import mock

import sandbox  # noqa: F401
import dev_reload as DR


class DevReloadTests(unittest.TestCase):
    def test_snapshot_only_watches_root_py_files(self):
        def put(path, text):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

        with tempfile.TemporaryDirectory() as tmp:
            put(os.path.join(tmp, "server.py"), "x = 1\n")
            put(os.path.join(tmp, "notes.txt"), "ignore\n")
            os.makedirs(os.path.join(tmp, "tests"))
            put(os.path.join(tmp, "tests", "t.py"), "y = 2\n")
            snap1 = DR.snapshot_py(tmp)
            self.assertEqual(sorted(snap1.keys()), ["server.py"])

            put(os.path.join(tmp, "server.py"), "x = 12345\n")
            put(os.path.join(tmp, "extra.py"), "z = 3\n")
            snap2 = DR.snapshot_py(tmp)
            self.assertEqual(DR.diff_snapshots(snap1, snap2), ["extra.py", "server.py"])

    def test_child_env_always_locks_test_mode_and_only_opens_browser_once(self):
        base = {"CONSOLE_LIVE": "1", "OPEN_BROWSER": "1", "PATH": "x"}
        e1 = DR.child_env(base, first=True)
        self.assertNotIn("CONSOLE_LIVE", e1)
        self.assertEqual(e1.get("OPEN_BROWSER"), "1")
        e2 = DR.child_env(base, first=False)
        self.assertNotIn("CONSOLE_LIVE", e2)
        self.assertNotIn("OPEN_BROWSER", e2)

    def test_live_mode_refuses_hot_reloader(self):
        with mock.patch.dict(os.environ, {"CONSOLE_LIVE": "1"}):
            with self.assertRaisesRegex(RuntimeError, "正式模式"):
                DR.ensure_test_mode()


if __name__ == "__main__":
    unittest.main()
