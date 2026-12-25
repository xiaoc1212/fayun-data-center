# -*- coding: utf-8 -*-
"""恒安（恒快发 TMS）多基地账号会话管理 v0.1

背景：恒安是一个基地一个账号，登录后才能调接口。恒安的登录态保存在浏览器
localStorage（wms-prod_token 等），有效期约 7 天，登录需要图形验证码，无法
无人值守自动登录。

本模块做法：
- 每个基地账号使用一个独立的 Chrome 用户目录（profiles/<key>），互不干扰；
- 首次 / 过期时用「有头 Chrome 窗口」打开恒安登录页，由人工登录，脚本自动
  从该窗口读出 token / 租户 / 仓库等信息保存到 accounts.json；
- 保存后不需要常驻浏览器：后台定时用心跳接口验证是否在线、记录过期时间，
  快过期或掉线时在状态里标记提醒，重新跑 login 即可。

用法：
  python hengan_accounts.py add <key> <基地名称> [--port 9331]
  python hengan_accounts.py login <key> [--keep-open]
  python hengan_accounts.py status
  python hengan_accounts.py check [--key <key>]
  python hengan_accounts.py keepalive [--interval 600]
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import runtime_env

runtime_env.add_libs_path()

BASE_DIR = runtime_env.BASE_DIR
DATA_DIR = runtime_env.DATA_DIR
ACCOUNTS_FILE = os.path.join(DATA_DIR, "accounts.json")
PROFILES_DIR = runtime_env.PROFILES_DIR
LOG_FILE = os.path.join(runtime_env.CACHE_DIR, "hengan_accounts.log")
LOCK_FILE = os.path.join(runtime_env.CACHE_DIR, ".accounts.lock")

DISPATCH_URL = "https://hkf.hengan.com/hadc-tenant/transport/dispatch/"
API_PAGE = "https://hkf.hengan.com/api/tms/dispatch/getDispatchPage"
API_ITEMS = "https://hkf.hengan.com/api/tms/dispatch/dispatchItemList"   # 派车单明细（DN 级：实际发货仓 warehouseName、客户、方数）
BASIC_AUTH = "Basic aGFkY190ZW5hbnQ6aGFkY190ZW5hbnRfc2VjcmV0"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

CHROME_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

DEFAULT_BASE_ACCOUNTS = [
    {"key": "shandong", "name": "山东基地", "port": 9336},
    {"key": "shangyu", "name": "上虞基地", "port": 9337},
    {"key": "wuhu", "name": "芜湖基地", "port": 9338},
]

_LOGIN_LOCK = threading.Lock()
_LOGIN = {}  # key -> {"state": waiting/ok/failed, "message": ...}

LS_PREFIX = "wms-prod_"


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = "[%s] %s" % (now_str(), msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line)


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    w = shutil.which("chrome.exe") or shutil.which("msedge.exe")
    return w


def load_accounts():
    data = {"accounts": []}
    if os.path.isfile(ACCOUNTS_FILE):
        try:
            with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f) or {"accounts": []}
        except Exception:
            data = {"accounts": []}
    data.setdefault("accounts", [])
    by_key = {a.get("key"): a for a in data["accounts"] if isinstance(a, dict)}
    for spec in DEFAULT_BASE_ACCOUNTS:
        if spec["key"] not in by_key:
            data["accounts"].append({
                "key": spec["key"], "name": spec["name"], "port": spec["port"],
                "profileDir": os.path.join(PROFILES_DIR, "hengan-" + spec["key"]),
                "note": "", "status": "nologin", "lastMsg": "尚未登录",
            })
        else:
            acc = by_key[spec["key"]]
            acc.setdefault("port", spec["port"])
            if not acc.get("profileDir"):
                acc["profileDir"] = os.path.join(PROFILES_DIR, "hengan-" + spec["key"])
    return data


def public_accounts():
    """返回不含 token 的安全状态列表，供操作台账号管理界面展示。"""
    data = load_accounts()
    out = []
    for a in data.get("accounts") or []:
        k = a.get("key") or ""
        lg = dict(_LOGIN.get(k) or {})
        exp = parse_expire(a.get("expireAt"))
        left_days = round((exp - datetime.datetime.now()).total_seconds() / 86400.0, 2) if exp else None
        out.append({
            "key": k, "name": a.get("name") or k,
            "status": a.get("status") or ("online" if a.get("token") else "nologin"),
            "userName": a.get("userName") or "",
            "tenantName": a.get("tenantName") or "",
            "expireAt": a.get("expireAt") or "",
            "leftDays": left_days,
            "lastOkAt": a.get("lastOkAt") or "",
            "lastCheckAt": a.get("lastCheckAt") or "",
            "lastMsg": a.get("lastMsg") or "",
            "hasToken": bool(a.get("token")),
            "loginState": lg.get("state") or "",
            "loginMessage": lg.get("message") or "",
        })
    return out


def start_login(key, log_fn=lambda m: None, timeout=600):
    """非阻塞打开独立 Edge/Chrome 窗口供人工登录恒安基地账号，登录进入派车单后自动保存会话并关窗。"""
    data = load_accounts()
    acc = find_acc(data, key)
    if not acc:
        raise RuntimeError("没有这个恒安基地账号：%s" % key)
    k = acc["key"]
    with _LOGIN_LOCK:
        if (_LOGIN.get(k) or {}).get("state") == "waiting":
            return "%s的登录窗口已经打开，请在窗口里完成登录" % acc["name"]
        _LOGIN[k] = {"state": "waiting", "message": "请在弹出的窗口里登录恒安【%s】账号（含图形验证码）" % acc["name"]}

    def _worker():
        port = int(acc.get("port") or 9336)
        profile_dir = acc.get("profileDir") or os.path.join(PROFILES_DIR, "hengan-" + k)
        try:
            if not chrome_alive(port):
                launch_chrome(profile_dir, port, DISPATCH_URL, headless=False)
            deadline = time.time() + int(timeout or 600)
            while time.time() < deadline:
                if not chrome_alive(port):
                    _LOGIN[k] = {"state": "failed", "message": "登录窗口已关闭，未检测到有效登录"}
                    log_fn("hengan login %s: failed window closed" % k)
                    return
                cred = read_cred_from_port(port)
                if cred and cred.get("token") and cred.get("userInfo"):
                    latest = load_accounts()
                    target = find_acc(latest, k)
                    if target and apply_cred(target, cred):
                        target["status"] = "online"
                        target["lastOkAt"] = now_str()
                        target["lastCheckAt"] = now_str()
                        target["lastMsg"] = "登录成功"
                        r = check_account(target)
                        save_accounts(latest)
                        try:
                            c = CDP(http_json("http://127.0.0.1:%d/json/version" % port, timeout=3)["webSocketDebuggerUrl"])
                            c.send("Browser.close")
                            c.close()
                        except Exception:
                            pass
                        _LOGIN[k] = {"state": "ok", "message": "登录成功（%s）" % (target.get("userName") or target["name"])}
                        log_fn("hengan login %s: ok %s" % (k, r.get("msg")))
                        return
                time.sleep(2.0)
            _LOGIN[k] = {"state": "failed", "message": "等待登录超时（10 分钟），请重新点击登录"}
            log_fn("hengan login %s: timeout" % k)
        except Exception as exc:
            _LOGIN[k] = {"state": "failed", "message": "登录失败：%s" % exc}
            log_fn("hengan login %s error: %s" % (k, exc))

    threading.Thread(target=_worker, name="HenganLogin-" + k, daemon=True).start()
    return _LOGIN[k]["message"]


def save_accounts(data):
    data["updatedAt"] = now_str()
    tmp = ACCOUNTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ACCOUNTS_FILE)


def find_acc(data, key):
    for a in data["accounts"]:
        if a.get("key") == key or a.get("name") == key:
            return a
    return None


# ---------------- Chrome / CDP ----------------
def http_json(url, timeout=3):
    import requests
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


class CDP(object):
    def __init__(self, ws_url):
        import websocket
        self.ws = websocket.create_connection(
            ws_url, timeout=15, suppress_origin=True,
            header=["Origin: http://127.0.0.1"])
        self._id = 0

    def send(self, method, params=None):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + 15
        while time.time() < deadline:
            raw = self.ws.recv()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("CDP error: %s" % msg["error"])
                return msg.get("result") or {}
        raise TimeoutError("CDP timeout: %s" % method)

    def eval(self, expr):
        r = self.send("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True})
        res = r.get("result") or {}
        if res.get("subtype") == "error":
            return None
        return res.get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def chrome_alive(port):
    try:
        http_json("http://127.0.0.1:%d/json/version" % port, timeout=2)
        return True
    except Exception:
        return False


def page_target(port):
    """返回恒安页面的 target（优先 hkf.hengan.com 的页面）。"""
    try:
        tabs = http_json("http://127.0.0.1:%d/json/list" % port, timeout=3)
    except Exception:
        return None
    cands = [t for t in tabs if t.get("type") == "page"]
    for t in cands:
        if "hkf.hengan.com" in (t.get("url") or ""):
            return t
    for t in cands:
        u = (t.get("url") or "")
        if u.startswith("http") and "chrome" not in u and "edge" not in u:
            return t
    return None


def launch_chrome(profile_dir, port, url, headless=False):
    exe = find_chrome()
    if not exe:
        raise RuntimeError("未找到本机 Chrome/Edge，请安装 Chrome")
    os.makedirs(profile_dir, exist_ok=True)
    args = [
        exe,
        "--user-data-dir=%s" % profile_dir,
        "--remote-debugging-port=%d" % port,
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-extensions",
        "--disable-popup-blocking",
        "--disable-features=Translate,OptimizationHints",
        "--window-size=1280,960",
    ]
    if headless:
        args.append("--headless=new")
    args.append(url)
    log("launch chrome port=%d profile=%s headless=%s" % (port, profile_dir, headless))
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if chrome_alive(port):
            return True
        time.sleep(0.5)
    raise RuntimeError("Chrome 启动超时（端口 %d 未就绪）" % port)


READ_CRED_JS = r"""
(() => {
  const g = k => { try { return JSON.parse(localStorage.getItem('wms-prod_' + k) || 'null'); } catch(e) { return null; } };
  return JSON.stringify({
    href: location.href,
    token: g('token'), refreshToken: g('refreshToken'),
    tenant: g('tenant'), subTenant: g('subTenant'),
    tenantView: g('tenantView'), subTenantView: g('subTenantView'),
    warehouseId: g('defaultWarehouseId'), warehouseCode: g('defaultWarehouseCode'),
    expiration: g('expirationTime'), userInfo: g('userInfo'),
    lastUserId: g('lastUserId')
  });
})()
"""


def read_cred_from_port(port):
    t = page_target(port)
    if not t or not t.get("webSocketDebuggerUrl"):
        return None
    c = CDP(t["webSocketDebuggerUrl"])
    try:
        raw = c.eval(READ_CRED_JS)
    finally:
        c.close()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def parse_expire(s):
    s = str(s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.datetime.strptime(s, fmt)
        except Exception:
            pass
    return None


def apply_cred(acc, cred):
    """把读到的登录凭据写入账号记录；返回是否有效。"""
    token = (cred.get("token") or "").strip()
    if not token or not cred.get("userInfo") or not cred.get("tenant"):
        return False
    if not token.startswith("Bearer "):
        token = "Bearer " + token
    acc["token"] = token
    acc["refreshToken"] = cred.get("refreshToken") or ""
    acc["tenant"] = cred.get("tenant") or acc.get("tenant") or ""
    # 上虞/芜湖账号登录后 localStorage 里租户和仓库为空，需要在顶部手动选租户+仓库；
    # 我们按基地归属把对应租户/仓库保存在账号记录里，重新登录时 localStorage 为空则沿用记录值
    acc["subTenant"] = cred.get("subTenant") or acc.get("subTenant") or ""
    acc["tenantView"] = cred.get("tenantView") or acc.get("tenantView") or ""
    acc["subTenantView"] = cred.get("subTenantView") or acc.get("subTenantView") or ""
    acc["warehouseId"] = cred.get("warehouseId") or acc.get("warehouseId") or ""
    acc["warehouseCode"] = cred.get("warehouseCode") or acc.get("warehouseCode") or ""
    acc["expireAt"] = cred.get("expiration") or ""
    acc["userInfo"] = cred.get("userInfo") or {}
    acc["userName"] = (cred.get("userInfo") or {}).get("name") or ""
    acc["loginAccount"] = (cred.get("userInfo") or {}).get("account") or ""
    acc["credentialAt"] = now_str()
    return True


def api_headers(acc):
    return {
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
        "Priority": "u=1, i",
        "token": acc.get("token") or "",
        "tenant": acc.get("tenant") or "",
        "sub_tenant": acc.get("subTenant") or "",
        "authorization": BASIC_AUTH,
        "Origin": "https://hkf.hengan.com",
        "Referer": DISPATCH_URL,
        "User-Agent": UA,
    }


def query_dispatch_page(acc, size=1, current=1, start=None, end=None):
    import requests
    now = datetime.datetime.now()
    if not start:
        start = (now - datetime.timedelta(days=13)).strftime("%Y-%m-%d 00:00:00")
    if not end:
        end = now.strftime("%Y-%m-%d 23:59:59")
    model = {
        "dispatchNo": "", "handleStatusList": [], "fleetName": "", "vehiclePlateNo": "",
        "driverName": "", "createTimeRange": [start, end],
        "transportCarrierName": "", "dispatchBookStatus": "", "driverPhone": "",
        "transportMode": "", "originPoint": "", "destPoint": "",
        "entrustExistFlag": "", "warehouseId": acc.get("warehouseId") or "",
        "dispatchInertingDisabled": False, "onlyMyArrangement": False,
    }
    body = {"size": size, "current": current, "sort": "id", "order": "descending",
            "model": model, "map": {}, "timeRange": None}
    r = requests.post(API_PAGE, headers=api_headers(acc), data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                      timeout=30)
    try:
        j = r.json()
    except Exception:
        j = {"code": -1, "msg": "HTTP %s 非 JSON" % r.status_code}
    return r.status_code, j


def query_dispatch_items(acc, dispatch_id):
    """只读查询一张派车单的明细（每张派车单下各送货单 DN 级，含实际发货仓 warehouseName 与方数 totalVolume）。"""
    import requests
    r = requests.get(API_ITEMS, params={"id": dispatch_id}, headers=api_headers(acc), timeout=30)
    try:
        j = r.json()
    except Exception:
        j = {"code": -1, "msg": "HTTP %s 非 JSON" % r.status_code}
    return r.status_code, j


UNLOGIN_CODES = {40001, 40002, 40005, 40007, 40008, 400, 401}


def check_account(acc):
    res = {"key": acc.get("key"), "name": acc.get("name"), "ok": False, "status": "offline",
           "checkedAt": now_str(), "msg": "", "total": None, "expireAt": acc.get("expireAt") or "",
           "daysLeft": None}
    if not acc.get("token"):
        res["msg"] = "尚未登录"
        acc["status"] = "nologin"
        acc["lastCheckAt"] = res["checkedAt"]
        acc["lastMsg"] = res["msg"]
        return res
    try:
        status, j = query_dispatch_page(acc, size=1, current=1)
        code = j.get("code")
        if code == 0:
            total = ((j.get("data") or {}).get("total"))
            res.update({"ok": True, "status": "online", "total": total, "msg": "在线"})
            acc["status"] = "online"
            acc["lastOkAt"] = res["checkedAt"]
        else:
            msg = str(j.get("msg") or ("HTTP %s" % status))
            res["msg"] = msg
            if code in UNLOGIN_CODES or "登录" in msg or "token" in msg.lower() or status in (401, 403):
                acc["status"] = "expired"
                res["status"] = "expired"
            else:
                acc["status"] = "error"
                res["status"] = "error"
    except Exception as exc:
        res["msg"] = "请求失败：%s" % exc
        acc["status"] = "error"
    acc["lastCheckAt"] = res["checkedAt"]
    acc["lastMsg"] = res["msg"]
    exp = parse_expire(acc.get("expireAt"))
    if exp:
        left = (exp - datetime.datetime.now()).total_seconds() / 86400.0
        res["daysLeft"] = round(left, 2)
        if acc.get("status") == "online":
            if left <= 0:
                acc["status"] = "expired"
            elif left < 1:
                acc["status"] = "expiring"
    return res


# ---------------- commands ----------------
def cmd_add(args):
    data = load_accounts()
    if find_acc(data, args.key):
        print("账号槽位已存在：%s" % args.key)
        return 1
    used = {int(a.get("port") or 0) for a in data["accounts"]}
    port = args.port or (9331 + len(data["accounts"]))
    while port in used:
        port += 1
    acc = {"key": args.key, "name": args.name, "port": port,
           "profileDir": os.path.join(PROFILES_DIR, args.key), "note": args.note or "",
           "status": "nologin", "addedAt": now_str()}
    data["accounts"].append(acc)
    save_accounts(data)
    print("已添加账号槽位：%s（%s），登录端口 %d。下一步运行：python hengan_accounts.py login %s" % (
        args.name, args.key, port, args.key))
    return 0


def cmd_login(args):
    data = load_accounts()
    acc = find_acc(data, args.key)
    if not acc:
        print("没有这个账号槽位：%s（先用 add 添加）" % args.key)
        return 1
    port = int(acc.get("port") or 9331)
    profile_dir = acc.get("profileDir") or os.path.join(PROFILES_DIR, acc["key"])
    if not chrome_alive(port):
        launch_chrome(profile_dir, port, DISPATCH_URL, headless=False)
    else:
        log("端口 %d 已有 Chrome 在运行，直接读取登录态" % port)
    print("=" * 60)
    print("请在弹出的 Chrome 窗口里登录【%s】（%s），验证码也在该窗口输入。" % (acc["name"], acc["key"]))
    print("登录成功进入「派车单管理」页面后无需关闭窗口，脚本会自动检测并保存会话…")
    print("=" * 60)
    deadline = time.time() + (args.timeout or 600)
    saved = False
    last_note = 0
    while time.time() < deadline:
        cred = read_cred_from_port(port)
        if cred and cred.get("token") and cred.get("userInfo"):
            if apply_cred(acc, cred):
                acc["status"] = "online"
                acc["lastOkAt"] = now_str()
                acc["lastCheckAt"] = now_str()
                acc["lastMsg"] = "登录成功"
                save_accounts(data)
                saved = True
                break
        if time.time() - last_note > 15:
            last_note = time.time()
            print("等待登录中…（%s）" % now_str())
        time.sleep(2)
    if not saved:
        print("等待登录超时，未检测到有效登录态。可重新运行 login。")
        return 2
    print("会话已保存：%s  %s  到期：%s" % (acc["name"], acc.get("userName"), acc.get("expireAt")))
    r = check_account(acc)
    save_accounts(data)
    print("在线校验：%s（总行数 %s） %s" % (r["status"], r["total"], r["msg"]))
    if not args.keep_open:
        # 登录窗口已无用，关闭释放内存；profile 保留，过期后可直接复用
        try:
            c = CDP(http_json("http://127.0.0.1:%d/json/version" % port, timeout=3)["webSocketDebuggerUrl"])
            c.send("Browser.close")
            c.close()
        except Exception:
            pass
    return 0


def cmd_status(args):
    data = load_accounts()
    if not data["accounts"]:
        print("还没有账号，先 add + login")
        return 0
    print("%-10s %-12s %-8s %-8s %-20s %-10s %s" % ("key", "基地", "状态", "用户", "到期", "剩余天", "端口"))
    for a in data["accounts"]:
        exp = parse_expire(a.get("expireAt"))
        left = "%.1f" % ((exp - datetime.datetime.now()).total_seconds() / 86400.0) if exp else "-"
        print("%-10s %-12s %-8s %-8s %-20s %-10s %s" % (
            a.get("key"), a.get("name"), a.get("status"), a.get("userName") or "-",
            a.get("expireAt") or "-", left, a.get("port")))
        if a.get("lastMsg"):
            print("   最近：%s  %s" % (a.get("lastCheckAt") or "", a.get("lastMsg")))
    return 0


def cmd_check(args):
    data = load_accounts()
    accs = data["accounts"]
    if args.key:
        accs = [a for a in accs if a.get("key") == args.key or a.get("name") == args.key]
    if not accs:
        print("没有匹配的账号")
        return 1
    all_ok = True
    for a in accs:
        r = check_account(a)
        print("[%s] %s：%s%s（剩余 %s 天）%s" % (
            r["checkedAt"], r["name"], r["status"],
            "，总行数 %s" % r["total"] if r["total"] is not None else "",
            r["daysLeft"], "" if r["ok"] else " - " + r["msg"]))
        if not r["ok"]:
            all_ok = False
    save_accounts(data)
    return 0 if all_ok else 1


def cmd_keepalive(args):
    interval = max(60, int(args.interval or 600))
    log("keepalive start interval=%ss" % interval)
    while True:
        data = load_accounts()
        for a in data["accounts"]:
            if not a.get("token"):
                continue
            r = check_account(a)
            log("keepalive %s %s daysLeft=%s total=%s %s" % (
                a.get("name"), r["status"], r["daysLeft"], r["total"], "" if r["ok"] else r["msg"]))
            if a.get("status") == "expired":
                acc_dir = a.get("profileDir") or os.path.join(PROFILES_DIR, a.get("key") or "")
                # 过期不自动登录（需要验证码），只记录，等人工 login 刷新
                log("NEED_LOGIN %s（%s）请重新执行 login 刷新会话" % (a.get("name"), a.get("key")))
        save_accounts(data)
        time.sleep(interval)


def main():
    p = argparse.ArgumentParser(description="恒安多基地账号会话管理")
    sub = p.add_subparsers(dest="cmd")

    pa = sub.add_parser("add", help="添加基地账号槽位")
    pa.add_argument("key")
    pa.add_argument("name")
    pa.add_argument("--port", type=int, default=0)
    pa.add_argument("--note", default="")
    pa.set_defaults(func=cmd_add)

    pl = sub.add_parser("login", help="打开登录窗口，人工登录后保存会话")
    pl.add_argument("key")
    pl.add_argument("--timeout", type=int, default=600)
    pl.add_argument("--keep-open", action="store_true")
    pl.set_defaults(func=cmd_login)

    ps = sub.add_parser("status", help="查看各基地账号状态")
    ps.set_defaults(func=cmd_status)

    pc = sub.add_parser("check", help="校验各基地账号是否在线")
    pc.add_argument("--key", default="")
    pc.set_defaults(func=cmd_check)

    pk = sub.add_parser("keepalive", help="后台定时校验会话")
    pk.add_argument("--interval", type=int, default=600)
    pk.set_defaults(func=cmd_keepalive)

    args = p.parse_args()
    if not getattr(args, "func", None):
        p.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
