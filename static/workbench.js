(function () {
  "use strict";

  // ==================== 状态 ====================
  var B, S = {
    view: "annto",
    ov: null,                // 总览 /api/v2/overview
    ovErr: "",
    annto: null, hengan: null, konka: null,
    config: null, meta: null, records: null, rules: null,

    logistics: "", locationFilter: "", loadFilter: "", lastExport: {},
    q: "",
    open: "",                // 右侧正在看的车
    sel: {},                 // 勾选袋：单元 id -> true，导出与预览共用，切分页和改筛选都不清空
    moved: {},               // 单元 id -> early | resend：在详情里人工确认过的车
    drafts: {},              // 单元 id -> {base: 原文, text: 手改后}
    lost: {},                // 单元 id -> 数据更新后没有套用的手改内容
    board: {},               // 安得、恒安两页各自的分页、筛选和展开状态（见 board.js）
    policy: null,            // 规则清单 /api/v2/policy

    range: {},               // 每个页面自己的日期
    dirty: {},               // 改了日期还没查
    acc: { konka: "all" },
    pg: {},                  // 各表当前页码（1-based）
    pageSize: 20,            // 每页显示条数上限（20 / 50 / 100 / 0=全部）

    cf: null,                // 发送前核对
    setTab: "acc",
    form: {},                // 设置页里还没保存的输入
    routes: null,
    simScope: "all",
    simGroup: "all",
    rule: null, rulePv: null,
    init: { step: 0, plats: { annto: true, hengan: true }, n: 0, snap: "", msg: "" },
    imp: null, bundle: "", cmdOut: "",

    jobs: {}, jobOrder: [], sseMap: {}, progOpen: false, progTimer: null, progHide: null,
    toast: null, pending: false, busy: {}, login: {}, pollTimer: null
  };

  var PLAT = { annto: "安得", hengan: "恒安", konka: "敏思达" };
  var TAB = { ready: "可发", check: "需核对", wait: "暂不可发", sent: "已发送", show: "只读" };
  var VIEWS = ["annto", "hengan", "konka", "groups", "tasks", "records", "accounts", "alias", "policy", "bot", "init", "data"];

  // ==================== 小工具 ====================
  function $(id) { return document.getElementById(id); }
  function pad(n) { return n < 10 ? "0" + n : "" + n; }
  function ymd(d) { return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function dayAgo(n) { var d = new Date(); d.setDate(d.getDate() - n); return ymd(d); }
  function now() { var d = new Date(); return ymd(d) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()); }
  function esc(v) {
    return String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function num(v, d) {
    var n = Number(v || 0);
    return isFinite(n) ? String(Number(n.toFixed(d == null ? 2 : d))) : "0";
  }
  function md(t) { t = String(t || ""); return t.length >= 10 ? t.slice(5, 10) : t; }
  function hm(t) { t = String(t || ""); return t.length >= 16 ? t.slice(11, 16) : ""; }
  function mdhm(t) { return (md(t) + " " + hm(t)).trim(); }
  function uniq(a) { return a.filter(function (x, i) { return x && a.indexOf(x) === i; }); }
  function sum(rows, k) { return rows.reduce(function (a, r) { return a + Number(r[k] || 0); }, 0); }
  function words(t) { return String(t || "").split(/[,，、;；\s]+/).filter(Boolean); }
  function matchesSearch(values, terms) {
    if (!terms.length) return true;
    var text = values.flat(Infinity).filter(Boolean).join(" ").toLowerCase();
    return terms.some(function (term) { return text.includes(term); });
  }

  function api(url, body) {
    var opt = body === undefined ? { cache: "no-store" } : {
      method: "POST",
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        "X-Console-Request": "1",
        "X-Requested-With": "dispatch-console"   // 后端目前实际校验的是这个头
      },
      body: JSON.stringify(body)
    };
    return fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return { ok: false, message: "返回内容读不出来（HTTP " + r.status + "）" }; })
        .then(function (d) { d = d || {}; d._http = r.status; return d; });
    }, function () {
      return { ok: false, _down: true, message: "连不上操作台服务，请确认它还开着" };
    });
  }

  function say(msg, bad) {
    S.toast = msg ? { msg: msg, bad: !!bad } : null;
    clearTimeout(S.toastHide);
    if (msg && !bad) S.toastHide = setTimeout(function () { say(""); }, 6000);   // 报错要人点掉，普通提示自己消失
    drawToast();
  }
  function drawToast() {
    $("toast").innerHTML = S.toast ? '<div class="toast' + (S.toast.bad ? " err" : "") + '"><span class="brk">' + esc(S.toast.msg)
      + '</span><button data-a="closeToast">知道了</button></div>' : "";
  }

  // ==================== 实时流式进度面板（按需 SSE + 刷新快照恢复） ====================
  function makeJobId(scope) { return scope + "-" + Date.now() + "-" + Math.random().toString(36).slice(2, 6); }
  function upsertJob(j) {
    if (!j || !j.jobId) return;
    S.jobs[j.jobId] = j;
    if (S.jobOrder.indexOf(j.jobId) < 0) S.jobOrder.push(j.jobId);
    if (S.jobOrder.length > 6) {
      var drop = S.jobOrder.shift();
      if (S.jobs[drop] && S.jobs[drop].status !== "running") delete S.jobs[drop];
    }
    if (j.extra && j.extra.accounts) {
      S.accounts = j.extra.accounts;
      if (S.ov) S.ov.accounts = j.extra.accounts;
      if (S.view === "accounts") render();
      else drawChrome();
    }
    drawProgress();
  }
  function anyJobRunning() {
    return S.jobOrder.some(function (id) { return S.jobs[id] && S.jobs[id].status === "running"; });
  }
  function ensureProgTimer() {
    if (anyJobRunning() && !S.progTimer) {
      S.progTimer = setInterval(function () {
        if (!anyJobRunning()) { clearInterval(S.progTimer); S.progTimer = null; return; }
        drawProgress();
      }, 500);
    } else if (!anyJobRunning() && S.progTimer) {
      clearInterval(S.progTimer); S.progTimer = null;
    }
  }
  // 进度条浮在底部：按它的实际高度给页面留白，正在看的翻页栏被挡住时顺势上移
  function reserveDock(box) {
    var root = document.documentElement, dock = box.firstElementChild, h = dock ? dock.offsetHeight + 14 : 0;
    if (h === S.dockH) return;
    var bar = document.querySelector(".pager"), r = bar && bar.getBoundingClientRect(), seen = r && r.bottom <= innerHeight - (S.dockH || 0) + 1 && r.top >= 0;
    S.dockH = h;
    root.style.setProperty("--dock", h + "px");
    if (seen && r.bottom > innerHeight - h) scrollBy(0, r.bottom - innerHeight + h + 8);
  }
  function drawProgress() {
    var box = $("progress");
    if (!box) return;
    drawDock(box);
    reserveDock(box);
  }
  function drawDock(box) {
    var list = S.jobOrder.map(function (id) { return S.jobs[id]; }).filter(Boolean);
    if (!list.length) { box.innerHTML = ""; ensureProgTimer(); return; }
    var running = list.filter(function (j) { return j.status === "running"; });
    var anyFail = list.some(function (j) { return j.status === "failed"; });
    var anyCancel = list.some(function (j) { return j.status === "cancelled"; });
    // 顺利完成的进度条过几秒自己消失；失败、中止或正在看日志时留着
    clearTimeout(S.progHide);
    if (!running.length && !anyFail && !anyCancel && !S.progOpen) S.progHide = setTimeout(closeAllFinishedJobs, 6000);
    var statusCls = running.length ? "" : anyFail ? " failed" : anyCancel ? " cancelled" : " done";
    var avgPct = Math.round(list.reduce(function (a, j) { return a + Number(j.pct || 0); }, 0) / list.length);
    var maxElapsed = list.reduce(function (m, j) {
      var e = j.elapsedSec != null ? j.elapsedSec : 0;
      if (j.status === "running" && j._clientAt) e = Math.max(e, (Date.now() - j._clientAt) / 1000);
      return Math.max(m, e);
    }, 0);
    var headJob = running[running.length - 1] || list[list.length - 1];
    var titleTxt = list.length > 1
      ? (running.length ? "并行执行中（" + running.length + "/" + list.length + " 项进行中）" : "任务已完成（共 " + list.length + " 项）")
      : (headJob.title || "正在处理");
    var allLogs = [];
    list.forEach(function (j) {
      (j.logs || []).forEach(function (l) { allLogs.push({ ts: l.ts, msg: l.msg }); });
    });
    var canCancel = running.some(function (j) { return j.cancellable; });
    var html = '<section class="prog-dock' + statusCls + (S.progOpen ? " open" : "") + '"><div class="prog-track"><div class="prog-fill" style="width:' + Math.max(3, Math.min(100, avgPct)) + '%"></div></div>'
      + '<div class="prog-hd"><div class="prog-title"><span class="prog-dot"></span><b>' + esc(titleTxt) + '</b><span class="ps">' + esc(headJob.step || "") + "</span></div>"
      + '<div class="row"><span style="font-size:12px;color:#A9BDC9;font-variant-numeric:tabular-nums">' + avgPct + "% · " + maxElapsed.toFixed(1) + "s</span>"
      + '<button class="lk" data-a="progToggle">' + (S.progOpen ? "收起日志" : "展开日志（" + allLogs.length + " 条）") + "</button>"
      + (canCancel ? '<button class="b-stop" data-a="cancelJobs" data-v="">中止</button>' : '<button class="b" data-a="progDismissAll">关闭</button>')
      + "</div></div>"
      + (list.length > 1 ? '<div class="prog-sub">' + list.map(function (j) {
        var st = j.status === "running" ? (j.pct || 0) + "%" : j.status === "done" ? "完成" : j.status === "cancelled" ? "已中止" : "失败";
        return '<span class="prog-chip">' + esc(j.title) + " · " + st + "</span>";
      }).join("") + "</div>" : "")
      + (S.progOpen && allLogs.length ? '<div class="prog-log">' + allLogs.slice(-120).map(function (l) {
        return '<div><span class="ts">[' + esc(l.ts) + "]</span>" + esc(l.msg) + "</div>";
      }).join("") + "</div>" : "") + "</section>";
    box.innerHTML = html;
    var logEl = box.querySelector(".prog-log");
    if (logEl) logEl.scrollTop = logEl.scrollHeight;
    ensureProgTimer();
    if (!running.length && S.busy._recovered) { delete S.busy._recovered; refresh(); }
  }
  function attachSSE(jobId, title, scope) {
    if (!jobId) return;
    if (!S.jobs[jobId]) {
      upsertJob({ jobId: jobId, scope: scope || "task", title: title || "任务执行中…", status: "running", pct: 4, step: "正在连接服务端…", logs: [{ ts: now().slice(11), msg: title || "任务已启动" }], elapsedSec: 0, cancellable: scope !== "send", _clientAt: Date.now() });
    } else if (!S.jobs[jobId]._clientAt) {
      S.jobs[jobId]._clientAt = Date.now();
    }
    if (S.sseMap[jobId]) { try { S.sseMap[jobId].close(); } catch (e) {} delete S.sseMap[jobId]; }
    if (typeof EventSource === "undefined") return;
    var es = new EventSource("/api/v2/progress/stream?jobId=" + encodeURIComponent(jobId));
    S.sseMap[jobId] = es;
    es.addEventListener("progress", function (ev) {
      try {
        var d = JSON.parse(ev.data || "{}");
        (d.jobs || []).forEach(function (j) {
          j._clientAt = (S.jobs[j.jobId] && S.jobs[j.jobId]._clientAt) || (Date.now() - (j.elapsedSec || 0) * 1000);
          upsertJob(j);
        });
        if (d.done) { es.close(); delete S.sseMap[jobId]; }
      } catch (e) {}
    });
    es.addEventListener("done", function () { es.close(); delete S.sseMap[jobId]; });
    es.onerror = function () {
      try { es.close(); } catch (e) {}
      delete S.sseMap[jobId];
      // 断线兜底读一次快照
      api("/api/v2/progress?jobId=" + encodeURIComponent(jobId)).then(function (d) {
        if (d.ok && (d.jobs || []).length) d.jobs.forEach(upsertJob);
      });
    };
  }
  function closeAllFinishedJobs() {
    S.jobOrder = S.jobOrder.filter(function (id) {
      var keep = S.jobs[id] && S.jobs[id].status === "running";
      if (!keep) delete S.jobs[id];
      return keep;
    });
    drawProgress();
  }
  function recoverRunningJobs() {
    api("/api/v2/progress").then(function (d) {
      if (!d.ok || !(d.active || []).length) return;
      S.busy._recovered = 1;
      d.active.forEach(function (j) {
        j._clientAt = Date.now() - (j.elapsedSec || 0) * 1000;
        upsertJob(j);
        attachSSE(j.jobId, j.title, j.scope);
      });
    });
  }
  function done(d, okMsg, badMsg) {
    if (d.ledgerCorrupt) refresh();
    say(d.message || (d.ok ? okMsg : badMsg || "没有成功，请再试一次"), !d.ok);
    return !!d.ok;
  }

  // 确认框：只用在会丢记录、删规则这类地方
  function ask(title, body, ok, red) {
    return new Promise(function (resolve) {
      var dlg = $("ask");
      $("askTitle").textContent = title;
      $("askBody").textContent = body;
      $("askOk").textContent = ok;
      $("askOk").className = "b1" + (red ? " red" : "");
      dlg.returnValue = "";
      $("askOk").onclick = function () { dlg.close("ok"); };
      $("askNo").onclick = function () { dlg.close(""); };
      dlg.onclose = function () { resolve(dlg.returnValue === "ok"); };
      dlg.showModal();
      $("askNo").focus();
    });
  }

  // ==================== 读取数据 ====================
  function refresh(selectAfterQuery) {
    return Promise.all([
      api("/api/v2/overview"), api("/api/config"), api("/api/meta"), api("/api/v2/annto-state"),
      api("/api/hengan/state"), api("/api/konka/state"), api("/api/v2/records"), S.policy || api("/api/v2/policy")
    ]).then(function (r) {
      if (r[7].ok) S.policy = r[7];
      S.before = { annto: B.units("annto"), hengan: B.units("hengan") };
      S.pending = false;
      S.oldService = r[3]._http === 404;
      if (r[3]._http === 200 && r[3].supportsWorkspace !== true) S.oldService = true;
      if (r[0].ok) { S.ov = r[0]; S.ovErr = ""; }
      else {
        S.ov = null;
        S.ovErr = r[0].message || "没有读到内容";
        if (!r[0]._down) return api("/api/v2/accounts").then(function (a) { S.accounts = a.ok ? a.accounts : []; return r; });
      }
      return r;
    }).then(function (r) {
      if (S.ov) S.accounts = S.ov.accounts || [];
      if (r[1].ok) S.config = r[1].config;
      if (r[2].ok) S.meta = r[2].meta;
      ["annto","hengan","konka"].forEach(function (p, i) {
        var next = okState(r[i + 3], S[p]);
        if (S[p] && next && (next.revision || next.exportedAt || next.queriedAt) !==
            (S[p].revision || S[p].exportedAt || S[p].queriedAt)) {
          if (B.has(p)) B.updated(p, S.before[p]);
          else [S.sel, S.moved, S.drafts].forEach(function (map) {
            Object.keys(map).forEach(function (id) { if (id.startsWith(p + "::")) delete map[id]; });
          });
        }
        S[p] = next;
      });
      if (r[6].ok) S.records = r[6];
      Object.keys(SOURCES).forEach(function (p) {
        var st = S[p];
        if (st && st.start && st.end && !S.dirty[p]) S.range[p] = { from:st.start.slice(0,10), to:st.end.slice(0,10) };
      });
      dropStale();
      if (corrupt()) { S.sel = {}; S.moved = {}; }
      else if (selectAfterQuery) B.selectDefaults(selectAfterQuery);
      render();
      watchLogin();
    });
  }
  function okState(d, old) { return d && d.ok !== false ? d : old; }

  // 结果里已经没有的车，去掉勾选和确认
  function dropStale() {
    if (!S.ov) return;
    var by = {};
    S.ov.items.forEach(function (x) { by[x.id] = x; });
    ["annto", "hengan"].forEach(function (p) { B.units(p).forEach(function (u) { by[u.id] = u; }); });
    [S.sel, S.moved, S.drafts].forEach(function (m) { Object.keys(m).forEach(function (id) { if (!by[id]) delete m[id]; }); });
    Object.keys(S.moved).forEach(function (id) { if (by[id].ack !== S.moved[id]) delete S.moved[id]; });
  }

  function loadRules() {
    return api("/api/v2/rules").then(function (d) { if (d.ok) S.rules = d; else say(d.message, true); render(); });
  }

  // 每分钟看一眼有没有新结果；列表不自动换，只提示
  function signature(ov) {
    return JSON.stringify(ov.items.map(function (x) { return [x.id, x.bucket, x.statusTag, x.messageText]; }));
  }
  setInterval(function () {
    if (document.hidden || S.view === "confirm" || Object.keys(S.busy).length || S.polling) return;
    S.polling = true;
    api("/api/v2/overview").then(function (d) {
      S.polling = false;
      if (S.view === "confirm" || Object.keys(S.busy).length) return;
      if (!d.ok) { if (S.ov && !d._down) refresh(); return; }
      if (!S.ov || S.ov.ledger.corrupt !== d.ledger.corrupt) { refresh(); return; }
      var changed = signature(d) !== signature(S.ov) || d.platformMeta.annto.hasBackgroundUpdate;
      S.accounts = S.ov.accounts = d.accounts;
      S.ov.platformMeta.annto.hasBackgroundUpdate = d.platformMeta.annto.hasBackgroundUpdate;
      if (changed) S.pending = true;
      // 时间门槛会随时钟变化（过 14:00、过 22:00），数据没变也要更新判定；正在打字时不重画
      else if (S.view === "hengan" && !/^(TEXTAREA|INPUT)$/.test(document.activeElement.tagName)) { S.ov.units = d.units; S.ov.now = d.now; render(); return; }
      drawChrome();
    });
  }, 60000);

  // 登录窗口打开后，每 3.5 秒看一次登录状态
  function watchLogin() {
    var waiting = false, finished = false;
    (S.accounts || []).forEach(function (a) {
      var k = a.platform + ":" + a.key, was = S.login[k];
      if (a.loginState === "waiting") waiting = true;
      else if (was === "waiting") {
        finished = true;
        if (a.loginState === "ok") say(accName(a) + "登录成功。重新获取后就能看到它的车。");
        else say(accName(a) + "：" + (a.loginMessage || "没有登录成功"), true);
      }
      S.login[k] = a.loginState || "";
    });
    if (finished) { refresh(); return; }
    if (waiting && !S.pollTimer) {
      S.pollTimer = setTimeout(function () {
        S.pollTimer = null;
        api("/api/v2/accounts").then(function (d) {
          if (d.ok) {
            var was = JSON.stringify(S.accounts);
            S.accounts = d.accounts;
            if (S.ov) S.ov.accounts = d.accounts;
            if (was !== JSON.stringify(d.accounts)) { if (S.view === "accounts") render(); else drawChrome(); }
          }
          watchLogin();
        });
      }, 3500);
    }
  }

  // ==================== 车辆 ====================
  function corrupt() { return !!(S.ov && S.ov.ledger.corrupt); }
  function items() {
    if (!S.ov) return [];
    var bad = corrupt();
    return S.ov.items.map(function (x) {
      var g = x.platform === "konka" ? "show" : { ready: "ready", review: "check", waiting: "wait", sent: "sent" }[x.bucket] || "check";
      return { x: x, id: x.id, g: g, tag: g === "check" && bad ? "不知道发没发过" : TAB[g], why: x.heldReason || (g === "show" ? "只展示，不发群" : "") };
    });
  }
  function lines(t) {
    return Math.min(26, String(t).split("\n").reduce(function (a, l) {
      return a + Math.max(1, Math.ceil(l.replace(/[\x00-\xff]{2}/g, "一").length / 22));
    }, 0) + 1);
  }

  // ==================== 账号与提示 ====================
  function accName(a) { return a.platform === "konka" ? a.name : a.platformLabel + a.name; }
  function accsOf(p) { return (S.accounts || []).filter(function (a) { return p === "all" || a.platform === p; }); }
  function needLogin(a) { return a.status === "expired" || a.status === "nologin"; }
  function gaps(p) {
    var bad = accsOf(p).filter(needLogin), errs = [], pm = S.ov && S.ov.platformMeta;
    if (pm) {
      if (p === "all" || p === "annto") errs = errs.concat((pm.annto.accountErrors || []).map(function (e) { return "安得" + e; }));
      if (p === "all" || p === "hengan") errs = errs.concat((pm.hengan.errors || []).map(function (e) { return "恒安" + e; }));
      if (p === "all" || p === "konka") errs = errs.concat((pm.konka.results || []).filter(function (r) { return !r.ok; })
        .map(function (r) { return r.name + "：" + r.message; }));
    }
    errs = errs.filter(function (e) { return !bad.some(function (a) { return e.indexOf(accName(a)) === 0; }); });
    return { bad: bad, errs: errs };
  }
  function gapStrip(p) {
    var g = gaps(p), h = "";
    if (S.acc[p] && S.acc[p] !== "all") {
      g.bad = g.bad.filter(function (a) { return a.key === S.acc[p]; });
      var scoped = S[p].scopeResults || S[p].results;
      if (scoped) g.errs = scoped.filter(function (x) { return !x.ok && x.key === S.acc[p]; })
        .map(function (x) { return x.message; });
    }
    if (g.bad.length) {
      var one = g.bad.length === 1 ? g.bad[0] : null, wait = one && one.loginState === "waiting";
      h += '<div class="strip" role="alert"><span><b>' + esc(g.bad.map(accName).join("、")) + "需要登录。</b> 登录后可联网更新数据。</span>"
        + (one ? '<button class="b" data-a="login" data-v="' + esc(one.platform + ":" + one.key) + '"' + (wait ? " disabled" : "") + ">"
          + (wait ? "等你在弹出的窗口里登录" : "登录" + esc(accName(one))) + "</button>"
          : '<button class="b" data-a="go" data-v="accounts">去登录</button>') + "</div>";
    }
    if (g.errs.length) h += '<div class="strip" role="alert"><span class="brk"><b>上次获取有账号未成功：</b>' + esc(g.errs.join("；")) + "。重新获取后更新。</span></div>";
    return h;
  }

  // ==================== 左侧和顶部 ====================
  function pill(id, text, cls) { var el = $(id); el.hidden = !text; el.textContent = text || ""; el.className = "pill" + (cls ? " " + cls : ""); }
  function drawChrome() {
    var cur = S.view === "confirm" ? S.cf.source : S.view;
    [].forEach.call(document.querySelectorAll(".nv"), function (b) {
      if (b.getAttribute("data-v") === cur) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    var TITLES = { groups: "分群与模拟", tasks: "自动任务", records: "操作记录", accounts: "账号管理", alias: "仓库简称", policy: "业务规则", bot: "机器人与口令", init: "切换初始化", data: "备份与迁移" };
    document.title = (S.view === "confirm" ? "群发预览" : TITLES[cur] || (SOURCES[cur] && SOURCES[cur].name) || "发运数据中心") + " · 发运数据中心";
    [["annto", "pillAnnto"], ["hengan", "pillHengan"], ["konka", "pillKonka"]].forEach(function (p) {
      var a = accsOf(p[0]);
      pill(p[1], a.some(needLogin) ? "需登录" : a.some(function (x) { return x.status === "expiring"; }) ? "即将过期" : "", "warn");
    });
    var allBad = (S.accounts || []).filter(needLogin).length;
    var allExp = (S.accounts || []).filter(function (x) { return x.status === "expiring"; }).length;
    if ($("pillAccounts")) pill("pillAccounts", allBad ? allBad + " 需登录" : allExp ? allExp + " 快过期" : "", "warn");
    var m = $("modeBox");
    m.hidden = !S.ov;
    if (S.ov) {
      m.className = "mode" + (S.ov.testMode ? "" : " live");
      m.innerHTML = S.ov.testMode ? "<b>测试模式</b><br>不会往群里发消息" : "<b>正式模式</b><br>确认后会发到群里";
    }

    var h = "";
    if (corrupt()) {
      var bk = S.ov.ledger.backups || [], t = bk[0] && bk[0].mtime;
      h += '<div class="stop" role="alert"><div><b>发送记录读不出来，已停止发送</b><div>现在分不清哪些车发过，所以手动发送、定时推送和群口令都停了。查询和查看不受影响。</div><div>'
        + (t ? "最近一份备份是 " + esc(mdhm(t)) + "，每次更新发送记录前自动备份。" : "没有找到备份，先不要发送。") + "</div></div>"
        + '<div class="row"><button class="b1" data-a="restore" data-v=""' + (t && !S.busy.restore ? "" : " disabled") + ">" + (t ? "用 " + esc(hm(t)) + " 的备份恢复" : "没有备份可用")
        + '</button><button class="b" data-a="reread">再读一次</button></div></div>';
    }
    if (S.pending || (S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate)) {
      h += '<div class="strip info"><span><b>后台有新的获取结果。</b> 现在的列表没有动，点“同步最新结果”再更新。</span>'
        + '<button class="b" data-a="sync"' + (S.busy.sync || S.view === "confirm" ? " disabled" : "") + ">同步最新结果</button></div>";
    }
    $("banners").innerHTML = h;
  }

  // ==================== 画页面 ====================
  // 绿色「使用」栏会随提示和窗口宽度变高，提示条、右侧详情和 ↑↓ 切车都要避开它
  function measureBar() {
    var bar = $("useBar"), root = document.documentElement.style;
    if (bar) root.setProperty("--use", bar.offsetHeight + "px"); else root.removeProperty("--use");
  }
  window.addEventListener("resize", measureBar);
  function render() {
    drawChrome();
    var page = $("page"), el = document.activeElement, keep = null;
    if (el && page.contains(el)) {
      keep = { id: el.id, a: el.getAttribute("data-a"), v: el.getAttribute("data-v") };
      try { keep.s = el.selectionStart; keep.e = el.selectionEnd; } catch (e) { keep.s = null; }
    }
    var scr = [].map.call(page.querySelectorAll("[data-scr]"), function (x) { return [x.getAttribute("data-scr"), x.scrollLeft, x.scrollTop]; });
    page.innerHTML = S.oldService ? '<section class="card pad" role="alert">页面已更新，请重启操作台服务后刷新本页，以使用按基地查询和手动导出。</section>'
      : B.has(S.view) ? B.render(S.view) : SOURCES[S.view] ? vPlatform()
      : { confirm: vConfirm, groups: vGroups, tasks: vTasks, records: vRecords, accounts: vAccounts, alias: vAlias, policy: vPolicy, bot: vBot, init: vInit, data: vData }[S.view]();
    if (S.busy.query) {
      page.querySelectorAll('.query-panel input, .query-panel select, .query-panel button:not([data-a="cancelJobs"])')
        .forEach(function (control) { control.disabled = true; });
    }
    measureBar();
    scr.forEach(function (p) {
      var x = page.querySelector('[data-scr="' + p[0] + '"]');
      if (x) { x.scrollLeft = p[1]; x.scrollTop = p[2]; }
    });
    if (!keep) return;
    var to = keep.id ? $(keep.id) : null;
    if (!to && keep.a) to = [].filter.call(page.querySelectorAll('[data-a="' + keep.a + '"]'), function (x) { return x.getAttribute("data-v") === keep.v; })[0];
    if (!to) return;
    to.focus({ preventScroll: true });
    if (keep.s != null) try { to.setSelectionRange(keep.s, keep.e); } catch (e) { /* 日期框没有光标 */ }
  }
  function go(v) {
    if (v !== "confirm" && !(S.view === "confirm" && S.cf.source === v)) { S.open = ""; if (B.has(v)) B.stateOf(v).shut = false; if (S.view === "konka") resetLocal(); }
    S.view = v;
    if (SOURCES[v]) try { localStorage.setItem("console.platform", v); } catch (e) {}
    if (v !== "confirm") { S.cf = null; try { history.replaceState(null, "", "#" + v); } catch (e) { /* 地址栏改不了没关系 */ } }
    render();
    window.scrollTo(0, 0);
    if (v === "records") refresh();
    if (v === "alias" && !S.rules) loadRules();
  }

  // ---------- 通用片段 ----------
  function seg(a, arr, cur, label) {
    return '<div class="sg">' + (label ? '<span class="sg-lbl">' + esc(label) + '：</span>' : "") + arr.map(function (x) {
      return '<button data-a="' + a + '" data-v="' + esc(x[0]) + '" aria-pressed="' + (x[0] === cur) + '">' + esc(x[1]) + "</button>";
    }).join("") + "</div>";
  }
  function vseg(a, arr, cur) {
    return '<div class="vseg" role="tablist">' + arr.map(function (x) {
      return '<button data-a="' + a + '" data-v="' + esc(x[0]) + '" aria-pressed="' + (x[0] === cur) + '">' + esc(x[1]) + "</button>";
    }).join("") + "</div>";
  }
  function docBadge(txt) {
    var t = String(txt || "").trim();
    if (!t) return '<span class="s">-</span>';
    var cls = /待到车|待装车|待提货|未发/.test(t) ? "pending" : /已签收|已离场|已卸货|抵达|待签收|完成/.test(t) ? "done" : /运输中|卸货中|在途/.test(t) ? "transit" : "";
    return '<span class="doc-st ' + cls + '">' + esc(t) + "</span>";
  }
  function paginate(key, rows) {
    var list = rows || [], total = list.length, sz = Number(S.pageSize || 0);
    if (!sz || sz <= 0) return { rows: list, total: total, page: 1, pages: 1, start: total ? 1 : 0, end: total, size: 0 };
    var pages = Math.max(1, Math.ceil(total / sz));
    var p = Math.max(1, Math.min(pages, Number(S.pg[key] || 1)));
    S.pg[key] = p;
    var s = (p - 1) * sz, e = Math.min(total, s + sz);
    return { rows: list.slice(s, e), total: total, page: p, pages: pages, start: total ? s + 1 : 0, end: e, size: sz };
  }
  function pagerHtml(key, pg) {
    if (!pg || !pg.total) return "";
    var opts = [[20, "20 条/页"], [50, "50 条/页"], [100, "100 条/页"], [0, "全部显示"]];
    return '<div class="pager"><div class="row"><span class="s">当前显示第 <b>' + pg.start + "–" + pg.end + "</b> 条，共 <b>" + pg.total + '</b> 条</span>'
      + '<select class="in" data-f="pageSize" aria-label="每页显示条数">' + opts.map(function (o) {
        return '<option value="' + o[0] + '"' + (pg.size === o[0] ? " selected" : "") + ">" + o[1] + "</option>";
      }).join("") + "</select></div>"
      + (pg.pages > 1 ? '<div class="row"><button class="b" data-a="pgGo" data-v="' + esc(key + ":1") + '"' + (pg.page <= 1 ? " disabled" : "") + ">首页</button>"
        + '<button class="b" data-a="pgGo" data-v="' + esc(key + ":" + (pg.page - 1)) + '"' + (pg.page <= 1 ? " disabled" : "") + ">上一页</button>"
        + '<span class="pg-cur">第 ' + pg.page + " / " + pg.pages + " 页</span>"
        + '<button class="b" data-a="pgGo" data-v="' + esc(key + ":" + (pg.page + 1)) + '"' + (pg.page >= pg.pages ? " disabled" : "") + ">下一页</button>"
        + '<button class="b" data-a="pgGo" data-v="' + esc(key + ":" + pg.pages) + '"' + (pg.page >= pg.pages ? " disabled" : "") + ">末页</button></div>" : "") + "</div>";
  }
  function resetPages() { S.pg = {}; }
  function table(key, min, heads, rows) {
    return '<div class="tw" data-scr="' + key + '"><table class="t" style="min-width:' + min + 'px"><thead><tr>' + heads.map(function (h) {
      return '<th scope="col"' + (h[2] ? ' class="n"' : "") + ' style="width:' + h[1] + '%">' + h[0] + "</th>";
    }).join("") + "</tr></thead><tbody>" + rows.join("") + "</tbody></table></div>";
  }
  function search(placeholder) {
    return '<input id="q" class="in" type="search" aria-label="在结果中搜索" placeholder="' + esc(placeholder || "搜司机、车牌、单号、地址") + '" value="' + esc(S.q) + '" data-f="q" title="可粘贴多个单号，用逗号、空格或换行分隔">';
  }
  function field(id, label, html) { return '<div class="fd"><label for="' + id + '">' + label + "</label>" + html + "</div>"; }
  function fv(k, def) { return S.form[k] !== undefined ? S.form[k] : def; }
  function input(k, def, more) { return '<input class="in" id="f-' + k + '" data-form="' + k + '" value="' + esc(fv(k, def)) + '" ' + (more || "") + ">"; }
  function check(k, def, label, more) {
    return '<label class="ck"><input type="checkbox" id="f-' + k + '" data-form="' + k + '"' + (fv(k, def) ? " checked" : "") + " " + (more || "") + ">" + label + "</label>";
  }

  // ---------- 页头：标题 + 日期 + 查询 ----------
  var MAXDAY = { todo: 60, annto: 120, hengan: 60, konka: 60 };
  function rangeOf(v) { return S.range[v] || (S.range[v] = { from: dayAgo({ konka: 6, annto: 2 }[v] || 0), to: dayAgo(0) }); }
  function metaOf(p) {
    var m = S.ov ? S.ov.platformMeta[p] : S[p] || {};
    return { at: m.exportedAt || m.queriedAt || "", start: m.start || "", end: m.end || "", empty: m.empty !== false };
  }
  function whenText(m) {
    if (m.empty || !m.at) return "尚未获取";
    return String(m.start).slice(0,10) + (m.start === m.end ? "" : " 至 " + String(m.end).slice(0,10)) + " · 获取于 " + mdhm(m.at);
  }
  function validateQuery(v) {
    var r = rangeOf(v === "init" ? "todo" : v);
    if (!r.from || !r.to) return { error: "当前条件不成立：请选择开始日期和结束日期。", warn: "" };
    if (r.from > r.to) return { error: "当前条件不成立：开始日期（" + r.from + "）不能晚于结束日期（" + r.to + "），请重新选择。", warn: "" };
    var days = Math.round((new Date(r.to + "T00:00:00") - new Date(r.from + "T00:00:00")) / 86400000) + 1;
    var lim = MAXDAY[v] || 60;
    if (days > lim) return { error: "当前条件不成立：日期跨度 " + days + " 天超过了上限（" + lim + " 天），请缩小范围。", warn: "" };
    if (v === "annto") {
    }
    return { error: "", warn: "" };
  }
  function vSide(v) {
    var x = v.x, why = (x.explain || []).map(function (e) { return [e.title, e.detail]; }).concat([
      ["司机", [x.driver, x.phone].filter(Boolean).join(" ")], ["单号", x.orderNo], ["收货地址", x.address], ["发群", "目标群和消息格式还没定，现在只看不发"]]);
    return '<div class="col"><div class="row between"><span class="pl plate">' + esc(x.plate || "没有车牌") + '</span><span class="tag show">' + v.tag + "</span></div>"
      + '<div><h2 style="margin-bottom:6px;font-size:14px">判定依据</h2><dl class="why">' + why.map(function (e) {
        return "<dt>" + esc(e[0]) + "</dt><dd>" + esc(e[1] || "没有") + "</dd>";
      }).join("") + "</dl></div></div>";
  }
  function targets() { return (S.ov && S.ov.wecom && S.ov.wecom.personalTargets) || []; }
  function meNow() { var t = targets(); return fv("me", t[0] ? t[0].id : ""); }
  function meTarget() {
    var t = targets();
    if (!t.length) return input("me", "", 'aria-label="你的企业微信 userid" placeholder="你的企业微信 userid" style="width:190px"');
    if (t.length === 1) return "";
    return '<select class="in" id="f-me" data-form="me" aria-label="发给谁">' + t.map(function (x) {
      return '<option value="' + esc(x.id) + '"' + (x.id === meNow() ? " selected" : "") + ">" + esc(x.label || x.id) + "</option>";
    }).join("") + "</select>";
  }

  // ==================== 发送前核对 ====================
  // picked：B.bag().send 里的单元，可以来自安得的两个分页
  function openConfirm(source, picked) {
    var snapshot = S[source].revision || S[source].exportedAt;
    if (!picked.length) return;
    S.busy.preview = 1; render();
    api("/api/v2/send-preview", { revision: snapshot, items: picked.reduce(function (a, u) {
      return a.concat(u.keys.map(function (k) { return { platform: source, key: k }; }));
    }, []) }).then(function (d) {
      delete S.busy.preview;
      if (source !== S.view) { render(); return; }
      if (snapshot !== (S[source].revision || S[source].exportedAt) || S.pending) {
        say("数据已更新，请刷新后重新核对。", true); render(); return;
      }
      if (!d.ok) { done(d); render(); return; }
      d.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var u = picked.find(function (x) { return x.keys.indexOf(c.primaryKey) >= 0; }) || { id: "", keys: [] };
          c.chatId = g.chatId;
          c.unit = u.id;
          c.base = c.text || "";
          c.merged = c.keys.length > 1;
          c.text = S.drafts[u.id] ? S.drafts[u.id].text : c.base;
          c.early = c.platform === "annto" && c.isHeld && c.heldKeys.length > 0 && S.moved[u.id] === "early";
          c.extra = c.keys.filter(function (k) { return u.keys.indexOf(k) < 0; }).length;   // 正常应为 0：一条消息对应一个勾选单元
          c.sentAt = u.sentAt || "";
        });
      });
      S.cf = { source: source, snapshot: snapshot, groups: d.groups, test: d.testMode, ack: false, personal: false, done: false, busy: false };
      S.toast = null; drawToast();
      go("confirm");
    });
  }
  function cfCards() { return S.cf.groups.reduce(function (a, g) { return a.concat(g.cards); }, []); }
  function flagOf(c) {
    return [c.isResend ? "重发" + (c.sentAt ? "，" + mdhm(c.sentAt) + " 发过" : "") : "", c.isHeld ? (c.early ? (c.isUnverified ? "齐套未核实，人工确认发送" : "未齐套，人工提前发") : "含未确认的扣留单，请返回逐车核对") : "", c.isUncertain ? "上次结果不明" : "",
      c.extra ? "带上了没勾选的 " + c.extra + " 张单" : ""].filter(Boolean).join("；");
  }
  function cantSend() {
    var cs = cfCards();
    return S.cf.test || S.cf.busy || cs.some(function(c) { return c.isUncertain || (c.isHeld && !c.early); }) || !cs.length || corrupt() || cs.some(function (c) { return !c.text.trim(); })
      || (!S.cf.ack && cs.some(function (c) { return c.early || (!S.cf.personal && flagOf(c)); })) || (S.cf.personal && !meNow());
  }
  function vConfirm() {
    var f = S.cf;
    if (!f) { S.view = "annto"; return vPlatform(); }
    var cs = cfCards(), n = cs.length, nF = cs.filter(function (c) { return c.early || (!f.personal && flagOf(c)); }).length;
    var unk = cs.filter(function (c) { return c.out === "unknown"; }).length, fail = cs.filter(function (c) { return c.out === "fail"; }).length;
    var title = !f.done ? "核对 " + n + " 条消息，" + (f.personal ? "发给个人" : "发到 " + f.groups.length + " 个群")
      : f.personal ? (fail ? "部分未发给个人" : "已发给个人") : [unk ? unk + " 条结果不明" : "", fail ? fail + " 条发送失败" : ""].filter(Boolean).join("，") || "全部发送成功";
    var h = '<header class="head"><div><button class="lk" data-a="go" data-v="' + f.source + '"' + (f.busy ? " disabled" : "") + ">返回列表</button><h1>" + title + "</h1></div>";
    if (!f.done && n) {
      h += '<div class="row" style="gap:10px 16px">' + seg("cfTo", [["group", "发到群"], ["me", "发给个人"]], f.personal ? "me" : "group", "发送方式") + (f.personal ? meTarget() : "")
        + (nF ? '<label class="ck red"><input type="checkbox" data-c="ack" id="ack"' + (f.ack ? " checked" : "") + ">已核对，确认发送标红的 " + nF + " 条</label>" : "")
        + '<button class="b1 big" id="cfGo" data-a="send"' + (cantSend() ? " disabled" : "") + ">" + (f.busy ? "发送中…" : (f.personal ? "发给个人 " : "确认发送 ") + n + " 条") + "</button></div>";
    } else if (f.done && f.files && f.files.length) {
      h += '<div class="row">' + f.files.map(function (e) { return '<button class="b1" data-a="file" data-v="' + esc(e.file_path) + '">打开' + PLAT[e.platform] + " Excel</button>"; }).join("")
        + '<button class="b" data-a="dir" data-v="' + esc(f.files[0].file_path) + '">打开所在目录</button></div>';
    }
    h += "</header>";
    if (f.note) h += '<div class="strip' + (unk || fail ? "" : " info") + '"><span class="brk">' + esc(f.note) + "</span></div>";
    else if (f.busy) h += '<div class="strip info"><span>一条一条发，每条隔几秒。发完会在这里显示每辆车的结果，请先不要关掉页面。</span></div>';
    else if (f.personal) h += '<div class="strip info"><span>发给个人不算已发送，也不写 Excel；安得和恒安均支持带上手改后的文字。</span></div>';
    else if (f.test) h += '<div class="strip info"><span>测试模式 · 仅可预览，实际发送已锁定。</span></div>';
    if (!n) return h + '<p class="card blank">没有要发的车了，返回列表重新选。</p>';

    return h + '<div class="gps">' + f.groups.map(function (g, gi) {
      if (!g.cards.length) return "";
      var k = g.cards.length;
      return '<section class="card pad" style="flex:' + k + " 1 " + (k > 2 ? 900 : k * 300) + 'px"><h2>' + esc(g.groupName) + '<span class="s">' + k + " 条</span></h2>"
        + (g.chatId || f.personal || f.done ? "" : '<p class="warn-t" style="margin:-6px 0 12px">' + esc(g.routeWarn || "这个群还没绑定") + "</p>")
        + '<div class="cards">' + g.cards.map(function (c, ci) {
          var fl = flagOf(c), red = !f.done && (!f.personal || c.early) && fl, id = gi + "-" + ci;
          var res = f.done ? { sent: ["sent", f.personal ? "已发给个人" : "已发送"], unknown: ["check", "结果不明"], back: ["ready", "已放回可发"], fail: ["red", "发送失败"] }[c.out]
            : fl ? ["red", fl] : S.drafts[c.unit] ? ["check", "已手改"] : ["", c.site];
          var b = '<div class="msg' + (red ? " red" : c.out === "unknown" ? " unk" : "") + '"><div class="row between"><span class="pl">' + esc(c.plate) + '</span><span class="st ' + res[0] + '" style="font-size:12px">' + esc(res[1]) + "</span></div>";
          if (!f.done) {
            if (c.isHeld && c.heldReason) b += '<span class="s bad-t">' + esc(c.heldReason) + "</span>";
            if (c.merged) b += '<span class="s">' + c.keys.length + " 张单合并成这一条</span>";
            b += '<textarea class="box sm" id="c-' + id + '" data-f="card" data-v="' + id + '" aria-label="' + esc(c.plate) + ' 的消息" rows="' + lines(c.text) + '"' + (f.busy ? " readonly" : "") + ">" + esc(c.text) + "</textarea>"
              + '<button class="lk" style="align-self:flex-start" data-a="drop" data-v="' + id + '"' + (f.busy ? " disabled" : "") + ">这辆先不发</button>";
          } else if (c.out === "unknown") {
            b += '<span class="warn-t">企业微信没有回应，不知道群里有没有收到。请到群里看一眼再选。</span><div class="row"><button class="b" data-a="cfGot" data-v="' + id + '">群里有，记为已发</button><button class="b" data-a="cfNot" data-v="' + id + '">群里没有，放回可发</button></div>';
          } else if (c.err) b += '<span class="s brk">' + esc(c.err) + "</span>";
          return b + "</div>";
        }).join("") + "</div></section>";
    }).join("") + "</div>";
  }
  function cardAt(v) { var p = v.split("-"); return S.cf.groups[+p[0]].cards[+p[1]]; }

  function doSend() {
    var f = S.cf, cs = cfCards(), start = now(), last = 0, jobId = makeJobId("send");
    if (cantSend()) return;
    f.busy = true; S.busy.send = 1; render();
    attachSSE(jobId, "正在" + (f.personal ? "发送到个人" : "发送到企业微信群") + "（" + cs.length + " 条）…", "send");
    api("/api/v2/records").then(function (r) {
      (r.attempts || []).forEach(function (a) { last = Math.max(last, a.id); });
      return api("/api/v2/send-confirm", {
        jobId: jobId, revision:f.snapshot, ack:f.ack,
        items: cs.map(function (c) {
          return { platform:c.platform, keys:c.keys, primaryKey:c.primaryKey, text:c.text, chatId:c.chatId, isResend:c.isResend, earlyKeys:c.early ? c.heldKeys : [] };
        }),
        personal: f.personal, personalTarget: f.personal ? meNow() : ""
      });
    }).then(function (d) {
      return api("/api/v2/records").then(function (r) {
        var at = (r.attempts || []).filter(function (a) { return a.id > last; });
        cs.forEach(function (c) {
          if (f.personal) {
            var pr = (d.results || []).filter(function (x) { return x.platform === c.platform; })[0];
            c.out = pr && pr.result.ok ? "sent" : "fail";
            c.err = c.out === "fail" ? (pr && pr.result.message) || d.message || "" : "";
            return;
          }
          // 以发送台账为准：后端返回的“已发清单”在部分失败时对不上具体车辆
          var a = at.filter(function (y) { return y.platform === c.platform && c.keys.indexOf(y.unit_key) >= 0; }).sort(function (p, q) { return q.id - p.id; })[0];
          c.out = a && a.status === "sent" ? "sent" : a && (a.status === "uncertain" || a.status === "sending") ? "unknown" : "fail";
          c.attempt = a ? a.id : 0;
          c.err = c.out === "fail" ? (a && a.error) || "没有发送" : "";
          if (c.out === "sent") [S.drafts, S.moved, S.sel].forEach(function (map) { delete map[c.unit]; });
        });
        f.busy = false; f.done = true; delete S.busy.send;
        f.files = f.personal ? [] : ["annto", "hengan"].map(function (p) {
          return (r.exports || []).filter(function (e) { return e.platform === p && e.exists && e.created_at >= start; })[0];
        }).filter(Boolean);
        f.note = d._down ? "发送过程中和操作台断开了，请以群里的实际情况为准。" : d.message || "";
        if (d.ledgerCorrupt) f.note = d.message;
        return refresh();
      });
    }).then(function () {
      if (S.view !== "confirm") say("发送结束：" + (f.note || "已处理 " + cs.length + " 条"), cs.some(function (c) { return c.out !== "sent"; }));
    });
  }

  function resolve(plat, key, action, attempt, quiet) {
    var b = { action: action, platform: plat, key: key };
    if (attempt) b.attemptId = attempt;
    return api("/api/v2/ledger/resolve-uncertain", b).then(function (d) {
      var ok = done(d, "已处理");
      if (quiet) return ok;
      return refresh().then(function () { return ok; });
    });
  }

  // 安得、恒安的页面在 board.js 和 page_*.js；下面只剩康佳 / 新飞的只读页面。
  var SOURCES = {
    annto: { name: "安得 · 数字化运营平台" },
    hengan: { name: "恒安 · 恒快发" },
    konka: { name: "敏思达 · 康佳 / 新飞", url: "https://tms.konka.com/msd/login", scopes: [["all","全部"],["konka","康佳"],["xinfei","新飞"]] }
  };

  function wait() { return '<p class="blank">' + (S.ovErr ? esc(S.ovErr) : "正在读取数据…") + '</p>'; }
  function clearSelection() { S.sel = {}; S.open = ""; S.moved = {}; resetPages(); }
  function resetLocal() {
    Object.keys(S.sel).forEach(function (id) { if (id.startsWith("konka::")) delete S.sel[id]; });
    S.open = ""; S.q = ""; S.logistics = ""; S.locationFilter = ""; S.loadFilter = ""; resetPages();
  }
  function scopeName() {
    return S.acc.konka === "all" ? "全部账号" : "仅" + SOURCES.konka.scopes.find(function (x) { return x[0] === S.acc.konka; })[1];
  }
  function onlinePanel(p) {
    var spec = SOURCES[p], r = rangeOf(p), t = dayAgo(0), chk = validateQuery(p);
    var dates = [[t, "今天"], [dayAgo(2), "近 3 天"], [dayAgo(6), "近 7 天"]];
    var h = '<section class="card query-panel"><div class="bar"><div class="row">'
      + seg("range", dates, r.to === t ? r.from : "", "日期")
      + '<input class="in" type="date" id="from" aria-label="开始日期" data-f="from" value="' + esc(r.from) + '">至'
      + '<input class="in" type="date" id="to" aria-label="结束日期" data-f="to" value="' + esc(r.to) + '">'
      + seg("acc", spec.scopes, S.acc[p], "账号")
      + '</div><div class="row"><button class="b1" data-a="query" data-v="' + p + '"' + (S.busy.query || chk.error ? ' disabled' : '') + '>'
      + (S.busy.query ? '查询中…' : '联网查询 · ' + scopeName()) + '</button>'
      + (S.busy.query ? '<button class="b-stop" data-a="cancelJobs" data-v="' + p + '">中止</button>' : '') + '</div></div>';
    if (chk.error || chk.warn) h += '<div class="note warn-t">' + esc(chk.error || chk.warn) + '</div>';
    if (S.dirty[p]) h += '<div class="note warn-t">联网条件已修改，当前仍显示上次结果。</div>';
    return h + '</section>' + gapStrip(p);
  }
  function selectMenu(f, label, options, current) {
    return '<select id="' + f + '" class="in" aria-label="' + label + '" data-f="' + f + '"><option value="">' + label + ' · 全部</option>'
      + options.map(function (x) { return '<option value="' + esc(x) + '"' + (current === x ? " selected" : "") + '>' + esc(x) + '</option>'; }).join("") + '</select>';
  }
  function loadingLabel(r) {
    if (!r["装车时间"]) return "无装车记录";
    if (!(Number(r["计划台数"]) > 0)) return "有装车记录";
    return Number(r["台数"]) >= Number(r["计划台数"]) ? "已装齐" : "部分装车";
  }
  function filteredTrips(p) {
    var st = S[p], by = {}, raw = st.rows || [];
    items().forEach(function (v) { if (v.x.platform === p) by[v.x.key] = v; });
    var scoped = raw.filter(function (r) { return S.acc[p] === "all" || r._account === S.acc[p]; });
    var status = function (r) { return r["系统状态"] || "未知"; };
    var terms = words(S.q.toLowerCase());
    var rows = scoped.filter(function (r) {
      if (S.logistics && status(r) !== S.logistics) return false;
      if (S.locationFilter && r["发货仓库"] !== S.locationFilter) return false;
      if (S.loadFilter && S.loadFilter !== loadingLabel(r)) return false;
      return matchesSearch([r["车牌号"], r["换车前车牌"], r["司机名字"], r["电话"], r["账号"], r["发货仓库"], r["单号"], r["品类"],
        (r["客户"] || []).map(function (c) { return [c["客户"], c["地址"], c["运单号"]]; })], terms);
    });
    return { p: p, by: by, rows: rows, statuses: uniq(scoped.map(status)), places: uniq(scoped.map(function (r) { return r["发货仓库"]; })),
      loads: uniq(scoped.map(loadingLabel)), total: scoped.length };
  }
  function tripId(p,r) { return p + "::" + r._key; }
  function selectedRows(model) { return model.rows.filter(function (r) { return S.sel[tripId(model.p, r)]; }); }
  function pickRows(kind) {
    var model = filteredTrips(S.view);
    model.rows.forEach(function (r) {
      if (kind === "all" && !r._stale) S.sel[tripId(model.p, r)] = true; else delete S.sel[tripId(model.p, r)];
    });
    render();
  }
  function exportKeys(p, body) {
    var st = S[p];
    if (S.busy.exporting || (body.keys && !body.keys.length)) return;
    S.busy.exporting = true; render();
    api("/api/v2/export-selected", Object.assign({ platform: p, revision: st.revision || st.exportedAt || st.queriedAt }, body)).then(function (d) {
      delete S.busy.exporting;
      if (d.ok) S.lastExport[p] = d.path;
      say(d.ok ? "已导出 " + d.count + " 行 · " + d.fileName : d.message, !d.ok);
      render();
    });
  }
  function exportRows() {
    var model = filteredTrips(S.view), selected = selectedRows(model);
    exportKeys(S.view, { keys: (selected.length ? selected : model.rows).map(function (r) { return r._key; }) });
  }

  function tripTable(model) {
    var p = model.p, pg = paginate(p, model.rows);
    var page = pg.rows.filter(function (r) { return !r._stale; });
    var checked = page.length && page.every(function (r) { return S.sel[tripId(p,r)]; });
    var heads = [['<input type="checkbox" data-c="page" aria-label="全选本页"' + (checked ? " checked" : "") + (!page.length ? " disabled" : "") + '>',4],
      ["物流状态",9], ["发车 / 装车",9], ["账号 / 发货地",11], ["车牌 / 司机",12], ["客户 / 收货地址",18], ["台数",6,1],["方数",8,1],["吨",6,1], ["发车判定",9], ["运输单 / 品类",12]];
    return table(p,1080,heads,pg.rows.map(function (r) {
      var id = tripId(p,r), plate = r["车牌号"], time = r["发车时间"] || r["装车时间"] || r["建单时间"], customers = r["客户"] || [];
      return '<tr' + (S.open === id || S.sel[id] ? ' class="on"' : '') + '><td><input type="checkbox" data-c="pick" data-v="' + esc(id)
        + '" aria-label="选择 ' + esc(plate) + '"' + (S.sel[id] ? " checked" : "") + (r._stale ? " disabled" : "") + '></td>'
        + '<td>' + docBadge(r["系统状态"] || "未知") + '</td><td>' + esc(mdhm(time))
        + (!r["发车时间"] ? '<div class="s">' + (r["装车时间"] ? "装车" : "建单") + '</div>' : "") + '</td><td>' + esc(r["账号"])
        + '<div class="s">' + esc(r["发货仓库"]) + '</div></td>'
        + '<td><button class="lk pl" data-a="inspect" data-v="' + esc(id) + '">' + esc(plate || "详情") + '</button>'
        + (r["换车前车牌"] ? '<div class="s">原车 ' + esc(r["换车前车牌"]) + '</div>' : "")
        + '<div>' + esc(r["司机名字"]) + '</div><div class="s">' + esc(r["电话"]) + '</div></td><td>' + esc(customers.map(function(c){return c["客户"];}).join("、"))
        + '<div class="s">' + esc(customers.map(function(c){return c["地址"];}).join("；")) + '</div></td><td class="n">' + num(r["台数"],0)
        + (r["计划台数"] !== r["台数"] ? '<div class="s">计划 ' + num(r["计划台数"],0) + '</div>' : "")
        + '</td><td class="n">' + num(r["体积"],4) + '</td><td class="n">' + num(r["重量"],3) + '</td><td>'
        + (r._stage === "departed" ? "已发车" : "待确认") + '<div class="warn-t s">' + esc(r._stale ? "上次查询失败" : r._note || loadingLabel(r)) + '</div>'
        + '</td><td>' + esc(r["单号"]) + '<div class="s" title="运单号">' + esc(customers.flatMap(function(c){ return c["运单号"] || []; }).join("、")) + '</div><div class="s">' + esc((r["品类"] || []).join("、")) + '</div></td></tr>';
    })) + pagerHtml(p,pg);
  }

  // 先按可见车次筛订单构成，再按客户归并。禁止过滤全基地预汇总值。
  function customerTotals(comp) {
    var groups = new Map();
    comp.forEach(function (r) {
      var k = r["构成"], g = groups.get(k);
      if (!g) {
        g = { "客户":k, bases:new Set(), trips:new Set(), plates:new Set(), "最近发车":"" };
        groups.set(k,g);
      }
      g.bases.add(r["服务平台"]); g.trips.add(r._tripKey); g.plates.add(r["车牌号"]);
      ["台数","方数","毛重","开单台数","开单方数","开单毛重"].forEach(function (f) { g[f] = (g[f] || 0) + Number(r[f] || 0); });
      if (r["日期"] > g["最近发车"]) g["最近发车"] = r["日期"];
      if (r._hasReal) g._hasReal = true;
    });
    return Array.from(groups.values()).map(function (g) {
      g["车次"] = g.trips.size; g["服务平台"] = Array.from(g.bases).join("、"); g["车牌号"] = Array.from(g.plates).join("、");
      return g;
    }).sort(function (a,b) { return b["方数"] - a["方数"]; });
  }
  function vPlatform() {
    var p = "konka", spec = SOURCES[p], st = S[p];
    if (!st) return wait();
    var model = filteredTrips(p), rows = model.rows, picked = selectedRows(model), n = picked.length;
    var targets = n ? picked : rows, dir = S.records && S.records.exportDirs[p];
    var h = '<header class="head"><div><div class="ttl"><h1>' + spec.name + '</h1><a class="s" href="' + spec.url + '" target="_blank" rel="noopener noreferrer">打开平台 ↗</a></div>'
      + '<div class="s">' + esc(whenText(metaOf(p))) + ' · 只读，不发群</div></div><div class="row">'
      + (S.lastExport[p] ? '<button class="lk" data-a="file" data-v="' + esc(S.lastExport[p]) + '">打开刚导出的文件</button>' : '')
      + '<button class="b" data-a="dir" data-v="' + esc(dir) + '"' + (!dir ? ' disabled' : '') + '>打开目录</button>'
      + '<button class="b" data-a="exportRows"' + (!targets.length || S.busy.exporting || S.busy.query || targets.some(function (r) { return r._stale; }) ? ' disabled' : '') + '>'
      + (S.busy.exporting ? '导出中…' : '导出 Excel · ' + (n ? "已选 " : "筛选 ") + targets.length + ' 辆') + '</button></div></header>' + onlinePanel(p);
    var coverage = st.scopeResults || st.results || [];
    if (!st.empty) h += '<div class="s coverage">数据更新　' + esc(spec.scopes.slice(1).map(function (x) {
      var hit = coverage.find(function (a) { return a.key === x[0]; });
      return x[1] + ' ' + (hit ? (hit.ok ? mdhm(hit.updatedAt || st.queriedAt) : "失败 · 旧数据不可操作") : "未查");
    }).join("　 /　 ")) + '</div>';
    h += '<section class="card"><div class="bar filters"><div class="row"><b>本地筛选</b>'
      + selectMenu("locationFilter","发货仓库",model.places,S.locationFilter) + selectMenu("logistics","物流状态",model.statuses,S.logistics)
      + selectMenu("loadFilter","装车情况",model.loads,S.loadFilter) + search("车牌、司机、电话、单号、客户、地址")
      + '<button class="lk" data-a="localReset">重置</button></div></div>'
      + '<div class="bar"><div class="row"><b>按车汇总</b></div><div class="row"><button class="lk" data-a="selectTrips" data-v="all">全选筛选结果</button>'
      + '<button class="lk" data-a="selectTrips" data-v="none">取消选择</button></div></div>'
      + '<div class="foot totals"><b>共 ' + rows.length + ' 辆　' + num(sum(rows,"台数"),0) + ' 台　' + num(sum(rows,"体积"),4) + ' 方　' + num(sum(rows,"重量"),3) + ' 吨</b><span>已选 ' + n + ' 辆'
      + (n ? ' / ' + num(sum(picked,"体积"),4) + ' 方' : '') + '</span></div>'
      + (rows.length ? tripTable(model) : '<p class="blank">' + (st.empty ? '请选择日期和范围后联网查询' : model.total ? '没有符合筛选条件的车次' : '当前范围没有缓存车次，可联网查询') + '</p>') + '</section>';
    var active = rows.find(function (r) { return tripId(p,r) === S.open; });
    if (active && model.by[active._key]) h += '<aside class="drawer card" aria-label="车辆详情"><div class="bar"><b>车辆详情</b>'
      + '<button class="b" data-a="inspect" data-v="">关闭</button></div><div class="pad">' + vSide(model.by[active._key]) + '</div></aside>';
    return h;
  }

  // ==================== 记录与 Excel ====================
  var OUT = { sent: ["sent", "已发送"], failed: ["red", "发送失败"], uncertain: ["check", "结果不明"], sending: ["", "发送中"], confirmed_sent: ["sent", "人工标为已发"], confirmed_retry: ["", "已放回可发"] };
  function size(n) { return n > 1048576 ? num(n / 1048576, 1) + " MB" : Math.max(1, Math.round((n || 0) / 1024)) + " KB"; }
  function vRecords() {
    var r = S.records, h = '<header class="head"><h1>操作记录</h1><button class="b" data-a="reread">刷新</button></header>';
    if (!r) return h + wait();
    var ex = r.exports || [], at = r.attempts || [], last = ex.filter(function (e) { return e.exists; })[0];
    h += '<section class="card pad row between"><div class="brk"><div class="s">最近一次导出</div><div style="font-size:17px;font-weight:600">' + (last ? esc(last.fileName) : "还没有导出过")
      + '</div><div class="s">' + (last ? esc(PLAT[last.platform]) + "，" + esc(mdhm(last.created_at)) : "发送成功后会自动生成 Excel。") + '</div></div><div class="row">'
      + (last ? '<button class="b1" data-a="file" data-v="' + esc(last.file_path) + '">打开这份 Excel</button>' : "")
      + '<button class="b" data-a="open" data-kind="dir" data-v="' + esc(r.exportDirs.annto) + '">打开安得目录</button><button class="b" data-a="open" data-kind="dir" data-v="' + esc(r.exportDirs.hengan) + '">打开恒安目录</button><button class="b" data-a="dir" data-v="' + esc(r.exportDirs.konka) + '">打开康佳 / 新飞目录</button></div></section>';
    var pgLog = paginate("log", at), pgXls = paginate("xls", ex);
    h += '<section class="card"><div class="bar"><h2>发送记录</h2><span class="s">最近 80 条，一辆车一条</span></div>'
      + (pgLog.rows.length ? table("log", 900, [["时间", 11], ["平台", 8], ["车牌", 11], ["群", 14], ["结果", 14], ["说明", 42]], pgLog.rows.map(function (a) {
        var o = OUT[a.status] || ["", a.status];
        return '<tr><td class="w">' + esc(mdhm(a.updated_at || a.created_at)) + "</td><td>" + esc(PLAT[a.platform] || a.platform) + '</td><td class="pl">' + esc(a.plate) + "</td><td>" + esc(a.group_name) + '</td><td><span class="st ' + o[0] + '">' + esc(o[1]) + "</span></td><td>"
          + (a.status === "uncertain" ? '<div class="col" style="gap:8px"><span class="warn-t">请到群里看有没有这辆车，再选一项。</span><div class="row"><button class="b" data-a="logGot" data-v="' + a.id + '">群里有，记为已发</button><button class="b" data-a="logNot" data-v="' + a.id + '">群里没有，允许重发</button></div></div>' : esc(a.error)) + "</td></tr>";
      })) + pagerHtml("log", pgLog) : '<p class="blank">' + (corrupt() ? "发送记录恢复后再看。" : "还没有发送记录。") + "</p>") + "</section>";
    h += '<section class="card"><div class="bar"><h2>Excel 文件</h2><span class="s">点文件名直接打开</span></div>'
      + (pgXls.rows.length ? table("xls", 900, [["时间", 11], ["平台", 8], ["文件", 34], ["内容", 27], ["操作", 20]], pgXls.rows.map(function (e) {
        return '<tr><td class="w">' + esc(mdhm(e.created_at)) + "</td><td>" + esc(PLAT[e.platform] || e.platform) + "</td><td>" + (e.exists ? '<button class="lk brk" style="white-space:normal" data-a="file" data-v="' + esc(e.file_path) + '">' + esc(e.fileName) + "</button>" : esc(e.fileName) + '<div class="s">文件不在了</div>')
          + "</td><td>" + esc(e.summary) + '</td><td><div class="row"><button class="lk" data-a="dir" data-v="' + esc(e.file_path) + '"' + (e.exists ? "" : " disabled") + ">打开所在目录</button>" + (e.txtExists ? '<button class="lk" data-a="file" data-v="' + esc(e.txt_path) + '">打开文本</button>' : "") + "</div></td></tr>";
      })) + pagerHtml("xls", pgXls) : '<p class="blank">还没有 Excel 文件。</p>') + "</section>";
    return h;
  }

  // ==================== 独立维护页面 ====================
  function vTasks() { return '<header class="head"><h1>自动任务</h1></header>' + (S.config && S.ov ? sPush() : wait()); }
  function vAccounts() { return '<header class="head"><h1>账号管理</h1></header>' + sAcc(); }
  function vPolicy() { return '<header class="head"><h1>业务规则</h1></header>' + sPolicy(); }
  function vAlias() { return '<header class="head"><h1>仓库简称</h1></header>' + sAlias(); }
  function vBot() { return '<header class="head"><h1>机器人与口令</h1></header>' + sBot(); }
  function vInit() { return '<header class="head"><h1>切换初始化</h1></header>' + sInit(); }
  function vData() { return '<header class="head"><h1>备份与迁移</h1></header>' + sData(); }

  function sAcc() {
    var ST = { online: ["sent", "在线"], expiring: ["check", "即将过期"], expired: ["red", "已过期"], nologin: ["red", "未登录"] };
    return '<section class="card"><div class="bar"><h2>7 个账号</h2><div class="row"><button class="b1" data-a="checkAll"' + (S.busy.check ? " disabled" : "") + ">" + (S.busy.check ? "并发检测中…" : "全部检测一次") + "</button>"
      + (S.busy.check ? '<button class="b-stop" data-a="cancelJobs" data-v="accounts">中止检测</button>' : "") + "</div></div>"
      + table("acc", 940, [["平台", 10], ["账号 / 备注", 19], ["状态", 9], ["实际登录与说明", 33], ["操作", 29]], (S.accounts || []).map(function (a) {
        var s = ST[a.status] || ["", a.status], w = a.loginState === "waiting", v = esc(a.platform + ":" + a.key);
        var t = w ? a.loginMessage || "等你在弹出的窗口里登录" : a.loginState === "failed" ? a.loginMessage : a.detail;
        if (!w && a.status === "online" && /尚未登录/.test(t)) t = "在线";
        var who = a.loginUser ? '<div class="acc-who">登录人：' + esc(a.loginUser) + "</div>" : "";
        var cleanDetail = a.loginUser ? String(t || "").replace("已登录：" + a.loginUser + " · ", "").replace("已登录：" + a.loginUser, "") : t;
        if (!w && who && (cleanDetail === "在线" || cleanDetail === "即将过期")) cleanDetail = "";
        var expireMeta = a.expireAt ? "到期 " + mdhm(a.expireAt) : (a.status === "online" ? "平台未提供到期时间" : "");
        return "<tr><td>" + esc(a.platformLabel || PLAT[a.platform] || a.platform) + "</td><td><b>" + esc(a.name) + "</b>"
          + (a.remark && a.defaultName && a.remark !== a.defaultName ? ' <span class="s">(' + esc(a.defaultName) + ")</span>" : "")
          + '<div class="s">' + esc(a.scopeText) + '</div></td><td><span class="st ' + s[0] + '">' + esc(s[1]) + "</span></td><td" + (w || a.duplicateOf ? ' class="warn-t"' : "") + ">" + who + esc(cleanDetail)
          + '<div class="s">' + [a.checkedAt ? "上次检测 " + mdhm(a.checkedAt) : "", expireMeta].filter(Boolean).map(esc).join(" · ") + '</div></td><td><div class="row"><button class="b" data-a="login" data-v="' + v + '"' + (w ? " disabled" : "") + ">" + (w ? "等待登录" : a.status === "nologin" || a.status === "expired" ? "登录" : "重新登录")
          + '</button><button class="b" data-a="loginFresh" data-v="' + v + '"' + (w ? " disabled" : "") + ' title="清空该槽位浏览器登录缓存后打开空白登录页">换号</button>'
          + '<button class="b" data-a="renameAcc" data-v="' + v + '">改备注</button>'
          + '<button class="b" data-a="check" data-v="' + v + '"' + (S.busy.check ? " disabled" : "") + ">检测</button></div></td></tr>";
      })) + '<p class="s note">每个账号使用独立浏览器目录互不串号；如与同平台其他槽位登录了同一账号会自动拦截。点「换号」只清该槽位缓存，不影响其他 6 个账号。</p></section>';
  }

  // 给接手人查的完整规则清单。内容来自后端 policy_catalog.py，只读
  function sPolicy() {
    if (!S.policy) return wait();
    var pages = [["normal", "安得 · 普通中心"], ["qingshui", "安得 · 芜湖清水"], ["hengan", "恒安"]];
    return pages.map(function (p) {
      return '<section class="card"><div class="bar"><h2>' + p[1] + "</h2></div>" + table("policy-" + p[0], 860, [["规则", 16], ["内容", 30], ["对谁生效", 14], ["为什么", 26], ["由哪些测试守着", 14]],
        S.policy.rules.filter(function (r) { return r.page === p[0]; }).map(function (r) {
          return "<tr><td><b>" + esc(r.title) + "</b></td><td>" + esc(r.short) + "</td><td>" + esc(r.scope) + "</td><td>" + esc(r.why) + '</td><td class="s">' + r.tests.map(function (t) { return esc(t.split(".").pop()); }).join("<br>") + "</td></tr>";
        })) + "</section>";
    }).join("") + '<p class="s">这些规则只供查看，不能在页面上关闭。天数、时间和适用中心都从程序实际配置读取。</p>';
  }
  function routes() {
    if (!S.routes) S.routes = JSON.parse(JSON.stringify((S.config && S.config.wecom.routes) || [])).map(function (r) {
      r.sites = Array.isArray(r.sites) ? r.sites.filter(Boolean) : words(r.words);
      r.words = r.sites.join("、");
      return r;
    });
    return S.routes;
  }
  function allSimUnits() {
    return B.units("annto").concat(B.units("hengan"));
  }
  function knownMetaSites() {
    var ms = (S.meta && S.meta.sites) || [];
    return ms.map(function (x) { return typeof x === "string" ? x : (x && x.name) || ""; }).filter(Boolean);
  }
  function excelOnlySites() {
    return (S.policy && S.policy.excelOnlySites) || (S.config && S.config.excelOnlySites) || ["佛山基干中心"];
  }
  function vGroups() {
    return '<header class="head"><div><h1>分群与模拟发群</h1><div class="s">点选每个群负责的中心（唯一归属，已被别的群选走的自动变灰），下方实时预览每个群收到的模拟消息。</div></div>'
      + (S.config ? '<div class="row"><button class="b" data-a="rtAdd">+ 新建群</button>'
        + (S.rtDirty ? '<button class="b" data-a="rtUndo">放弃修改</button>' : "")
        + '<button class="b1" data-a="rtSave"' + (S.rtDirty ? "" : " disabled") + ">保存分群规则</button></div>" : "")
      + "</header>" + sGrp(true);
  }
  function sGrp(standalone) {
    if (!S.config) return wait();
    var VM = window.VM, list = routes(), units = allSimUnits(), ms = knownMetaSites(), ex = excelOnlySites();
    var platOpts = [["annto", "安得"], ["hengan", "恒安"], ["konka", "敏思达"], ["*", "全部"]];
    var platLbl = { annto: "安得", hengan: "恒安", konka: "敏思达", "*": "全部", "": "全部" };
    var anntoPool = VM.sitePool("annto", units, ms, ex), anntoOwn = VM.siteOwners(list, "annto", anntoPool);
    var freeAnnto = anntoPool.filter(function (s) { return anntoOwn.owners[s.key] < 0; });
    var defAnnto = list.find(function (r) { return (!r.platform || r.platform === "*" || r.platform === "annto") && r.isDefault; });

    var h = "";
    if (S.rtDirty) {
      h += '<div class="strip info"><span><b>正在试调分群规则（尚未保存）。</b> 下方模拟消息已按当前勾选实时更新，确认无误后点「保存分群规则」生效。</span></div>';
    }
    if (!standalone) {
      h += '<div class="row between"><div><h2>分群规则（唯一归属）</h2><div class="s">被别的群选走的中心会直接变灰，剩下亮起的才是可选的；下方同步模拟发群效果。</div></div>'
        + '<div class="row"><button class="b" data-a="rtAdd">+ 新建群</button>'
        + (S.rtDirty ? '<button class="b" data-a="rtUndo">放弃修改</button>' : "")
        + '<button class="b1" data-a="rtSave"' + (S.rtDirty ? "" : " disabled") + ">保存分群规则</button></div></div>";
    }
    h += '<section class="grp-grid">' + list.map(function (r, i) {
      var plat = r.platform || "annto";
      var pool = VM.sitePool(plat, units, ms, ex);
      var own = VM.siteOwners(list, plat, pool);
      var extras = own.extras[i] || [];
      var bound = !!String(r.chatId || "").trim();
      var gname = String(r.groupName || "").trim();
      var pickedCnt = pool.filter(function (s) { return own.owners[s.key] === i; }).length + extras.length;
      var siteWord = { annto: "中心", hengan: "基地", konka: "业务" }[plat] || "站点";
      return '<article class="card grp-card">'
        + '<div class="grp-hd"><input class="in grp-name" id="rt-' + i + '-groupName" data-rt="' + i + '" data-k="groupName" aria-label="群名" placeholder="输入群名，如 华东群" value="' + esc(r.groupName) + '">'
        + '<select class="in grp-plat" id="rt-' + i + '-platform" data-rt="' + i + '" data-k="platform" aria-label="平台">'
        + platOpts.map(function (p) { return '<option value="' + p[0] + '"' + (plat === p[0] ? " selected" : "") + ">" + p[1] + "</option>"; }).join("")
        + '</select><span class="st ' + (bound ? "sent" : "check") + '">' + (bound ? "已绑定" : "未绑定") + "</span>"
        + '<button class="lk bad-t" data-a="rtDel" data-v="' + i + '">删除</button></div>'
        + '<div class="grp-sec"><span class="s">负责的' + siteWord + "（已选 " + pickedCnt + " 个" + (r.isDefault ? " · 含兜底" : "") + "）</span>"
        + '<div class="site-pool">' + pool.map(function (s) {
          var owner = own.owners[s.key], mine = owner === i, taken = owner >= 0 && !mine;
          return '<button type="button" class="site-chip' + (mine ? " on" : taken ? " taken" : "") + '" data-a="rtSite" data-v="' + i + "|" + esc(s.key) + '"'
            + ' aria-pressed="' + (mine ? "true" : "false") + '"' + (taken ? " disabled" : "") + ">"
            + (mine ? "✓ " : "") + esc(s.label) + "</button>";
        }).join("") + "</div>"
        + (extras.length ? '<div class="s" style="margin-top:6px">补充关键词：' + esc(extras.join("、")) + "</div>" : "")
        + "</div>"
        + '<div class="grp-ft"><label class="ck"><input type="checkbox" id="rt-' + i + '-d" data-rt="' + i + '" data-k="isDefault"' + (r.isDefault ? " checked" : "") + '><span>没单独选到的中心也发这里（兜底）</span></label>'
        + '<details class="grp-bind" open><summary class="lk">群绑定与自定义词</summary><div class="grp-bind-in">'
        + '<div class="row"><input class="in" style="flex:1 1 180px" id="rt-' + i + '-chatId" data-rt="' + i + '" data-k="chatId" aria-label="群 ChatID" placeholder="群 ChatID（可群内 @机器人 自动填）" value="' + esc(r.chatId) + '">'
        + '<button class="sb" data-a="rtCopyBind" data-v="' + esc(gname) + '"' + (gname ? "" : " disabled") + '>复制「绑定 ' + esc(gname || "群名") + "」口令</button></div>"
        + '<input class="in" style="width:100%" id="rt-' + i + '-words" data-rt="' + i + '" data-k="words" aria-label="完整关键词" placeholder="手工补充关键词（用顿号隔开）" value="' + esc(r.words) + '">'
        + "</div></details></div></article>";
    }).join("") + "</section>";

    if (freeAnnto.length) {
      h += '<div class="s" style="padding:0 2px">' + (defAnnto
        ? "未单独勾选的安得中心（" + esc(freeAnnto.map(function (s) { return s.label; }).join("、")) + "）会自动走兜底群「<b>" + esc(defAnnto.groupName || "未命名") + "</b>」。"
        : '<span class="warn-t">⚠ ' + esc(freeAnnto.map(function (s) { return s.label; }).join("、")) + " 尚未归入任何群且没有设兜底，这些中心的车不会发群。</span>")
        + "（" + esc(ex.join("、")) + " 仅导出 Excel，不参与分群发群。）</div>";
    }

    // ---- 下半区：实时模拟发群沙盘 ----
    var sim = VM.simulateRoutes(list, units, S.drafts);
    var totAll = units.length;
    var totReady = sim.groups.reduce(function (a, g) { return a + g.readyCount; }, 0) + sim.unmatched.filter(function (x) { return x.bucket === "ready"; }).length;
    var totHeld = sim.groups.reduce(function (a, g) { return a + g.heldCount; }, 0) + sim.unmatched.filter(function (x) { return x.bucket === "held"; }).length;
    var totSent = sim.groups.reduce(function (a, g) { return a + g.sentCount; }, 0) + sim.unmatched.filter(function (x) { return x.bucket === "sent"; }).length;
    var keepItem = function (x) { return S.simScope === "all" || x.bucket === S.simScope; };
    var sortItems = function (arr) {
      var ord = { ready: 0, held: 1, sent: 2 };
      return arr.slice().sort(function (a, b) { return (ord[a.bucket] - ord[b.bucket]) || String(b.unit.time || "").localeCompare(String(a.unit.time || "")); });
    };

    h += '<section class="card pad col sim-box"><div class="row between"><div><h2>模拟发群预览' + (S.ov && S.ov.testMode ? ' <span class="mini">测试模式 · 不会真发</span>' : "") + '</h2>'
      + '<div class="s">基于当前已获取的数据（安得 ' + B.units("annto").length + " 车 · 恒安 " + B.units("hengan").length + " 趟），实时模拟各个群会收到的消息。</div></div>"
      + '<div class="vseg" role="group" aria-label="模拟范围">'
      + [["all", "全部 " + totAll], ["ready", "可发 " + totReady], ["held", "暂不可发 " + totHeld], ["sent", "已发送 " + totSent]].map(function (t) {
        return '<button data-a="simScope" data-v="' + t[0] + '" aria-pressed="' + (S.simScope === t[0]) + '">' + t[1] + "</button>";
      }).join("") + "</div></div>";

    if (!totAll) {
      h += '<div class="blank">当前还没有拉取到安得或恒安数据，先获取一次数据就能在这里实时看各群的模拟发群效果。<div class="row" style="justify-content:center;margin-top:12px">'
        + '<button class="b1" data-a="go" data-v="annto">去安得页获取数据</button><button class="b" data-a="go" data-v="hengan">去恒安页获取数据</button></div></div>';
    } else {
      var gChips = '<div class="sg"><span class="sg-lbl">查看分群</span><button data-a="simGroup" data-v="all" aria-pressed="' + (S.simGroup === "all") + '">全部群（' + sim.groups.length + "）</button>"
        + sim.groups.map(function (g) {
          var n = g.items.filter(keepItem).length;
          return '<button data-a="simGroup" data-v="' + g.index + '" aria-pressed="' + (String(S.simGroup) === String(g.index)) + '">' + esc(g.groupName) + " (" + n + ")</button>";
        }).join("")
        + (sim.unmatched.length ? '<button data-a="simGroup" data-v="unmatched" aria-pressed="' + (S.simGroup === "unmatched") + '">未匹配群 (' + sim.unmatched.filter(keepItem).length + ")</button>" : "")
        + "</div>";
      h += gChips;

      var renderEntries = function (entries) {
        var shown = sortItems(entries.filter(keepItem));
        if (!shown.length) return '<p class="s" style="padding:10px 0">当前筛选下这个群没有消息。</p>';
        return '<div class="sim-list">' + shown.map(function (x) {
          var u = x.unit;
          var stCls = x.bucket === "ready" ? "ready" : x.bucket === "sent" ? "sent" : "held";
          return '<div class="sim-item"><div class="row between"><div class="row"><b class="pl">' + esc(u.plate || u.driver || "-") + "</b>"
            + '<span class="vd ' + stCls + '">' + esc(u.label) + "</span>"
            + (x.via === "default" ? '<span class="mini">兜底命中</span>' : "")
            + '</div><span class="s">' + esc(u.site) + (u.time ? " · " + esc(mdhm(u.time)) : "") + "</span></div>"
            + (x.text ? '<pre class="sim-msg">' + esc(x.text) + "</pre>" : '<div class="s">未发车，发车后生成群消息。</div>')
            + "</div>";
        }).join("") + "</div>";
      };

      var showGroups = sim.groups.filter(function (g) { return S.simGroup === "all" || String(S.simGroup) === String(g.index); });
      h += '<div class="sim-grid">' + showGroups.map(function (g) {
        return '<section class="sim-card"><div class="sim-hd"><div><b>' + esc(g.groupName) + '</b> <span class="mini">' + esc(platLbl[g.platform] || "全部") + "</span>"
          + (g.bound ? "" : ' <span class="warn-t s">未绑定</span>') + '</div><div class="s">可发 <b>' + g.readyCount + "</b> · 暂不可发 " + g.heldCount + " · 已发送 " + g.sentCount + "</div></div>"
          + renderEntries(g.items) + "</section>";
      }).join("");
      if (sim.unmatched.length && (S.simGroup === "all" || S.simGroup === "unmatched")) {
        h += '<section class="sim-card warn"><div class="sim-hd"><div><b class="bad-t">未匹配到任何群（不会发送）</b></div><div class="s">共 ' + sim.unmatched.length + " 辆</div></div>"
          + renderEntries(sim.unmatched) + "</section>";
      }
      h += "</div>";
    }
    return h + "</section>";
  }

  function sPush() {
    if (!S.config || !S.ov) return S.ovErr ? '<p class="card blank">' + esc(S.ovErr) + "</p>" : wait();
    var d = S.config.dailyPush, hc = S.hengan && S.hengan.config, test = S.ov.testMode, mode = fv("dpMode", d.mode || "interval"), rng = fv("dpRange", d.range);
    var sw = function (k, on) { return test && !on ? '<label class="ck"><input type="checkbox" disabled>定时推送（测试模式下打不开）</label>' : check(k, on, "定时推送"); };
    return '<section class="card pad col"><h2>安得</h2>' + sw("dpOn", !!d.enabled) + '<div class="col" style="gap:10px">'
      + field("f-dpMode", "什么时候获取", seg("dpMode", [["interval", "每隔一段时间"], ["daily", "每天固定时间"]], mode))
      + '<div class="grid">' + (mode === "daily" ? field("f-dpTime", "几点", input("dpTime", d.time || "06:30", 'type="time"')) : field("f-dpEvery", "间隔（分钟，5 到 1440）", input("dpEvery", d.intervalMinutes || 120, 'type="number" min="5" max="1440"'))) + "</div>"
      + field("f-dpRange", "获取哪几天", seg("dpRange", [["last3d", "近 3 天（建议）"], ["last7d", "近 7 天"], ["today", "今天"], ["yesterday", "昨天"]], rng)) + "</div>"
      + (/^(today|yesterday)$/.test(rng) ? '<div class="alert">只查一天会漏车：芜湖清水一车货可能装 2～3 天，会被拆散；跨零点确认的车也会漏。建议改成近 3 天，发过的不会重发。</div>' : "")
      + ((d.statusCodes || []).length || d.includePending === false ? '<div class="alert">现在的设置只取部分单据，整车可能缺单。保存后会改为取全部单据，再由规则判断能不能发。</div>' : "")
      + check("dpEmpty", d.notifyWhenEmpty !== false, "没有新车时也回一条") + '<div><button class="b1" data-a="savePush">保存安得设置</button></div></section>'
      + (hc ? '<section class="card pad col"><h2>恒安</h2>' + sw("hpOn", !!hc.dailyPush.enabled) + '<div class="grid">' + field("f-hpT1", "第一次", input("hpT1", hc.dailyPush.times[0] || "14:00", 'type="time" max="' + hc.dailyPush.latest + '"')) + field("f-hpT2", "第二次", input("hpT2", hc.dailyPush.times[1] || "22:00", 'type="time" max="' + hc.dailyPush.latest + '"')) + "</div>"
        + '<p class="s">固定一天两次，次日不自动补发。最晚填 ' + esc(hc.dailyPush.latest) + "：程序会随机延后最多 5 分钟，再晚可能跨过零点漏发。第二次之后才发车的，在恒安页提示人工发。</p>"
        + (hc.dailyPush.timesWarning ? '<div class="alert">现在保存的时间是 ' + esc(hc.dailyPush.times.join("、")) + "。" + esc(hc.dailyPush.timesWarning) + "</div>" : "")
        + check("hpEmpty", !!hc.dailyPush.notifyWhenEmpty, "没有新车时也回一条") + '<div><button class="b1" data-a="savePushHg">保存恒安设置</button></div></section>' : '<section class="card pad"><h2>恒安</h2><p class="s">获取过一次恒安后，这里可以设置每天几点推送。</p></section>')
      + '<section class="card pad col" style="gap:6px"><b>没有新车时，每个群只按自己平台的结果回一条</b><span>都获取到了、确实没有新车：发“无新发货信息”。</span><span>有账号失效或获取失败：发“本轮数据不完整”，并写明是哪个账号。</span><span class="s">敏思达（康佳 / 新飞）当前只展示，没有定时推送。</span></section>';
  }

  var RULE_CONDS = [
    ["city", "收货城市（选填）", "例如：襄阳；不填代表不限城市"],
    ["any_kw", "地址包含任意词（用逗号隔开）", "例如：高新区,物流园"],
    ["all_kw", "地址必须同时包含（选填）", "用逗号隔开，全部出现才算"],
    ["recv_kw", "收货客户必须包含（选填）", "例如：苏宁、京东；不填代表不限"]
  ];
  var RULE = [["name", "则消息里显示为（仓库简称，必填）", "例如：襄阳中心仓"]].concat(RULE_CONDS);
  function ruleBody() {
    var r = S.rule || {}, b = { scope: r.scope || "all", enabled: r.enabled === undefined ? true : !!r.enabled, note: r.note || "" };
    RULE.forEach(function (f) { b[f[0]] = String(r[f[0]] || "").trim(); });
    if (r.id) b.id = r.id;
    return b;
  }
  function sAlias() {
    if (!S.rules) return wait();
    var c = S.rules.custom || [], n = S.rules.builtinCounts || {}, pv = S.rulePv, r = S.rule, h = "";
    var sc = { all: "全部平台", wuhu: "仅芜湖" };
    h += '<section class="card"><div class="bar"><h2>自己加的规则</h2><div class="row"><button class="b" data-a="rulesReload">重新读取规则文件</button><button class="b1" data-a="ruleNew">补一条规则</button></div></div>'
      + (c.length ? table("rule", 860, [["如果：适用平台", 10], ["收货城市", 9], ["地址关键词", 25], ["收货客户", 14], ["→ 则显示为（仓库简称）", 17], ["状态", 8], ["操作", 17]], c.map(function (x) {
        return "<tr><td>" + esc(sc[x.scope] || x.scope) + "</td><td>" + esc(x.city || "不限") + "</td><td>" + esc([x.any_kw && "含其一：" + x.any_kw, x.all_kw && "同时含：" + x.all_kw].filter(Boolean).join("；") || "-") + "</td><td>" + esc(x.recv_kw || "-")
          + '</td><td><span class="rule-arrow">→</span><b>' + esc(x.name) + "</b></td><td>" + (x.enabled ? '<span class="st sent">在用</span>' : '<span class="st">停用</span>')
          + '</td><td><div class="row" style="gap:4px 14px"><button class="lk" data-a="ruleEdit" data-v="' + x.id + '">修改</button><button class="lk" data-a="ruleSwitch" data-v="' + x.id + '">' + (x.enabled ? "停用" : "启用") + '</button><button class="lk bad-t" data-a="ruleDel" data-v="' + x.id + '">删除</button></div></td></tr>';
      })) : '<p class="blank">还没有自己加的规则，现在用的都是自带规则。</p>')
      + '<p class="s note">自己加的规则比自带规则优先。改简称不会让已发过的车重发。恒安的仓库名按系统固定写法，不走这张表。</p></section>';
    if (r) {
      var scopeOpts = [["all", "全部平台"], ["wuhu", "仅芜湖"]];
      if (r.scope && !sc[r.scope]) scopeOpts.push([r.scope, r.scope]);
      h += '<section class="card pad col"><h2>' + (r.id ? "修改仓库简称规则" : "补一条仓库简称规则") + '</h2>'
        + '<div class="rule-flow">'
        + '<div class="rule-if"><div class="rule-step"><em>如果（IF）</em>订单满足以下条件</div>'
        + '<div class="grid">' + RULE_CONDS.map(function (f) {
          return field("rl-" + f[0], f[1], '<input class="in" id="rl-' + f[0] + '" data-rule="' + f[0] + '" placeholder="' + f[2] + '" value="' + esc(r[f[0]]) + '">');
        }).join("") + "</div>"
        + field("rl-scope", "适用平台", seg("ruleScope", scopeOpts, r.scope || "all")) + "</div>"
        + '<div class="rule-then"><div class="rule-step"><em>则保存为（THEN）</em>消息里的仓库称呼</div>'
        + field("rl-name", "显示为（必填）", '<input class="in" id="rl-name" data-rule="name" placeholder="例如：襄阳中心仓" value="' + esc(r.name) + '">')
        + '<div class="s">满足左侧条件后，发群消息里的收货地将统一写成这个称呼。</div></div></div>'
        + '<div class="row"><button class="b" data-a="rulePreview"' + (S.busy.rule ? " disabled" : "") + '>先看会影响哪些车</button><button class="b1" data-a="ruleSave"' + (pv && !S.busy.rule ? "" : " disabled") + '>保存规则</button><button class="b" data-a="ruleCancel">取消</button></div>';
      if (pv) h += "<div><b>" + (pv.affectedCount ? "当前安得的车里有 " + pv.affectedCount + " 条消息会变" : "当前安得的车里没有消息会变") + '</b></div>' + (pv.affected.length ? '<div class="inner scroll">' + table("pv", 600, [["车牌", 18], ["现在", 20], ["→ 改成", 20], ["地址", 42]], pv.affected.map(function (a) {
        return '<tr><td class="pl">' + esc(a.plate) + "</td><td>" + esc(a.before) + '</td><td><span class="rule-arrow">→</span><b>' + esc(a.after) + "</b></td><td>" + esc(a.addr) + "</td></tr>";
      })) + "</div>" : "");
      h += "</section>";
    }
    return h + '<section class="card"><details open><summary class="pad" style="cursor:pointer;font-weight:600">自带规则 ' + (Number(n.wuhu || 0) + Number(n.hub || 0) + Number(n.ac || 0) + Number(n.bingxi || 0)) + ' 条<span class="s" style="font-weight:400">　芜湖 ' + (n.wuhu || 0) + "，客户仓 " + (n.hub || 0) + "，空调 " + (n.ac || 0) + "，冰洗 " + (n.bingxi || 0) + "</span></summary>"
      + table("bi", 600, [["如果：收货城市", 14], ["地址关键词", 58], ["→ 则显示为（仓库简称）", 28]], (S.rules.builtinSample || []).map(function (x) { return "<tr><td>" + esc(x.city || "不限") + "</td><td>" + esc((x.any || []).join("、")) + '</td><td><span class="rule-arrow">→</span><b>' + esc(x.name) + "</b></td></tr>"; })) + '<p class="s note">这里列出前 40 条。</p></details></section>';
  }

  function sBot() {
    if (!S.config) return wait();
    var w = S.config.wecom, st = (S.ov && S.ov.wecom.service.state) || "", test = S.ov && S.ov.testMode;
    return '<section class="card pad col"><div><h2>企业微信机器人</h2><div>' + (test ? "未连接。测试模式下不会连接。" : st === "connected" ? '<span class="ok-t b7">已连接</span>' : '<span class="bad-t b7">没连上</span>，请检查下面的设置。') + '</div></div><div class="grid">'
      + field("f-botId", "机器人 BotID", input("botId", w.botId, 'autocomplete="off"')) + field("f-secret", "机器人 Secret", input("secret", "", 'type="password" autocomplete="new-password" placeholder="' + (w.hasSecret ? "已填，不改就留空" : "还没填") + '"'))
      + field("f-hook", "备用群机器人地址", input("hook", "", 'type="password" autocomplete="new-password" placeholder="' + (w.hasWebhook ? "已填，不改就留空" : "可以不填") + '"')) + field("f-allow", "哪些人可以用口令", input("allow", (w.allowedUserIds || []).join("、"), 'placeholder="企业微信 userid，用顿号隔开"')) + "</div>"
      + '<div><button class="b1" data-a="saveBot">保存</button></div></section>'
      + '<section class="card pad col"><div><label for="f-cmd" class="b7">试一条群口令</label><div class="row" style="margin-top:6px">' + input("cmd", "状态", 'style="flex:0 1 320px"') + '<button class="b" data-a="cmd"' + (S.busy.cmd ? " disabled" : "") + ">" + (S.busy.cmd ? "执行中…" : "看看会回什么") + '</button></div><div class="s" style="margin-top:6px">例如：状态、分群、帮助、导出。只在这里显示，不发群。“导出”会真的去查一次安得。</div></div>'
      + (S.cmdOut ? '<div class="pre">' + esc(S.cmdOut) + "</div>" : "") + "</section>";
  }

  // 会被标记的车：和后端一样，安得看有没有发车时间，恒安看是不是已经发车
  function initRows() {
    return items().filter(function (v) {
      return S.init.plats[v.x.platform] && !v.x.isResend && (v.x.platform === "annto" ? !!v.x.time : v.x.platform === "hengan" && v.x.canSend);
    });
  }
  function sInit() {
    if (!S.ov) return S.ovErr ? '<p class="card blank">' + esc(S.ovErr) + "</p>" : wait();
    var I = S.init, ps = ["annto", "hengan"], miss = [];
    ps.forEach(function (p) {
      if (!I.plats[p]) return;
      if (metaOf(p).empty) miss.push(PLAT[p] + "尚未获取");
      else if (p === "annto" && S.annto && S.annto.coverageComplete === false) miss.push("安得账号尚未获取完整");
      else if (p === "hengan" && S.hengan && (S.hengan.coverageComplete === false ||
          (S.hengan.coverageComplete == null && (S.hengan.baseKeys || []).length))) miss.push("恒安基地尚未获取完整");
      var g = gaps(p);
      g.bad.forEach(function (a) { miss.push(accName(a) + "未登录"); });
      g.errs.forEach(function (e) { miss.push(e); });
    });
    var h = '<section class="card pad col" style="gap:16px;max-width:900px"><div><h2 style="font-size:17px;margin-bottom:4px">切换初始化</h2><div>换到这台电脑接管时用一次：把之前已经发车的记为“已发送”，不发群。这样启用后不会把旧车再发一遍。</div></div>';
    var gapBox = miss.length ? '<div class="alert"><span><b>有车会漏标：</b>' + esc(miss.join("；")) + '。请确认登录后获取全部账号，避免漏标或重发。</span><div class="row"><button class="b" data-a="go" data-v="accounts">去登录</button></div></div>' : "";
    if (corrupt()) return h + '<div class="alert">发送记录读不出来，恢复之后才能做切换初始化。</div></section>';
    if (I.step === 0) {
      h += '<div><b>只会标记已经获取到的车</b><p>同事最近几天发过的车都要先获取出来，没获取到的日期不会标记。</p></div>' + ps.map(function (p) {
        return '<label class="ck"><input type="checkbox" data-c="initPlat" data-v="' + p + '" id="ip-' + p + '"' + (I.plats[p] ? " checked" : "") + ">" + PLAT[p] + '<span class="s">' + esc(whenText(metaOf(p))) + "</span></label>";
      }).join("") + gapBox + '<div class="row"><button class="b" data-a="initQuery" data-v="3"' + (S.busy.query ? " disabled" : "") + ">" + (S.busy.query ? "获取中…" : "获取近 3 天") + '</button><button class="b" data-a="initQuery" data-v="7"' + (S.busy.query ? " disabled" : "") + '>获取近 7 天</button><button class="b1" data-a="initLook"' + (I.plats.annto || I.plats.hengan ? "" : " disabled") + ">先看会标记哪些车</button></div>";
    } else if (I.step === 1) {
      var rows = initRows(), held = rows.filter(function (v) { return v.x.isHeld; }).length;
      h += "<div><b>会把 " + rows.length + ' 车记为已发送</b><span style="color:#56626A">，还没发车的不动，发车后照常处理。</span></div>'
        + (held ? '<div class="alert">其中 ' + held + " 车安得记录未齐套。标记后剩下的单装车了也不会自动发，需要的话请到“已发送”里重发。</div>" : "") + gapBox
        + (rows.length ? '<div class="inner scroll" data-scr="initBox">' + table("init", 560, [["车牌", 22], ["平台 / 发货地", 38], ["发车", 18], ["现在的状态", 22]], rows.map(function (v) {
          return '<tr><td class="pl">' + esc(v.x.plate) + "</td><td>" + esc(v.x.platform === "annto" ? "安得" + v.x.accountName + "，" + v.x.site : "恒安，" + v.x.site) + '</td><td class="w">' + esc(mdhm(v.x.time)) + '</td><td class="' + (v.x.isHeld ? "warn-t" : "") + '">' + (v.x.isHeld ? "未齐套" : esc(v.tag)) + "</td></tr>";
        })) + "</div>" : "")
        + check("initStop", false, "同事那台电脑已经停止发送", 'data-draw="1"') + (miss.length ? check("initMiss", false, "我知道上面这些账号的旧车没有标记", 'data-draw="1"') : "")
        + '<div class="row"><button class="b1" data-a="initGo"' + (rows.length && fv("initStop") && (!miss.length || fv("initMiss")) && !S.busy.init ? "" : " disabled") + ">" + (S.busy.init ? "标记中…" : "记为已发，不发群") + '</button><button class="b" data-a="initBack">返回</button></div>';
    } else {
      h += '<div class="init-done">' + esc(I.msg) + '</div><div class="row">' + (I.snap ? '<button class="b" data-a="initUndo"' + (S.busy.restore ? " disabled" : "") + ">撤销这次标记</button>" : "") + '<button class="b" data-a="go" data-v="annto">查看安得数据</button></div>';
    }
    return h + "</section>";
  }

  function sData() {
    var l = S.ov && S.ov.ledger, r = S.records, hc = S.hengan && S.hengan.config, p = S.imp;
    if (!l) return S.ovErr ? '<p class="card blank">' + esc(S.ovErr) + "</p>" : wait();
    var bk = l.backups || [];
    var h = '<section class="card"><div class="bar"><div><h2>发送记录备份</h2><span class="s">记着哪些车发过。每次更新前自动备份，保留最近 8 份。</span></div><button class="b" data-a="backup"' + (l.corrupt ? " disabled" : "") + ">现在备份一份</button></div>"
      + (bk.length ? '<div class="scroll" data-scr="bkBox">' + table("bk", 560, [["备份时间", 30], ["文件", 36], ["大小", 14], ["操作", 20]], bk.map(function (b) {
        return '<tr><td class="w">' + esc(b.mtime) + (b.latest ? '<span class="s">　最新</span>' : "") + "</td><td>" + esc(b.name) + "</td><td>" + size(b.size) + '</td><td><button class="lk" data-a="restore" data-v="' + esc(b.name) + '">恢复到这一份</button></td></tr>';
      })) + "</div>" : '<p class="blank">还没有备份。</p>') + "</section>";
    h += '<section class="card pad col"><div><h2>换电脑：打包和导入</h2><p>把发送记录和简称规则带到另一台电脑，已发过的车不会重发。包里没有密码、登录信息和企业微信密钥。</p></div>'
      + '<div class="row"><button class="b" data-a="bundle"' + (S.busy.bundle || l.corrupt ? " disabled" : "") + ">" + (S.busy.bundle ? "打包中…" : "打包这台电脑的记录") + "</button>" + (S.bundle ? '<span class="brk">已生成：' + esc(S.bundle) + '</span><button class="lk" data-a="dir" data-v="' + esc(S.bundle) + '">打开所在目录</button>' : "") + "</div>"
      + field("f-imp", "导入别的电脑的记录", input("imp", "", 'placeholder="迁移包 .zip，或同事电脑上的 .cache 文件夹，填完整路径"')) + '<div><button class="b" data-a="impLook"' + (S.busy.imp || l.corrupt ? " disabled" : "") + ">" + (S.busy.imp ? "读取中…" : "先看会加进来多少") + "</button></div>";
    if (p) {
      h += '<div class="inner">' + table("imp", 460, [["", 34], ["包里有", 22, 1], ["新增", 22, 1], ["更新", 22, 1]], [["安得发送记录", p.annto], ["恒安发送记录", p.hengan], ["司机固定车号", p.driverFix]].map(function (x) {
        return "<tr><td>" + x[0] + '</td><td class="n">' + x[1].incoming + '</td><td class="n">' + x[1].added + '</td><td class="n">' + x[1].updated + "</td></tr>";
      }).concat(['<tr><td>简称规则</td><td class="n">' + p.customRules.incoming + '</td><td class="n">' + (p.customRules.added == null ? "导入时去重" : p.customRules.added) + '</td><td class="n">0</td></tr>'])) + "</div>"
        + (p.dryRun ? '<div class="row"><button class="b1" data-a="impGo"' + (S.busy.imp ? " disabled" : "") + '>确认导入</button><span class="s">只会合并，不会冲掉这台电脑已有的记录；导入前会自动备份。</span></div>' : '<div class="done">' + esc(p.message) + "</div>");
    }
    h += '</section><section class="card pad col"><h2>清空页面上的当前数据</h2><p>只清空页面缓存，不影响发送记录、Excel 和登录状态。</p><div class="row">' + ["annto", "hengan", "konka"].map(function (x) {
      return '<button class="b" data-a="clearView" data-v="' + x + '"' + (S.busy.query ? " disabled" : "") + ">清空" + PLAT[x] + "</button>";
    }).join("") + "</div>";
    h += '</section><section class="card pad col"><h2>Excel 存在哪里</h2><div class="brk"><b>安得</b>　' + esc(r ? r.exportDirs.annto : "") + '<div class="s">安得目录要在 config.json 的 localExportDir 里改，改完重启操作台。</div></div>'
      + (hc ? field("f-hgDir", "恒安", input("hgDir", hc.localExportDir)) + '<div><button class="b" data-a="saveDir">保存恒安目录</button></div>' : "") + "</section>";
    return h;
  }

  // ==================== 查询 ====================
  function query(v) {
    var plats = v === "init" ? ["annto", "hengan"] : [v];
    var r = Object.assign({}, rangeOf(v === "init" ? "todo" : v));
    var chk = validateQuery(v === "init" ? "todo" : v);
    if (chk.error) { say(chk.error, true); return; }
    if (v === "konka") resetLocal();
    closeAllFinishedJobs();
    S.busy.query = 1; render();
    var one = {
      annto: function () {
        var jobId = makeJobId("annto"), keys = v === "init" ? [] : B.sources("annto"), all = B.stateOf("annto");
        if (keys.length === Object.keys(all.src).length) keys = [];
        attachSSE(jobId, "联网获取安得 · " + (keys.length ? "部分账号" : "全部账号") + "（" + r.from + " ~ " + r.to + "）", "annto");
        // 只按账号和日期取全部单据；状态、车牌等条件一律在结果里筛选，否则整车会缺单
        return api("/api/export", { workspace: true, accounts: keys, start: r.from, end: r.to, force: true, jobId: jobId })
          .then(function (d) { return [d, d.refreshedCount == null ? (d.summaryRows || []).length : d.refreshedCount]; });
      },
      hengan: function () {
        var jobId = makeJobId("hengan"), keys = v === "init" ? [] : B.sources("hengan");
        if (keys.length === Object.keys(B.stateOf("hengan").src).length) keys = [];
        attachSSE(jobId, "联网获取恒安 · " + (keys.length ? "部分基地" : "全部基地") + "（" + r.from + " ~ " + r.to + "）", "hengan");
        return api("/api/hengan/query", { start: r.from, end: r.to, bases: keys, force: true, jobId: jobId }).then(function (d) { return [d, d.refreshedCount || 0]; });
      },
      konka: function () {
        var jobId = makeJobId("konka");
        attachSSE(jobId, "联网查询 · " + scopeName() + "（" + r.from + " ~ " + r.to + "）", "konka");
        return api("/api/konka/query", { start: r.from, end: r.to, accounts: S.acc.konka === "all" ? ["konka", "xinfei"] : [S.acc.konka], jobId: jobId }).then(function (d) { return [d, (d.rows || []).length]; });
      }
    };
    Promise.all(plats.map(function (p) { return one[p]().then(function (x) { return [p, x[0], x[1]]; }); })).then(function (res) {
      delete S.busy.query;
      res.forEach(function (entry) {
        var d = entry[1], reports = d.results || d.accountResults;
        if (d.ok && reports && reports.length && !reports.some(function (r) { return r.ok; })) {
          d.ok = false;
          d.message = "本次获取失败，已保留上次数据";
        }
      });
      var good = res.filter(function (x) { return x[1].ok; });
      var cancelled = res.filter(function (x) { return x[1].cancelled; });
      var bad = res.filter(function (x) { return !x[1].ok && !x[1].cancelled; });
      if (good.length) {
        if (v === "konka") resetLocal(); else resetPages();
        good.forEach(function (x) { S.range[x[0]] = { from: r.from, to: r.to }; S.dirty[x[0]] = false; });
      }
      var msg = (good.length ? "获取完成：" + good.map(function (x) { return PLAT[x[0]] + " " + x[2] + " 行数据"; }).join("，") + "。" : "")
        + (cancelled.length ? "已中止：" + cancelled.map(function (x) { return PLAT[x[0]]; }).join("、") + "。" : "")
        + bad.map(function (x) { return PLAT[x[0]] + "获取失败：" + (x[1].message || "原因不明").split("\n")[0]; }).join("；");
      say(msg || "获取结束。", bad.length > 0);
      return refresh(good.length && v !== "init" && S.view === v ? v : "");
    });
  }

  function openPath(path, dir) {
    if (!path) { say("没有找到路径。", true); return; }
    api("/api/v2/open-path", { path: path, dirOnly: !!dir }).then(function (d) { if (d.ok) say("已在这台电脑上打开。"); else done(d); });
  }
  function restore(name) {
    S.busy.restore = 1; render();
    return api("/api/v2/ledger/restore", { backup: name || "" }).then(function (d) {
      delete S.busy.restore;
      if (d.ok) clearSelection();
      say(d.ok ? "发送记录已恢复。请先对照群里核对“已发送”，再去发新车。" : d.message || "没有恢复成功", !d.ok);
      return refresh().then(function () { return d.ok; });
    });
  }
  function saveConfig(body, keys) {
    api("/api/config", body).then(function (d) {
      say(d.ok ? "已保存。" : d.message || "没有保存成功", !d.ok);
      if (d.ok) { keys.forEach(function (k) { delete S.form[k]; }); if (body.wecom && body.wecom.routes) { S.routes = null; S.rtDirty = false; } }
      refresh();
    });
  }
  function byId(list, id) { return (list || []).filter(function (x) { return String(x.id) === String(id); })[0]; }

  // ==================== 按钮 ====================
  var A = {
    closeToast: function () { say(""); },
    go: function (v) { say(""); go(v); },
    inspect: function (id) { S.open = S.open === id ? "" : id; render(); },
    selectTrips: pickRows,
    exportRows: exportRows,
    open: function (v) { openPath(v, true); },
    file: function (v) { openPath(v, false); },
    dir: function (v) { openPath(v, true); },
    reread: function () { refresh().then(function () { say(corrupt() ? "又读了一次，发送记录还是读不出来，发送保持停止。" : S.ovErr ? "又读了一次，还是读不出来。" : "已刷新。", corrupt() || S.ovErr); }); },
    sync: function () {
      S.busy.sync = 1; drawChrome();
      var bg = S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate;
      (bg ? api("/api/v2/sync-bg-state", {}) : Promise.resolve({ ok: true })).then(function (d) {
        delete S.busy.sync;
        if (d.ok) { clearSelection(); S.annto = null; }
        return refresh().then(function () { say(d.ok ? "已换成最新结果。" : d.message, !d.ok); });
      });
    },
    restore: function (v) {
      if (corrupt()) { restore(v); return; }
      ask("恢复到这一份备份？", "这份备份之后发过的车会变回“没发过”，可能会被重发。现在的发送记录是好的，一般不需要恢复。", "恢复", true).then(function (y) { if (y) restore(v); });
    },

    range: function (v) { var k = S.view; S.range[k] = { from: v, to: dayAgo(0) }; S.dirty[k] = true; render(); },
    query: function (v) { query(v); },

    cfTo: function (v) { S.cf.ack = false; S.cf.personal = v === "me"; render(); },
    drop: function (v) {
      var p = v.split("-"), c = cardAt(v);
      delete S.sel[c.unit]; delete S.moved[c.unit];
      S.cf.groups[+p[0]].cards.splice(+p[1], 1);
      S.cf.groups = S.cf.groups.filter(function (g) { return g.cards.length; });
      render();
    },
    send: doSend,
    cfGot: function (v) { var c = cardAt(v); resolve(c.platform, c.primaryKey, "mark_sent", c.attempt).then(function (ok) { if (ok) { c.out = "sent"; render(); } }); },
    cfNot: function (v) { var c = cardAt(v); resolve(c.platform, c.primaryKey, "allow_retry", c.attempt).then(function (ok) { if (ok) { c.out = "back"; render(); } }); },
    logGot: function (v) { var a = byId(S.records.attempts, v); resolve(a.platform, a.unit_key, "mark_sent", a.id); },
    logNot: function (v) { var a = byId(S.records.attempts, v); resolve(a.platform, a.unit_key, "allow_retry", a.id); },

    acc: function (v) { if (!S.busy.query) { S.acc[S.view] = v; resetLocal(); render(); } },
    localReset: function () { resetLocal(); render(); },
    pgGo: function (v) { var p = v.split(":"); S.pg[p[0]] = Math.max(1, +p[1] || 1); render(); },
    progToggle: function () { S.progOpen = !S.progOpen; drawProgress(); },
    progDismissAll: function () {
      Object.keys(S.sseMap).forEach(function (k) { try { S.sseMap[k].close(); } catch (e) {} });
      S.sseMap = {}; S.jobs = {}; S.jobOrder = [];
      drawProgress();
    },
    progDismiss: function (v) {
      if (S.sseMap[v]) { try { S.sseMap[v].close(); } catch (e) {} delete S.sseMap[v]; }
      delete S.jobs[v]; S.jobOrder = S.jobOrder.filter(function (id) { return id !== v; });
      drawProgress();
    },
    clearView: function (v) {
      var plats = [v], label = PLAT[v];
      ask("清空" + label + "的当前展示数据？", "仅清空页面上的本次查询缓存，让列表回到初始空状态。\n不会删除已发送记录、SQLite 账本、已导出 Excel 或账号登录状态。", "清空展示数据", false).then(function (y) {
        if (!y) return;
        api("/api/v2/clear-view", { platforms: plats }).then(function (d) {
          if (d.ok) {
            if (plats.indexOf("annto") >= 0) S.annto = { empty: true };
            if (plats.indexOf("hengan") >= 0) S.hengan = { empty: true };
            if (plats.indexOf("konka") >= 0) S.konka = { empty: true };
            S.sel = {}; S.moved = {}; S.open = ""; resetPages();
          }
          done(d, "已清空当前展示数据");
          refresh();
        });
      });
    },
    cancelJob: function (v) {
      api("/api/v2/progress/cancel", { jobId: v }).then(function (d) { say(d.message || "已发送中止指令"); });
    },
    cancelJobs: function (v) {
      api("/api/v2/progress/cancel", v ? { scope: v } : {}).then(function (d) { say(d.message || "已发送中止指令"); });
    },

    setTab: function (v) { go({ acc: "accounts", grp: "groups", policy: "policy", alias: "alias", bot: "bot", init: "init", data: "data" }[v] || "accounts"); },
    dpMode: function (v) { S.form.dpMode = v; render(); },
    dpRange: function (v) { S.form.dpRange = v; render(); },
    ruleScope: function (v) { if (S.rule) { S.rule.scope = v; S.rulePv = null; render(); } },
    login: function (v) {
      var p = v.split(":");
      api("/api/v2/accounts/login", { platform: p[0], key: p[1] }).then(function (d) {
        done(d, "登录窗口已打开");
        if (d.accounts) { S.accounts = d.accounts; if (S.ov) S.ov.accounts = d.accounts; }
        render(); watchLogin();
      });
    },
    loginFresh: function (v) {
      var p = v.split(":");
      ask("清缓存换号登录？", "这只会清除这一个账号槽位的独立浏览器登录缓存并重新弹出空白登录页，不会影响另外 6 个账号。", "清缓存并登录", false).then(function (y) {
        if (!y) return;
        api("/api/v2/accounts/login", { platform: p[0], key: p[1], fresh: true }).then(function (d) {
          done(d, "已清缓存并打开空白登录窗口");
          if (d.accounts) { S.accounts = d.accounts; if (S.ov) S.ov.accounts = d.accounts; }
          render(); watchLogin();
        });
      });
    },
    renameAcc: function (v) {
      var p = v.split(":");
      var cur = (S.accounts || []).filter(function (x) { return x.platform === p[0] && x.key === p[1]; })[0];
      var next = window.prompt("请输入该账号的自定义备注名（如「无锡智链」「山东基地」；留空则恢复默认名）：", cur ? (cur.remark || cur.name || "") : "");
      if (next === null) return;
      api("/api/v2/accounts/rename", { platform: p[0], key: p[1], remark: next.trim() }).then(function (d) {
        done(d, "备注已更新");
        if (d.accounts) { S.accounts = d.accounts; if (S.ov) S.ov.accounts = d.accounts; }
        render();
      });
    },
    check: function (v) { var p = v.split(":"); A.checkAll({ platform: p[0], key: p[1] }); },
    checkAll: function (b) {
      b = b && b.platform ? b : {};
      var jobId = makeJobId("accounts");
      b.jobId = jobId;
      closeAllFinishedJobs();
      S.busy.check = 1; render();
      attachSSE(jobId, b.platform ? "检测账号登录状态…" : "并发检测 7 个账号登录状态（同站串行）…", "accounts");
      api("/api/v2/accounts/check", b).then(function (d) {
        delete S.busy.check;
        if (d.cancelled) say("已中止账号检测。");
        else if (d.ok) {
          var a = (d.accounts || []).filter(function (x) { return !b.platform || (x.platform === b.platform && x.key === b.key); }), bad = a.filter(needLogin);
          say("检测完成：" + (bad.length ? bad.map(accName).join("、") + "需登录。" : a.length === 1 ? accName(a[0]) + "在线。" : "全部在线。"), bad.length);
        } else done(d);
        refresh();
      });
    },

    rtAdd: function () { routes().push({ groupName: "", platform: "annto", sites: [], words: "", chatId: "", isDefault: false }); S.rtDirty = true; render(); },
    rtDel: function (v) { routes().splice(+v, 1); if (String(S.simGroup) === String(v)) S.simGroup = "all"; S.rtDirty = true; render(); },
    rtUndo: function () { S.routes = null; S.rtDirty = false; S.simGroup = "all"; render(); },
    rtSite: function (v) {
      var p = String(v || "").split("|"), idx = +p[0], key = p.slice(1).join("|"), list = routes(), r = list[idx];
      if (!r) return;
      var pool = window.VM.sitePool(r.platform || "annto", allSimUnits(), knownMetaSites(), excelOnlySites());
      var site = pool.find(function (s) { return s.key === key; });
      if (!site) return;
      S.routes = window.VM.toggleRouteSite(list, idx, site, pool);
      S.rtDirty = true;
      render();
    },
    rtCopyBind: function (v) { if (v) C.copyText("绑定 " + v); },
    simScope: function (v) { S.simScope = v || "all"; render(); },
    simGroup: function (v) { S.simGroup = v || "all"; render(); },
    rtSave: function () {
      var seen = {}, bad = "";
      var out = routes().map(function (r) {
        var n = String(r.groupName || "").trim();
        var kws = words(r.words);
        if (!n) bad = "有一个群没填名字。";
        else if (seen[n]) bad = "“" + n + "”写了两次，群名不能重复。";
        else if (!kws.length && !r.isDefault) bad = "“" + n + "”还没有勾选任何中心（如果只用来兜底，请勾选「没单独选到的中心也发这里」）。";
        seen[n] = 1;
        return { groupName: n, platform: r.platform, sites: kws, chatId: String(r.chatId || "").trim(), isDefault: !!r.isDefault, boundAt: r.boundAt || "" };
      });
      if (bad) { say(bad, true); return; }
      saveConfig({ wecom: { routes: out } }, []);
    },
    savePush: function () {
      var d = S.config.dailyPush, mode = fv("dpMode", d.mode || "interval"), n = Number(fv("dpEvery", d.intervalMinutes || 120));
      if (mode === "interval" && !(n >= 5 && n <= 1440)) { say("间隔要在 5 到 1440 分钟之间。", true); return; }
      saveConfig({ dailyPush: { enabled: !!fv("dpOn", !!d.enabled), mode: mode, intervalMinutes: n, time: fv("dpTime", d.time || "06:30"), range: fv("dpRange", d.range), statusCodes: [], includePending: true, notifyWhenEmpty: !!fv("dpEmpty", d.notifyWhenEmpty !== false) } },
        ["dpOn", "dpMode", "dpEvery", "dpTime", "dpRange", "dpEmpty"]);
    },
    savePushHg: function () {
      var d = S.hengan.config.dailyPush, t = [fv("hpT1", d.times[0] || "14:00"), fv("hpT2", d.times[1] || "22:00")];
      api("/api/hengan/config", { dailyPush: { enabled: !!fv("hpOn", !!d.enabled), times: t, notifyWhenEmpty: !!fv("hpEmpty", !!d.notifyWhenEmpty) } }).then(function (r) {
        if (done(r, "已保存。")) ["hpOn", "hpT1", "hpT2", "hpEmpty"].forEach(function (k) { delete S.form[k]; });
        refresh();
      });
    },
    saveDir: function () { api("/api/hengan/config", { localExportDir: String(fv("hgDir", S.hengan.config.localExportDir)).trim() }).then(function (r) { if (done(r, "已保存。")) delete S.form.hgDir; refresh(); }); },
    saveBot: function () {
      var w = S.config.wecom, b = { botId: String(fv("botId", w.botId)).trim(), allowedUserIds: words(fv("allow", (w.allowedUserIds || []).join("、"))) };
      if (String(fv("secret", "")).trim()) b.secret = S.form.secret.trim();
      if (String(fv("hook", "")).trim()) b.webhookUrl = S.form.hook.trim();
      saveConfig({ wecom: b }, ["botId", "secret", "hook", "allow"]);
    },
    cmd: function () {
      var t = String(fv("cmd", "状态")).trim();
      if (!t) return;
      S.busy.cmd = 1; render();
      api("/api/command", { text: t }).then(function (d) { delete S.busy.cmd; S.cmdOut = String(d.reply || d.message || "没有内容").replace(/\*\*/g, "").replace(/^> ?/gm, ""); render(); });
    },

    ruleNew: function () { S.rule = { scope: "all" }; S.rulePv = null; render(); $("rl-any_kw").focus(); },
    ruleEdit: function (v) { S.rule = JSON.parse(JSON.stringify(byId(S.rules.custom, v))); S.rulePv = null; render(); $("rl-any_kw").focus(); },
    ruleCancel: function () { S.rule = null; S.rulePv = null; render(); },
    rulePreview: function () {
      S.busy.rule = 1; render();
      api("/api/v2/rules/preview", ruleBody()).then(function (d) { delete S.busy.rule; if (d.ok) S.rulePv = d; else done(d); render(); });
    },
    ruleSave: function () {
      S.busy.rule = 1; render();
      api("/api/v2/rules/save", ruleBody()).then(function (d) {
        delete S.busy.rule;
        if (done(d, "规则已保存。")) { S.rule = null; S.rulePv = null; S.rules.custom = d.custom; }
        refresh();
      });
    },
    ruleSwitch: function (v) {
      var r = JSON.parse(JSON.stringify(byId(S.rules.custom, v)));
      r.enabled = !r.enabled;
      api("/api/v2/rules/save", r).then(function (d) { if (d.ok) { S.rules.custom = d.custom; say(r.enabled ? "已启用“" + r.name + "”。" : "已停用“" + r.name + "”。"); } else done(d); refresh(); });
    },
    ruleDel: function (v) {
      var r = byId(S.rules.custom, v);
      ask("删除“" + r.name + "”这条规则？", "删除后，这些地址会按自带规则来写。", "删除", true).then(function (y) {
        if (y) api("/api/v2/rules/delete", { id: r.id }).then(function (d) { if (done(d)) S.rules.custom = d.custom; refresh(); });
      });
    },
    rulesReload: function () { api("/api/v2/rules/reload", {}).then(function (d) { say(d.ok ? "已重新读取规则文件。" : d.message, !d.ok); loadRules(); refresh(); }); },

    initQuery: function (v) { S.range.todo = { from: dayAgo(+v - 1), to: dayAgo(0) }; query("init"); },
    initLook: function () { S.init.step = 1; delete S.form.initStop; delete S.form.initMiss; render(); },
    initBack: function () { S.init.step = 0; render(); },
    initGo: function () {
      var ps = Object.keys(S.init.plats).filter(function (p) { return S.init.plats[p]; }), n = initRows().length;
      S.busy.init = 1; render();
      // 先留一份备份，标错了可以撤销
      api("/api/v2/ledger/backup", {}).then(function (b) {
        if (!b.ok) { delete S.busy.init; done(b, "", "备份没有成功，没有标记任何车"); render(); return; }
        var snap = (b.ledger.backups || []).filter(function (x) { return !x.latest; })[0];
        return api("/api/v2/ledger/baseline-init", { platforms: ps }).then(function (d) {
          delete S.busy.init;
          if (d.ok) { S.init.step = 2; S.init.n = n; S.init.snap = snap ? snap.name : ""; S.init.msg = "已把 " + n + " 辆记为已发，没有发送任何消息。"; say(""); } else done(d);
          return refresh();
        });
      });
    },
    initUndo: function () { restore(S.init.snap).then(function (ok) { if (ok) { S.init.step = 0; S.init.snap = ""; say("已撤销，这些车回到标记之前的状态。"); render(); } }); },

    backup: function () { api("/api/v2/ledger/backup", {}).then(function (d) { say(d.ok ? "已备份。" : d.message, !d.ok); refresh(); }); },
    bundle: function () { S.busy.bundle = 1; render(); api("/api/v2/ledger/export-bundle", {}).then(function (d) { delete S.busy.bundle; if (d.ok) S.bundle = d.path; else done(d); render(); }); },
    impLook: function () { imp(true); },
    impGo: function () { imp(false); }
  };
  function imp(dry) {
    var p = String(fv("imp", "")).trim().replace(/^"|"$/g, "");
    if (!p) { say("先填迁移包或文件夹的完整路径。", true); return; }
    S.busy.imp = 1; render();
    api("/api/v2/ledger/import-history", { sourcePath: p, dryRun: dry }).then(function (d) {
      delete S.busy.imp;
      if (!d.ok) { S.imp = null; done(d); render(); return; }
      S.imp = d;
      if (dry) { say(""); render(); } else { S.rules = null; say("导入完成。"); refresh(); }
    });
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest("input,select,textarea,label,summary")) return;
    var el = e.target.closest("[data-a]");
    if (el) { if (!el.disabled) A[el.getAttribute("data-a")](el.getAttribute("data-v"), el); }
    else B.clickRow(e);
  });

  document.addEventListener("keydown", function (e) { B.key(e); });

  // ==================== 输入框和勾选 ====================
  function onField(el) {
    var f = el.getAttribute("data-f"), v = el.value, id = el.getAttribute("data-v");
    if (f === "plateNew") { S.plateEdit.value = v; return; }
    if (B.has(S.view) && B.field(f, v, id)) return;
    if (f === "card") {
      var c = cardAt(id);
      c.text = v;
      if (c.unit) { if (v === c.base) delete S.drafts[c.unit]; else S.drafts[c.unit] = { base: c.base, text: v }; }
      $("cfGo").disabled = cantSend();
      return;
    }
    if (f === "from" || f === "to") { if (v) { rangeOf(S.view)[f] = v; S.dirty[S.view] = true; render(); } return; }
    if (f === "days") { if (v) { S.range[S.view] = { from: dayAgo(+v - 1), to: dayAgo(0) }; S.dirty[S.view] = true; render(); } return; }
    if (f === "pageSize") {
      S.pageSize = Number(v || 0);
      try { localStorage.setItem("console.pageSize", String(S.pageSize)); } catch (e) {}
      resetPages(); render(); return;
    }
    if (["q","logistics","locationFilter","loadFilter"].includes(f)) { S[f] = v; resetPages(); render(); return; }
  }
  function onInput(e) {
    var el = e.target;
    if (el.hasAttribute("data-f")) {
      if (e.isComposing) return;      // 拼音还没选字时不重画，否则打不了中文
      if (el.type === "date" || el.tagName === "SELECT") return;
      onField(el);
    } else if (el.hasAttribute("data-form")) S.form[el.getAttribute("data-form")] = el.type === "checkbox" ? el.checked : el.value;
    else if (el.hasAttribute("data-rt")) {
      if (el.type === "checkbox" || el.tagName === "SELECT") return;
      var r = routes()[+el.getAttribute("data-rt")], rk = el.getAttribute("data-k");
      r[rk] = el.value;
      if (rk === "words") r.sites = words(r.words);
      if (!S.rtDirty) { S.rtDirty = true; if (!e.isComposing) render(); }
      else if (rk === "words" && !e.isComposing) render();
    } else if (el.hasAttribute("data-rule")) {
      S.rule[el.getAttribute("data-rule")] = el.value;
      if (S.rulePv && !e.isComposing) { S.rulePv = null; render(); }     // 改了条件就要重新预览
    }
  }
  document.addEventListener("paste", function (e) {
    if (!/^b?q$/.test(e.target.id) || !e.clipboardData) return;
    var pasted = e.clipboardData.getData("text/plain");
    if (!/[\r\n]/.test(pasted)) return;
    e.preventDefault();
    e.target.setRangeText(pasted.replace(/[\r\n]+/g, " "), e.target.selectionStart, e.target.selectionEnd, "end");
    onField(e.target);
  });
  document.addEventListener("input", onInput);
  document.addEventListener("compositionend", function (e) { onInput({ target: e.target, isComposing: false }); });
  document.addEventListener("change", function (e) {
    var el = e.target, c = el.getAttribute("data-c"), v = el.getAttribute("data-v");
    if (B.change(c, v, el)) return;
    if (c === "pick") { if (el.checked) S.sel[v] = true; else delete S.sel[v]; render(); }
    else if (c === "page") {
      var p = S.view;
      paginate(p, filteredTrips(p).rows).rows.forEach(function (r) { if (!r._stale && el.checked) S.sel[tripId(p,r)] = true; else delete S.sel[tripId(p,r)]; });
      render();
    }
    else if (c === "ack") { S.cf.ack = el.checked; render(); }
    else if (c === "initPlat") { S.init.plats[v] = el.checked; render(); }
    else if (el.hasAttribute("data-f") && (el.type === "date" || el.tagName === "SELECT")) onField(el);
    else if (el.hasAttribute("data-rt") && (el.type === "checkbox" || el.tagName === "SELECT")) {
      var rr = routes()[+el.getAttribute("data-rt")], rrk = el.getAttribute("data-k");
      rr[rrk] = el.type === "checkbox" ? el.checked : el.value;
      if (rrk === "platform") { rr.sites = []; rr.words = ""; }
      S.rtDirty = true;
      render();
    }
    else if (el.hasAttribute("data-draw")) render();
  });

  // ==================== 装配安得、恒安两页 ====================
  var C = {
    S: S, esc: esc, num: num, md: md, hm: hm, mdhm: mdhm, clock: function () { return (S.ov && S.ov.now) || now(); }, dayAgo: dayAgo, lines: lines, api: api, say: say,
    render: function () { render(); }, refresh: function () { return refresh(); }, wait: wait, resetPages: resetPages, paginate: paginate, pagerHtml: pagerHtml,
    vseg: vseg, docBadge: docBadge, rangeOf: rangeOf, metaOf: metaOf, whenText: whenText, validateQuery: validateQuery, gapStrip: gapStrip,
    customerTotals: customerTotals, exportKeys: exportKeys, openConfirm: openConfirm, resolve: resolve,
    actions: function (more) { Object.assign(A, more); },
    copyText: function (t) {
      if (!navigator.clipboard) { say("浏览器不允许复制，请在框里手动选中复制。", true); return; }
      navigator.clipboard.writeText(t).then(function () { say("消息已复制。"); }, function () { say("浏览器不允许复制，请在框里手动选中复制。", true); });
    },
    newAlias: function (city) { S.rule = { scope: "all", city: city }; S.rulePv = null; go("alias"); }
  };
  B = window.Board(C);
  C.actions(B.actions);
  window.AnntoPage(C, B);
  window.HenganPage(C, B);

  // ==================== 启动 ====================
  try {
    var last = localStorage.getItem("console.platform");
    if (Object.prototype.hasOwnProperty.call(SOURCES,last)) S.view = last;
  } catch (e) {}
  try {
    var ps = localStorage.getItem("console.pageSize");
    if (ps !== null && ps !== "") S.pageSize = Number(ps);
  } catch (e) {}
  var h0 = location.hash.slice(1);
  if (h0 === "settings") S.view = "accounts";
  else if (VIEWS.indexOf(h0) >= 0) S.view = h0;
  drawChrome();
  refresh();
  if (S.view === "alias") loadRules();
  recoverRunningJobs();
})();
