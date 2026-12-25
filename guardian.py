# -*- coding: utf-8 -*-
"""守护进程：由计划任务每 5 分钟调用一次；若操作台服务未监听端口，则后台拉起。"""
import json
import os
import socket
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, ".cache", "guardian.log")


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def read_port():
    try:
        with open(os.path.join(BASE, "config.json"), "r", encoding="utf-8") as f:
            return int(json.load(f).get("port") or 8765)
    except Exception:
        return 8765


def is_up(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5):
            return True
    except Exception:
        return False


def find_pythonw():
    exe = sys.executable or "python"
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.exists(cand) else exe


def main():
    port = read_port()
    if is_up(port):
        return 0
    exe = find_pythonw()
    flags = 0
    if os.name == "nt":
        flags = 0x08000000  # CREATE_NO_WINDOW
    try:
        subprocess.Popen([exe, os.path.join(BASE, "server.py")], cwd=BASE,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
        log("server not running on port %d, restarted with %s" % (port, exe))
    except Exception as exc:
        log("restart failed: %s" % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
