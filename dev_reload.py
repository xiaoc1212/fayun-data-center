# -*- coding: utf-8 -*-
"""测试模式轻量热重载启动器（零外部依赖）。

- 仅允许在测试模式下运行；若设置了 CONSOLE_LIVE=1 直接拒绝，防止正式上线时意外重启打断推送。
- 监听项目根目录的 *.py 文件改动：保存后防抖 0.35 秒自动平滑重启 server.py，黑窗保持打开。
- 首次启动按环境决定是否打开浏览器；后续自动重启不重复弹出新标签页，浏览器按 F5 刷新即可。
"""
import datetime
import os
import subprocess
import sys
import time

import runtime_env

APP_DIR = os.path.dirname(os.path.abspath(__file__))
POLL_SEC = 0.6
DEBOUNCE_SEC = 0.35


def ensure_test_mode():
    if runtime_env.is_live():
        raise RuntimeError("正式模式禁止使用热重载，请直接运行 server.py")


def snapshot_py(root=APP_DIR):
    out = {}
    try:
        entries = os.listdir(root)
    except OSError:
        return out
    for name in entries:
        if not name.endswith(".py"):
            continue
        path = os.path.join(root, name)
        try:
            st = os.stat(path)
            if os.path.isfile(path):
                out[name] = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return out


def diff_snapshots(before, after):
    keys = set(before or {}) | set(after or {})
    return sorted(k for k in keys if (before or {}).get(k) != (after or {}).get(k))


def child_env(base_env=None, first=False):
    env = dict(os.environ if base_env is None else base_env)
    env.pop("CONSOLE_LIVE", None)
    env["PYTHONUTF8"] = "1"
    if not first:
        env.pop("OPEN_BROWSER", None)
    return env


def _ts():
    return datetime.datetime.now().strftime("%H:%M:%S")


def _stop_child(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


def _spawn(first):
    cmd = [sys.executable, "-B", os.path.join(APP_DIR, "server.py")]
    return subprocess.Popen(cmd, cwd=APP_DIR, env=child_env(first=first))


def main():
    ensure_test_mode()
    snap = snapshot_py(APP_DIR)
    proc = _spawn(first=True)
    waiting_fix = False
    try:
        while True:
            time.sleep(POLL_SEC)
            now_snap = snapshot_py(APP_DIR)
            changed = diff_snapshots(snap, now_snap)
            if changed:
                time.sleep(DEBOUNCE_SEC)
                now_snap = snapshot_py(APP_DIR)
                changed = diff_snapshots(snap, now_snap) or changed
                snap = now_snap
                print("[%s] [热重载] 检测到代码更新（%s），正在重启服务…" % (_ts(), "、".join(changed[:5])), flush=True)
                _stop_child(proc)
                time.sleep(0.25)
                proc = _spawn(first=False)
                waiting_fix = False
                continue
            code = proc.poll()
            if code is not None and not waiting_fix:
                waiting_fix = True
                print("[%s] [热重载] 服务已退出（code=%s），等待代码保存后自动重启（或关闭窗口结束）…" % (_ts(), code), flush=True)
    except KeyboardInterrupt:
        print("\n[%s] [热重载] 正在停止操作台…" % _ts(), flush=True)
    finally:
        _stop_child(proc)


if __name__ == "__main__":
    main()
