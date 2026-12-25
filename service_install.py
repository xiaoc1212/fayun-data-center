# -*- coding: utf-8 -*-
"""注册 / 卸载「发运数据操作台」Windows 计划任务（当前用户，无需管理员权限）。

- 发运数据操作台：用户登录时自动后台启动服务
- 发运数据操作台-守护：每 5 分钟检查一次，服务意外退出时自动拉起
"""
import os
import subprocess
import sys

import runtime_env

BASE = os.path.dirname(os.path.abspath(__file__))
TASK_MAIN = "发运数据操作台"
TASK_GUARD = "发运数据操作台-守护"


def pythonw():
    exe = sys.executable
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.exists(cand) else exe


def run(args):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="gbk", errors="replace")
        out = ((p.stdout or "") + " " + (p.stderr or "")).strip()
        return p.returncode, out
    except Exception as exc:
        return 1, str(exc)


def install():
    if not runtime_env.is_live():
        print("当前是测试模式，不安装开机自启。")
        return 1
    pyw = pythonw()
    server_tr = '"%s" "%s"' % (pyw, os.path.join(BASE, "server.py"))
    guard_tr = '"%s" "%s"' % (pyw, os.path.join(BASE, "guardian.py"))
    steps = [
        ("登录自启", ["schtasks", "/Create", "/TN", TASK_MAIN, "/TR", server_tr, "/SC", "ONLOGON", "/RL", "LIMITED", "/F"]),
        ("每5分钟守护", ["schtasks", "/Create", "/TN", TASK_GUARD, "/TR", guard_tr, "/SC", "MINUTE", "/MO", "5", "/RL", "LIMITED", "/F"]),
    ]
    ok_all = True
    for label, cmd in steps:
        code, out = run(cmd)
        print("[%s] %s -> %s" % ("OK" if code == 0 else "FAIL", label, out))
        ok_all = ok_all and code == 0
    if ok_all:
        print("已安装完成：登录后操作台会自动在后台运行，并每 5 分钟检查服务是否在线。")
    return 0 if ok_all else 1


def uninstall():
    ok_all = True
    for name in (TASK_MAIN, TASK_GUARD):
        code, out = run(["schtasks", "/Delete", "/TN", name, "/F"])
        print("[%s] 删除 %s -> %s" % ("OK" if code == 0 else "FAIL", name, out))
        ok_all = ok_all and code == 0
    if ok_all:
        print("已卸载计划任务。")
    return 0 if ok_all else 1


if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "install").lower()
    if action == "uninstall":
        sys.exit(uninstall())
    sys.exit(install())
