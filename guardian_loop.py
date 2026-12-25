# -*- coding: utf-8 -*-
"""常驻守护进程：随登录自启，常驻后台，每 8 秒检查一次本地服务端口。

- 服务未监听（进程退出、被结束、崩溃）时自动用 pythonw 后台重新拉起 server.py；
- 单实例锁避免重复运行多个守护进程；
- 服务本身单实例锁 + 端口探测保证不会重复启动多个操作台。
"""
import json
import os
import socket
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, ".cache")
LOG = os.path.join(CACHE, "guardian.log")
LOCK = os.path.join(CACHE, "guardian.lock")
HEARTBEAT = os.path.join(CACHE, "guardian_heartbeat.json")
CHECK_INTERVAL = 8


def log(msg):
    try:
        os.makedirs(CACHE, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def beat():
    try:
        os.makedirs(CACHE, exist_ok=True)
        with open(HEARTBEAT, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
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


def acquire_lock():
    try:
        import msvcrt
    except Exception:
        return True
    try:
        os.makedirs(CACHE, exist_ok=True)
        f = open(LOCK, "a+b")
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except Exception:
        return None


def launch_server(exe, port):
    flags = 0x08000000  # CREATE_NO_WINDOW
    if os.name == "nt":
        flags |= 0x00000008  # DETACHED_PROCESS
    subprocess.Popen(
        [exe, os.path.join(BASE, "server.py")],
        cwd=BASE,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    log("server not running on port %d, restarted with %s" % (port, exe))


def main():
    lock = acquire_lock()
    if lock is None:
        return 0  # 已有守护进程在运行
    port = read_port()
    exe = find_pythonw()
    log("guardian loop started pid=%s port=%d interval=%ds" % (os.getpid(), port, CHECK_INTERVAL))
    beat()
    while True:
        try:
            beat()
            if not is_up(port):
                launch_server(exe, port)
                # 给新进程几秒绑定端口，避免连续重复拉起
                time.sleep(5)
        except Exception as exc:
            log("guardian error: %s" % exc)
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        import traceback
        log("guardian crashed: %s" % traceback.format_exc())
        raise
