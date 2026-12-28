# -*- coding: utf-8 -*-
"""测试模式发送锁，以及仓库里不能出现的内容。"""
import asyncio
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import sandbox  # noqa: E402,F401  必须先于程序模块
import runtime_env  # noqa: E402
import wecom_bot  # noqa: E402

WEBHOOK = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=fake"


class SendLock(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        os.environ.pop("CONSOLE_LIVE", None)
        self.addCleanup(self.env.stop)

    def test_only_exact_value_unlocks(self):
        for v in ("", "0", "true", "yes", " 1"):
            with mock.patch.dict(os.environ, CONSOLE_LIVE=v):
                self.assertFalse(runtime_env.is_live(), v)
        with mock.patch.dict(os.environ, CONSOLE_LIVE="1"):
            self.assertTrue(runtime_env.is_live())

    def test_webhook_blocked_before_network(self):
        with mock.patch.object(wecom_bot, "requests") as req:
            for call in (lambda: wecom_bot.webhook_send_markdown(WEBHOOK, "x"),
                         lambda: wecom_bot.webhook_send_file(WEBHOOK, __file__)):
                with self.assertRaisesRegex(wecom_bot.WeComError, "测试模式"):
                    call()
            req.post.assert_not_called()

    def test_bot_never_connects_or_sends(self):
        bot = wecom_bot.WeComBot("id", "secret")
        bot._ws, bot._authed = mock.AsyncMock(), True
        with mock.patch.object(wecom_bot, "websockets") as ws:
            for coro in (bot.run(), bot.send_markdown("c", "x"), bot.reply_markdown("r", "x"),
                         bot.send_file("c", "m"), bot.reply_file("r", "m")):
                with self.assertRaisesRegex(wecom_bot.WeComError, "测试模式"):
                    asyncio.run(coro)
            ws.connect.assert_not_called()
        bot._ws.send.assert_not_called()

    def test_service_ignores_configured_bot(self):
        svc = wecom_bot.WeComService(lambda: {"botId": "id", "secret": "secret"})
        with mock.patch.object(wecom_bot, "websockets", mock.Mock()), mock.patch.object(wecom_bot, "WeComBot") as bot:
            async def briefly():
                task = asyncio.create_task(svc._main())
                await asyncio.sleep(0.05)
                task.cancel()
            asyncio.run(briefly())
            bot.assert_not_called()
        self.assertEqual(svc.status()["state"], "test")

    def test_schedulers_exit_in_test_mode(self):
        """定时推送、守护、安得凭据保活在测试模式下立即返回；没锁住的话子进程会一直跑到超时。"""
        code = ("import server as S; S.scheduler_loop(); S.HENGAN_CONSOLE.scheduler_loop(); S.guardian_watch_loop();"
                "S.ANNTO = None; S.cookie_keeper_loop(); print('returned')")
        import shutil
        import tempfile
        work = tempfile.mkdtemp(prefix="console-lock-")
        self.addCleanup(shutil.rmtree, work, True)
        for n in os.listdir(APP):
            if n.endswith(".py"):
                shutil.copy(os.path.join(APP, n), work)
        p = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertIn("returned", p.stdout, p.stderr[-1000:])


class RepoContent(unittest.TestCase):
    RULES = {
        "手机号": re.compile(r"(?<![\d.])1[3-9]\d{9}(?!\d)"),
        "同事电脑的路径": re.compile(r"workbuddy-downloads|[Uu]sers[\\/]+86133|彼氪源数据"),
        "企业微信群机器人密钥": re.compile(r"webhook/send\?key=[0-9a-f]{8}-"),
        "企业微信密钥已填写": re.compile(r'"(?:secret|botId|chatId)"\s*:\s*"[^"•]{8,}"'),
    }
    SKIP_DIRS = {".git", ".cache", ".venv", "__pycache__", "pylibs", "导出", "profiles", "node_modules", ".vite"}
    LOCAL_ONLY = {"config.json", "accounts.json"}

    def test_no_private_content(self):
        found = []
        for root, dirs, files in os.walk(APP):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
            for n in files:
                path = os.path.join(root, n)
                if n in self.LOCAL_ONLY or n.startswith("cookies") or n.endswith(".log") or path == os.path.abspath(__file__):
                    continue
                with open(path, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
                for label, rx in self.RULES.items():
                    for m in rx.finditer(text):
                        found.append("%s 第 %d 行：%s" % (os.path.relpath(path, APP), text.count("\n", 0, m.start()) + 1, label))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
