# -*- coding: utf-8 -*-
"""真实数据只读核对：取一次真实单据，新版和 v3.79 各自离线算一遍，逐车比对。

双击「真实数据核对.bat」运行。它保证：
- 始终是测试模式，不连企业微信，不启动定时推送，不发任何消息；
- 主目录只读三个登录文件（cookies.json、cookies.b.json、accounts.json），复制到隔离目录再用，不写主目录；
- 不登录、不打开登录窗口、不刷新凭据，所以不会产生新的登录；
- 只允许四个查询接口，其他任何网络请求直接报错；
- 取完数就断网，并删掉复制过来的登录信息；之后打开的页面只能看。
所有结果写在 E:\\物流\\真实核对，不进 Git。
"""
import argparse
import atexit
import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CREDENTIALS = ("cookies.json", "cookies.b.json", "accounts.json")
SEED_FILES = ("sent_history.json", "driver_plate_fix.json")
NO_LOGIN = "核对模式不登录，避免影响同事正在用的登录。请关掉窗口，和同事商量好时间后再处理登录。"
V379 = os.path.join("分支其他人做", "新版本", "发运数据操作台_v3.79_20261225", "发运数据操作台_v3.79")


class Stop(Exception):
    pass


def say(text=""):
    print(text, flush=True)


def find_up(relative, need):
    """从本程序所在位置往上找，例如 E:\\物流 下的「发运操作台」。"""
    here = APP
    while True:
        path = os.path.join(here, relative)
        if os.path.isfile(os.path.join(path, need)):
            return path
        parent = os.path.dirname(here)
        if parent == here:
            return ""
        here = parent


def inside(path, folder):
    path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    return path == folder or path.startswith(folder + os.sep)


def stamp(folder):
    out = {}
    for name in CREDENTIALS:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            st = os.stat(path)
            out[name] = (st.st_mtime_ns, st.st_size)
    return out


def prepare(source, work):
    """建隔离目录，复制登录文件。返回运行目录。"""
    if inside(work, source) or inside(work, APP):
        raise Stop("核对目录不能放在程序目录里：%s" % work)
    data = os.path.join(work, "运行数据")
    shutil.rmtree(data, ignore_errors=True)        # 上次核对的运行数据不带进这一次
    os.makedirs(os.path.join(data, ".cache"), exist_ok=True)
    os.makedirs(os.path.join(work, "结果"), exist_ok=True)
    os.makedirs(os.path.join(work, "同事资料"), exist_ok=True)
    found = []
    for name in CREDENTIALS:
        path = os.path.join(source, name)
        if os.path.isfile(path):
            shutil.copyfile(path, os.path.join(data, name))
            found.append(name)
    if not found:
        raise Stop("在 %s 没有找到登录文件" % source)
    path = os.path.join(data, "accounts.json")
    if os.path.isfile(path):                       # 里面记着主目录的浏览器目录，改成隔离目录
        with open(path, encoding="utf-8") as f:
            accounts = json.load(f)
        for a in accounts.get("accounts") or []:
            a["profileDir"] = os.path.join(data, "profiles", "hengan-%s" % a.get("key"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(accounts, f, ensure_ascii=False)
    with open(os.path.join(APP, "config.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)                         # 用示例配置：业务范围一样，但没有任何企业微信密钥
    cfg["localExportDir"] = os.path.join(work, "运行数据", "导出")
    cfg["dailyPush"]["enabled"] = False
    with open(os.path.join(data, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    return data


def forget(data):
    """删掉复制过来的登录信息。恒安账号名单留着给页面显示，令牌去掉。"""
    for name in CREDENTIALS:
        path = os.path.join(data, name)
        if os.path.isfile(path + ".tmp"):
            os.remove(path + ".tmp")
        if not os.path.isfile(path):
            continue
        accounts = None
        if name == "accounts.json":
            with open(path, encoding="utf-8") as f:
                accounts = json.load(f).get("accounts") or []
        os.remove(path)
        if accounts is not None:
            keep = [{k: a.get(k) for k in ("key", "name", "status", "lastMsg", "lastOkAt", "expireAt", "profileDir")} for a in accounts]
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"accounts": keep}, f, ensure_ascii=False)


def guard(S):
    """只放行四个查询接口；登录、刷新凭据、企业微信和打开浏览器登录窗口全部挡住。"""
    import annto_client as AC
    import konka_accounts as KA
    import requests
    allowed = {("POST", AC.API_URL), ("POST", AC.ITEM_URL), ("POST", S.HENGAN_CONSOLE.HA.API_PAGE), ("GET", S.HENGAN_CONSOLE.HA.API_ITEMS)}
    real = requests.sessions.Session.request
    count = {"n": 0, "open": True}

    def request(self, method, url, **kw):
        if not count["open"]:
            raise RuntimeError("核对已经完成，这个页面只能看，不再联网取数")
        if (str(method).upper(), url) not in allowed:
            raise RuntimeError("核对模式不允许访问：%s" % url)
        count["n"] += 1
        kw["allow_redirects"] = False              # 登录失效时接口会跳去登录页，不跟过去
        return real(self, method, url, **kw)
    requests.sessions.Session.request = request

    def refuse(*args, **kwargs):
        raise RuntimeError(NO_LOGIN)
    for owner, names in ((S, ("refresh_cookie_now", "refresh_cookies_via_ego", "start_login")), (S.HENGAN_CONSOLE.HA, ("start_login", "launch_chrome")),
                         (KA, ("start_login",)), (AC, ("refresh_cookies_via_ego", "refresh_cookies_via_cdp")), (type(S.ANNTO), ("start_login",)),
                         (type(S.SERVICE), ("start", "call"))):
        for name in names:
            if hasattr(owner, name):
                setattr(owner, name, refuse)
    return count


def check_logins(S, only=""):
    """逐个账号查一条单据，看登录还有没有效。返回 [{platform,key,name,ok,message}]。"""
    out = []
    for acc in S.ANNTO.enabled_accounts() if only != "hengan" else []:
        ok, msg = acc["client"].probe()
        out.append({"platform": "annto", "key": acc["id"], "name": acc["name"], "ok": bool(ok), "message": "" if ok else msg, "count": 0})
    if only == "annto":
        return out
    HA = S.HENGAN_CONSOLE.HA
    data = HA.load_accounts()
    for acc in data["accounts"]:
        r = HA.check_account(acc)
        out.append({"platform": "hengan", "key": acc["key"], "name": acc["name"], "ok": bool(r["ok"]), "message": "" if r["ok"] else r["msg"], "count": 0})
    HA.save_accounts(data)
    return out


def record(S, raw):
    """取数时顺手把接口返回的原始单据记下来，供离线重放。"""
    for acc in S.ANNTO.enabled_accounts():
        def post(payload, timeout=30, url=None, real=acc["client"]._post, key=acc["id"]):
            data = real(payload, timeout=timeout, url=url)
            if "dispatchNo" in payload:
                raw["anntoItems"][payload["dispatchNo"]] = data.get("data") or []
            else:
                box = raw["annto"].setdefault(key, {"orders": {}})["orders"]
                for o in (data.get("data") or {}).get("list") or []:
                    box[str(o.get("dispatchNo"))] = json.loads(json.dumps(o))
            return data
        acc["client"]._post = post
    HA = S.HENGAN_CONSOLE.HA
    page, items = HA.query_dispatch_page, HA.query_dispatch_items

    def query_page(acc, *args, **kw):
        status, j = page(acc, *args, **kw)
        if status == 200 and j.get("code") == 0:
            box = raw["hengan"].setdefault(acc["key"], {"name": acc["name"], "orders": {}, "items": {}})["orders"]
            for o in (j.get("data") or {}).get("records") or []:
                box[str(o.get("id"))] = json.loads(json.dumps(o))
        return status, j

    def query_items(acc, dispatch_id):
        status, j = items(acc, dispatch_id)
        if status == 200 and j.get("code") == 0:
            raw["hengan"].setdefault(acc["key"], {"name": acc["name"], "orders": {}, "items": {}})["items"][str(dispatch_id)] = j.get("data") or []
        return status, j
    HA.query_dispatch_page, HA.query_dispatch_items = query_page, query_items


def fetch(S, logins, raw):
    def run(platform, action):
        """取一个平台。没取成的账号标出原因，不参与比对。"""
        mine = [x for x in logins if x["platform"] == platform]
        try:
            state = action([x["key"] for x in mine if x["ok"]])
            failed = {r["key"]: r.get("message") or "取数失败" for r in state.get("scopeResults") or [] if not r.get("ok")}
        except Exception as exc:
            failed = {x["key"]: str(exc) for x in mine}
        for x in mine:
            if x["ok"] and x["key"] in failed:
                x.update(ok=False, message=failed[x["key"]])
            if not x["ok"]:
                raw[platform].pop(x["key"], None)
            x["count"] = len(raw[platform][x["key"]]["orders"]) if x["key"] in raw[platform] else 0

    def annto(keys):
        state = S.run_export_data(raw["start"], raw["end"], save_local=False, workspace=True,
                                  account_keys=keys if len(keys) < len(S.ANNTO.enabled_accounts()) else [])
        if S.plate_history(force=True).get("refreshFailed"):     # 清水要看近 30 天，两个版本都从这里取
            raise RuntimeError("清水近 30 天的单据没有取成")
        return state
    if any(x["ok"] for x in logins if x["platform"] == "annto"):
        say("正在取安得的单据和明细。每次请求隔 1～2 秒，大约要 3～10 分钟……")
        run("annto", annto)
    if any(x["ok"] for x in logins if x["platform"] == "hengan"):
        say("正在取恒安的派车单……")
        run("hengan", lambda keys: S.HENGAN_CONSOLE.run_query(raw["start"], raw["end"], base_keys=keys))


def dump(raw, path):
    out = dict(raw, annto={k: {"orders": list(v["orders"].values())} for k, v in raw["annto"].items()},
               hengan={k: {"name": v["name"], "orders": list(v["orders"].values()), "items": v["items"]} for k, v in raw["hengan"].items()})
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def replay(app_dir, raw_path, out_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONSOLE_")}
    env["PYTHONIOENCODING"] = "utf-8"
    log = out_path[:-5] + ".log"
    with open(log, "w", encoding="utf-8") as f:
        code = subprocess.call([sys.executable, "-B", os.path.join(APP, "tools", "replay.py"), app_dir, raw_path, out_path], stdout=f, stderr=f, env=env)
    if code:
        with open(log, encoding="utf-8") as f:
            raise Stop("离线计算失败（%s）：\n%s" % (app_dir, f.read()[-1500:]))
    with open(out_path, encoding="utf-8") as f:
        return json.load(f)


def compare_all(raw, folder, v379, helper, items=None):
    """先当作都没发过，逐车比消息；有同事的发送历史时，再带上历史比一次谁会发、谁会拦。"""
    raw["seed"] = ""
    path, lines = compare(raw, folder, v379, helper, items)
    lines += ["", "比对表：" + path]
    if any(os.path.isfile(os.path.join(helper, name)) for name in SEED_FILES):
        raw["seed"] = helper
        path, more = compare(raw, folder, v379, helper, items, "_带同事发送历史")
        lines += ["", "带上同事的发送历史：", next((x for x in more if x.startswith("安得 ")), "安得没有取成"), "比对表：" + path]
    return lines


def compare(raw, folder, v379, helper, items=None, mark=""):
    """两个版本各重放一遍并出表。items：缺商品明细时补取用的函数。"""
    sys.path.insert(0, os.path.join(APP, "tools"))
    import compare_report
    raw_path = os.path.join(folder, "原始单据.json")
    for turn in range(3):
        plain = dump(raw, raw_path)
        old, new = (replay(d, raw_path, os.path.join(folder, n + mark + ".json")) for d, n in ((v379, "旧版结果"), (APP, "新版结果")))
        missing = sorted({cp for side in (old, new) if side["annto"] for cp in side["annto"]["missingItems"]})
        if not missing or not items or turn == 2:
            break
        say("补取 %d 张单的商品明细……" % len(missing))
        items(missing)
    path = os.path.join(folder, "逐车比对表%s.xlsx" % mark)
    return path, compare_report.build(plain, old, new, path, compare_report.read_exports(helper))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="", help="已经登录过的主目录，只读三个登录文件")
    ap.add_argument("--v379", default="", help="同事 v3.79 的程序目录，只读")
    ap.add_argument("--work", default="", help="核对用的隔离目录")
    ap.add_argument("--only", choices=("annto", "hengan"), default="", help="只核对一个平台")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--yes", action="store_true", help="不等按回车")
    ap.add_argument("--no-page", action="store_true", help="只出表，不打开页面")
    ap.add_argument("--again", default="", help="用上次的结果文件夹重新出表，不联网")
    args = ap.parse_args(argv)
    if args.port == 8765:
        raise Stop("8765 是正式操作台的端口，请换一个。")
    source = args.source or find_up("发运操作台", "cookies.json")
    v379 = args.v379 or find_up(V379, "server.py")
    if not v379:
        raise Stop("没有找到同事的 v3.79 程序目录，请用 --v379 指定。")
    if not source and not args.again:
        raise Stop("没有找到已经登录过的主目录，请用 --source 指定。")
    work = os.path.abspath(args.work or os.path.join(os.path.dirname(source or APP), "真实核对"))
    helper = os.path.join(work, "同事资料")
    if args.again:
        with open(os.path.join(args.again, "原始单据.json"), encoding="utf-8") as f:
            raw = json.load(f)
        for box in list(raw["annto"].values()) + list(raw["hengan"].values()):
            box["orders"] = {str(i): o for i, o in enumerate(box["orders"])}
        folder = os.path.join(work, "结果", datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_重新比对")
        os.makedirs(folder)
        say("\n".join(compare_all(raw, folder, v379, helper)))
        return 0

    say("真实数据只读核对（测试模式，不会往群里发消息）")
    say("登录文件来自：%s（只读复制）" % source)
    say("v3.79 程序：%s（只读）" % v379)
    say("核对目录：%s" % work)
    if not args.yes:
        input("\n确认后按回车开始，不想继续就直接关掉窗口：")
    before = stamp(source)
    data = prepare(source, work)
    atexit.register(forget, data)
    for name in ("CONSOLE_LIVE", "CONSOLE_EXPORT_DIR"):
        os.environ.pop(name, None)
    os.environ["CONSOLE_DATA_DIR"] = data
    os.environ.setdefault("CONSOLE_PYLIBS", os.path.join(data, "none"))
    for name in SEED_FILES:                        # 有同事的发送历史和固定车牌时，页面也按它显示
        target, path = os.path.join(data, ".cache", name), os.path.join(helper, name)
        if os.path.isfile(path):
            shutil.copyfile(path, target)
    sys.path.insert(0, APP)
    import server as S
    count = guard(S)
    say("\n正在检查登录是否有效……")
    logins = check_logins(S, args.only)
    for x in logins:
        say("  %s %s%s" % ("√" if x["ok"] else "×", x["name"], "" if x["ok"] else "：%s" % x["message"]))
    if not any(x["ok"] for x in logins):
        raise Stop("所有登录都失效了，没有取数。先不要重新登录，把这个结果发给我。")
    now = datetime.datetime.now()
    raw = {"at": now.strftime("%Y-%m-%d %H:%M:%S"), "start": str(now.date() - datetime.timedelta(days=2)), "end": str(now.date()),
           "seed": "", "annto": {}, "anntoItems": {}, "hengan": {}, "accounts": logins}
    record(S, raw)
    fetch(S, logins, raw)
    if not raw["annto"] and not raw["hengan"]:
        raise Stop("两个平台都没有取成：\n" + "\n".join("%s：%s" % (x["name"], x["message"]) for x in logins))
    folder = os.path.join(work, "结果", now.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(folder)
    say("取数完成，共请求 %d 次。正在离线计算两个版本……" % count["n"])

    def items(missing):
        for cp in missing:
            S.ANNTO.query_items(cp)
    lines = compare_all(raw, folder, v379, helper, items)
    count["open"] = False
    forget(data)
    say("\n" + "\n".join(lines))
    say("\n主目录登录文件：" + ("没有改动" if stamp(source) == before else "核对期间有变化，可能是主目录的操作台正在运行"))
    if args.no_page:
        return 0
    server = ThreadingHTTPServer(("127.0.0.1", args.port), S.Handler)
    server.daemon_threads = True
    say("\n页面：http://127.0.0.1:%d/ （真实数据，测试模式，发不出去）" % args.port)
    say("只能看，不能再取数。复制过来的登录信息已经删掉，看完直接关窗口。")
    if os.name == "nt":
        threading.Timer(1, lambda: os.startfile("http://127.0.0.1:%d/" % args.port)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Stop as exc:
        say("\n没有完成：%s" % exc)
        code = 1
    except KeyboardInterrupt:
        code = 1
    sys.exit(code)
