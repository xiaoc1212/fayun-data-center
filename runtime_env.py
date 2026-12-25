# -*- coding: utf-8 -*-
"""运行环境：程序目录与数据目录分离、依赖目录、默认导出目录、测试/正式模式开关。

所有与「这台电脑」有关的位置都从这里取，业务代码里不写死任何人的本机路径：
- BASE_DIR：程序代码所在目录；
- DATA_DIR：运行数据目录（.cache、profiles、config.json、cookies*.json、accounts.json、导出/），
  默认等于 BASE_DIR；设置环境变量 CONSOLE_DATA_DIR 即可把数据目录与程序彻底分开，升级覆盖程序不丢数据。

正式模式必须在启动前显式设置环境变量 CONSOLE_LIVE=1。没有设置时一律是测试模式：
- 不连接企业微信机器人，不调用群机器人 Webhook；
- 不运行安得、恒安的定时推送；
- 不自动拉起守护进程。
页面上的开关和 config.json 都不能解除测试模式。
"""
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.environ.get("CONSOLE_DATA_DIR") or BASE_DIR)
CACHE_DIR = os.path.join(DATA_DIR, ".cache")
PROFILES_DIR = os.path.join(DATA_DIR, "profiles")
LIBS_DIR = os.environ.get("CONSOLE_PYLIBS") or os.path.join(BASE_DIR, "pylibs")
EXPORT_DIR = os.environ.get("CONSOLE_EXPORT_DIR") or os.path.join(DATA_DIR, "导出")
HENGAN_EXPORT_DIR = os.path.join(EXPORT_DIR, "恒安")

TEST_MODE_MESSAGE = "测试模式：真实发送已锁定，没有向企业微信发送任何内容"


def data_path(*parts):
    return os.path.join(DATA_DIR, *parts)


def is_live():
    return os.environ.get("CONSOLE_LIVE") == "1"


def add_libs_path():
    if os.path.isdir(LIBS_DIR) and LIBS_DIR not in sys.path:
        sys.path.insert(0, LIBS_DIR)
