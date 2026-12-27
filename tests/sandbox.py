# -*- coding: utf-8 -*-
"""让测试自带配置：导入任何程序模块之前，先把数据目录指到临时目录。

配置取自仓库里的 config.example.json，所以在没有 config.json 的新目录、新电脑上结果一致，
也不会读写本机真实的 config.json、.cache、Cookie、浏览器目录和导出文件。
每个测试文件都要在导入程序模块之前先 import sandbox。
"""
import atexit
import os
import shutil
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = tempfile.mkdtemp(prefix="console-tests-")
atexit.register(shutil.rmtree, DATA_DIR, True)

os.environ["CONSOLE_DATA_DIR"] = DATA_DIR
for name in ("CONSOLE_LIVE", "CONSOLE_EXPORT_DIR"):
    os.environ.pop(name, None)
os.makedirs(os.path.join(DATA_DIR, ".cache"))
shutil.copy(os.path.join(APP, "config.example.json"), os.path.join(DATA_DIR, "config.json"))
if APP not in sys.path:
    sys.path.insert(0, APP)
