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
import socket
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
EMPTY_TENANTS = {"", "0000", "MDAwMA=="}


def is_empty_tenant(t):
    return str(t or "").strip() in EMPTY_TENANTS


def effective_base_tenant(obj):
    """提取真实基地租户编码：通过「恒安集团管理端」登录再切换基地时，tenant 保持 MDAwMA==（0000），
    真实基地写在 subTenant（如安徽/芜湖基地 MDA5OQ==）；直登基地时写在 tenant。"""
    if not isinstance(obj, dict):
        return ""
    st = str(obj.get("subTenant") or "").strip()
    if not is_empty_tenant(st):
        return st
    t = str(obj.get("tenant") or "").strip()
    if not is_empty_tenant(t):
        return t
    return ""


def has_valid_base_tenant(obj):
    return bool(effective_base_tenant(obj))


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
        raw_st = a.get("status") or ("online" if a.get("token") else "nologin")
        last_msg = a.get("lastMsg") or ""
        if a.get("token") and not has_valid_base_tenant(a):
            raw_st = "expired"
            last_msg = "未选定基地租户（当前为默认 0000），请点重新登录并在左上角选择对应基地（如山东/上虞/安徽基地）"
        out.append({
            "key": k, "name": a.get("name") or k,
            "status": raw_st,
            "userName": a.get("userName") or "",
            "loginAccount": a.get("loginAccount") or "",
            "tenant": a.get("tenant") or "",
            "tenantName": a.get("tenantName") or "",
            "expireAt": a.get("expireAt") or "",
            "leftDays": left_days,
            "lastOkAt": a.get("lastOkAt") or "",
            "lastCheckAt": a.get("lastCheckAt") or "",
            "lastMsg": last_msg,
            "hasToken": bool(a.get("token")),
            "loginState": lg.get("state") or "",
            "loginMessage": lg.get("message") or "",
        })
    return out


def clear_profile_session(profile_dir):
    """仅清理单个独立浏览器目录内的登录 Cookie/LocalStorage，不影响其他基地槽位。"""
    if not profile_dir:
        return
    try:
        base = os.path.abspath(PROFILES_DIR)
        target = os.path.abspath(profile_dir)
        if not (target == base or target.startswith(base + os.sep)):
            return
    except Exception:
        return
    default_dir = os.path.join(target, "Default")
    for rel in (
        os.path.join("Network", "Cookies"),
        os.path.join("Network", "Cookies-journal"),
        "Cookies",
        "Cookies-journal",
        "Local Storage",
        "Session Storage",
        "Sessions",
    ):
        p = os.path.join(default_dir, rel)
        try:
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.isfile(p):
                os.remove(p)
        except Exception:
            pass


def start_login(key, log_fn=lambda m: None, timeout=600, fresh=False):
    """非阻塞打开独立 Edge/Chrome 窗口供人工登录恒安基地账号，登录进入派车单后自动保存会话并关窗。
    fresh=True 时先清理该槽位自身的浏览器缓存，便于换号登录。"""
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
        pref_port = int(acc.get("port") or 9336)
        profile_dir = acc.get("profileDir") or os.path.join(PROFILES_DIR, "hengan-" + k)
        if fresh:
            if chrome_alive(pref_port):
                try:
                    base = cdp_base_url(pref_port, timeout=2)
                    if base:
                        c = CDP(http_json(base + "/json/version", timeout=2)["webSocketDebuggerUrl"])
                        c.send("Browser.close")
                        c.close()
                except Exception:
                    pass
                time.sleep(0.9)
            clear_profile_session(profile_dir)
            reused = False
        else:
            reused = chrome_alive(pref_port)
        port = pref_port if reused else pick_free_port(pref_port)
        try:
            if not reused:
                launch_chrome(profile_dir, port, DISPATCH_URL, headless=False)
            deadline = time.time() + int(timeout or 600)
            stale_tokens = set()
            while time.time() < deadline:
                if not chrome_alive(port):
                    _LOGIN[k] = {"state": "failed", "message": "登录窗口已关闭，未检测到有效登录"}
                    log_fn("hengan login %s: failed window closed" % k)
                    return
                cred = read_cred_from_port(port)
                if cred and cred.get("token") and cred.get("userInfo"):
                    raw_tok = str(cred.get("token") or "").strip()
                    if raw_tok in stale_tokens:
                        time.sleep(0.8)
                        continue
                    latest = load_accounts()
                    target = find_acc(latest, k)
                    new_ui = cred.get("userInfo") or {}
                    new_acc_id = str(new_ui.get("account") or "").strip()
                    new_uname = str(new_ui.get("name") or "").strip()
                    eff_tenant = effective_base_tenant(cred) or effective_base_tenant(target or {})
                    # 若 tenant 和 subTenant 均仍为默认空租户 0000（MDAwMA==）且未曾存过有效基地租户：不关窗，引导在页面左上角选好对应基地
                    if not eff_tenant:
                        _LOGIN[k] = {
                            "state": "waiting",
                            "message": "已登录【%s】，请在弹出的恒安窗口左上角「当前租户」选择对应基地（如安徽/山东/上虞基地），选好后会自动保存并关窗" % (
                                new_uname or new_acc_id or acc["name"]),
                        }
                        time.sleep(1.5)
                        continue
                    new_tenant = eff_tenant
                    dup = None
                    if new_acc_id:
                        for o in latest.get("accounts") or []:
                            if o.get("key") == k or not o.get("token"):
                                continue
                            o_acc_id = str(o.get("loginAccount") or (o.get("userInfo") or {}).get("account") or "").strip()
                            o_tenant = effective_base_tenant(o)
                            if o_acc_id and o_acc_id.lower() == new_acc_id.lower() and (
                                not new_tenant or not o_tenant or o_tenant == new_tenant
                            ):
                                dup = o
                                break
                    if dup is not None:
                        who = ("%s（%s）" % (new_uname, new_acc_id)) if new_uname else new_acc_id
                        _LOGIN[k] = {
                            "state": "failed",
                            "message": "检测到登录的是【%s】，与「%s」重复！请在窗口里退出改登其他账号，或切换基地租户后再试" % (
                                who, dup.get("name") or dup.get("key")),
                        }
                        log_fn("hengan login %s rejected duplicate %s (same as %s)" % (k, new_acc_id, dup.get("key")))
                        return
                    if target:
                        trial = dict(target)
                        if apply_cred(trial, cred):
                            r = check_account(trial)
                            if not r.get("ok"):
                                stale_tokens.add(raw_tok)
                                _LOGIN[k] = {
                                    "state": "waiting",
                                    "message": "检测到浏览器残留的旧登录已过期（%s），请在弹出的窗口里重新登录恒安【%s】" % (
                                        r.get("msg") or "已失效", acc["name"]),
                                }
                                time.sleep(0.8)
                                continue
                            target.update(trial)
                            target["status"] = "online"
                            target["lastOkAt"] = now_str()
                            target["lastCheckAt"] = now_str()
                            target["lastMsg"] = "在线"
                            save_accounts(latest)
                            try:
                                base = cdp_base_url(port, timeout=3)
                                if base:
                                    c = CDP(http_json(base + "/json/version", timeout=3)["webSocketDebuggerUrl"])
                                    c.send("Browser.close")
                                    c.close()
                            except Exception:
                                pass
                            who = ("%s（%s）" % (target.get("userName"), target.get("loginAccount"))) if target.get("userName") and target.get("loginAccount") else (target.get("userName") or target["name"])
                            _LOGIN[k] = {"state": "ok", "message": "登录成功（%s）" % who}
                            log_fn("hengan login %s: ok %s" % (k, r.get("msg")))
                            return
                time.sleep(0.8)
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
_NO_PROXY = {"http": None, "https": None}


def http_json(url, timeout=3):
    import requests
    kw = {"timeout": timeout}
    if "127.0.0.1" in url or "[::1]" in url or "localhost" in url:
        kw["proxies"] = _NO_PROXY
    r = requests.get(url, **kw)
    r.raise_for_status()
    return r.json()


def _tcp_listening(host, port, timeout=0.15):
    """快速探测本机端口是否在监听，避免 Windows 下未监听回环端口 2s SYN 超时卡顿。"""
    af = socket.AF_INET6 if ":" in host else socket.AF_INET
    addr = (host, int(port), 0, 0) if af == socket.AF_INET6 else (host, int(port))
    s = socket.socket(af, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        return s.connect_ex(addr) == 0
    except OSError:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def cdp_base_url(port, timeout=1.5):
    """兼容 Edge/Chrome 绑定 127.0.0.1 或 [::1] 的本地调试端口，绕过系统代理。"""
    p = int(port)
    for raw_host, url_host in (("127.0.0.1", "127.0.0.1"), ("::1", "[::1]")):
        if not _tcp_listening(raw_host, p, timeout=min(0.15, float(timeout))):
            continue
        base = "http://%s:%d" % (url_host, p)
        try:
            http_json(base + "/json/version", timeout=timeout)
            return base
        except Exception:
            continue
    return ""


def pick_free_port(preferred):
    """首选端口在 IPv4 上未被占用时直接沿用；否则自动分配空闲端口避免撞代理或旧进程。"""
    p = int(preferred)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", p))
            return p
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])
    except OSError:
        return p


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
    return bool(cdp_base_url(port, timeout=2))


def page_target(port):
    """返回恒安页面的 target（优先 hkf.hengan.com 的页面）。"""
    base = cdp_base_url(port, timeout=3)
    if not base:
        return None
    try:
        tabs = http_json(base + "/json/list", timeout=3)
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
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-background-networking",
        "--disable-popup-blocking",
        "--disable-background-mode",
        "--disable-features=msEdgeStartupBoost,Translate,OptimizationHints",
        "--proxy-bypass-list=*.annto.com;*.annto.com.cn;*.midea.com;*.midea.com.cn;*.hengan.com;*.hengan.com.cn;*.konka.com;*.konka.com.cn;localhost;127.0.0.1",
        "--window-size=1280,960",
    ]
    if headless:
        args.append("--headless=new")
    args.append(url)
    log("launch chrome port=%d profile=%s headless=%s" % (port, profile_dir, headless))
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        if chrome_alive(port):
            return True
        time.sleep(0.15)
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
    """把读到的登录凭据写入账号记录；返回是否有效（tenant 与 subTenant 均为空/0000 时拒绝）。"""
    token = (cred.get("token") or "").strip()
    if not token or not cred.get("userInfo"):
        return False
    eff_base = effective_base_tenant(cred) or effective_base_tenant(acc)
    if not eff_base:
        return False
    if not token.startswith("Bearer "):
        token = "Bearer " + token
    acc["token"] = token
    acc["refreshToken"] = cred.get("refreshToken") or ""
    raw_t = str(cred.get("tenant") or "").strip()
    raw_st = str(cred.get("subTenant") or "").strip()
    # 集团管理端登录后 tenant 保持 MDAwMA==、真实基地落在 subTenant；按浏览器原样保存 tenant/subTenant
    if not is_empty_tenant(raw_st):
        acc["tenant"] = raw_t or acc.get("tenant") or "MDAwMA=="
        acc["subTenant"] = raw_st
    elif not is_empty_tenant(raw_t):
        acc["tenant"] = raw_t
        acc["subTenant"] = raw_t
    else:
        # 重新登录瞬间两个都读到 0000，沿用此前已存的真实基地租户
        acc["tenant"] = acc.get("tenant") or eff_base
        acc["subTenant"] = eff_base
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
    if not has_valid_base_tenant(acc):
        res["msg"] = "未选定基地租户（0000），请点重新登录并在窗口左上角选择对应基地"
        res["status"] = "expired"
        acc["status"] = "expired"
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
