# -*- coding: utf-8 -*-
"""康佳 TMS（康佳、新飞两个账号）的登录与只读接口。

- 每个账号一个独立的浏览器目录 profiles/konka-<账号>，互不影响，也不影响日常使用的浏览器；
- 账号、密码、验证码由人在弹出的窗口里输入，程序不接触；登录成功后只记下页面自己发请求时用的令牌；
- 令牌存在 konka_accounts.json（不入库）。过期后不自动登录，页面提示重新登录；
- 只调用查询接口，和网页点「查询」时发的请求相同。
"""
import datetime
import json
import os
import subprocess
import threading
import time

import runtime_env

runtime_env.add_libs_path()

import hengan_accounts as HA  # noqa: E402  复用其中的浏览器调试通道

BASE_DIR = runtime_env.BASE_DIR
DATA_DIR = runtime_env.DATA_DIR
ACCOUNTS_FILE = os.path.join(DATA_DIR, "konka_accounts.json")
PROFILES_DIR = runtime_env.PROFILES_DIR

SITE = "https://tms.konka.com"
LOGIN_URL = SITE + "/msd/login"
HOME_URL = SITE + "/msd/home/index"
LIST_PAGE = HOME_URL   # 登录后真实首页；运输单子路径直接打开会 404，需经首页 TMS 菜单进入
API = "/api/tms-proc/proc/"
API_TRANSPORT = API + "waybillAllocate/transport/selectList"   # 运输单：一行一车
API_WAYBILL = API + "waybill/selectList"                       # 运单：一行一个收货方
API_ORDER_ITEMS = API + "order/listDetails"                    # 订单明细报表：一行一个机型，含实际装车量

ACCOUNTS = [
    {"key": "konka", "name": "康佳", "port": 9341},
    {"key": "xinfei", "name": "新飞", "port": 9342},
]
LOGIN_TIMEOUT = 600
PAGE_SIZE = 200
MAX_PAGES = 20
PAGE_INTERVAL = 1.0

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

_FILE_LOCK = threading.RLock()
_LOGIN_LOCK = threading.Lock()
_LOGIN = {}   # key -> {"state": waiting/ok/failed, "message": ...}


class KonkaError(Exception):
    pass


class LoginExpired(KonkaError):
    pass


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------- 账号记录 ----------------
def _read_saved():
    if not os.path.isfile(ACCOUNTS_FILE):
        return {}
    with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def load_account(key):
    spec = next((a for a in ACCOUNTS if a["key"] == key), None)
    if not spec:
        raise KonkaError("没有这个账号：%s" % key)
    with _FILE_LOCK:
        return dict(_read_saved().get(key) or {}, **spec)


def update_account(key, **fields):
    with _FILE_LOCK:
        data = _read_saved()
        data.setdefault(key, {}).update(fields)
        tmp = ACCOUNTS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, ACCOUNTS_FILE)


def public_accounts():
    """给页面看的账号状态，不含令牌。"""
    out = []
    for spec in ACCOUNTS:
        acc = load_account(spec["key"])
        login = _LOGIN.get(spec["key"]) or {}
        out.append({"key": acc["key"], "name": acc["name"],
                    "status": acc.get("status") or "nologin", "lastMsg": acc.get("lastMsg") or "",
                    "loginAt": acc.get("loginAt") or "", "lastOkAt": acc.get("lastOkAt") or "",
                    "loginState": login.get("state") or "", "loginMessage": login.get("message") or ""})
    return out


# ---------------- 查询接口 ----------------
def _post(acc, path, params, body):
    import requests
    headers = {"Content-Type": "application/json;charset=UTF-8", "Accept": "application/json, text/plain, */*",
               "Origin": SITE, "Referer": LIST_PAGE, "User-Agent": acc.get("userAgent") or HA.UA}
    headers.update(acc.get("headers") or {})
    r = requests.post(SITE + path, params=params, headers=headers,
                      data=json.dumps(body, ensure_ascii=False).encode("utf-8"), timeout=30)
    try:
        j = r.json()
    except ValueError:
        raise KonkaError("接口返回的不是数据（HTTP %s）" % r.status_code)
    code = j.get("code")
    if code == 200:
        return j
    msg = str(j.get("msg") or "HTTP %s" % r.status_code)
    if r.status_code == 401 or code == 401 or "登录" in msg or "令牌" in msg:
        raise LoginExpired("登录已过期，请重新登录")
    raise KonkaError("接口报错：%s" % msg)


def query_all(acc, path, body):
    """翻页取完一个列表；取到的条数与接口给的总数不符时报错，不拿残缺数据当完整结果。"""
    rows = []
    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            time.sleep(PAGE_INTERVAL)
        j = _post(acc, path, {"pageNum": page, "pageSize": PAGE_SIZE}, body)
        part = j.get("rows") or []
        rows.extend(part)
        total = int(j.get("total") or 0)
        if len(rows) >= total or not part:
            break
    if len(rows) != total:
        raise KonkaError("数据没有取完整：共 %d 条，取到 %d 条，请重新查询" % (total, len(rows)))
    return rows


def site_scope(acc):
    return dict(acc.get("scope") or {})


# ---------------- 登录 ----------------
def _find_browser():
    return next((p for p in EDGE_CANDIDATES if os.path.isfile(p)), None) or HA.find_chrome()


def _open_browser(acc):
    if HA.chrome_alive(acc["port"]):
        return
    exe = _find_browser()
    if not exe:
        raise KonkaError("没有找到 Edge 或 Chrome 浏览器")
    profile = os.path.join(PROFILES_DIR, "konka-" + acc["key"])
    os.makedirs(profile, exist_ok=True)
    subprocess.Popen([exe, "--user-data-dir=" + profile, "--remote-debugging-port=%d" % acc["port"],
                      "--remote-allow-origins=http://127.0.0.1", "--no-first-run", "--no-default-browser-check",
                      "--disable-background-mode", "--disable-features=msEdgeStartupBoost,Translate",
                      "--window-size=1280,900", LOGIN_URL],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if HA.chrome_alive(acc["port"]):
            return
        time.sleep(0.5)
    raise KonkaError("浏览器窗口没有启动成功")


def _site_page(port):
    for t in HA.http_json("http://127.0.0.1:%d/json/list" % port):
        if t.get("type") == "page" and (t.get("url") or "").startswith(SITE):
            return t.get("webSocketDebuggerUrl")
    return None


def session_from_request(request):
    """从页面自己发出的列表请求里取出登录信息；不是要找的请求返回 None。"""
    if API_TRANSPORT not in (request.get("url") or ""):
        return None
    headers = {k.lower(): v for k, v in (request.get("headers") or {}).items()}
    if not headers.get("authorization") or not headers.get("tenantid"):
        return None
    try:
        body = json.loads(request.get("postData") or "{}")
    except ValueError:
        body = {}
    keep = {"Authorization": headers["authorization"], "tenantId": headers["tenantid"]}
    if headers.get("langr"):
        keep["Langr"] = headers["langr"]
    return {"headers": keep, "userAgent": headers.get("user-agent") or "",
            "scope": {k: v for k, v in body.items() if k.startswith("siteDataPermission")}}


SIGNED_IN_JS = "location.pathname.indexOf('login') < 0 && document.cookie.indexOf('TOKEN_MSD') >= 0"
IS_404_JS = "document.title.indexOf('404') >= 0 || (document.body && /^\\s*404\\s+Not\\s+Found/i.test(document.body.innerText || ''))"
# 在登录后的首页/菜单中温和尝试点 TMS 入口、运输单管理菜单和查询按钮（绝不硬跳容易 404 的子地址）
NAV_AND_QUERY_JS = """(function () {
  var txt = function (el) { return (el.textContent || '').replace(/\\s+/g, ''); };
  var visible = function (el) { return !!(el && (el.offsetParent || el.getClientRects().length)); };
  var all = Array.prototype.slice.call(document.querySelectorAll('a, button, li, span, div[role="menuitem"]'));
  if (location.pathname === '/tms/transport/transportNo') {
    var q = all.find(function (el) {
      return el.tagName === 'BUTTON' && visible(el) && !el.disabled && /^(查询|搜索)$/.test(txt(el));
    });
    if (q) { q.click(); return 'query'; }
    return 'on_list';
  }
  var link = document.querySelector('a[href="/tms/transport/transportNo"]');
  if (link && visible(link)) { link.click(); return 'menu_link'; }
  var leaf = all.find(function (el) {
    return visible(el) && txt(el) === '运输单管理' && el.children.length === 0;
  });
  if (leaf) { leaf.click(); return 'menu_leaf'; }
  var parent = all.find(function (el) {
    return visible(el) && txt(el) === '运单管理' && el.children.length <= 2;
  });
  if (parent) { parent.click(); return 'menu_parent'; }
  var tms = all.find(function (el) {
    return visible(el) && /^TMS$/i.test(txt(el)) && el.children.length <= 2;
  });
  if (tms) { tms.click(); return 'menu_tms'; }
  return '';
})()"""


def wait_for_session(cdp, deadline, on_stuck=lambda: None):
    """等人登录完成，温和尝试进入「TMS → 运单管理 → 运输单管理」并点查询，截取页面自己的列表请求。

    绝不再硬跳易 404 的固定子路径；人在窗口里手动点菜单进入并查询同样能 100% 捕获。
    """
    cdp.send("Network.enable")
    signed_at, last_nav, stuck = 0, 0, False
    while time.time() < deadline:
        if not cdp.eval(SIGNED_IN_JS):
            signed_at, last_nav, stuck = 0, 0, False
        else:
            if not signed_at:
                signed_at = time.time()
            # 如果意外落在 404 页面，自动拉回首页 /msd/home/index
            try:
                if cdp.eval(IS_404_JS):
                    cdp.send("Page.navigate", {"url": HOME_URL})
                    last_nav = time.time()
            except Exception:
                pass
            # 登录后每 4 秒温和点一次下一级菜单（最多尝试 3 次），不打断人工操作
            if time.time() - signed_at >= 2 and time.time() - signed_at <= 14 and time.time() - last_nav >= 4:
                try:
                    cdp.eval(NAV_AND_QUERY_JS)
                except Exception:
                    pass
                last_nav = time.time()
            if not stuck and time.time() - signed_at > 12:
                stuck = True
                on_stuck()
        step_end = time.time() + 1.5
        while time.time() < step_end:
            event = cdp.next_event(step_end - time.time())
            if event and event.get("method") == "Network.requestWillBeSent":
                found = session_from_request(event["params"]["request"])
                if found:
                    return found
    return None


class EventCDP(HA.CDP):
    """在恒安的调试通道上补充事件读取；等命令返回期间收到的事件也不丢。"""

    def __init__(self, ws_url):
        super().__init__(ws_url)
        self.events = []

    def send(self, method, params=None):
        self._id += 1
        mid = self._id
        self.ws.settimeout(15)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + 15
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("CDP error: %s" % msg["error"])
                return msg.get("result") or {}
            if msg.get("method"):
                self.events.append(msg)
        raise TimeoutError("CDP timeout: %s" % method)

    def next_event(self, wait):
        import websocket
        if self.events:
            return self.events.pop(0)
        self.ws.settimeout(max(0.05, wait))
        try:
            return json.loads(self.ws.recv())
        except websocket.WebSocketTimeoutException:
            return None


def _close_browser(port):
    try:
        c = HA.CDP(HA.http_json("http://127.0.0.1:%d/json/version" % port)["webSocketDebuggerUrl"])
        c.send("Browser.close")
        c.close()
    except Exception:
        pass   # 窗口已经被人关掉


def _other_account_scope(key):
    """另一个账号的数据主体，用来发现「在新飞的窗口里登录了康佳」这类情况。"""
    return [site_scope(load_account(a["key"])) for a in ACCOUNTS if a["key"] != key]


def _login_worker(key, log):
    acc = load_account(key)

    def finish(state, message):
        _LOGIN[key] = {"state": state, "message": message}
        log("konka login %s: %s %s" % (key, state, message))

    def stuck():
        _LOGIN[key] = {"state": "waiting", "message": "%s已登录，请在弹出的窗口里点「TMS → 运单管理 → 运输单管理」，再点「查询」即可自动完成" % acc["name"]}

    try:
        _open_browser(acc)
        deadline = time.time() + LOGIN_TIMEOUT
        session = None
        while session is None and time.time() < deadline:
            if not HA.chrome_alive(acc["port"]):
                finish("failed", "登录窗口已关闭，没有登录成功")
                return
            url = _site_page(acc["port"])
            if not url:
                time.sleep(1)
                continue
            cdp = None
            try:
                cdp = EventCDP(url)
                session = wait_for_session(cdp, deadline, stuck)
            except Exception:
                time.sleep(1)   # 页面跳转时通道会断开，重新连接
            finally:
                if cdp:
                    cdp.close()
        if session is None:
            finish("failed", "等了 10 分钟没有检测到登录，请重新点「登录」")
            return
        if session["scope"] and session["scope"] in _other_account_scope(key):
            finish("failed", "这个窗口里登录的是另一个账号，请点「登录」后换成%s账号" % acc["name"])
            return
        _post(dict(acc, **session), API_TRANSPORT, {"pageNum": 1, "pageSize": 1}, query_body(session, today(), today()))
        update_account(key, status="online", lastMsg="", loginAt=now_str(), lastOkAt=now_str(), **session)
        _close_browser(acc["port"])
        finish("ok", "登录成功")
    except Exception as exc:
        finish("failed", "登录没有完成：%s" % exc)


def today():
    return datetime.date.today().strftime("%Y-%m-%d")


def query_body(acc, start, end, prefix="create"):
    names = ("createBeginTime", "createEndTime") if prefix == "create" else ("beginTime", "endTime")
    body = {names[0]: start + " 00:00:00", names[1]: end + " 23:59:59"}
    body.update(site_scope(acc))
    return body


def check_account(key):
    """在线校验康佳/新飞账号登录态是否有效。"""
    acc = load_account(key)
    if not acc.get("headers"):
        update_account(key, status="nologin", lastMsg="尚未登录")
        return {"ok": False, "status": "nologin", "message": "尚未登录"}
    try:
        _post(acc, API_TRANSPORT, {"pageNum": 1, "pageSize": 1}, query_body(acc, today(), today()))
        update_account(key, status="online", lastMsg="在线有效", lastOkAt=now_str())
        return {"ok": True, "status": "online", "message": "在线有效"}
    except LoginExpired as exc:
        update_account(key, status="expired", lastMsg=str(exc))
        return {"ok": False, "status": "expired", "message": str(exc)}
    except Exception as exc:
        update_account(key, status="error", lastMsg=str(exc))
        return {"ok": False, "status": "error", "message": str(exc)}


def start_login(key, log=lambda m: None):
    acc = load_account(key)
    with _LOGIN_LOCK:
        if (_LOGIN.get(key) or {}).get("state") == "waiting":
            return "%s的登录窗口已经打开，请在窗口里完成登录" % acc["name"]
        _LOGIN[key] = {"state": "waiting", "message": "请在弹出的窗口里登录%s账号" % acc["name"]}
    threading.Thread(target=_login_worker, args=(key, log), name="KonkaLogin-" + key, daemon=True).start()
    return _LOGIN[key]["message"]
