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
from progress_bus import PROGRESS, JobCancelledError  # noqa: E402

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
        sc = acc.get("scope") or {}
        out.append({"key": acc["key"], "name": acc["name"],
                    "status": acc.get("status") or "nologin", "lastMsg": acc.get("lastMsg") or "",
                    "scopeName": sc.get("siteDataPermissionName") or "",
                    "scopeCode": sc.get("siteDataPermissionCode") or "",
                    "loginUser": acc.get("loginUser") or "",
                    "loginAccount": acc.get("loginAccount") or "",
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


def query_all(acc, path, body, job_id=None, stage_label=""):
    """翻页取完一个列表；取到的条数与接口给的总数不符时报错，不拿残缺数据当完整结果。"""
    rows = []
    for page in range(1, MAX_PAGES + 1):
        PROGRESS.check_cancelled(job_id)
        if page > 1:
            if job_id:
                PROGRESS.sleep(job_id, PAGE_INTERVAL)
            else:
                time.sleep(PAGE_INTERVAL)
        j = _post(acc, path, {"pageNum": page, "pageSize": PAGE_SIZE}, body)
        part = j.get("rows") or []
        rows.extend(part)
        total = int(j.get("total") or 0)
        if job_id and stage_label:
            PROGRESS.emit(job_id, "%s · %s 第 %d 页（%d/%d 条）" % (acc.get("name") or acc.get("key"), stage_label, page, len(rows), total))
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


def _open_browser(acc, fresh=False):
    pref = int(acc["port"])
    profile = os.path.join(PROFILES_DIR, "konka-" + acc["key"])
    if fresh:
        if HA.chrome_alive(pref):
            _close_browser(pref)
            time.sleep(0.9)
        HA.clear_profile_session(profile)
    elif HA.chrome_alive(pref):
        return pref
    port = HA.pick_free_port(pref)
    exe = _find_browser()
    if not exe:
        raise KonkaError("没有找到 Edge 或 Chrome 浏览器")
    os.makedirs(profile, exist_ok=True)
    subprocess.Popen([exe, "--user-data-dir=" + profile, "--remote-debugging-port=%d" % port,
                      "--remote-allow-origins=*", "--no-first-run", "--no-default-browser-check",
                      "--disable-extensions", "--disable-sync", "--disable-component-update",
                      "--disable-default-apps", "--disable-background-networking",
                      "--disable-background-mode", "--disable-features=msEdgeStartupBoost,Translate,OptimizationHints",
                      "--proxy-bypass-list=*.annto.com;*.annto.com.cn;*.midea.com;*.midea.com.cn;*.hengan.com;*.hengan.com.cn;*.konka.com;*.konka.com.cn;localhost;127.0.0.1",
                      "--window-size=1280,900", LOGIN_URL],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        if HA.chrome_alive(port):
            return port
        time.sleep(0.15)
    raise KonkaError("浏览器窗口没有启动成功")


def _site_page(port):
    base = HA.cdp_base_url(port, timeout=3)
    if not base:
        return None
    pages = [t for t in HA.http_json(base + "/json/list")
             if t.get("type") == "page" and (t.get("url") or "").startswith(SITE)]
    if not pages:
        return None
    # 优先绑定已进入 /tms/ 的标签页（点 TMS 菜单若新开标签页也能自动跟过去）
    pages.sort(key=lambda t: (0 if "/tms/" in (t.get("url") or "") else 1))
    return pages[0].get("webSocketDebuggerUrl")


def session_from_cookies(cookies, saved_scope=None, user_agent=""):
    """直接从浏览器 Cookie（TOKEN_MSD_E3_msd / TENANT_MSD_E3_msd）组装会话，
    适合已有 scope 的重新登录或网站自动登录停在首页的场景，无需人工逐级点菜单。"""
    if not saved_scope:
        return None
    by = {}
    for c in cookies or []:
        dom = str(c.get("domain") or "").lstrip(".").lower()
        if dom and "konka.com" not in dom:
            continue
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if name and val:
            by[name] = val
    tok = by.get("TOKEN_MSD_E3_msd") or ""
    tid = by.get("TENANT_MSD_E3_msd") or ""
    if not tok or not tid:
        return None
    auth = tok if tok.lower().startswith("bearer ") else ("Bearer " + tok)
    keep = {"Authorization": auth, "tenantId": tid}
    if by.get("LANG_MSD_E3_msd"):
        keep["Langr"] = by["LANG_MSD_E3_msd"]
    return {"headers": keep, "userAgent": user_agent or HA.UA, "scope": dict(saved_scope)}


def session_from_request(request):
    """从页面自己发出的列表请求（运输单管理或运单管理）里取出登录信息；不是要找的请求返回 None。"""
    url = request.get("url") or ""
    if API_TRANSPORT not in url and API_WAYBILL not in url:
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


def extract_user_identity(payload):
    """从登录后页面自身返回的用户信息 JSON 中提取 (显示名, 登录用户名/工号)，严禁读取令牌/密码字段。"""
    name_keys = ("realName", "nickName", "employeeName", "staffName", "fullName", "chineseName", "userRealName", "name")
    acct_keys = ("userName", "username", "loginName", "account", "userCode", "employeeNo", "empNo", "empCode", "workNo")
    found_name, found_acct = "", ""

    def _walk(obj, depth=0):
        nonlocal found_name, found_acct
        if depth > 4 or (found_name and found_acct):
            return
        if isinstance(obj, dict):
            for k in acct_keys:
                v = obj.get(k)
                if isinstance(v, str) and v.strip() and not found_acct and len(v.strip()) <= 40:
                    if not any(b in k.lower() for b in ("pass", "pwd", "token", "secret")):
                        found_acct = v.strip()
            for k in name_keys:
                v = obj.get(k)
                if isinstance(v, str) and v.strip() and not found_name and len(v.strip()) <= 30:
                    s = v.strip()
                    if s.lower() not in ("ok", "success", "true", "false"):
                        found_name = s
            for k, v in obj.items():
                if isinstance(v, dict) and k.lower() in ("data", "user", "userinfo", "currentuser", "loginuser", "result", "sysuser"):
                    _walk(v, depth + 1)

    _walk(payload)
    if found_name and found_acct and found_name.lower() == found_acct.lower():
        found_name = ""
    return found_name, found_acct


def format_login_user(name, acct):
    n = str(name or "").strip()
    a = str(acct or "").strip()
    if n and a and n.lower() != a.lower():
        return "%s（%s）" % (n, a)
    return n or a


READ_HEADER_USER_JS = r"""(function () {
  try {
    var sels = ['header', '.el-header', '.ant-layout-header', '.navbar', '.header-right', '.user-info', '.user-name', '.username'];
    var chunks = [];
    for (var i = 0; i < sels.length; i++) {
      var nodes = document.querySelectorAll(sels[i]);
      for (var j = 0; j < nodes.length && j < 4; j++) {
        var t = (nodes[j].innerText || '').trim();
        if (t && t.length <= 200) chunks.push(t);
      }
    }
    var joined = chunks.join(' ');
    var codeM = joined.match(/\b([A-Za-z]{1,6}\d{3,10})\b/);
    var nameM = '';
    var smallNodes = document.querySelectorAll('header span, .el-header span, .ant-layout-header span, .user-name, .username, .el-dropdown-link, .ant-dropdown-trigger');
    for (var k = 0; k < smallNodes.length && k < 30; k++) {
      var st = (smallNodes[k].textContent || '').replace(/\s+/g, ' ').trim();
      if (/^[\u4e00-\u9fa5]{2,4}$/.test(st) && !/^(首页|退出|注销|设置|消息|帮助|菜单|全部|通知|中心|简体|中文|英文|系统|平台|管理)$/.test(st)) {
        nameM = st; break;
      }
    }
    return JSON.stringify({ name: nameM, acct: codeM ? codeM[1] : '' });
  } catch (e) { return '{}'; }
})()"""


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


def wait_for_session(cdp, deadline, on_stuck=lambda: None, port=None, current_ws=None,
                     saved_scope=None, validate_fn=None, rejected_tokens=None):
    """等人登录完成：
    1) 已有 scope 时，登录后（或自动登录进首页）直接从 Cookie 读取 TOKEN_MSD_E3_msd 并实测校验，
       通过立即返回并自动关窗，跳过无效的旧过期 Cookie；
    2) 首次登录/换号没有 scope 时，温和引导进入运输单/运单列表并截取列表请求。
    同时捕获登录后页面右上角的真实姓名与登录用户名。
    """
    cdp.send("Network.enable")
    signed_at, last_nav, stuck = 0, 0, False
    cand_user_reqs = {}  # requestId -> url
    captured_name, captured_acct = "", ""
    rejected = rejected_tokens if rejected_tokens is not None else set()

    def _read_dom_identity():
        nonlocal captured_name, captured_acct
        try:
            raw_dom = cdp.eval(READ_HEADER_USER_JS)
            if raw_dom:
                d = json.loads(raw_dom)
                if d.get("name") and not captured_name:
                    captured_name = str(d["name"]).strip()
                if d.get("acct") and not captured_acct:
                    captured_acct = str(d["acct"]).strip()
        except Exception:
            pass

    def _try_cookie_capture():
        if not saved_scope or not validate_fn:
            return None
        try:
            allc = (cdp.send("Network.getAllCookies") or {}).get("cookies") or []
        except Exception:
            return None
        cand = session_from_cookies(allc, saved_scope=saved_scope)
        if not cand:
            return None
        auth = cand["headers"]["Authorization"]
        if auth in rejected:
            return None
        try:
            validate_fn(cand)
        except LoginExpired:
            rejected.add(auth)
            return None
        except Exception:
            return None
        # 校验通过：最多等 2 秒让顶部姓名渲染出来再返回
        wait_until = time.time() + 2.0
        while not (captured_name and captured_acct) and time.time() < wait_until:
            _read_dom_identity()
            if captured_name or captured_acct:
                break
            time.sleep(0.35)
        lu = format_login_user(captured_name, captured_acct)
        if lu:
            cand["loginUser"] = lu
        if captured_acct:
            cand["loginAccount"] = captured_acct
        return cand

    def _try_read_user_body(req_id):
        nonlocal captured_name, captured_acct
        if captured_name and captured_acct:
            return
        try:
            body_res = cdp.send("Network.getResponseBody", {"requestId": req_id})
            txt = body_res.get("body") or ""
            if not txt or len(txt) > 200000:
                return
            pl = json.loads(txt)
            nm, ac = extract_user_identity(pl)
            if nm and not captured_name:
                captured_name = nm
            if ac and not captured_acct:
                captured_acct = ac
        except Exception:
            pass

    while time.time() < deadline:
        # 若点击 TMS 菜单新开了 /tms/ 标签页，主动返回 None 让外层切到新标签页继续监听
        if port and current_ws:
            try:
                latest_ws = _site_page(port)
                if latest_ws and latest_ws != current_ws:
                    return None
            except Exception:
                pass
        if not cdp.eval(SIGNED_IN_JS):
            signed_at, last_nav, stuck = 0, 0, False
        else:
            if not signed_at:
                signed_at = time.time()
            # 优先尝试直接读取 Cookie 中的有效令牌（自动登录进首页即可 1 秒完成）
            quick = _try_cookie_capture()
            if quick:
                return quick
            # 如果意外落在 404 页面，自动拉回首页 /msd/home/index
            try:
                if cdp.eval(IS_404_JS):
                    cdp.send("Page.navigate", {"url": HOME_URL})
                    last_nav = time.time()
            except Exception:
                pass
            # 登录后每 2.5 秒温和点一次下一级菜单（最多持续 35 秒），不打断人工操作
            if time.time() - signed_at >= 1.5 and time.time() - signed_at <= 35 and time.time() - last_nav >= 2.5:
                try:
                    cdp.eval(NAV_AND_QUERY_JS)
                except Exception:
                    pass
                last_nav = time.time()
            if not stuck and time.time() - signed_at > 12:
                stuck = True
                on_stuck()
        step_end = time.time() + 1.0
        while time.time() < step_end:
            event = cdp.next_event(step_end - time.time())
            if not event:
                continue
            method = event.get("method") or ""
            params = event.get("params") or {}
            if method == "Network.responseReceived":
                resp = params.get("response") or {}
                rurl = str(resp.get("url") or "")
                ctype = str((resp.get("headers") or {}).get("content-type") or resp.get("mimeType") or "").lower()
                if rurl.startswith(SITE) and "json" in ctype:
                    low = rurl.lower()
                    if any(k in low for k in ("user", "login", "info", "profile", "account", "current", "auth")):
                        rid = params.get("requestId")
                        if rid:
                            cand_user_reqs[rid] = rurl
            elif method == "Network.loadingFinished":
                rid = params.get("requestId")
                if rid and rid in cand_user_reqs:
                    cand_user_reqs.pop(rid, None)
                    _try_read_user_body(rid)
            elif method == "Network.requestWillBeSent":
                found = session_from_request(params.get("request") or {})
                if found:
                    if not (captured_name and captured_acct):
                        _read_dom_identity()
                    lu = format_login_user(captured_name, captured_acct)
                    if lu:
                        found["loginUser"] = lu
                    if captured_acct:
                        found["loginAccount"] = captured_acct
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
        base = HA.cdp_base_url(port, timeout=3)
        if not base:
            return
        c = HA.CDP(HA.http_json(base + "/json/version")["webSocketDebuggerUrl"])
        c.send("Browser.close")
        c.close()
    except Exception:
        pass   # 窗口已经被人关掉


def _other_account_scope(key):
    """另一个账号的数据主体，用来发现「在新飞的窗口里登录了康佳」这类情况。"""
    return [site_scope(load_account(a["key"])) for a in ACCOUNTS if a["key"] != key]


def _login_worker(key, log, fresh=False):
    acc = load_account(key)

    def finish(state, message):
        _LOGIN[key] = {"state": state, "message": message}
        log("konka login %s: %s %s" % (key, state, message))

    def stuck():
        _LOGIN[key] = {"state": "waiting", "message": "%s已登录，请在弹出的窗口里点「TMS → 运单管理」（或运输单管理）即可自动完成" % acc["name"]}

    try:
        port = _open_browser(acc, fresh=fresh)
        deadline = time.time() + LOGIN_TIMEOUT
        session = None
        saved_scope = None if fresh else (site_scope(acc) or None)
        rejected_tokens = set()

        def _validate(cand):
            _post(dict(acc, **cand), API_TRANSPORT, {"pageNum": 1, "pageSize": 1}, query_body(cand, today(), today()))

        while session is None and time.time() < deadline:
            if not HA.chrome_alive(port):
                finish("failed", "登录窗口已关闭，没有登录成功")
                return
            url = _site_page(port)
            if not url:
                time.sleep(0.5)
                continue
            cdp = None
            try:
                cdp = EventCDP(url)
                session = wait_for_session(cdp, deadline, stuck, port=port, current_ws=url,
                                           saved_scope=saved_scope, validate_fn=_validate,
                                           rejected_tokens=rejected_tokens)
            except Exception:
                time.sleep(0.5)   # 页面跳转时通道会断开，重新连接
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
        _close_browser(port)
        who = session.get("loginUser") or (session.get("scope") or {}).get("siteDataPermissionName") or acc["name"]
        finish("ok", "登录成功（%s）" % who)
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


def start_login(key, log=lambda m: None, fresh=False):
    acc = load_account(key)
    with _LOGIN_LOCK:
        if (_LOGIN.get(key) or {}).get("state") == "waiting":
            return "%s的登录窗口已经打开，请在窗口里完成登录" % acc["name"]
        _LOGIN[key] = {"state": "waiting", "message": "请在弹出的窗口里登录%s账号" % acc["name"]}
    threading.Thread(target=_login_worker, args=(key, log, bool(fresh)), name="KonkaLogin-" + key, daemon=True).start()
    return _LOGIN[key]["message"]
