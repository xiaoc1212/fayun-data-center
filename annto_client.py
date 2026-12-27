# -*- coding: utf-8 -*-
"""安得数字化运营平台 · 发车单查询接口客户端（直连 HTTP，不依赖浏览器模拟点击）

鉴权方式：复用从已登录浏览器导出的 Cookie（apmUser / MAS_TGC / midea_auth / JSESSIONID）。
数据获取：直接 POST 安得查询接口（与网页内部请求一致），按页拉取全部发车单。
"""
import datetime
import json
from query_scope import annto_request
import os
import random
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid

import runtime_env

runtime_env.add_libs_path()

try:
    import requests
except Exception as _exc:  # pragma: no cover
    requests = None
    _REQ_IMPORT_ERR = _exc

BASE_DIR = runtime_env.BASE_DIR
DATA_DIR = runtime_env.DATA_DIR
CACHE_DIR = runtime_env.CACHE_DIR
COOKIES_PATH = os.path.join(DATA_DIR, "cookies.json")

API_URL = "https://anapi.annto.com/api-antms/query/dispatch/queryByPage"
# 发车单「商品维度」明细（同发车单详情页同一接口）：返回该派车单下每个商品行，
# 带仓库 whName、事业部分类 itemClassName、实发数量 actQty、实发体积 loadedVolume。
ITEM_URL = "https://anapi.annto.com/api-antms/query/dispatch/queryItemList"
PAGE_URL = "https://el.annto.com/#/microLsp/performance/dispatch-order"
CARRIER_CODE = "HC000870"
API_HOST = "anapi.annto.com"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")

# 安得账号池：每个账号一个独立 Cookie 文件 + 负责的承运商编码列表（多账号查询时按承运商分开取数，互不覆盖凭据）
# refresh: "edge-cdp" / "chrome-cdp" 使用各自独立的 Edge/Chrome 目录登录和刷新，跨电脑不依赖 ego；仍兼容 "ego"
PROFILES_DIR = runtime_env.PROFILES_DIR

DEFAULT_ACCOUNT_SPECS = [
    {"id": "main", "name": "青佳", "cookiesFile": "cookies.json", "carriers": [CARRIER_CODE],
     "enabled": True, "refresh": "edge-cdp", "browserProfile": os.path.join("profiles", "annto-main"),
     "browserPort": 9331, "sites": [], "destCities": []},
    {"id": "zhilian", "name": "智链", "cookiesFile": "cookies.b.json",
     "carriers": ["HC2201855847", "HC24113552"],
     "enabled": True, "refresh": "edge-cdp", "browserProfile": os.path.join("profiles", "annto-zhilian"),
     "browserPort": 9332, "sites": ["无锡基干中心"],
     "destCities": ["武汉市", "仙桃市", "潜江市", "天门市", "孝感市", "鄂州市", "咸宁市", "黄冈市",
                    "黄石市", "徐州市", "宿迁市", "盐城市", "淮安市", "连云港市", "扬州市", "泰州市"]},
]


def normalize_carriers(carriers):
    out = []
    for c in (carriers or []):
        s = str(c or "").strip()
        if s and s not in out:
            out.append(s)
    return out or [CARRIER_CODE]


def normalize_str_list(v):
    """把字符串或列表规整成去重后的非空子串列表（支持逗号/顿号/换行分隔的字符串）。"""
    if v is None:
        return []
    if isinstance(v, str):
        v = v.replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",").replace("\n", ",").split(",")
    out = []
    for x in (v or []):
        t = str(x or "").strip()
        if t and t not in out:
            out.append(t)
    return out


def normalize_account_specs(specs):
    """把配置里的 accounts 规整成标准结构（至少保留一个主账号）。"""
    out = []
    seen = set()
    for sp in (specs or []):
        if not isinstance(sp, dict):
            continue
        aid = str(sp.get("id") or "").strip() or ("acc%d" % (len(out) + 1))
        if aid in seen:
            continue
        seen.add(aid)
        refresh = str(sp.get("refresh") or "").strip().lower()
        if refresh not in ("ego", "chrome-cdp", "edge-cdp"):
            refresh = "edge-cdp"
        default_port = 9331 if aid == "main" else (9332 if aid == "zhilian" else 9333 + len(out))
        try:
            port = int(sp.get("browserPort") or default_port)
        except Exception:
            port = default_port
        prof = str(sp.get("browserProfile") or "").strip()
        if not prof:
            prof = os.path.join(PROFILES_DIR, "annto-%s" % aid)
        elif not os.path.isabs(prof):
            prof = os.path.join(DATA_DIR, prof)
        out.append({
            "id": aid,
            "name": str(sp.get("name") or aid).strip(),
            "cookiesFile": str(sp.get("cookiesFile") or ("cookies.%s.json" % aid)).strip(),
            "carriers": normalize_carriers(sp.get("carriers")),
            "enabled": bool(sp.get("enabled", True)),
            "refresh": refresh,
            "browserProfile": prof,
            "browserPort": port,
            # 账号级数据范围（空 = 不过滤）：
            #   sites      - 只取这些服务平台（如 无锡基干中心）
            #   destCities - 只取送货地在该城市名单内的单（按 收货城市/区县/详细地址 匹配）
            "sites": normalize_str_list(sp.get("sites")),
            "destCities": normalize_str_list(sp.get("destCities")),
        })
    if not out:
        out = [dict(x) for x in DEFAULT_ACCOUNT_SPECS]
    if not any(x["id"] == "main" for x in out):
        out.insert(0, dict(DEFAULT_ACCOUNT_SPECS[0]))
    return out


class AnntoError(Exception):
    def __init__(self, message, need_login=False):
        super().__init__(message)
        self.need_login = need_login


# 安得接口真正认的登录 Cookie。缺了它接口不报 401，而是返回 code=0、空列表，看起来像「没有单」。
# apmUser 只是用户名，不拿它判断登录。
AUTH_COOKIE = "midea_auth"
EMPTY_CHECK_DAYS = 30


def _expires(cookie):
    try:
        return float(cookie.get("expires") or cookie.get("expiresAt") or 0)
    except Exception:
        return 0.0


def _for_api(cookie):
    domain = str(cookie.get("domain") or "").lstrip(".").lower()
    return not domain or API_HOST == domain or API_HOST.endswith("." + domain)


def auth_problem(cookies, now=None):
    """登录 Cookie 缺失或过期时返回原因，有效时返回空串。"""
    now = now or time.time()
    found = [c for c in cookies or [] if str(c.get("name") or "").strip().lower() == AUTH_COOKIE and str(c.get("value") or "") and _for_api(c)]
    if any(not 0 < _expires(c) < now for c in found):
        return ""
    if found:
        return "安得登录已过期（%s 到期），请重新登录" % time.strftime("%m-%d %H:%M", time.localtime(max(_expires(c) for c in found)))
    return "安得登录凭据不完整（缺少 %s），请重新登录" % AUTH_COOKIE if cookies else "尚未登录安得，请先登录"


class AnntoClient:
    """直连发车单查询接口的客户端（线程安全）。"""

    def __init__(self, cookies_path=COOKIES_PATH, carriers=None, account_id="main", account_name="",
                 sites=None, dest_cities=None):
        self._lock = threading.RLock()
        self.cookies_path = cookies_path
        self.account_id = str(account_id or "main")
        self.account_name = str(account_name or "")
        self.carriers = normalize_carriers(carriers)
        self.sites = normalize_str_list(sites)
        self.dest_cities = normalize_str_list(dest_cities)
        self._cookies = []
        self._meta = {}
        self._api_lock = threading.Lock()
        self._last_call_ts = 0.0
        self.min_interval = 1.0  # 接口调用间隔下限（秒）
        self.max_interval = 2.0  # 接口调用间隔上限（秒）：每次请求前在 1.0~2.0 秒之间随机等待，避免固定节奏
        self.load()

    # ---------- cookie 管理 ----------
    def load(self):
        with self._lock:
            if not os.path.exists(self.cookies_path):
                self._cookies = []
                self._meta = {}
                return
            try:
                with open(self.cookies_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            except Exception:
                self._cookies = []
                self._meta = {}
                return
            if isinstance(raw, dict):
                self._cookies = raw.get("cookies") or []
                self._meta = {k: v for k, v in raw.items() if k != "cookies"}
            elif isinstance(raw, list):
                self._cookies = raw
                self._meta = {}

    def save(self, cookies, source="manual", display_name=None):
        with self._lock:
            old_acct = _extract_annto_login_user(self._cookies)
            new_acct = _extract_annto_login_user(cookies)
            dn = extract_annto_display_name(display_name)
            if not dn and old_acct and new_acct and old_acct.lower() == new_acct.lower():
                dn = extract_annto_display_name(self._meta.get("displayName"))
            self._cookies = cookies or []
            self._meta = {
                "savedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source": source,
                "displayName": dn,
            }
            data = dict(self._meta)
            data["cookies"] = self._cookies
            tmp = self.cookies_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.cookies_path)

    def cookie_header(self):
        """组装适用于 anapi.annto.com 的 Cookie 请求头。"""
        with self._lock:
            cookies = list(self._cookies)
        now = time.time()
        parts = []
        for c in cookies:
            name = str(c.get("name") or "").strip()
            value = str(c.get("value") or "")
            if not name:
                continue
            if not _for_api(c) or 0 < _expires(c) < now:
                continue
            parts.append("%s=%s" % (name, value))
        return "; ".join(parts)

    def auth_problem(self):
        with self._lock:
            return auth_problem(self._cookies)

    def cookie_summary(self):
        """给前端展示的 Cookie 状态摘要（不含明文值）。"""
        with self._lock:
            cookies = list(self._cookies)
            meta = dict(self._meta)
        now = time.time()
        items = []
        expiries = []
        for c in cookies:
            name = str(c.get("name") or "")
            expires = c.get("expires") or 0
            try:
                expires = float(expires)
            except Exception:
                expires = 0
            expired = bool(0 < expires < now)
            if 0 < expires:
                expiries.append((name.strip().lower() != AUTH_COOKIE, expires))
            items.append({
                "name": name,
                "domain": c.get("domain") or "",
                "expired": expired,
                "expiresAt": (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expires)) if expires > 0 else ""),
            })
        # 到期时间以登录 Cookie 为准；没有它的到期时间时才看其他 Cookie
        earliest = min(expiries)[1] if expiries else 0
        login_acct = _extract_annto_login_user(cookies)
        display_name = extract_annto_display_name(meta.get("displayName"))
        return {
            "savedAt": meta.get("savedAt", ""),
            "source": meta.get("source", ""),
            "count": len(cookies),
            "hasHeader": bool(self.cookie_header()),
            "loginUser": format_annto_login_user(display_name, login_acct),
            "loginAccount": login_acct,
            "displayName": display_name,
            "earliestExpiresAt": (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(earliest)) if earliest else ""),
            "earliestExpiresInSec": (int(earliest - now) if earliest else -1),
            "cookies": items,
        }

    def import_cookie_string(self, cookie_text):
        """导入手工粘贴的 Cookie 字符串，如 apmUser=xx; MAS_TGC=yy; ..."""
        cookie_text = (cookie_text or "").strip()
        if cookie_text.lower().startswith("cookie:"):
            cookie_text = cookie_text[7:].strip()
        pairs = []
        for seg in cookie_text.replace("\n", ";").split(";"):
            seg = seg.strip()
            if not seg or "=" not in seg:
                continue
            name, value = seg.split("=", 1)
            name = name.strip()
            if name:
                pairs.append({"name": name, "value": value.strip(), "domain": ".annto.com",
                              "path": "/", "expires": 0})
        if not pairs:
            raise AnntoError("未解析到有效的 Cookie 键值对")
        self.save(pairs, source="manual")
        return len(pairs)

    # ---------- 请求 ----------
    def _headers(self):
        problem = self.auth_problem()
        if problem:
            raise AnntoError(problem, need_login=True)
        cookie = self.cookie_header()
        return {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "sec-ch-ua": '"Google Chrome";v="158", "Chromium";v="158", "Not_A Brand";v="24"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Priority": "u=1, i",
            "tenantCode": "annto",
            "Origin": "https://el.annto.com",
            "Referer": "https://el.annto.com/",
            "User-Agent": UA,
            "X-Device-Info": "%7B%22webUrl%22%3A%22https%3A%2F%2Fel.annto.com%2F%23%2FmicroLsp%2Fperformance%2Fdispatch-order%22%7D",
            "Cookie": cookie,
        }

    def _post(self, payload, timeout=30, url=None):
        """带节流与限流重试的接口请求。"""
        if requests is None:
            raise AnntoError("缺少 requests 依赖：%s" % _REQ_IMPORT_ERR)
        last_err = None
        for attempt in range(4):
            with self._api_lock:
                gap = time.time() - self._last_call_ts
                # 1~2 秒随机抖动，翻页/重试都不固定节奏
                target = random.uniform(self.min_interval, self.max_interval)
                if gap < target:
                    time.sleep(target - gap)
                self._last_call_ts = time.time()
            try:
                data = self._post_once(payload, timeout, url=url or API_URL)
                return data
            except AnntoError as exc:
                msg = str(exc)
                last_err = exc
                if exc.need_login:
                    raise
                # 触发平台频率限制：稍等后重试
                if ("频繁" in msg or "稍后" in msg) and attempt < 3:
                    time.sleep(1.5 + attempt * 1.0)
                    continue
                raise
        raise last_err

    def _post_once(self, payload, timeout=30, url=None):
        try:
            resp = requests.post(url or API_URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers=self._headers(), timeout=timeout)
        except AnntoError:
            raise
        except Exception as exc:
            raise AnntoError("请求安得接口失败：%s" % exc)
        if resp.status_code in (401, 403):
            raise AnntoError("登录凭据已失效（HTTP %d）" % resp.status_code, need_login=True)
        if resp.status_code != 200:
            raise AnntoError("安得接口返回异常（HTTP %d）" % resp.status_code)
        text = resp.text or ""
        try:
            data = resp.json()
        except Exception:
            if "<html" in text.lower() or "login" in text.lower():
                raise AnntoError("登录凭据已失效或接口被重定向到登录页", need_login=True)
            raise AnntoError("安得接口返回了无法解析的内容")
        if not isinstance(data, dict):
            raise AnntoError("安得接口返回格式异常")
        code = str(data.get("code"))
        if code not in ("0", "200"):
            msg = str(data.get("msg") or data.get("errMsg") or data.get("message") or "接口返回异常")
            need_login = any(k in msg for k in ("登录", "认证", "token", "Token", "权限", "未授权", "鉴权"))
            raise AnntoError("安得接口返回错误：%s（code=%s）" % (msg, code), need_login=need_login)
        return data

    def _reject_silent_logout(self):
        """查到 0 单时再确认一次：近 30 天也是 0 单，说明登录在平台那边已经失效，不能当成「没有单」。"""
        today = datetime.date.today()
        data = self._post({"pageSize": 1, "pageNo": 1, "param": {
            "createTimeStart": (today - datetime.timedelta(days=EMPTY_CHECK_DAYS)).strftime("%Y-%m-%d 00:00:00"),
            "createTimeEnd": today.strftime("%Y-%m-%d 23:59:59"), "carrierCodeList": list(self.carriers)}}, timeout=20)
        if not ((data.get("data") or {}).get("list") or []):
            raise AnntoError("近 %d 天一单都查不到，登录多半已经失效，请重新登录" % EMPTY_CHECK_DAYS, need_login=True)

    def probe(self):
        """探测登录凭据是否有效。返回 (ok, message)。"""
        today = datetime.date.today()
        start = today.strftime("%Y-%m-%d 00:00:00")
        end = today.strftime("%Y-%m-%d 23:59:59")
        try:
            data = self._post({"pageSize": 1, "pageNo": 1, "param": {
                "createTimeStart": start, "createTimeEnd": end, "carrierCodeList": list(self.carriers)}}, timeout=20)
            if not ((data.get("data") or {}).get("list") or []):
                self._reject_silent_logout()       # 今天还没有单时，光看 code=0 分不清是没单还是没登录
            return True, "凭据有效"
        except AnntoError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, str(exc)

    def row_in_scope(self, r):
        """账号级数据范围过滤：sites（服务平台）/ dest_cities（送货地级市）任一配置即生效；空则全部通过。"""
        if self.sites:
            site = str(r.get("siteName") or "").strip()
            if not any((w == site) or (w in site) or (site and site in w) for w in self.sites):
                return False
        if self.dest_cities:
            city_txt = str(r.get("receiverCityName") or "") + " " + str(r.get("receiverDistrictName") or "")
            addr = str(r.get("receiverDetailAddr") or "")
            hit = False
            for c in self.dest_cities:
                core = c[:-1] if (c.endswith("市") and len(c) > 2) else c
                if not core:
                    continue
                if core in city_txt or ((core + "市") in addr) or (core + "县" in addr):
                    hit = True
                    break
            if not hit:
                return False
        return True

    def query_by_page(self, start_dt, end_dt, page_size=100, max_pages=200, extra_param=None,
                      on_progress=None, cancel_check=None):
        """按创建时间区间翻页查询全部发车单记录（可带与网页一致的筛选条件）。返回 list[dict]。"""
        all_rows = []
        seen_ids = set()
        for page_no in range(1, max_pages + 1):
            if cancel_check:
                cancel_check()
            param = {
                "createTimeStart": start_dt,
                "createTimeEnd": end_dt,
            }
            if extra_param:
                for k, v in extra_param.items():
                    if k == "carrierCodeList":
                        continue
                    if v is None or v == "" or v == []:
                        continue
                    param[k] = v
            # 强制只查本账号负责的承运商（写在 extra 之后，任何调用方都无法覆盖或去掉）
            param["carrierCodeList"] = list(self.carriers)
            data = self._post({
                "pageSize": page_size,
                "pageNo": page_no,
                "param": param,
            })
            d = data.get("data") or {}
            rows = d.get("list") or []
            if not rows:
                if page_no == 1:
                    self._reject_silent_logout()   # 装齐回查也走这里：误当成「没有单」会把没装齐的车放行
                break
            new_count = 0
            for r in rows:
                # 防御：返回记录若带承运商编码且不是本承运商，直接丢弃（不进入后续处理）
                rc = str(r.get("carrierCode") or "").strip()
                if rc and rc not in self.carriers:
                    continue
                rid = r.get("id") or r.get("dispatchNo")
                if rid is not None:
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                new_count += 1
                # 账号级范围过滤（如 无锡基干中心 + 报价表城市）：不影响翻页，仅决定是否收入结果
                if not self.row_in_scope(r):
                    continue
                all_rows.append(r)
            if on_progress:
                try:
                    on_progress("page", self.account_name, page_no, len(rows), len(all_rows))
                except Exception:
                    pass
            if len(rows) < page_size or new_count == 0:
                break
        return all_rows

    def query_items(self, dispatch_no, timeout=30):
        """查询一张派车单（CP 单号）的商品维度明细（只读）。返回 list[dict]。"""
        cp = str(dispatch_no or "").strip()
        if not cp:
            return []
        data = self._post({"dispatchNo": cp}, timeout=timeout, url=ITEM_URL)
        rows = data.get("data")
        return rows if isinstance(rows, list) else []


# ---------------- 通过 ego lite 刷新登录 Cookie（仅取 Cookie，不做点击操作） ----------------

def find_ego():
    cands = []
    env = os.environ.get("EGO_BROWSER_PATH")
    if env:
        cands.append(env)
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        cands.append(os.path.join(local, "Citro Labs", "ego lite", "Application", "Current", "ego-browser.exe"))
    cands.append(os.path.join("C:\\Program Files", "Citro Labs", "ego lite", "Application", "Current", "ego-browser.exe"))
    cands.append(os.path.join("C:\\Program Files (x86)", "Citro Labs", "ego lite", "Application", "Current", "ego-browser.exe"))
    cands.append(os.path.join(os.path.expanduser("~"), ".local", "share", "ego", "active_version_dir", "ego-browser.exe"))
    w = shutil.which("ego-browser")
    if w:
        cands.append(w)
    for c in cands:
        try:
            if c and os.path.exists(c):
                return c
        except Exception:
            continue
    return None


_COOKIE_JS = r'''
const fs = await import("node:fs/promises");
const OUT = __OUT__;
const NAME = "更新登录Cookie";
const res = { ok: false, needLogin: false, cookies: [], message: "" };
let task = null;
try {
  try { task = await useTaskSpace(NAME); }
  catch (e1) {
    try { task = await takeOverTaskSpace(NAME); }
    catch (e2) { task = await createTaskSpace(NAME); }
  }
  let page;
  try { page = task.page("p1"); } catch (e) { page = task.userPage ? task.userPage() : task.page("p1"); }
  await page.goto("https://el.annto.com/#/microLsp/performance/dispatch-order");
  try {
    await page.waitForFunction(
      () => location.hash.includes("login") || document.body.innerText.trim().length > 20,
      undefined, { timeout: 45000 }
    );
  } catch (e) {}
  const url = await page.url();
  if (url.includes("/login")) {
    res.needLogin = true;
    res.message = "登录态已失效，需要在 ego lite 窗口中重新登录";
  } else {
    try { await page.waitForFunction(() => /\u5171\s*\d+\s*\u6761/.test(document.body.innerText), undefined, { timeout: 15000 }); } catch (e) {}
    await page.events();
    await page.cdp("Network.enable");
    const all = await page.cdp("Network.getAllCookies");
    res.cookies = (all.cookies || []).filter(c => /annto/i.test(c.domain));
    res.ok = res.cookies.length > 0;
    if (!res.ok) res.message = "未读取到安得域 Cookie";
  }
  await fs.writeFile(OUT, JSON.stringify(res), "utf8");
  if (task) {
    try { if (res.needLogin) await task.handOff(); else await task.finish({ keep: [] }); } catch (e) {}
  }
} catch (err) {
  res.message = String((err && err.message) || err);
  try { await fs.writeFile(OUT, JSON.stringify(res), "utf8"); } catch (e) {}
}
'''


def refresh_cookies_via_ego(client, timeout=150):
    """打开 ego lite 的已登录页面，导出最新 Cookie 并保存到 client。

    返回 dict: {ok, needLogin, message, count}
    """
    ego = find_ego()
    if not ego:
        return {"ok": False, "needLogin": False, "message": "未找到 ego lite（ego-browser.exe）", "count": 0}
    os.makedirs(CACHE_DIR, exist_ok=True)
    out_path = os.path.join(CACHE_DIR, "cookie_refresh_%s.json" % uuid.uuid4().hex[:8])
    script = _COOKIE_JS.replace("__OUT__", json.dumps(out_path.replace("\\", "/")))
    try:
        proc = subprocess.run([ego, "nodejs"], input=script, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout, cwd=BASE_DIR)
    except subprocess.TimeoutExpired:
        return {"ok": False, "needLogin": False, "message": "刷新登录凭据超时", "count": 0}
    except Exception as exc:
        return {"ok": False, "needLogin": False, "message": "调用 ego lite 失败：%s" % exc, "count": 0}
    if not os.path.exists(out_path):
        detail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()[-300:]
        return {"ok": False, "needLogin": False, "message": "刷新登录凭据无返回" + ("：" + detail if detail else ""), "count": 0}
    try:
        with open(out_path, "r", encoding="utf-8") as f:
            res = json.load(f)
    except Exception as exc:
        return {"ok": False, "needLogin": False, "message": "读取刷新结果失败：%s" % exc, "count": 0}
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass
    if res.get("needLogin"):
        return {"ok": False, "needLogin": True, "message": res.get("message") or "登录态已失效，需要在 ego lite 窗口中重新登录", "count": 0}
    if not res.get("ok"):
        return {"ok": False, "needLogin": False, "message": res.get("message") or "刷新登录凭据失败", "count": 0}
    cookies = res.get("cookies") or []
    client.save(cookies, source="ego")
    return {"ok": True, "needLogin": False, "message": "登录凭据已更新（%d 条）" % len(cookies), "count": len(cookies)}


# ---------------- 独立 Chrome 窗口（专用配置目录）读取 Cookie：用于第二个账号，互不干扰主账号 ----------------

DOMESTIC_PROXY_BYPASS = (
    "*.annto.com;*.annto.com.cn;*.midea.com;*.midea.com.cn;"
    "*.hengan.com;*.hengan.com.cn;*.konka.com;*.konka.com.cn;localhost;127.0.0.1"
)

CDP_SKIP_ARGS = [
    "--no-first-run", "--no-default-browser-check", "--remote-allow-origins=*",
    "--disable-extensions", "--disable-sync", "--disable-component-update",
    "--disable-default-apps", "--disable-background-networking",
    "--disable-background-mode", "--disable-features=msEdgeStartupBoost,Translate,OptimizationHints",
    "--proxy-bypass-list=" + DOMESTIC_PROXY_BYPASS,
]
_NO_PROXY = {"http": None, "https": None}


def find_chrome():
    """定位本机 Edge / Chrome（优先 Edge，Windows 开箱即有，不依赖 ego）。"""
    cands = []
    env = os.environ.get("CHROME_PATH")
    if env:
        cands.append(env)
    pf = os.environ.get("ProgramFiles") or r"C:/Program Files"
    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:/Program Files (x86)"
    local = os.environ.get("LOCALAPPDATA") or ""
    cands.append(os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"))
    cands.append(os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"))
    cands.append(os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"))
    cands.append(os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"))
    if local:
        cands.append(os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"))
    for c in cands:
        try:
            if c and os.path.exists(c):
                return c
        except Exception:
            continue
    return shutil.which("msedge.exe") or shutil.which("chrome.exe")


def _tcp_listening(host, port, timeout=0.15):
    """快速探测本机端口是否在监听（本机存活端口握手 <1ms，未监听端口 0.15s 即返回，避免 Windows 2s SYN 重试卡顿）。"""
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


def _cdp_base_url(port, timeout=1.5):
    """兼容 Windows 上 Edge 绑定 IPv4(127.0.0.1) 或 IPv6([::1]) 的调试端口，并绕过系统代理。"""
    p = int(port)
    for raw_host, url_host in (("127.0.0.1", "127.0.0.1"), ("::1", "[::1]")):
        if not _tcp_listening(raw_host, p, timeout=min(0.15, float(timeout))):
            continue
        base = "http://%s:%d" % (url_host, p)
        try:
            r = requests.get(base + "/json/version", timeout=timeout, proxies=_NO_PROXY)
            if r.status_code == 200:
                return base
        except Exception:
            continue
    return ""


def _pick_free_port(preferred):
    """首选端口在 IPv4 上未被占用时直接沿用；若被代理/其他程序临时占用则动态分配空闲端口。"""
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


_UI_NAME_STOPWORDS = {
    "首页", "退出", "注销", "退出登录", "工作台", "消息", "通知", "设置", "帮助", "菜单",
    "全部", "中心", "安得", "管理", "系统", "平台", "切换", "登录", "运输", "运单",
    "发车", "看板", "个人中心", "简体", "中文", "英文", "服务", "订单", "查询", "导出",
}

READ_ANNTO_USER_JS = r"""(function () {
  try {
    var stop = /^(首页|退出|注销|退出登录|工作台|消息|通知|设置|帮助|菜单|全部|中心|安得|管理|系统|平台|切换|登录|运输|运单|发车|看板|个人中心|简体|中文|英文|服务|订单|查询|导出)$/;
    var ok = function (s) {
      s = String(s || '').replace(/\s+/g, ' ').trim();
      return /^[\u4e00-\u9fa5]{2,5}$/.test(s) && !stop.test(s) ? s : '';
    };
    var keys = ['realName', 'nickName', 'userRealName', 'employeeName', 'staffName', 'trueName', 'chineseName', 'userName', 'name'];
    var scanObj = function (o, depth) {
      if (!o || typeof o !== 'object' || depth > 4) return '';
      for (var i = 0; i < keys.length; i++) {
        var hit = ok(o[keys[i]]);
        if (hit) return hit;
      }
      var ks = Object.keys(o);
      for (var j = 0; j < ks.length; j++) {
        var lk = ks[j].toLowerCase();
        if (/(pass|pwd|token|secret|auth|cookie)/.test(lk)) continue;
        if (o[ks[j]] && typeof o[ks[j]] === 'object') {
          var sub = scanObj(o[ks[j]], depth + 1);
          if (sub) return sub;
        }
      }
      return '';
    };
    var stores = [window.localStorage, window.sessionStorage];
    for (var si = 0; si < stores.length; si++) {
      var st = stores[si];
      if (!st) continue;
      for (var k = 0; k < st.length && k < 60; k++) {
        var key = st.key(k) || '';
        if (!/(user|login|account|profile|info)/i.test(key) || /(token|secret|auth|pwd)/i.test(key)) continue;
        var val = st.getItem(key) || '';
        if (val.length > 50000) continue;
        var direct = ok(val);
        if (direct) return JSON.stringify({ name: direct });
        if (val.charAt(0) === '{') {
          try {
            var found = scanObj(JSON.parse(val), 0);
            if (found) return JSON.stringify({ name: found });
          } catch (e) {}
        }
      }
    }
    var sels = [
      'header [class*="user"]', '.el-header [class*="user"]', '.ant-layout-header [class*="user"]',
      '.header-right span', '.user-name', '.username', '.el-dropdown-link', '.ant-dropdown-trigger',
      'header span', '.el-header span', '.ant-layout-header span',
      '[class*="header"] span', '[class*="topbar"] span', '[class*="navbar"] span'
    ];
    for (var a = 0; a < sels.length; a++) {
      var nodes = document.querySelectorAll(sels[a]);
      for (var b = 0; b < nodes.length && b < 40; b++) {
        var n = nodes[b];
        if (!n || (n.children && n.children.length > 2)) continue;
        var hit = ok(n.textContent);
        if (hit) return JSON.stringify({ name: hit });
      }
    }
    var w = window.innerWidth || 1280;
    var all = document.querySelectorAll('span, div, a, p, b');
    for (var idx = 0; idx < all.length && idx < 400; idx++) {
      var el = all[idx];
      if (!el || el.children.length > 1) continue;
      var txt = ok(el.textContent);
      if (!txt) continue;
      var rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0 && rect.top >= 0 && rect.top < 95 && rect.left > w * 0.55) {
        return JSON.stringify({ name: txt });
      }
    }
    return '{}';
  } catch (e) { return '{}'; }
})()"""


def extract_annto_display_name(raw):
    """提取安得页面右上角展示的中文姓名（如「张佐明」），过滤网址、令牌与常见界面词。"""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        for k in ("name", "realName", "nickName", "displayName", "userRealName", "employeeName", "userName"):
            v = extract_annto_display_name(raw.get(k))
            if v:
                return v
        return ""
    s = str(raw).strip()
    if not s or len(s) > 400 or "://" in s:
        return ""
    if s.startswith("{") and s.endswith("}"):
        try:
            return extract_annto_display_name(json.loads(s))
        except Exception:
            return ""
    s = " ".join(s.split())
    if 2 <= len(s) <= 5 and all("\u4e00" <= ch <= "\u9fff" for ch in s) and s not in _UI_NAME_STOPWORDS:
        return s
    return ""


def format_annto_login_user(display_name, account_code):
    dn = extract_annto_display_name(display_name)
    ac = str(account_code or "").strip()
    if dn and ac and dn.lower() != ac.lower():
        return "%s（%s）" % (dn, ac)
    return dn or ac


def _extract_annto_login_user(cookies):
    """从安得域 Cookie 中提取真实登录用户名（apmUser，如 hc000870），不含敏感令牌值。"""
    for c in cookies or []:
        if str(c.get("name") or "").strip().lower() == "apmuser":
            val = urllib.parse.unquote(str(c.get("value") or "")).strip()
            if val:
                return val
    return ""


def clear_profile_session(profile_dir):
    """仅清理单个独立浏览器目录内的登录 Cookie/Storage，绝不影响其他账号槽位。"""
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


def _close_cdp_browser(port):
    try:
        import websocket
        base = _cdp_base_url(port, timeout=3)
        if not base:
            return
        r = requests.get(base + "/json/version", timeout=3, proxies=_NO_PROXY)
        ws_url = (r.json() or {}).get("webSocketDebuggerUrl")
        if ws_url:
            ws = websocket.create_connection(ws_url, timeout=5, suppress_origin=True)
            ws.send(json.dumps({"id": 1, "method": "Browser.close", "params": {}}))
            ws.close()
    except Exception:
        pass


def _cdp_alive(port, timeout=2):
    return bool(_cdp_base_url(port, timeout=timeout))


def ensure_cdp_browser(profile_dir, port=9333, url=PAGE_URL, wait=22, skip_alive_check=False):
    """若独立 Chrome 没在跑则用同一个配置目录重新拉起（保留上次登录态）；返回是否已可连接。"""
    if not profile_dir:
        return False
    if not skip_alive_check and _cdp_alive(port):
        return True
    chrome = find_chrome()
    if not chrome:
        return False
    try:
        os.makedirs(profile_dir, exist_ok=True)
        args = [chrome, "--user-data-dir=%s" % profile_dir, "--remote-debugging-port=%d" % int(port)] + CDP_SKIP_ARGS + \
               ["--new-window", url]
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(args, creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except Exception:
        return False
    deadline = time.time() + wait
    while time.time() < deadline:
        if _cdp_alive(port):
            time.sleep(0.15)
            return True
        time.sleep(0.15)
    return False


def _pick_annto_target(port, timeout=5):
    base = _cdp_base_url(port, timeout=timeout)
    if not base:
        return None
    r = requests.get(base + "/json", timeout=timeout, proxies=_NO_PROXY)
    targets = r.json() or []
    pages = [t for t in targets if t.get("type") == "page"]
    pages.sort(key=lambda t: (0 if "annto" in (t.get("url") or "") else 1))
    return pages[0] if pages else None


def read_cookies_via_cdp(port=9333, reload_page=True, timeout=25):
    """连接独立 Chrome 的调试端口，读取安得域 Cookie（不点击页面、不输入任何账号密码）。
    返回 {ok, needLogin, cookies, pageUrl, message}。"""
    if not _cdp_alive(port):
        return {"ok": False, "needLogin": False, "cookies": [], "pageUrl": "",
                "message": "独立浏览器未运行（调试端口 %d 无响应）" % int(port)}
    try:
        import websocket  # websocket-client（放在 pylibs 目录）
    except Exception as exc:
        return {"ok": False, "needLogin": False, "cookies": [], "pageUrl": "",
                "message": "缺少 websocket-client 依赖：%s" % exc}
    tgt = None
    deadline = time.time() + 8
    while time.time() < deadline:
        try:
            tgt = _pick_annto_target(port)
            if tgt:
                break
        except Exception:
            pass
        time.sleep(0.5)
    if not tgt:
        return {"ok": False, "needLogin": False, "cookies": [], "pageUrl": "",
                "message": "独立浏览器里没有可用的页面"}
    ws = None
    try:
        ws = websocket.create_connection(tgt["webSocketDebuggerUrl"], timeout=timeout, suppress_origin=True)

        def cmd(i, method, params=None):
            ws.send(json.dumps({"id": i, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == i:
                    return msg

        if reload_page:
            try:
                cmd(1, "Page.reload", {"ignoreCache": False})
            except Exception:
                pass
            time.sleep(3.2)
        url = ""
        try:
            r = cmd(2, "Runtime.evaluate", {"expression": "location.href", "returnByValue": True})
            url = str((r.get("result") or {}).get("result", {}).get("value") or "")
        except Exception:
            pass
        r = cmd(3, "Network.getAllCookies")
        allc = (r.get("result") or {}).get("cookies") or []
        cookies = [c for c in allc if "annto" in str(c.get("domain") or "")]
        if "/login" in url:
            return {"ok": False, "needLogin": True, "cookies": cookies, "pageUrl": url,
                    "message": "独立浏览器停在登录页，需要输入账号密码重新登录"}
        if not cookies:
            return {"ok": False, "needLogin": False, "cookies": [], "pageUrl": url,
                    "message": "未读取到安得域 Cookie"}
        problem = auth_problem(cookies)
        if problem:                                # 页面还没跳到登录页、或还没登录完：不能当成已登录
            return {"ok": False, "needLogin": False, "noAuth": True, "cookies": [], "pageUrl": url, "displayName": "", "message": problem}
        display_name = ""
        try:
            r_name = cmd(4, "Runtime.evaluate", {"expression": READ_ANNTO_USER_JS, "returnByValue": True})
            raw_name = (r_name.get("result") or {}).get("result", {}).get("value")
            display_name = extract_annto_display_name(raw_name)
        except Exception:
            pass
        return {"ok": True, "needLogin": False, "cookies": cookies, "pageUrl": url, "displayName": display_name, "message": ""}
    except Exception as exc:
        return {"ok": False, "needLogin": False, "cookies": [], "pageUrl": "", "message": "读取独立浏览器 Cookie 失败：%s" % exc}
    finally:
        try:
            if ws is not None:
                ws.close()
        except Exception:
            pass


def refresh_cookies_via_cdp(client, port=9333, profile_dir="", auto_launch=True, timeout=25):
    """从独立 Chrome 窗口读取最新 Cookie 保存到 client；浏览器没开时按原配置目录重新拉起后再读。"""
    res = read_cookies_via_cdp(port=port, reload_page=True)
    if (not res.get("ok")) and auto_launch and profile_dir:
        if ensure_cdp_browser(profile_dir, port=port):
            deadline = time.time() + max(8, int(timeout or 25) - 8)
            while time.time() < deadline:
                res = read_cookies_via_cdp(port=port, reload_page=True)
                if res.get("ok") or res.get("needLogin"):
                    break
                time.sleep(1.5)
    if res.get("needLogin") or res.get("noAuth"):
        return {"ok": False, "needLogin": True, "message": res.get("message") or "独立浏览器需要重新登录", "count": 0}
    if not res.get("ok"):
        return {"ok": False, "needLogin": False, "message": res.get("message") or "读取独立浏览器 Cookie 失败", "count": 0}
    cookies = res.get("cookies") or []
    client.save(cookies, source="chrome-cdp", display_name=res.get("displayName"))
    return {"ok": True, "needLogin": False, "message": "登录凭据已更新（%d 条）" % len(cookies), "count": len(cookies)}


# ---------------- 多账号池：每个账号独立 Cookie 文件 + 负责的承运商，查询时合并结果、明细按 CP 归属路由 ----------------

class AnntoAccountPool:
    """对上层暴露与 AnntoClient 相同的查询/探测/凭据接口，内部按账号逐个查询并合并。

    - 账号 A（主账号，cookies.json，承运商 HC000870）继续用 ego lite 刷新；
    - 账号 B（cookies.<id>.json，其余承运商）用独立 Chrome 窗口刷新，凭据文件与主账号完全分开；
    - 某个副账号登录失效时只有它的数据缺失（记入 last_errors，主账号照常返回，不拖垮操作台）。
    """

    def __init__(self, specs=None):
        self._lock = threading.RLock()
        self._cp_owner = {}
        self._status = {}
        self._errors = []
        self._last_results = []
        self._login = {}
        self.accounts = []
        self.reload(specs)

    def reload(self, specs):
        sps = normalize_account_specs(specs)
        accs = []
        for sp in sps:
            path = sp["cookiesFile"]
            if not os.path.isabs(path):
                path = os.path.join(DATA_DIR, path)
            cli = AnntoClient(cookies_path=path, carriers=sp["carriers"],
                              account_id=sp["id"], account_name=sp["name"],
                              sites=sp.get("sites"), dest_cities=sp.get("destCities"))
            acc = dict(sp)
            acc["cookiesPath"] = path
            acc["client"] = cli
            accs.append(acc)
        with self._lock:
            self.accounts = accs

    # ---------- 账号遍历 ----------
    def enabled_accounts(self):
        with self._lock:
            return [a for a in self.accounts if a.get("enabled", True)]

    def primary(self):
        accs = self.enabled_accounts()
        for a in accs:
            if a["id"] == "main":
                return a
        return accs[0] if accs else None

    def get_account(self, aid):
        with self._lock:
            for a in self.accounts:
                if a["id"] == aid:
                    return a
        return None

    def last_errors(self):
        with self._lock:
            return list(self._errors)

    def last_results(self):
        with self._lock:
            return [dict(x) for x in self._last_results]

    def login_statuses(self):
        with self._lock:
            return {k: dict(v) for k, v in self._login.items()}

    def _query_accounts(self):
        accounts = self.enabled_accounts()
        scope = annto_request.get()
        if scope and scope["keys"]:
            accounts = [a for a in accounts if a["id"] in scope["keys"]]
            if len(accounts) != len(scope["keys"]):
                raise AnntoError("所选安得账号不可用，请检查账号设置")
        return accounts

    # ---------- 查询 ----------
    def query_by_page(self, start_dt, end_dt, page_size=100, max_pages=200, extra_param=None,
                      on_progress=None, cancel_check=None):
        merged = []
        seen = set()
        errors = []
        results = []
        accs = self._query_accounts()
        primary = next((a for a in accs if a["id"] == "main"), accs[0] if accs else None)
        for idx_a, acc in enumerate(accs):
            if cancel_check:
                cancel_check()
            cli = acc["client"]
            if on_progress:
                try:
                    on_progress("account_start", acc["name"], idx_a + 1, len(accs), 0)
                except Exception:
                    pass
            try:
                rows = cli.query_by_page(start_dt, end_dt, page_size=page_size, max_pages=max_pages,
                                         extra_param=extra_param, on_progress=on_progress, cancel_check=cancel_check)
            except AnntoError as exc:
                msg = str(exc)
                errors.append("%s：%s" % (acc["name"], msg))
                results.append({"id": acc["id"], "name": acc["name"], "ok": False, "count": 0,
                                "needLogin": bool(exc.need_login), "message": msg})
                with self._lock:
                    self._status[acc["id"]] = {"ok": False, "message": msg,
                                               "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
                if on_progress:
                    try:
                        on_progress("account_error", acc["name"], idx_a + 1, len(accs), msg)
                    except Exception:
                        pass
                if primary is not None and acc["id"] == primary["id"]:
                    with self._lock:
                        self._errors = errors
                        self._last_results = results
                    raise
                continue
            results.append({"id": acc["id"], "name": acc["name"], "ok": True,
                            "count": len(rows or []), "needLogin": False, "message": ""})
            if on_progress:
                try:
                    on_progress("account_done", acc["name"], idx_a + 1, len(accs), len(rows or []))
                except Exception:
                    pass
            with self._lock:
                self._status[acc["id"]] = {"ok": True, "message": "凭据有效",
                                           "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
            for r in rows or []:
                rid = r.get("id") or r.get("dispatchNo")
                cp = str(r.get("dispatchNo") or "").strip()
                if cp:
                    with self._lock:
                        self._cp_owner[cp] = acc["id"]
                key = ("id", rid) if rid is not None else ("cp", cp)
                if key in seen:
                    continue
                seen.add(key)
                r["_accountId"] = acc["id"]
                r["_accountName"] = acc["name"]
                merged.append(r)
            with self._lock:
                if len(self._cp_owner) > 8000:
                    # 只保留最近的归属记录，避免常驻内存膨胀
                    for k in list(self._cp_owner.keys())[:2000]:
                        self._cp_owner.pop(k, None)
        scope = annto_request.get()
        if scope is not None and "results" in scope:
            # 一次查询可能拆成多个日期窗口。有任一段失败就不替换该账号的旧数据。
            for result in results:
                prev = scope["results"].get(result["id"])
                if not prev or prev["ok"]:
                    scope["results"][result["id"]] = dict(result, count=(prev or {}).get("count", 0) + result["count"])
        with self._lock:
            self._errors = errors
            self._last_results = results
        return merged

    def query_items(self, dispatch_no, timeout=30):
        cp = str(dispatch_no or "").strip()
        with self._lock:
            aid = self._cp_owner.get(cp)
        accs = self._query_accounts()
        order = [a for a in accs if a["id"] == aid] + [a for a in accs if a["id"] != aid]
        errs = []
        for acc in order:
            try:
                rows = acc["client"].query_items(cp, timeout=timeout)
            except AnntoError as exc:
                errs.append(exc)
                continue
            if rows:
                return rows
        if errs and len(errs) == len(order):
            raise errs[0]
        return []

    # ---------- 凭据 ----------
    def probe(self):
        accs = self.enabled_accounts()
        bad = []
        for acc in accs:
            try:
                ok, msg = acc["client"].probe()
            except Exception as exc:
                ok, msg = False, str(exc)
            with self._lock:
                self._status[acc["id"]] = {"ok": bool(ok), "message": msg or "",
                                           "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
            if not ok:
                bad.append("%s：%s" % (acc["name"], msg or "登录凭据已失效"))
        if not accs:
            return False, "未配置安得查询账号"
        if bad:
            return False, "；".join(bad)
        return True, ("凭据有效" if len(accs) == 1 else "凭据有效（%d 个账号）" % len(accs))

    def cookie_summary(self):
        p = self.primary()
        if not p:
            return {"savedAt": "", "source": "", "count": 0, "hasHeader": False,
                    "earliestExpiresAt": "", "earliestExpiresInSec": -1, "cookies": []}
        return p["client"].cookie_summary()

    def import_cookie_string(self, cookie_text):
        p = self.primary()
        if not p:
            raise AnntoError("未配置主账号")
        return p["client"].import_cookie_string(cookie_text)

    def account_statuses(self):
        out = []
        for acc in self.enabled_accounts():
            cs = acc["client"].cookie_summary()
            with self._lock:
                st = dict(self._status.get(acc["id"]) or {})
                lg = dict(self._login.get(acc["id"]) or {})
            problem = acc["client"].auth_problem()
            if problem:                            # 不等下一次检测：凭据过期马上显示「需登录」
                st.update(ok=False, message=problem)
            out.append({
                "id": acc["id"], "name": acc["name"], "carriers": list(acc["carriers"]),
                "sites": list(acc.get("sites") or []), "destCities": list(acc.get("destCities") or []),
                "refresh": acc["refresh"], "cookiesFile": os.path.basename(acc["cookiesPath"]),
                "hasBrowserProfile": bool(acc.get("browserProfile")),
                "savedAt": cs.get("savedAt") or "", "source": cs.get("source") or "",
                "loginUser": cs.get("loginUser") or "",
                "loginAccount": cs.get("loginAccount") or "",
                "displayName": cs.get("displayName") or "",
                "earliestExpiresAt": cs.get("earliestExpiresAt") or "",
                "earliestExpiresInSec": cs.get("earliestExpiresInSec", -1),
                "ok": st.get("ok"), "message": st.get("message") or "", "checkedAt": st.get("checkedAt") or "",
                "loginState": lg.get("state") or "", "loginMessage": lg.get("message") or "",
            })
        return out

    def probe_account(self, aid):
        acc = self.get_account(aid)
        if not acc:
            return {"ok": False, "message": "未找到账号：%s" % aid}
        try:
            ok, msg = acc["client"].probe()
        except Exception as exc:
            ok, msg = False, str(exc)
        with self._lock:
            self._status[acc["id"]] = {"ok": bool(ok), "message": msg or "",
                                       "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
        return {"ok": bool(ok), "id": acc["id"], "name": acc["name"], "message": msg or ""}

    def start_login(self, aid, log=lambda m: None, timeout=600, fresh=False):
        """打开各自独立的 Edge/Chrome 窗口供人工登录安得账号，登录完成后自动捕获 Cookie、校验并关窗。
        fresh=True 时先清理该槽位自身的浏览器登录缓存，便于切换不同账号。"""
        acc = self.get_account(aid)
        if not acc:
            raise AnntoError("未找到安得账号：%s" % aid)
        with self._lock:
            if (self._login.get(aid) or {}).get("state") == "waiting":
                return "%s的登录窗口已打开，请在窗口里完成登录" % acc["name"]
            self._login[aid] = {"state": "waiting", "message": "请在弹出的窗口里登录安得【%s】账号" % acc["name"]}

        def _worker():
            pref_port = int(acc.get("browserPort") or (9331 if aid == "main" else 9332))
            prof = acc.get("browserProfile") or os.path.join(PROFILES_DIR, "annto-%s" % aid)
            if fresh:
                if _cdp_alive(pref_port, timeout=1.0):
                    _close_cdp_browser(pref_port)
                    time.sleep(0.9)
                clear_profile_session(prof)
                reused = False
            else:
                reused = _cdp_alive(pref_port, timeout=1.0)
            port = pref_port if reused else _pick_free_port(pref_port)
            cli = acc["client"]
            try:
                if not reused and not ensure_cdp_browser(prof, port=port, url=PAGE_URL, wait=25, skip_alive_check=True):
                    raise AnntoError("未能在端口 %d 拉起独立 Edge/Chrome 窗口" % port)
                deadline = time.time() + int(timeout or 600)
                valid_since = 0.0
                while time.time() < deadline:
                    if not _cdp_alive(port, timeout=1.5):
                        with self._lock:
                            self._login[aid] = {"state": "failed", "message": "登录窗口已关闭，未检测到有效登录"}
                        log("annto login %s: failed window closed" % aid)
                        return
                    res = read_cookies_via_cdp(port=port, reload_page=False, timeout=12)
                    if res.get("ok") and res.get("cookies"):
                        new_user = _extract_annto_login_user(res["cookies"])
                        new_display = extract_annto_display_name(res.get("displayName"))
                        if not new_display:
                            if not valid_since:
                                valid_since = time.time()
                            if time.time() - valid_since < 5.0:
                                time.sleep(0.5)
                                continue
                        dup_acc = None
                        if new_user:
                            for other in self.enabled_accounts():
                                if other["id"] == aid:
                                    continue
                                ocs = other["client"].cookie_summary()
                                other_u = ocs.get("loginAccount") or ocs.get("loginUser") or ""
                                if other_u and other_u.lower() == new_user.lower():
                                    dup_acc = other
                                    break
                        if dup_acc is not None:
                            who_dup = format_annto_login_user(new_display, new_user) or new_user
                            with self._lock:
                                self._login[aid] = {
                                    "state": "failed",
                                    "message": "检测到登录的是【%s】，该用户名已在「%s」登录，请在窗口内退出并改登其他账号" % (
                                        who_dup, dup_acc["name"]),
                                }
                            log("annto login %s rejected duplicate user %s (already in %s)" % (aid, new_user, dup_acc["id"]))
                            return
                        cli.save(res["cookies"], source="edge-cdp", display_name=new_display)
                        ok, msg = cli.probe()
                        if ok:
                            who_ok = format_annto_login_user(new_display, new_user) or acc["name"]
                            with self._lock:
                                self._status[aid] = {"ok": True, "message": "凭据有效",
                                                     "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
                                self._login[aid] = {"state": "ok", "message": "登录成功（%s）" % who_ok}
                            _close_cdp_browser(port)
                            log("annto login %s: ok (%s)" % (aid, who_ok))
                            return
                    time.sleep(0.8)
                with self._lock:
                    self._login[aid] = {"state": "failed", "message": "等待登录超时（10 分钟），请重新点击登录"}
                log("annto login %s: timeout" % aid)
            except Exception as exc:
                with self._lock:
                    self._login[aid] = {"state": "failed", "message": "登录失败：%s" % exc}
                log("annto login %s error: %s" % (aid, exc))

        threading.Thread(target=_worker, name="AnntoLogin-" + aid, daemon=True).start()
        return self._login[aid]["message"]

    def _refresh_one(self, acc):
        cli = acc["client"]
        try:
            if acc["refresh"] in ("chrome-cdp", "edge-cdp"):
                res = refresh_cookies_via_cdp(cli, port=acc.get("browserPort") or 9331,
                                              profile_dir=acc.get("browserProfile") or "")
            else:
                res = refresh_cookies_via_ego(cli)
        except Exception as exc:
            res = {"ok": False, "needLogin": False, "message": "刷新登录凭据失败：%s" % exc, "count": 0}
        if res.get("ok"):
            ok, msg = cli.probe()
            with self._lock:
                self._status[acc["id"]] = {"ok": bool(ok), "message": msg or "",
                                           "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
            if ok:
                res["message"] = "登录凭据已刷新并校验有效（%d 条）" % res.get("count", 0)
            else:
                res["message"] = "已获取凭据但校验未通过：%s" % (msg or "")
                res["ok"] = False
        elif res.get("needLogin"):
            with self._lock:
                self._status[acc["id"]] = {"ok": False, "message": res.get("message") or "登录态已失效",
                                           "checkedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
        out = dict(res)
        out["id"] = acc["id"]
        out["name"] = acc["name"]
        return out

    def refresh_all(self):
        """刷新所有启用账号的凭据（主账号走 ego lite，副账号走独立 Chrome）。返回汇总。"""
        results = []
        bad = []
        need_login = False
        for acc in self.enabled_accounts():
            r = self._refresh_one(acc)
            results.append(r)
            if not r.get("ok"):
                bad.append("%s：%s" % (acc["name"], r.get("message") or "刷新失败"))
            if r.get("needLogin"):
                need_login = True
        ok = bool(results) and not bad
        if ok:
            msg = "登录凭据已刷新并校验有效（%d 个账号）" % len(results) if len(results) > 1 else \
                (results[0].get("message") if results else "")
        else:
            msg = "；".join(bad) if bad else "刷新登录凭据失败"
        return {"ok": ok, "needLogin": need_login, "message": msg, "results": results,
                "count": sum(int(r.get("count") or 0) for r in results)}
