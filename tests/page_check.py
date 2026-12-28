# -*- coding: utf-8 -*-
"""页面检查：用虚构数据打开安得两页、恒安页和敏思达两页，在四种屏宽下量列、找截断、对用词。
另对九个维护页测六种尺寸，检查侧栏、图标与常用交互。

用法：python tests/page_check.py [--shots 目录]
- 用本机的 Edge 或 Chrome 无界面运行，自带独立临时目录，不碰日常使用的浏览器；
- 数据来自 tests/demo_server.py，全部虚构，不联网、不发送；
- 找不到浏览器时 test_page_layout.py 会跳过。可用环境变量 CONSOLE_TEST_BROWSER 指定浏览器路径。
"""
import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import websocket

HERE = os.path.dirname(os.path.abspath(__file__))
WIDTHS = [(1366, 768), (1440, 900), (1920, 1080), (2560, 1440)]
PAGES = [("安得普通中心", "annto", "normal"), ("芜湖清水", "annto", "qingshui"), ("恒安", "hengan", ""), ("敏思达待发计划", "konka", "plan"), ("敏思达发运记录", "konka", "records")]
OTHERS = ["groups", "tasks", "records", "accounts", "alias", "policy", "bot", "init", "data"]
# 只做筛选、切换和预览，不提交账号操作或写入接管记录。
MAINTENANCE_CHECKS = {
    "groups": [(".grp-bind summary", ".grp-bind[open]"), ("[data-a=rtAdd]", "[data-a=rtUndo]"),
               ("[data-a=rtUndo]", "[data-a=rtSave]:disabled")],
    "tasks": [("[data-a=dpMode][data-v=daily]", "#f-dpTime"), ("[data-a=dpMode][data-v=interval]", "#f-dpEvery")],
    "records": [("[data-a=logFilter][data-v=uncertain]", "[data-a=logGot]"), ("[data-a=logFilter][data-v=all]", "[data-scr=log]")],
    "alias": [("#builtin summary", "#builtin:not([open])"), ("[data-a=ruleNew]", "#rl-name"),
              ("[data-a=ruleCancel]", "#builtin:not([open])")],
    "policy": [("[data-a=policyPage][data-v=hengan]", "#rule-hg-gate"), ("#rule-hg-gate summary", "#rule-hg-gate[open]"),
               ("[data-a=policyPage][data-v=all]", "#rule-annto-ready")],
    "init": [("[data-a=initLook]", "[data-a=initGo]:disabled"), ("[data-a=initBack]", "[data-a=initLook]")],
}
SKELETON = ["pick", "code", "time", "status", "whole", "plate", "basis", "driver", "from", "account", "group", "to", "qty", "volume", "gross", "no"]
WIDE_ONLY, FOLDED = {"account", "group"}, {"whole", "basis", "gross", "no"}
OWN_NAME = {"basis", "qty", "no"}                 # 只有这三列的名称可以随平台不同
# 待发计划还没有车：同一套列去掉这几列，时间列写计划日期，其余列的顺序、名称和宽度都不变
GONE, RENAMED = {"plan": {"plate", "driver", "group"}}, {"plan": {"time": "计划日期"}}
OPEN_FROM, SIDE_FROM = 1840, 1360
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def find_browser():
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    paths = [os.environ.get("CONSOLE_TEST_BROWSER")] + [os.path.join(r, *p) for r in roots if r for p in (
        ("Microsoft", "Edge", "Application", "msedge.exe"), ("Google", "Chrome", "Application", "chrome.exe"))]
    paths += [shutil.which(n) for n in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser")]
    return next((p for p in paths if p and os.path.isfile(p)), "")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_url(url, proc, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("进程提前退出：%s" % url)
        try:
            return LOCAL.open(url, timeout=2).read()
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("等不到 %s" % url)


class Browser:
    """最小的 Chrome 调试连接，只用到打开、执行脚本、改窗口、按键和截图。"""

    def __init__(self, path):
        self.dir, port = tempfile.mkdtemp(prefix="page-check-"), free_port()
        self.proc = subprocess.Popen([path, "--headless=new", "--remote-debugging-port=%d" % port, "--user-data-dir=" + self.dir, "--remote-allow-origins=*",
                                      "--no-first-run", "--no-default-browser-check", "--disable-gpu", "--no-proxy-server"]
                                     + (["--no-sandbox"] if sys.platform.startswith("linux") else []) + ["about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = None
        try:
            wait_url("http://127.0.0.1:%d/json/version" % port, self.proc)
            page = next(t for t in json.loads(wait_url("http://127.0.0.1:%d/json/list" % port, self.proc)) if t["type"] == "page")
            self.ws, self.n = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=60, http_no_proxy=["127.0.0.1"]), 0
        except Exception:
            self.close()
            raise

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            got = json.loads(self.ws.recv())
            if got.get("id") == self.n:
                if "error" in got:
                    raise RuntimeError("%s：%s" % (method, got["error"]))
                return got["result"]

    def js(self, code):
        got = self.call("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True)
        if got.get("exceptionDetails"):
            raise RuntimeError(json.dumps(got["exceptionDetails"], ensure_ascii=False)[:600])
        return got["result"].get("value")

    def until(self, code, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            if self.js("!!(%s)" % code):
                return
            time.sleep(0.05)
        raise RuntimeError("等不到页面：%s" % code)

    def size(self, width, height):
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

    def key(self, name):
        for kind in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode={"Escape": 27}[name])

    def shot(self, path):
        with open(path, "wb") as f:
            f.write(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))

    def close(self):
        if self.ws:
            try:
                self.call("Browser.close")
            except Exception:
                pass
            self.ws.close()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        shutil.rmtree(self.dir, True)


def expected_keys(table, tab=""):
    drop = (FOLDED | WIDE_ONLY if table < 1190 else WIDE_ONLY if table < 1620 else set()) | GONE.get(tab, set())
    return [k for k in SKELETON if k not in drop]


def check_selection(web, problems):
    """只使用虚构数据和预览，验证跨路由、跨平台和筛选后的有效勾选范围。"""
    def click(selector):
        web.js("document.querySelector(%s).click()" % json.dumps(selector))

    def check(expr, message):
        if not web.js("!!(%s)" % expr):
            problems.append("勾选范围：" + message)

    def preview(count):
        click("#useBar .btn-emerald-solid")
        web.until("document.querySelector('.msg-card')")
        check("document.querySelectorAll('.msg-card').length === %d" % count, "预览应为 %d 条" % count)

    def back():
        click("#page .head button")
        web.until("document.querySelector('.bt tbody tr')")

    unit = "[data-c=unit]"
    selected = "document.querySelectorAll('[data-c=unit]:checked').length"
    click(unit)
    click(".btabs .qingshui")
    click(unit)
    click("#useBar .ant-checkbox-wrapper input")
    preview(1)
    back()
    check("document.querySelector('.qingshui[aria-selected=true]') && document.querySelector('#useBar input:checked')",
          "返回列表后应保留芜湖清水和仅操作本页签")
    preview(1)
    web.js("Array.from(document.querySelectorAll('.msg-card button')).find(b => b.textContent.includes('这辆先不发')).click()")
    back()
    check(selected + " === 0", "预览排除后不应重新勾选")
    click(".btabs .normal")
    check(selected + " === 1", "预览排除不应影响普通中心")
    click(".nav .plat-hengan")
    web.until("document.querySelector('.hengan .bt tbody tr')")
    click(unit)
    click("[data-a=pickUnits][data-v=none]")
    click(".nav .plat-annto")
    web.until("document.querySelector('.normal .bt tbody tr')")
    check(selected + " === 1", "清空恒安不应影响安得")
    # 搜索武汉后仍有结果，但已勾选的首车不在结果中。
    web.js("document.querySelector('#bq').focus()")
    web.call("Input.insertText", text="武汉")
    web.until("document.querySelector('#bq').value === '武汉' && document.querySelector('.use .notes')")
    check("document.querySelector('.bt tbody tr') && document.querySelector('#useBar .btn-emerald-outline:disabled')",
          "已选车全被筛掉时不得回退到导出其他车")


def run(browser_path, shots=""):
    """返回（问题列表，每种情况的测量结果）。"""
    port, problems, seen = free_port(), [], []
    server = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "demo_server.py"), "--port", str(port), "--clock", "14:30"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, PYTHONUTF8="1"))
    web, base = None, "http://127.0.0.1:%d/" % port
    with open(os.path.join(HERE, "page_probe.js"), encoding="utf-8") as f:
        probe = f.read()
    try:
        wait_url(base, server)
        web = Browser(browser_path)

        def visit(view, ready):
            web.call("Page.navigate", url="about:blank")
            web.until("location.href === 'about:blank'")
            web.call("Page.navigate", url=base + "#" + view)
            web.until("document.readyState === 'complete' && " + ready)
            web.js(probe)

        for width, height in WIDTHS:
            web.size(width, height)
            for detail in ("关", "开"):
                heads = {}
                for name, view, tab in PAGES:
                    where = "%d %s 详情%s" % (width, name, detail)
                    say = lambda text, where=where: problems.append("%s：%s" % (where, text))
                    visit(view, "document.querySelector('.bt tbody tr')")
                    if tab:
                        web.js("document.querySelector('.btabs .%s').click()" % tab)
                    if web.js("!!document.querySelector('.pane')") != (width >= OPEN_FROM):
                        say("详情默认开关不对，窗口 %d 以上才默认打开" % OPEN_FROM)
                    if detail == "关":
                        web.key("Escape")
                        web.until("!document.querySelector('.pane')")
                    else:
                        web.js("document.querySelector('.bt tbody tr .c-time').click()")
                        web.until("document.querySelector('.pane')")
                    m = web.js("pageProbe.layout()")
                    if shots:
                        web.shot(os.path.join(shots, "%d_%s_详情%s.png" % (width, name, detail)))
                    seen.append(dict(m, where=where))
                    heads[name] = m
                    if m["keys"] != expected_keys(m["table"], tab):
                        say("列或顺序不对：%s" % m["keys"])
                    if m["overflow"] > 0:
                        say("页面横向多出 %d 像素" % m["overflow"])
                    if m["clipped"]:
                        say("有文字被截断：%s" % "、".join(sorted(set(m["clipped"]))[:8]))
                    if m["to"] < 110:
                        say("收货地只剩 %d 像素" % m["to"])
                    if m["filterLines"] != 3 or (width >= 1440 and m["filterWrapped"]):
                        say("筛选区不是三行")
                    if not m["titlesMarked"] or any(g < 20 for g in m["gaps"]):
                        say("筛选分组的标题没有底色竖条，或分组间距不够：%s" % m["gaps"])
                    if m["tabReady"] != m["facetReady"]:
                        say("分页写可发 %s，筛选写可发 %s" % (m["tabReady"], m["facetReady"]))
                    got = web.js("pageProbe.facets()")
                    if not got["checked"] or got["bad"]:
                        say("筛选项和表格对不上：%s" % "；".join(got["bad"] or ["没有可点的筛选项"]))
                    words = web.js("pageProbe.oldWords()")
                    if words:
                        say("出现旧叫法：%s" % "、".join(words))
                    # 换成最长的手机号、新能源车牌和方数，也不能截断
                    web.js("""[['.c-driver .s', '1'.padEnd(11, '0')], ['.c-plate .pl', '皖AD00000'], ['.c-volume>div:first-child', '1234.5678']].forEach(function (x) {
                        document.querySelectorAll('.bt tbody tr:not(.sub-row) ' + x[0]).forEach(function (el) { el.textContent = x[1]; }); })""")
                    longest = web.js("pageProbe.layout()")["clipped"]
                    if longest:
                        say("最长的手机号、车牌或方数放不下：%s" % "、".join(sorted(set(longest))[:8]))
                    # 地址再长也只省略，不能改变任何一列的宽度
                    before = m["left"]
                    web.js("document.querySelectorAll('.bt .c-to .el').forEach(function (x) { x.textContent = '很长的收货地址'.repeat(60); })")
                    after = web.js("pageProbe.layout()")
                    if after["left"] != before or after["overflow"] > 0 or after["rowHeight"] > m["rowHeight"] + 1:      # 行高取整会差 1 像素
                        say("超长地址撑动了表格")
                    # 全部勾上以后使用栏不能横向溢出或截断
                    web.js("document.querySelector('[data-a=pickUnits][data-v=all]').click()")
                    picked = web.js("pageProbe.layout()")
                    if picked["overflow"] > 0 or picked["clipped"]:
                        say("勾选后有文字被截断：%s" % "、".join(sorted(set(picked["clipped"]))[:8]))
                    if picked["useHeight"] > m["useHeight"] + 30:
                        say("勾选后使用栏从 %d 涨到 %d，会把表格顶下去" % (m["useHeight"], picked["useHeight"]))
                    seen[-1]["useHeightPicked"] = picked["useHeight"]
                first = heads[PAGES[0][0]]
                for name, _, tab in PAGES:
                    m, gone, renamed = heads[name], GONE.get(tab, set()), RENAMED.get(tab, {})
                    want = {k: renamed.get(k, n) for k, n in zip(first["keys"], first["names"]) if k not in OWN_NAME | gone}
                    same = {k: n for k, n in zip(m["keys"], m["names"]) if k not in OWN_NAME} == want
                    wide = lambda x: [w for k, w in zip(x["keys"], x["widths"]) if k not in gone | {"to"}]
                    if (m["left"] != first["left"] if not gone else wide(m) != wide(first)) or not same:
                        problems.append("%d 详情%s：%s 的列名或位置和 %s 不一致" % (width, detail, name, PAGES[0][0]))
        # 和用户一样从侧栏切换，等待异步表格就绪，再逐个调整窗口。
        web.size(1440, 900)
        visit("annto", "document.querySelector('.bt tbody tr')")
        check_selection(web, problems)
        visit("accounts", "document.querySelector('[data-scr=acc] tbody tr')")
        for view in OTHERS:
            web.js("document.querySelector('.nav [data-v=%s]').click()" % view)
            web.until("document.querySelector('#page[data-view=%s] .scard')" % view)
            words = web.js("pageProbe.oldWords()")
            if words:
                problems.append("%s 页出现旧叫法：%s" % (view, "、".join(words)))
            for width, height in WIDTHS + [(1536, 768), (390, 844)]:
                web.size(width, height)
                for message in web.js("pageProbe.management()"):
                    problems.append("%d %s：%s" % (width, view, message))
                if shots:
                    web.shot(os.path.join(shots, "%d_其他_%s.png" % (width, view)))
            web.size(1440, 900)
            for action, result in MAINTENANCE_CHECKS.get(view, []):
                web.js("document.querySelector('%s').click()" % action)
                if not web.js("!!document.querySelector('%s')" % result):
                    problems.append("%s 操作 %s 后缺少 %s" % (view, action, result))
    finally:
        if web:
            web.close()
        server.terminate()
        server.wait(10)
    return problems, seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", default="", help="顺便把每种情况截图存到这个目录")
    args = ap.parse_args()
    path = find_browser()
    if not path:
        raise SystemExit("没有找到 Edge 或 Chrome")
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)
    problems, seen = run(path, args.shots)
    for m in seen:
        print("%-22s 表宽 %4d  %2d 列  收货地 %3d  行高最大 %d  使用栏 %d/%d" % (m["where"], m["table"], len(m["keys"]), m["to"], m["rowHeight"], m["useHeight"], m["useHeightPicked"]))
    print("\n".join(problems) if problems else "全部通过，共 %d 种情况" % len(seen))
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
