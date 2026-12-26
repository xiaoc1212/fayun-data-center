(function () {
  "use strict";

  // ==================== 状态 ====================
  var S = {
    view: "annto",
    ov: null,                // 总览 /api/v2/overview
    ovErr: "",
    annto: null, hengan: null, konka: null,
    config: null, meta: null, records: null, rules: null,

    logistics: "", historyFilter: "", locationFilter: "", loadFilter: "", lastExport: {},
    q: "",
    open: "",                // 右侧正在看的车
    sel: {},                 // 显式选择，导出与预览共用
    moved: {},               // id -> {flag, bucket}：人工放进“可发送”的车
    drafts: {},              // id -> 手改过的消息

    range: {},               // 每个页面自己的日期
    dirty: {},               // 改了日期还没查
    af: { statuses: ["40"], sites: [], plate: "", batchKey: "", batchValue: "", includePending: true },
    more: { annto: false },
    acc: { annto: "all", hengan: "all", konka: "all" },
    sub: { annto: "car", hengan: "car" },
    pg: {},                  // 各表当前页码（1-based）
    pageSize: 20,            // 每页显示条数上限（20 / 50 / 100 / 0=全部）

    cf: null,                // 发送前核对
    setTab: "acc",
    form: {},                // 设置页里还没保存的输入
    routes: null,
    rule: null, rulePv: null,
    init: { step: 0, plats: { annto: true, hengan: true }, n: 0, snap: "", msg: "" },
    imp: null, bundle: "", cmdOut: "",

    jobs: {}, jobOrder: [], sseMap: {}, progOpen: true, progTimer: null,
    toast: null, pending: false, busy: {}, login: {}, pollTimer: null
  };

  var PLAT = { annto: "安得", hengan: "恒安", konka: "康佳 / 新飞" };
  var TAB = { ready: "未发送", check: "需核对", wait: "暂不可发", sent: "已发送", show: "只读" };
  var VIEWS = ["annto", "hengan", "konka", "tasks", "records", "settings"];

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
  function cps(t) { return String(t || "").split(/[、,，;；\s]+/).filter(Boolean); }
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
      if (S.view === "settings" && S.setTab === "acc") render();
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
  function drawProgress() {
    var box = $("progress");
    if (!box) return;
    var list = S.jobOrder.map(function (id) { return S.jobs[id]; }).filter(Boolean);
    if (!list.length) { box.innerHTML = ""; ensureProgTimer(); return; }
    var running = list.filter(function (j) { return j.status === "running"; });
    var anyFail = list.some(function (j) { return j.status === "failed"; });
    var anyCancel = list.some(function (j) { return j.status === "cancelled"; });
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
    var html = '<section class="prog-dock' + statusCls + '"><div class="prog-track"><div class="prog-fill" style="width:' + Math.max(3, Math.min(100, avgPct)) + '%"></div></div>'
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
      api("/api/hengan/state"), api("/api/konka/state"), api("/api/v2/records")
    ]).then(function (r) {
      S.pending = false;
      S.oldService = r[3]._http === 404;
      S.oldAnnto = r[3]._http === 200 && r[3].supportsAccountQuery !== true;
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
          [S.sel, S.moved, S.drafts].forEach(function (map) {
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
      else if (selectAfterQuery === S.view && S.view !== "konka" && SOURCES[S.view] && S[S.view]) {
        chooseRows(filteredTrips(S.view), "new");
      }
      render();
      watchLogin();
    });
  }
  function okState(d, old) { return d && d.ok !== false ? d : old; }

  // 已经不在原来分组里的车，去掉人工标记
  function dropStale() {
    if (!S.ov) return;
    var by = {};
    S.ov.items.forEach(function (x) { by[x.id] = x; });
    Object.keys(S.moved).forEach(function (id) { if (!by[id] || by[id].bucket !== S.moved[id].bucket) delete S.moved[id]; });
    [S.sel, S.drafts].forEach(function (m) { Object.keys(m).forEach(function (id) { if (!by[id]) delete m[id]; }); });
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
        if (a.loginState === "ok") say(accName(a) + "登录成功。重新查询后就能看到它的车。");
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
            if (was !== JSON.stringify(d.accounts)) { if (S.view === "settings" && S.setTab === "acc") render(); else drawChrome(); }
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
      var mv = S.moved[x.id], flag = "";
      if (mv && !bad && x.canSend) { g = "ready"; flag = mv.flag; }
      var tag = TAB[g];
      if (g === "ready") tag = { resend: "重发", early: "提前发", repost: "补发" }[flag] || tag;
      if (g === "check") tag = bad ? "不知道发没发过" : x.isUncertain ? "结果不明" : x.isRepost ? "车牌改了" : "简称要核对";
      var red = flag === "resend" || flag === "early";
      var why;
      if (g === "ready") why = flag === "resend" ? "重发，" + mdhm(x.sentAt) + " 发过"
        : flag === "early" ? "未齐套，已选提前发送"
        : x.targetChatId ? "发到" + x.targetGroup : x.targetGroup + "还没绑定，发不出去";
      else if (g === "sent") why = (x.sentAt ? mdhm(x.sentAt) + " " : "") + "已发" + (x.targetGroup ? "，" + x.targetGroup : "");
      else if (g === "show") why = x.heldReason || "只展示，不发群";
      else if (g === "wait") why = x.heldReason || "还没发车";
      else why = bad ? "发送记录读不出来" : x.isUncertain ? "要到群里看有没有收到" : x.isRepost ? "发过之后在途车牌变了" : "收货仓没有简称";
      var can = (g === "ready" || (g === "check" && x.defaultChecked)) && x.canSend && !bad;
      return { x: x, id: x.id, g: g, flag: flag, red: red, tag: tag, why: why, can: can,
        whyBad: red ? "bad-t" : g === "check" || (g === "ready" && !x.targetChatId) ? "warn-t" : "s",
        sel: !!S.sel[x.id] };
    });
  }
  function find(id) { return items().find(function (v) { return v.id === id; }); }
  function textOf(x) { return S.drafts[x.id] != null ? S.drafts[x.id] : x.messageText || ""; }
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
          : '<button class="b" data-a="setTab" data-v="acc">去登录</button>') + "</div>";
    }
    if (g.errs.length) h += '<div class="strip" role="alert"><span class="brk"><b>上次查询有账号没查到：</b>' + esc(g.errs.join("；")) + "。重新查询后更新。</span></div>";
    return h;
  }

  // ==================== 左侧和顶部 ====================
  function pill(id, text, cls) { var el = $(id); el.hidden = !text; el.textContent = text || ""; el.className = "pill" + (cls ? " " + cls : ""); }
  function drawChrome() {
    var cur = S.view === "confirm" ? S.cf.source : S.view;
    [].forEach.call(document.querySelectorAll(".nv"), function (b) {
      if (b.getAttribute("data-v") === cur) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    document.title = (S.view === "confirm" ? "群发预览" : { records:"操作记录", tasks:"自动任务", settings:"系统设置" }[cur] || SOURCES[cur].name) + " · 发运数据中心";
    [["annto", "pillAnnto"], ["hengan", "pillHengan"], ["konka", "pillKonka"]].forEach(function (p) {
      var a = accsOf(p[0]);
      pill(p[1], a.some(needLogin) ? "需登录" : a.some(function (x) { return x.status === "expiring"; }) ? "快到期" : "", "warn");
    });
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
      h += '<div class="strip info"><span><b>后台有新的查询结果。</b> 现在的列表没有动，点“同步最新结果”再更新。</span>'
        + '<button class="b" data-a="sync"' + (S.busy.sync || S.view === "confirm" ? " disabled" : "") + ">同步最新结果</button></div>";
    }
    $("banners").innerHTML = h;
  }

  // ==================== 画页面 ====================
  function render() {
    drawChrome();
    var page = $("page"), el = document.activeElement, keep = null;
    if (el && page.contains(el)) {
      keep = { id: el.id, a: el.getAttribute("data-a"), v: el.getAttribute("data-v") };
      try { keep.s = el.selectionStart; keep.e = el.selectionEnd; } catch (e) { keep.s = null; }
    }
    var scr = [].map.call(page.querySelectorAll("[data-scr]"), function (x) { return [x.getAttribute("data-scr"), x.scrollLeft, x.scrollTop]; });
    page.innerHTML = S.oldService ? '<section class="card pad" role="alert">页面已更新，请重启操作台服务后刷新本页，以使用按基地查询和手动导出。</section>' : SOURCES[S.view] ? vPlatform() : { confirm:vConfirm, tasks:vTasks, records:vRecords, settings:vSettings }[S.view]();
    if (S.busy.query) {
      page.querySelectorAll('.query-panel input, .query-panel select, .query-panel button:not([data-a="cancelJobs"])')
        .forEach(function (control) { control.disabled = true; });
    }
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
    if (v !== "confirm" && !(S.view === "confirm" && S.cf.source === v)) resetLocal();
    S.view = v;
    if (SOURCES[v]) try { localStorage.setItem("console.platform", v); } catch (e) {}
    if (v !== "confirm") { S.cf = null; try { history.replaceState(null, "", "#" + v); } catch (e) { /* 地址栏改不了没关系 */ } }
    render();
    window.scrollTo(0, 0);
    if (v === "records") refresh();
    if (v === "settings" && S.setTab === "alias" && !S.rules) loadRules();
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
  function multi(a, arr, cur, label) {
    return '<div class="sg">' + (label ? '<span class="sg-lbl">' + esc(label) + '：</span>' : "") + arr.map(function (x) {
      return '<button data-a="' + a + '" data-v="' + esc(x[0]) + '" aria-pressed="' + (cur.indexOf(x[0]) >= 0) + '">' + esc(x[1]) + "</button>";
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
  function rangeOf(v) { return S.range[v] || (S.range[v] = { from: dayAgo(v === "konka" ? 6 : 0), to: dayAgo(0) }); }
  function metaOf(p) {
    var m = S.ov ? S.ov.platformMeta[p] : S[p] || {};
    return { at: m.exportedAt || m.queriedAt || "", start: m.start || "", end: m.end || "", empty: m.empty !== false };
  }
  function whenText(m) {
    if (m.empty || !m.at) return "还没查过";
    return String(m.start).slice(0,10) + (m.start === m.end ? "" : " 至 " + String(m.end).slice(0,10)) + " · 查询于 " + mdhm(m.at);
  }
  function validateQuery(v) {
    var r = rangeOf(v === "init" ? "todo" : v);
    if (!r.from || !r.to) return { error: "当前条件不成立：请选择开始日期和结束日期。", warn: "" };
    if (r.from > r.to) return { error: "当前条件不成立：开始日期（" + r.from + "）不能晚于结束日期（" + r.to + "），请重新选择。", warn: "" };
    var days = Math.round((new Date(r.to + "T00:00:00") - new Date(r.from + "T00:00:00")) / 86400000) + 1;
    var lim = MAXDAY[v] || 60;
    if (days > lim) return { error: "当前条件不成立：日期跨度 " + days + " 天超过了上限（" + lim + " 天），请缩小范围。", warn: "" };
    if (v === "annto") {
      if (S.acc.annto !== "all" && !S.annto?.supportsAccountQuery) {
        return { error: "当前服务无法按账号查询，请重启操作台服务并刷新页面。", warn: "" };
      }
      if (!S.af.includePending && S.af.statuses.length && S.af.statuses.every(function (c) { return c === "10" || c === "20"; })) {
        return { error: "当前条件组合不成立：已取消勾选「含未发车单据」，但单据状态只选了「待到车 / 待装车」，结果必为空，请重新选择。", warn: "" };
      }
      if (words(S.af.batchValue).length > 100) {
        return { error: "当前条件不成立：批量单号最多 100 个，当前已填 " + words(S.af.batchValue).length + " 个，请删减。", warn: "" };
      }
      if (days >= 7 && !S.af.sites.length && !S.af.plate.trim() && !S.af.batchValue.trim()) {
        return { error: "", warn: "提示：当前查询跨度 " + days + " 天且未选服务平台或单号，首次补全商品明细耗时可能较长；查询过程中可随时点红色「中止查询」。" };
      }
    }
    return { error: "", warn: "" };
  }
  function actBtn(a, id, label) { return '<button class="b" data-a="' + a + '" data-v="' + esc(id) + '">' + label + "</button>"; }
  function vSide(v) {
    var x = v.x, bad = corrupt(), alert = "", acts = "";
    if (bad && v.g !== "show") alert = "发送记录读不出来，不知道这辆车发没发过。恢复记录后会自动归到“可发送”或“已发送”。";
    else if (v.g === "check" && x.isUncertain) {
      alert = "上次发送时企业微信没有回应，不知道群里有没有收到。请先到群里看一眼。";
      acts = actBtn("got", v.id, "群里有，记为已发") + actBtn("notGot", v.id, "群里没有，允许重发");
    } else if (v.g === "check" && x.isRepost) {
      alert = "这辆车发过之后，系统里的在途车牌改了。核对新车牌，没问题就补发一次。";
      acts = actBtn("mvRepost", v.id, "确认车牌并勾选");
    } else if (v.g === "check") {
      alert = "仓库简称未命中，目前显示为“" + x.destination + "”。可直接编辑本次消息。";
      acts = actBtn("toAlias", v.id, "维护简称");
    } else if (v.g === "wait" && x.platform === "annto") {
      alert = (x.heldReason || "还没齐套") + (x.heldPending && x.heldPending.length ? "：" + x.heldPending.join("、") : "") + "。";
      acts = !S.oldAnnto && x.canSend && x.isHeld ? actBtn("mvEarly", v.id, "人工确认，提前发这辆") : "";
    } else if (v.g === "wait") alert = (x.heldReason || "还没发车，发车后才能发") + "。";
    else if (v.g === "sent") {
      alert = (x.sentAt ? mdhm(x.sentAt) + " " : "") + "已发到" + x.targetGroup + "。";
      acts = x.canSend ? actBtn("mvResend", v.id, "要重发这辆") : "";
    } else if (v.flag) {
      alert = v.flag === "early" ? "还有订单未齐套，本次拟提前发送，请在预览中再次确认。" : v.flag === "resend" ? "这次是重发，发送前要再确认一次。" : v.flag === "repost" ? "车牌改过，这次是补发。" : "";
      if (alert) acts = actBtn("mvBack", v.id, "撤销确认");
    }

    var h = '<div class="col"><div class="row between"><span class="pl plate">' + esc(x.plate || "没有车牌") + '</span><span class="tag ' + (v.red ? "red" : v.g) + '">' + v.tag + "</span></div>";
    if (alert) h += '<div class="alert"><span class="brk">' + esc(alert) + "</span>" + (acts ? '<div class="row">' + acts + "</div>" : "") + "</div>";
    if (v.g !== "show") {
      var t = textOf(x), edited = S.drafts[v.id] != null, lock = bad || v.g === "sent";
      h += '<div class="col" style="gap:8px"><div class="row between"><label for="msg" class="b7">群里会看到的消息</label>'
        + '</div>'
        + '<textarea id="msg" class="box" data-f="msg" data-v="' + esc(v.id) + '" rows="' + lines(t) + '"' + (lock ? " readonly" : "") + ">" + esc(t) + "</textarea>"
        + '<div class="row between"><span class="s" id="msgNote">' + (bad ? "发送已停止，恢复记录后才能改" : v.g === "sent" ? "按现在的数据排的消息，要改请先点“要重发这辆”" : edited ? "已手改，只影响这次发送，不改 Excel" : "可以直接改字。换行按手机端显示处理过")
        + '</span><span class="row"><button class="lk" id="msgReset" data-a="unedit" data-v="' + esc(v.id) + '"' + (edited ? "" : " hidden") + '>恢复原文</button><button class="lk" data-a="copy" data-v="' + esc(v.id) + '">复制</button></span></div></div>';
    }
    var why = (x.explain || []).map(function (e) { return [e.title, e.detail]; });
    if (v.g === "show") why = why.concat([["司机", [x.driver, x.phone].filter(Boolean).join(" ")], ["单号", x.orderNo], ["收货地址", x.address], ["发群", "目标群和消息格式还没定，现在只看不发"]]);
    else why.push(["发到", x.routeWarn || x.targetGroup]);
    h += '<div><h2 style="margin-bottom:6px;font-size:14px">判定依据</h2><dl class="why">' + why.map(function (e) {
      return "<dt>" + esc(e[0]) + "</dt><dd>" + esc(e[1] || "没有") + "</dd>";
    }).join("") + "</dl></div>";
    return h + "</div>";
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
  function openConfirm() {
    var source = S.view, model = filteredTrips(source), picked = previewItems(model);
    var snapshot = S[source].revision || S[source].exportedAt;
    if (!picked.length) return;
    S.busy.preview = 1; render();
    api("/api/v2/send-preview", { revision:snapshot, items: picked.map(function (v) { return { platform: v.x.platform, key: v.x.key }; }) }).then(function (d) {
      delete S.busy.preview;
      if (source !== S.view) { render(); return; }
      if (snapshot !== (S[source].revision || S[source].exportedAt) || S.pending) {
        say("数据已更新，请刷新后重新核对。", true); render(); return;
      }
      if (!d.ok) { done(d); render(); return; }
      var by = {};
      items().forEach(function (v) { by[v.id] = v; });
      d.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          c.chatId = g.chatId;
          var mine = c.keys.map(function (k) { return by[c.platform + "::" + k]; }).filter(Boolean);
          c.base = c.text || "";
          c.merged = c.keys.length > 1;
          var draft = mine.filter(function (v) { return S.drafts[v.id] != null; })[0];
          c.lost = c.merged && !!draft;                          // 合并成一条后，单张单的手改不能直接套用
          c.text = !c.merged && draft ? S.drafts[draft.id] : c.base;
          c.early = c.platform === "annto" && c.isHeld && c.heldKeys.length > 0 && c.heldKeys.every(function (key) {
            return picked.some(function (v) { return v.x.key === key && v.flag === "early"; });
          });
          c.extra = mine.filter(function (v) { return !picked.some(function (p) { return v.id === p.id; }); }).length;     // 同一辆车没勾选的单，后端会合并进来
          c.sentAt = mine.map(function (v) { return v.x.sentAt; }).filter(Boolean)[0] || "";
        });
      });
      S.cf = { source:source, snapshot:snapshot, groups: d.groups, test: d.testMode, ack: false, personal: false, done: false, busy: false };
      S.toast = null; drawToast();
      go("confirm");
    });
  }
  function cfCards() { return S.cf.groups.reduce(function (a, g) { return a.concat(g.cards); }, []); }
  function flagOf(c) {
    return [c.isResend ? "重发" + (c.sentAt ? "，" + mdhm(c.sentAt) + " 发过" : "") : "", c.isHeld ? (c.early ? "未齐套，人工提前发" : "含未确认的扣留单，请返回逐车核对") : "", c.isUncertain ? "上次结果不明" : "",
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
      : f.personal ? (fail ? "没有全部发给个人" : "已发给个人") : [unk ? unk + " 条结果不明" : "", fail ? fail + " 条没发出去" : ""].filter(Boolean).join("，") || "全部送达";
    var h = '<header class="head"><div><button class="lk" data-a="go" data-v="' + f.source + '"' + (f.busy ? " disabled" : "") + ">返回查询结果</button><h1>" + title + "</h1></div>";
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
    if (!n) return h + '<p class="card blank">没有要发的车了，返回查询结果重新选。</p>';

    return h + '<div class="gps">' + f.groups.map(function (g, gi) {
      if (!g.cards.length) return "";
      var k = g.cards.length;
      return '<section class="card pad" style="flex:' + k + " 1 " + (k > 2 ? 900 : k * 300) + 'px"><h2>' + esc(g.groupName) + '<span class="s">' + k + " 条</span></h2>"
        + (g.chatId || f.personal || f.done ? "" : '<p class="warn-t" style="margin:-6px 0 12px">' + esc(g.routeWarn || "这个群还没绑定") + "</p>")
        + '<div class="cards">' + g.cards.map(function (c, ci) {
          var fl = flagOf(c), red = !f.done && (!f.personal || c.early) && fl, id = gi + "-" + ci;
          var res = f.done ? { sent: ["sent", f.personal ? "已发给个人" : "已送达"], unknown: ["check", "结果不明"], back: ["ready", "已放回可发送"], fail: ["red", f.personal ? "可能没收到" : "没发出去"] }[c.out]
            : fl ? ["red", fl] : S.drafts[c.id] != null && !c.merged ? ["check", "已手改"] : ["", c.site];
          var b = '<div class="msg' + (red ? " red" : c.out === "unknown" ? " unk" : "") + '"><div class="row between"><span class="pl">' + esc(c.plate) + '</span><span class="st ' + res[0] + '" style="font-size:12px">' + esc(res[1]) + "</span></div>";
          if (!f.done) {
            if (c.isHeld && c.heldReason) b += '<span class="s bad-t">' + esc(c.heldReason) + "</span>";
            if (c.merged) b += '<span class="s">' + c.keys.length + " 张单合并成这一条" + (c.lost ? "。<b class=\"warn-t\">之前单独改的字没有带过来，请在这里改。</b>" : "") + "</span>";
            b += '<textarea class="box sm" id="c-' + id + '" data-f="card" data-v="' + id + '" aria-label="' + esc(c.plate) + ' 的消息" rows="' + lines(c.text) + '"' + (f.busy ? " readonly" : "") + ">" + esc(c.text) + "</textarea>"
              + '<button class="lk" style="align-self:flex-start" data-a="drop" data-v="' + id + '"' + (f.busy ? " disabled" : "") + ">这辆先不发</button>";
          } else if (c.out === "unknown") {
            b += '<span class="warn-t">企业微信没有回应，不知道群里有没有收到。请到群里看一眼再选。</span><div class="row"><button class="b" data-a="cfGot" data-v="' + id + '">群里有，记为已发</button><button class="b" data-a="cfNot" data-v="' + id + '">群里没有，放回可发送</button></div>';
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
          if (c.out === "sent") c.keys.forEach(function (k) { var id = c.platform + "::" + k; delete S.drafts[id]; delete S.moved[id]; delete S.sel[id]; });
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

  function resolve(plat, key, action, attempt) {
    var b = { action: action, platform: plat, key: key };
    if (attempt) b.attemptId = attempt;
    return api("/api/v2/ledger/resolve-uncertain", b).then(function (d) {
      var ok = done(d, "已处理");
      return refresh().then(function () { return ok; });
    });
  }

  // 三个平台共用车次选择、范围提示与操作栏。明细视图仍按整车导出，避免半趟发群。
  var SOURCES = {
    annto: { name: "安得 · 数字化运营平台", url: "https://el.annto.com/#/microLsp/performance/dispatch-order",
      views: [["car","按车汇总"],["cp","订单明细"]], scopes: [["all","全部"],["main","青佳"],["zhilian","智链"]] },
    hengan: { name: "恒安 · 恒快发", url: "https://hkf.hengan.com/hadc-tenant/transport/dispatch/",
      views: [["car","按车汇总"],["comp","订单构成"],["cust","客户汇总"]],
      scopes: [["all","全部"],["shandong","山东基地"],["shangyu","上虞基地"],["wuhu","芜湖基地"]] },
    konka: { name: "敏思达 · 康佳 / 新飞", url: "https://tms.konka.com/msd/login",
      views: [["car","按车汇总"]], scopes: [["all","全部"],["konka","康佳"],["xinfei","新飞"]] }
  };

  function wait() { return '<p class="blank">' + (S.ovErr ? esc(S.ovErr) : "正在读取数据…") + '</p>'; }
  function anntoAcc(r) { return r._accountName || (r._accountId === "zhilian" ? "智链" : "青佳"); }
  function diff(on, plan, real, d) {
    return on && plan != null && Math.abs(Number(plan) - Number(real)) > 0.005
      ? '<div class="warn-t">开单 ' + num(plan, d) + '</div>' : "";
  }
  function clearSelection() {
    S.sel = {}; S.open = ""; S.moved = {}; resetPages();
  }
  function resetLocal() {
    clearSelection(); S.q = ""; S.logistics = ""; S.historyFilter = ""; S.locationFilter = ""; S.loadFilter = "";
  }
  function scopeName(p) {
    var spec = SOURCES[p];
    if (S.acc[p] === "all") return p === "hengan" ? "全部基地" : "全部账号";
    return "仅" + spec.scopes.find(function (x) { return x[0] === S.acc[p]; })[1];
  }
  function scopeKeys(p, mode) {
    if (mode === p && S.acc[p] !== "all") return [S.acc[p]];
    return p === "konka" ? ["konka", "xinfei"] : [];
  }
  function onlinePanel(p) {
    var spec = SOURCES[p], r = rangeOf(p), t = dayAgo(0), chk = validateQuery(p), m = S.meta || {};
    var dates = [[t, "今天"], [dayAgo(2), "近 3 天"], [dayAgo(6), "近 7 天"]];
    var h = '<section class="card query-panel"><div class="bar"><div class="row">'
      + seg("range", dates, r.to === t ? r.from : "", "日期")
      + '<input class="in" type="date" id="from" aria-label="开始日期" data-f="from" value="' + esc(r.from) + '">至'
      + '<input class="in" type="date" id="to" aria-label="结束日期" data-f="to" value="' + esc(r.to) + '">'
      + seg("acc", spec.scopes, S.acc[p], p === "hengan" ? "基地" : "账号")
      + (p === "annto" ? '<button class="lk" data-a="more" data-v="annto" aria-expanded="' + !!S.more.annto + '">' + (S.more.annto ? "收起条件" : anntoQueryLabel() + " ▾") + '</button>' : "")
      + '</div><div class="row"><button class="b1" data-a="query" data-v="' + p + '"' + (S.busy.query || chk.error ? ' disabled' : '') + '>'
      + (S.busy.query ? '查询中…' : '联网查询 · ' + scopeName(p)) + '</button>'
      + (S.busy.query ? '<button class="b-stop" data-a="cancelJobs" data-v="' + p + '">中止</button>' : '') + '</div></div>';
    if (p === "annto" && S.more.annto) {
      h += '<div class="cond-box"><div class="cond-hd"><div><b>安得查询条件</b></div>'
        + '<div class="row"><label class="ck"><input type="checkbox" data-c="afPend"' + (S.af.includePending ? " checked" : "") + '><span>含未发车单据</span></label><button class="lk" data-a="afClear">恢复默认在途</button></div></div>'
        + multi("afSt", (m.statuses || []).map(function (x) { return [x.code, x.name]; }), S.af.statuses, "单据状态")
        + ((m.sites || []).length ? multi("afSite", m.sites.map(function (x) { return [x.code, x.name]; }), S.af.sites, "服务平台") : "")
        + '<div class="row"><span class="sg-lbl">精确条件：</span><input class="in" id="afPlate" data-f="af.plate" aria-label="完整车牌" placeholder="完整车牌，可填多个" value="' + esc(S.af.plate) + '" style="width:190px">'
        + '<select class="in" id="afKey" data-f="af.batchKey" aria-label="单号类型">' + (m.batchKeys || []).map(function (x) { return '<option value="' + esc(x.key) + '"' + (S.af.batchKey === x.key ? " selected" : "") + ">" + esc(x.label) + "</option>"; }).join("") + "</select>"
        + '<input class="in" id="afNo" data-f="af.batchValue" aria-label="批量单号" placeholder="批量单号，最多 100 个" value="' + esc(S.af.batchValue) + '" style="width:210px"></div>'
        + '<span class="s">未选状态时查全部。查当前结果中的车牌、CP 或客户，可直接用下方本地搜索。</span></div>';
    }
    if (chk.error || chk.warn) h += '<div class="note warn-t">' + esc(chk.error || chk.warn) + '</div>';
    if (p === "annto" && S.oldAnnto && !chk.error) h += '<div class="note warn-t">服务已更新，请重启操作台并刷新页面以使用单账号查询和人工提前发送。</div>';
    if (S.dirty[p]) h += '<div class="note warn-t">联网条件已修改，当前仍显示上次结果。</div>';
    if (p === "annto" && !S[p].empty) {
      var extra = S[p].paramExtra || {}, current = (S[p].filters || []).filter(function (e) { return !e.startsWith("确认日期"); });
      if (!extra.dispatchStatus) current.unshift("全部单据状态");
      if (current.length) h += '<div class="note s">当前结果　' + esc(current.join(" · ")) + '</div>';
    }
    return h + '</section>' + gapStrip(p);
  }

  function anntoQueryLabel() {
    var statuses = S.af.statuses, names = (S.meta && S.meta.statuses || []).filter(function (s) { return statuses.includes(s.code); });
    var label = !statuses.length ? "全部状态" : statuses.length === 1 ? (names[0] && names[0].name || "在途") : statuses.length + " 种状态";
    var more = S.af.sites.length || S.af.plate.trim() || S.af.batchValue.trim() || !S.af.includePending;
    return "查" + label + (more ? " · 已限定" : "");
  }
  function statusList(p, r) {
    if (p === "annto") return (r._statuses || [r._status]).map(function (s) { return s === "30" ? "未发车 (30)" : s || "未知"; });
    return [(p === "hengan" ? r._logiState : r["系统状态"]) || "未知"];
  }
  function selectMenu(f, label, options, current) {
    return '<select id="' + f + '" class="in" aria-label="' + label + '" data-f="' + f + '"><option value="">' + label + ' · 全部</option>'
      + options.map(function (x) { return '<option value="' + esc(x) + '"' + (current === x ? " selected" : "") + '>' + esc(x) + '</option>'; }).join("") + '</select>';
  }
  function recordLabel(v, r) {
    if (!v || corrupt()) return "记录异常";
    if (v.x.isUncertain) return "结果不明";
    if (v.x.isRepost) return "待补发";
    return v.x.isResend || r._sent ? "已发送" : "未发送";
  }
  function locations(p, r) {
    if (p === "konka") return [r["发货仓库"]];
    return (p === "annto" ? [r["服务平台"]] : []).concat(r._whNames || []);
  }
  function loadingLabel(r) {
    if (!r["装车时间"]) return "无装车记录";
    if (!(Number(r["计划台数"]) > 0)) return "有装车记录";
    return Number(r["台数"]) >= Number(r["计划台数"]) ? "已装齐" : "部分装车";
  }
  function filteredTrips(p) {
    var st = S[p], by = {}, raw = st.summaryRows || st.rows || [];
    items().forEach(function (v) { if (v.x.platform === p) by[v.x.key] = v; });
    var scoped = raw.filter(function (r) {
      return S.acc[p] === "all" || (p === "annto" ? r._accountId || "main" : p === "hengan" ? r._baseKey : r._account) === S.acc[p];
    });
    var statuses = uniq(scoped.flatMap(function (r) { return statusList(p, r); }));
    var places = uniq(scoped.flatMap(function (r) { return locations(p,r); }));
    var loads = p === "konka" ? uniq(scoped.map(loadingLabel)) : [];
    var terms = words(S.q.toLowerCase());
    var rows = scoped.filter(function (r) {
      var v = by[r._key], stat = statusList(p, r), rec = recordLabel(v, r);
      if (S.logistics && !stat.includes(S.logistics)) return false;
      if (S.locationFilter && !locations(p,r).includes(S.locationFilter)) return false;
      if (S.loadFilter && S.loadFilter !== loadingLabel(r)) return false;
      if (S.historyFilter && S.historyFilter !== rec) return false;
      return matchesSearch([r["车牌号"], r._ocrPlate, r["换车前车牌"], r["司机名字"], r["电话"], r["服务平台"], r["账号"], r["发货仓库"],
        r["cp单号"], r["单号"], r["收货地址"], r._whNames, r["品类"], v && v.x.destination, v && v.x.address,
        (r._customers || []).map(function (c) { return c.name; }), (r["客户"] || []).map(function (c) { return [c["客户"], c["地址"], c["运单号"]]; }), r._dests], terms);
    });
    if (p === "hengan" && S.sub[p] !== "car") rows = rows.filter(function (r) { return r._report; });
    return { p:p, by:by, rows:rows, statuses:statuses, places:places, loads:loads, total:scoped.length };
  }
  function tripId(p,r) { return p + "::" + r._key; }
  function selectedRows(model) {
    return model.rows.filter(function (r) { return S.sel[tripId(model.p, r)]; });
  }
  function selectableForSend(model, r) {
    var v = model.by[r._key];
    return !r._stale && v && v.can && !v.x.isUncertain && (!v.x.isHeld || (model.p === "annto" && v.flag === "early")) && !S.pending
      && !(model.p === "annto" && S.annto.dataComplete === false);
  }
  function previewItems(model) {
    return selectedRows(model).filter(function (r) { return selectableForSend(model,r); }).map(function (r) { return model.by[r._key]; });
  }
  function chooseRows(model, kind) {
    S.sel = {}; S.moved = {};
    model.rows.forEach(function (r) {
      var v = model.by[r._key];
      if (!r._stale && (kind === "all" || (kind === "new" && v && v.x.defaultChecked && !v.x.isHeld && selectableForSend(model,r))))
        S.sel[tripId(model.p,r)] = true;
    });
  }
  function pickRows(kind) {
    S.moved = {};
    chooseRows(filteredTrips(S.view),kind);
    render();
  }
  function exportRows() {
    var p = S.view, model = filteredTrips(p), selected = selectedRows(model), st = S[p];
    var rows = selected.length ? selected : model.rows;
    if (!rows.length || S.busy.exporting) return;
    S.busy.exporting = true; render();
    api("/api/v2/export-selected", { platform:p, revision:st.revision || st.exportedAt || st.queriedAt,
      keys:rows.map(function (r) { return r._key; }) }).then(function (d) {
      delete S.busy.exporting;
      if (d.ok) S.lastExport[p] = d.path;
      say(d.ok ? "已导出 " + d.count + " 辆 · " + d.fileName : d.message, !d.ok);
      render();
    });
  }

  function tripTable(model) {
    var p = model.p, kk = p === "konka", hg = p === "hengan", pg = paginate(p, model.rows);
    var page = pg.rows.filter(function (r) { return !r._stale; });
    var checked = page.length && page.every(function (r) { return S.sel[tripId(p,r)]; });
    var heads = [['<input type="checkbox" data-c="page" aria-label="全选本页"' + (checked ? " checked" : "") + (!page.length ? " disabled" : "") + '>',4],
      ["物流状态",9], [kk ? "发车 / 装车" : "发车时间",9], [hg ? "基地" : "账号 / 发货地",11], ["车牌 / 司机",12],
      ["客户 / 收货地址",18], [hg ? "件数" : "台数",6,1],["方数",8,1],["吨",6,1], [kk ? "发车判定" : "群发记录",9], [kk ? "运输单 / 品类" : hg ? "派车单号" : "CP 单号",12]];
    return table(p,1080,heads,pg.rows.map(function (r) {
      var id = tripId(p,r), v = model.by[r._key], plate = r._ocrPlate || r["车牌号"], rec = recordLabel(v,r);
      var time = kk ? r["发车时间"] || r["装车时间"] || r["建单时间"] : hg && !r._hasDeparture ? "" : r["日期"];
      var note = r._stale ? "上次查询失败" : kk ? r._note || loadingLabel(r)
        : v && v.flag === "early" ? "已选提前发" : v && !hg && v.x.isHeld ? "未齐套" : v && (v.g === "wait" || v.g === "check") ? v.why : v && v.x.sentAt ? mdhm(v.x.sentAt) : "";
      var origin = hg ? r["服务平台"] : kk ? r["账号"] : anntoAcc(r);
      var dst = kk ? (r["客户"] || []).map(function(c){return c["客户"];}).join("、") : hg ? (r._customers || []).map(function(c){return c.name+" "+num(c.vol,4)+"方";}).join("、") : v && v.x.destination;
      var addr = kk ? (r["客户"] || []).map(function(c){return c["地址"];}).join("；") : r["收货地址"];
      var transit = kk ? r["换车前车牌"] : plate !== r["车牌号"] ? r["车牌号"] : "";
      return '<tr' + (S.open === id || S.sel[id] ? ' class="on"' : '') + '><td><input type="checkbox" data-c="pick" data-v="' + esc(id)
        + '" aria-label="选择 ' + esc(plate) + '"' + (S.sel[id] ? " checked" : "") + (r._stale ? " disabled" : "") + '></td>'
        + '<td>' + statusList(p,r).map(docBadge).join(" ") + '</td><td>' + (time ? esc(mdhm(time)) : "未发车")
        + (kk && !r["发车时间"] ? '<div class="s">' + (r["装车时间"] ? "装车" : "建单") + '</div>' : "") + '</td><td>' + esc(origin)
        + '<div class="s">' + esc(hg ? (r._whNames || []).join("、") : kk ? r["发货仓库"] : r["服务平台"]) + '</div></td>'
        + '<td><button class="lk pl" data-a="inspect" data-v="' + esc(id) + '">' + esc(plate || "详情") + '</button>'
        + (transit ? '<div class="s">' + (kk ? "原车 " : "在途 ") + esc(transit) + '</div>' : "")
        + '<div>' + esc(r["司机名字"]) + '</div><div class="s">' + esc(r["电话"]) + '</div></td><td>' + esc(dst)
        + '<div class="s">' + esc(addr) + '</div></td><td class="n">' + num(r["台数"],0) + diff(hg && r._hasReal,r["开单台数"],r["台数"],0)
        + (kk && r["计划台数"] !== r["台数"] ? '<div class="s">计划 ' + num(r["计划台数"],0) + '</div>' : "")
        + '</td><td class="n">' + num(r["体积"],4) + diff(hg && r._hasReal,r["开单体积"],r["体积"],4)
        + '</td><td class="n">' + num(kk ? r["重量"] : r["毛重"],3) + '</td><td>'
        + esc(kk ? r._stage === "departed" ? "已发车" : "待确认" : rec)
        + (note ? '<div class="' + (r._stale || !v || v.g !== "sent" ? "warn-t s" : "s") + '">' + esc(note) + '</div>' : "")
        + '</td><td>' + esc(kk ? r["单号"] : r["cp单号"]) + (kk ? '<div class="s" title="运单号">' + esc((r["客户"] || []).flatMap(function(c){ return c["运单号"] || []; }).join("、")) + '</div><div class="s">' + esc((r["品类"] || []).join("、")) + '</div>' : "") + '</td></tr>';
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
  function detailTable(model, sub) {
    var h = "", st = S[model.p];
    if (sub === "cp") {
      var ids = new Set(model.rows.map(function (r) { return JSON.stringify([r["车牌号"],r._trip]); }));
      var pg = paginate("anntoCp", (st.detailRows || []).filter(function (r) { return ids.has(JSON.stringify([r["车牌号"],r._trip])); }));
      if (pg.rows.length) h += table("anntoCp", 1060, [["CP 单号", 11], ["单据状态", 8], ["账号", 5], ["确认时间", 10], ["车牌", 9], ["服务平台", 12], ["司机", 8], ["台数", 5, 1], ["体积", 7, 1], ["毛重", 5, 1], ["收货地址", 20]],
      pg.rows.map(function (r) {
        return "<tr><td>" + esc(r["cp单号"]) + "</td><td>" + docBadge(r._status || (r["日期"] ? "在途" : "未发车")) + "</td><td>" + esc(anntoAcc(r)) + '</td><td class="w">' + (r["日期"] ? esc(mdhm(r["日期"])) : '<span class="warn-t">还没发车</span>') + '</td><td class="pl">' + esc(r["车牌号"]) + "</td><td>" + esc(r["服务平台"])
          + "</td><td>" + esc(r["司机名字"]) + '</td><td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["体积"], 4) + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + esc(r["收货地址"]) + "</td></tr>";
      })) + pagerHtml("anntoCp", pg);
      return h;
    }
    var keys = new Set(model.rows.map(function (r) { return r._key; }));
    var comp = (st.compositionRows || []).filter(function (r) { return keys.has(r._tripKey); });
    var pgComp = paginate("comp",comp), pgCust = paginate("cust",customerTotals(comp));
    if (sub === "comp" && pgComp.rows.length) h += table("comp", 1000, [["车牌", 10], ["基地", 9], ["发车", 10], ["司机", 8], ["送货客户", 16], ["件数（实装）", 8, 1], ["方数（实装）", 9, 1], ["毛重", 6, 1], ["派车单号", 9], ["收货地址", 15]],
      pgComp.rows.map(function (r) {
        return '<tr><td class="pl">' + esc(r["车牌号"]) + "</td><td>" + esc(r["服务平台"]) + '</td><td class="w">' + esc(mdhm(r["日期"])) + "</td><td>" + esc(r["司机名字"]) + "</td><td>" + esc(r["构成"]) + (r["客户原名"] !== r["构成"] ? '<div class="s">' + esc(r["客户原名"]) + "</div>" : "")
          + '</td><td class="n">' + num(r["台数"], 0) + diff(r._hasReal, r["开单台数"], r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + diff(r._hasReal, r["开单方数"], r["方数"], 4) + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + cps(r["派车单号"]).map(function (c) { return "<div>" + esc(c) + "</div>"; }).join("") + "</td><td>" + esc(r["收货地址"]) + "</td></tr>";
      })) + pagerHtml("comp", pgComp);
    else if (sub === "cust" && pgCust.rows.length) h += table("cust", 860, [["送货客户", 20], ["发货基地", 17], ["车次", 8, 1], ["件数（实装）", 10, 1], ["方数（实装）", 11, 1], ["毛重", 8, 1], ["最近发车", 10], ["车牌", 16]],
      pgCust.rows.map(function (r) {
        return "<tr><td>" + esc(r["客户"]) + "</td><td>" + esc(r["服务平台"]) + '</td><td class="n">' + esc(r["车次"]) + '</td><td class="n">' + num(r["台数"], 0) + diff(r._hasReal, r["开单台数"], r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + diff(r._hasReal, r["开单方数"], r["方数"], 4)
          + '</td><td class="n">' + num(r["毛重"], 3) + '</td><td class="w">' + esc(mdhm(r["最近发车"])) + "</td><td>" + esc(r["车牌号"]) + "</td></tr>";
      })) + pagerHtml("cust", pgCust);
    return h;
  }

  function vPlatform() {
    var p = S.view, spec = SOURCES[p], st = S[p], kk = p === "konka";
    if (!st) return wait();
    var model = filteredTrips(p), rows = model.rows, picked = selectedRows(model), n = picked.length;
    var targets = n ? picked : rows, sendCount = previewItems(model).length;
    var dir = S.records && S.records.exportDirs[p], sub = S.sub[p] || "car";
    var h = '<header class="head"><div><div class="ttl"><h1>' + spec.name + '</h1><a class="s" href="' + spec.url + '" target="_blank" rel="noopener noreferrer">打开平台 ↗</a></div>'
      + '<div class="s">' + esc(whenText(metaOf(p))) + (kk ? ' · 只读，不发群' : '') + '</div></div><div class="row">'
      + (S.lastExport[p] ? '<button class="lk" data-a="file" data-v="' + esc(S.lastExport[p]) + '">打开刚导出的文件</button>' : '')
      + '<button class="b" data-a="dir" data-v="' + esc(dir) + '"' + (!dir ? ' disabled' : '') + '>打开目录</button>'
      + '<button class="b" data-a="exportRows"' + (!targets.length || S.busy.exporting || S.busy.query || targets.some(function (r) { return r._stale; }) ? ' disabled' : '') + '>'
      + (S.busy.exporting ? '导出中…' : '导出 Excel · ' + (n ? "已选 " : "筛选 ") + targets.length + ' 辆') + '</button>'
      + (kk ? '' : '<button class="b1" data-a="confirm"' + (!sendCount || S.busy.preview || S.busy.query ? ' disabled' : '') + '>群发预览 (' + sendCount + ')</button>')
      + '</div></header>' + onlinePanel(p);
    if (S.ovErr) h += '<div class="strip" role="alert">群发记录读取失败，暂不能预览。' + esc(S.ovErr) + '</div>';
    var coverage = st.scopeResults || st.results || st.accountResults || [];
    if (spec.scopes && !st.empty) {
      var info = spec.scopes.slice(1).map(function (s) {
        var hit = coverage.find(function (a) { return (a.key || a.id) === s[0]; });
        return s[1] + ' ' + (hit ? (hit.ok ? mdhm(hit.updatedAt || st.queriedAt || st.exportedAt) : "失败 · 旧数据不可操作")
          : !coverage.length && p === "annto" && (st.summaryRows || []).some(function (r) { return (r._accountId || "main") === s[0]; }) ? mdhm(st.exportedAt)
          : !st.scopeResults && p === "hengan" && (!(st.baseKeys || []).length || st.baseKeys.includes(s[0])) ? mdhm(st.exportedAt) : "未查");
      });
      h += '<div class="s coverage">数据更新　' + esc(info.join("　 /　 ")) + '</div>';
    }
    h += '<section class="card"><div class="bar filters"><div class="row"><b>本地筛选</b>'
      + selectMenu("locationFilter",p === "annto" ? "服务平台 / 仓库" : "发货仓库",model.places,S.locationFilter)
      + selectMenu("logistics","物流状态",model.statuses,S.logistics)
      + (kk ? selectMenu("loadFilter","装车情况",model.loads,S.loadFilter) : selectMenu("historyFilter","群发记录",p === "annto" ? ["未发送","已发送","待补发","结果不明"] : ["未发送","已发送","结果不明"],S.historyFilter))
      + search("车牌、司机、电话、单号、客户、地址")
      + '<button class="lk" data-a="localReset">重置</button></div>'
      + '<button class="lk minor" data-a="clearView" data-v="' + p + '"' + (S.busy.query ? ' disabled' : '') + '>清空本平台缓存</button></div>'
      + '<div class="bar"><div class="row">' + (kk ? '<b>按车汇总</b>' : vseg("sub",spec.views,sub))
      + (sub !== "car" ? '<span class="s">按整车选择和导出</span>' : "") + '</div><div class="row">'
      + '<button class="lk" data-a="selectTrips" data-v="all">全选筛选结果</button>'
      + (kk ? '' : '<button class="lk" data-a="selectTrips" data-v="new">仅选可发未发送</button>')
      + '<button class="lk" data-a="selectTrips" data-v="none">取消选择</button></div></div>';
    h += '<div class="foot totals"><b>共 ' + rows.length + ' 辆　' + num(sum(rows,"台数"),0) + (p === "hengan" ? " 件" : " 台")
      + '　' + num(sum(rows,"体积"),4) + ' 方　' + num(sum(rows,kk ? "重量" : "毛重"),3) + ' 吨</b><span>已选 ' + n + ' 辆'
      + (n ? ' / ' + num(sum(picked,"体积"),4) + ' 方' : '') + '</span>'
      + (!kk && n > sendCount ? '<span class="warn-t">' + (n - sendCount) + ' 辆不进入群发预览，点击车牌查看原因</span>' : '')
      + (p === "hengan" ? '<span class="s">实装优先，未回填用开单量</span>' : '') + '</div>';
    if (rows.length) h += (sub === "car" ? tripTable(model) : detailTable(model,sub)) || '<p class="blank">暂无明细</p>';
    else h += '<p class="blank">' + (st.empty ? '请选择日期和范围后联网查询' : model.total ? '没有符合筛选条件的车次' : '当前范围没有缓存车次，可联网查询') + '</p>';
    h += '</section>';
    var active = rows.find(function (r) { return tripId(p,r) === S.open; });
    if (active && model.by[active._key]) h += '<aside class="drawer card" aria-label="车辆详情"><div class="bar"><b>车辆详情</b>'
      + '<button class="b" data-a="inspect" data-v="">关闭</button></div><div class="pad">' + vSide(model.by[active._key]) + '</div></aside>';
    return h;
  }

  // ==================== 记录与 Excel ====================
  var OUT = { sent: ["sent", "已送达"], failed: ["red", "没发出去"], uncertain: ["check", "结果不明"], sending: ["", "发送中"], confirmed_sent: ["sent", "人工确认已发"], confirmed_retry: ["", "群里没收到，已放回"] };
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

  // ==================== 设置 ====================
  function vTasks() {
    return '<header class="head"><h1>自动任务</h1></header>' + (S.config && S.ov ? sPush() : wait());
  }
  function vSettings() {
    var tabs = [["acc", "账号"], ["grp", "群"], ["alias", "仓库简称"], ["bot", "机器人与口令"], ["init", "切换初始化"], ["data", "备份与迁移"]];
    return '<header class="head"><h1>系统设置</h1></header>' + seg("setTab", tabs, S.setTab)
      + { acc: sAcc, grp: sGrp, alias: sAlias, bot: sBot, init: sInit, data: sData }[S.setTab]();
  }

  function sAcc() {
    var ST = { online: ["sent", "正常"], expiring: ["check", "快到期"], expired: ["red", "需登录"], nologin: ["red", "没登录过"] };
    return '<section class="card"><div class="bar"><h2>7 个账号</h2><div class="row"><button class="b1" data-a="checkAll"' + (S.busy.check ? " disabled" : "") + ">" + (S.busy.check ? "并发检测中…" : "全部检测一次") + "</button>"
      + (S.busy.check ? '<button class="b-stop" data-a="cancelJobs" data-v="accounts">中止检测</button>' : "") + "</div></div>"
      + table("acc", 940, [["平台", 10], ["账号 / 备注", 19], ["状态", 9], ["实际登录与说明", 33], ["操作", 29]], (S.accounts || []).map(function (a) {
        var s = ST[a.status] || ["", a.status], w = a.loginState === "waiting", v = esc(a.platform + ":" + a.key);
        var t = w ? a.loginMessage || "等你在弹出的窗口里登录" : a.loginState === "failed" ? a.loginMessage : a.detail;
        if (!w && a.status === "online" && /尚未登录/.test(t)) t = "";
        return "<tr><td>" + esc(a.platform === "konka" ? PLAT.konka : a.platformLabel) + "</td><td><b>" + esc(a.name) + "</b>"
          + (a.remark && a.defaultName && a.remark !== a.defaultName ? ' <span class="s">(' + esc(a.defaultName) + ")</span>" : "")
          + '<div class="s">' + esc(a.scopeText) + '</div></td><td><span class="st ' + s[0] + '">' + esc(s[1]) + "</span></td><td" + (w || a.duplicateOf ? ' class="warn-t"' : "") + ">" + esc(t)
          + '<div class="s">' + [a.checkedAt ? "上次检测 " + mdhm(a.checkedAt) : "", a.expireAt ? "到期 " + mdhm(a.expireAt) : ""].filter(Boolean).map(esc).join("，") + '</div></td><td><div class="row"><button class="b" data-a="login" data-v="' + v + '"' + (w ? " disabled" : "") + ">" + (w ? "等待登录" : a.status === "nologin" || a.status === "expired" ? "登录" : "重新登录")
          + '</button><button class="b" data-a="loginFresh" data-v="' + v + '"' + (w ? " disabled" : "") + ' title="清空该槽位浏览器登录缓存后打开空白登录页">换号</button>'
          + '<button class="b" data-a="renameAcc" data-v="' + v + '">改备注</button>'
          + '<button class="b" data-a="check" data-v="' + v + '"' + (S.busy.check ? " disabled" : "") + ">检测</button></div></td></tr>";
      })) + '<p class="s note">每个账号使用独立浏览器目录互不串号；如与同平台其他槽位登录了同一账号会自动拦截。点「换号」只清该槽位缓存，不影响其他 6 个账号。</p></section>';
  }

  function routes() {
    if (!S.routes) S.routes = JSON.parse(JSON.stringify((S.config && S.config.wecom.routes) || [])).map(function (r) { r.words = (r.sites || []).join("、"); return r; });
    return S.routes;
  }
  function sGrp() {
    if (!S.config) return wait();
    var inp = function (i, k, v, label, more) { return '<input class="in" style="width:100%" id="rt-' + i + "-" + k + '" data-rt="' + i + '" data-k="' + k + '" aria-label="' + label + '" value="' + esc(v) + '" ' + (more || "") + ">"; };
    return '<section class="card">' + table("grp", 900, [["群", 17], ["平台", 14], ["哪些发货地发到这里", 24], ["群 ChatID", 22], ["没匹配到的也发这里", 13], ["", 10]], routes().map(function (r, i) {
      return "<tr><td>" + inp(i, "groupName", r.groupName, "群名") + '</td><td><select class="in" id="rt-' + i + '-platform" data-rt="' + i + '" data-k="platform" aria-label="平台">' + [["annto", "安得"], ["hengan", "恒安"], ["konka", "康佳 / 新飞"], ["*", "全部"]].map(function (p) { return '<option value="' + p[0] + '"' + (r.platform === p[0] ? " selected" : "") + ">" + p[1] + "</option>"; }).join("")
        + "</select></td><td>" + inp(i, "words", r.words, "发货地关键词", 'placeholder="用顿号隔开，* 表示全部"') + "</td><td>" + inp(i, "chatId", r.chatId, "群 ChatID", 'placeholder="还没绑定"')
        + '</td><td><label class="ck" style="min-height:36px"><input type="checkbox" id="rt-' + i + '-d" data-rt="' + i + '" data-k="isDefault"' + (r.isDefault ? " checked" : "") + '><span class="s">' + (r.chatId ? "已绑定" : '<span class="warn-t">还没绑定</span>') + '</span></label></td><td><button class="lk bad-t" style="min-height:36px" data-a="rtDel" data-v="' + i + '">删除</button></td></tr>';
    })) + '<div class="note row between"><button class="b" data-a="rtAdd">加一个群</button><div class="row">' + (S.rtDirty ? '<span class="warn-t">改了还没保存</span><button class="b" data-a="rtUndo">放弃修改</button>' : "") + '<button class="b1" data-a="rtSave"' + (S.rtDirty ? "" : " disabled") + '>保存</button></div></div><p class="s note">把机器人拉进群，在群里 @机器人 发“绑定 群名”就会绑定。没绑定的群先不发，绑定后补发，不会发到别的群。康佳 / 新飞现在只展示，配了群也不会发。</p></section>';
  }

  function sPush() {
    if (!S.config || !S.ov) return S.ovErr ? '<p class="card blank">' + esc(S.ovErr) + "</p>" : wait();
    var d = S.config.dailyPush, hc = S.hengan && S.hengan.config, test = S.ov.testMode, mode = fv("dpMode", d.mode || "interval");
    var sw = function (k, on) { return test && !on ? '<label class="ck"><input type="checkbox" disabled>定时推送（测试模式下打不开）</label>' : check(k, on, "定时推送"); };
    var opt = function (arr, cur) { return arr.map(function (o) { return '<option value="' + o[0] + '"' + (o[0] === cur ? " selected" : "") + ">" + o[1] + "</option>"; }).join(""); };
    return '<section class="card pad col"><h2>安得</h2>' + sw("dpOn", !!d.enabled) + '<div class="grid">'
      + field("f-dpMode", "什么时候查", '<select class="in" id="f-dpMode" data-form="dpMode" data-draw="1">' + opt([["interval", "每隔一段时间"], ["daily", "每天固定时间"]], mode) + "</select>")
      + (mode === "daily" ? field("f-dpTime", "几点", input("dpTime", d.time || "06:30", 'type="time"')) : field("f-dpEvery", "间隔（分钟，5 到 1440）", input("dpEvery", d.intervalMinutes || 120, 'type="number" min="5" max="1440"')))
      + field("f-dpRange", "查哪几天", '<select class="in" id="f-dpRange" data-form="dpRange">' + opt([["today", "今天"], ["yesterday", "昨天"], ["last3d", "近 3 天"], ["last7d", "近 7 天"]], fv("dpRange", d.range)) + "</select>") + "</div>"
      + field("f-dpStatus", "推送车辆状态", '<select class="in" id="f-dpStatus" data-form="dpStatus">' + opt([["","不限状态"],["40","仅在途"],["40,50,60,100","在途及之后"]], fv("dpStatus",(d.statusCodes || []).join(","))) + '</select>')
      + check("dpPending", d.includePending !== false, "包含未发车单据")
      + check("dpEmpty", d.notifyWhenEmpty !== false, "没有新车时也回一条") + '<div><button class="b1" data-a="savePush">保存安得设置</button></div></section>'
      + (hc ? '<section class="card pad col"><h2>恒安</h2>' + sw("hpOn", !!hc.dailyPush.enabled) + '<div class="grid">' + field("f-hpTimes", "每天几点查（最多 4 个）", input("hpTimes", (hc.dailyPush.times || []).join("、"), 'placeholder="14:00、22:00"')) + "</div>"
        + check("hpEmpty", !!hc.dailyPush.notifyWhenEmpty, "没有新车时也回一条") + '<div><button class="b1" data-a="savePushHg">保存恒安设置</button></div></section>' : '<section class="card pad"><h2>恒安</h2><p class="s">查过一次恒安后，这里可以设置每天几点推送。</p></section>')
      + '<section class="card pad col" style="gap:6px"><b>没有新车时，每个群只按自己平台的结果回一条</b><span>都查到了、确实没有新车：发“无新发货信息”。</span><span>有账号失效或查询失败：发“本轮数据不完整”，并写明是哪个账号。</span><span class="s">康佳 / 新飞只展示，没有定时推送。</span></section>';
  }

  var RULE = [["name", "消息里写成（必填）", "例如：襄阳中心仓"], ["any_kw", "地址里有其中一个词", "用逗号隔开"], ["all_kw", "地址里必须都有", "可以不填"], ["recv_kw", "收货客户里必须都有", "可以不填"], ["city", "只在这个城市", "可以不填，例如：襄阳"]];
  function ruleBody() {
    var r = S.rule || {}, b = { scope: r.scope || "all", enabled: r.enabled === undefined ? true : !!r.enabled, note: r.note || "" };
    RULE.forEach(function (f) { b[f[0]] = String(r[f[0]] || "").trim(); });
    if (r.id) b.id = r.id;
    return b;
  }
  function sAlias() {
    if (!S.rules) return wait();
    var c = S.rules.custom || [], n = S.rules.builtinCounts || {}, pv = S.rulePv, r = S.rule, h = "";
    var sc = { all: "全部", wuhu: "只芜湖" };
    h += '<section class="card"><div class="bar"><h2>自己加的规则</h2><div class="row"><button class="b" data-a="rulesReload">重新读取规则文件</button><button class="b1" data-a="ruleNew">补一条规则</button></div></div>'
      + (c.length ? table("rule", 860, [["消息里写成", 16], ["地址关键词", 26], ["收货客户", 14], ["城市", 9], ["哪些平台", 10], ["状态", 8], ["操作", 17]], c.map(function (x) {
        return "<tr><td><b>" + esc(x.name) + "</b></td><td>" + esc([x.any_kw && "有一个：" + x.any_kw, x.all_kw && "都要有：" + x.all_kw].filter(Boolean).join("；")) + "</td><td>" + esc(x.recv_kw) + "</td><td>" + esc(x.city || "全部") + "</td><td>" + esc(sc[x.scope] || x.scope) + "</td><td>" + (x.enabled ? '<span class="st sent">在用</span>' : '<span class="st">停用</span>')
          + '</td><td><div class="row" style="gap:4px 14px"><button class="lk" data-a="ruleEdit" data-v="' + x.id + '">修改</button><button class="lk" data-a="ruleSwitch" data-v="' + x.id + '">' + (x.enabled ? "停用" : "启用") + '</button><button class="lk bad-t" data-a="ruleDel" data-v="' + x.id + '">删除</button></div></td></tr>';
      })) : '<p class="blank">还没有自己加的规则，现在用的都是自带规则。</p>')
      + '<p class="s note">自己加的规则比自带规则优先。改简称不会让已发过的车重发。恒安的仓库名按系统固定写法，不走这张表。</p></section>';
    if (r) {
      h += '<section class="card pad col"><h2>' + (r.id ? "修改规则" : "补一条规则") + '</h2><div class="grid">' + RULE.map(function (f) {
        return field("rl-" + f[0], f[1], '<input class="in" id="rl-' + f[0] + '" data-rule="' + f[0] + '" placeholder="' + f[2] + '" value="' + esc(r[f[0]]) + '">');
      }).join("") + field("rl-scope", "哪些平台用", '<select class="in" id="rl-scope" data-rule="scope"><option value="all">全部平台</option><option value="wuhu"' + (r.scope === "wuhu" ? " selected" : "") + ">只芜湖</option>" + (r.scope && !sc[r.scope] ? '<option selected value="' + esc(r.scope) + '">' + esc(r.scope) + "</option>" : "") + "</select>") + "</div>"
        + '<div class="row"><button class="b" data-a="rulePreview"' + (S.busy.rule ? " disabled" : "") + '>先看会影响哪些车</button><button class="b1" data-a="ruleSave"' + (pv && !S.busy.rule ? "" : " disabled") + '>保存规则</button><button class="b" data-a="ruleCancel">取消</button></div>';
      if (pv) h += "<div><b>" + (pv.affectedCount ? "当前安得的车里有 " + pv.affectedCount + " 条消息会变" : "当前安得的车里没有消息会变") + '</b></div>' + (pv.affected.length ? '<div class="inner scroll">' + table("pv", 600, [["车牌", 18], ["现在", 20], ["改成", 20], ["地址", 42]], pv.affected.map(function (a) {
        return '<tr><td class="pl">' + esc(a.plate) + "</td><td>" + esc(a.before) + "</td><td><b>" + esc(a.after) + "</b></td><td>" + esc(a.addr) + "</td></tr>";
      })) + "</div>" : "");
      h += "</section>";
    }
    return h + '<section class="card"><details><summary class="pad" style="cursor:pointer;font-weight:600">自带规则 ' + (Number(n.wuhu || 0) + Number(n.hub || 0) + Number(n.ac || 0) + Number(n.bingxi || 0)) + ' 条<span class="s" style="font-weight:400">　芜湖 ' + (n.wuhu || 0) + "，客户仓 " + (n.hub || 0) + "，空调 " + (n.ac || 0) + "，冰洗 " + (n.bingxi || 0) + "</span></summary>"
      + table("bi", 600, [["消息里写成", 28], ["城市", 14], ["地址关键词", 58]], (S.rules.builtinSample || []).map(function (x) { return "<tr><td>" + esc(x.name) + "</td><td>" + esc(x.city) + "</td><td>" + esc((x.any || []).join("、")) + "</td></tr>"; })) + '<p class="s note">这里列出前 40 条。</p></details></section>';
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
      if (metaOf(p).empty) miss.push(PLAT[p] + "还没查过");
      else if (p === "annto" && S.annto && S.annto.coverageComplete === false) miss.push("安得账号尚未查全");
      else if (p === "hengan" && S.hengan && (S.hengan.coverageComplete === false ||
          (S.hengan.coverageComplete == null && (S.hengan.baseKeys || []).length))) miss.push("恒安基地尚未查全");
      var g = gaps(p);
      g.bad.forEach(function (a) { miss.push(accName(a) + "没登录"); });
      g.errs.forEach(function (e) { miss.push(e); });
    });
    var h = '<section class="card pad col" style="gap:16px;max-width:900px"><div><h2 style="font-size:17px;margin-bottom:4px">切换初始化</h2><div>换到这台电脑接管时用一次：把之前已经发车的记为“已发”，不发群。这样启用后不会把旧车再发一遍。</div></div>';
    var gapBox = miss.length ? '<div class="alert"><span><b>有车会漏标：</b>' + esc(miss.join("；")) + '。请确认登录后查询全部账号，避免漏标或重发。</span><div class="row"><button class="b" data-a="setTab" data-v="acc">去登录</button></div></div>' : "";
    if (corrupt()) return h + '<div class="alert">发送记录读不出来，恢复之后才能做切换初始化。</div></section>';
    if (I.step === 0) {
      h += '<div><b>只会标记已经查出来的车</b><p>同事最近几天发过的车都要先查出来，没查到的日期不会标记。</p></div>' + ps.map(function (p) {
        return '<label class="ck"><input type="checkbox" data-c="initPlat" data-v="' + p + '" id="ip-' + p + '"' + (I.plats[p] ? " checked" : "") + ">" + PLAT[p] + '<span class="s">' + esc(whenText(metaOf(p))) + "</span></label>";
      }).join("") + gapBox + '<div class="row"><button class="b" data-a="initQuery" data-v="3"' + (S.busy.query ? " disabled" : "") + ">" + (S.busy.query ? "查询中…" : "查近 3 天") + '</button><button class="b" data-a="initQuery" data-v="7"' + (S.busy.query ? " disabled" : "") + '>查近 7 天</button><button class="b1" data-a="initLook"' + (I.plats.annto || I.plats.hengan ? "" : " disabled") + ">先看会标记哪些车</button></div>";
    } else if (I.step === 1) {
      var rows = initRows(), held = rows.filter(function (v) { return v.x.isHeld; }).length;
      h += "<div><b>会把 " + rows.length + ' 辆记为已发</b><span style="color:#56626A">，还没发车的不动，发车后照常处理。</span></div>'
        + (held ? '<div class="alert">其中 ' + held + " 辆安得的车还没齐套。标记后剩下的单装车了也不会自动发，需要的话请到“已发送”里重发。</div>" : "") + gapBox
        + (rows.length ? '<div class="inner scroll" data-scr="initBox">' + table("init", 560, [["车牌", 22], ["平台 / 发货地", 38], ["发车", 18], ["现在的状态", 22]], rows.map(function (v) {
          return '<tr><td class="pl">' + esc(v.x.plate) + "</td><td>" + esc(v.x.platform === "annto" ? "安得" + v.x.accountName + "，" + v.x.site : "恒安，" + v.x.site) + '</td><td class="w">' + esc(mdhm(v.x.time)) + '</td><td class="' + (v.x.isHeld ? "warn-t" : "") + '">' + (v.x.isHeld ? "没齐套" : esc(v.tag)) + "</td></tr>";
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
    clearSelection();
    closeAllFinishedJobs();
    S.busy.query = 1; S.progOpen = true; render();
    var one = {
      annto: function () {
        var jobId = makeJobId("annto");
        attachSSE(jobId, "联网查询安得 · " + (v === "init" ? "全部账号" : scopeName("annto")) + "（" + r.from + " ~ " + r.to + "）", "annto");
        var b = { accounts: scopeKeys("annto", v), start: r.from, end: r.to, includePending: v === "annto" ? !!S.af.includePending : true, force: true, sendToWecom: false, jobId: jobId };
        if (v === "annto") {
          if (S.af.statuses.length) b.dispatchStatus = b.statusCodes = S.af.statuses;
          if (S.af.sites.length) b.siteCodes = b.sites = S.af.sites;
          if (S.af.plate.trim()) b.vehicleCards = S.af.plate.trim();
          if (S.af.batchValue.trim()) { b.batchValue = S.af.batchValue.trim(); b.batchKey = S.af.batchKey || (((S.meta || {}).batchKeys || [])[0] || {}).key; }
        }
        return api("/api/export", b).then(function (d) { return [d, d.refreshedCount == null ? (d.summaryRows || []).length : d.refreshedCount]; });
      },
      hengan: function () {
        var jobId = makeJobId("hengan");
        attachSSE(jobId, "联网查询恒安 · " + (v === "init" ? "全部基地" : scopeName("hengan")) + "（" + r.from + " ~ " + r.to + "）", "hengan");
        return api("/api/hengan/query", { start: r.from, end: r.to, bases: scopeKeys("hengan", v), force: true, jobId: jobId }).then(function (d) { return [d, d.refreshedCount || 0]; });
      },
      konka: function () {
        var jobId = makeJobId("konka");
        attachSSE(jobId, "联网查询 · " + scopeName("konka") + "（" + r.from + " ~ " + r.to + "）", "konka");
        return api("/api/konka/query", { start: r.from, end: r.to, accounts: scopeKeys("konka", v), jobId: jobId }).then(function (d) { return [d, (d.rows || []).length]; });
      }
    };
    Promise.all(plats.map(function (p) { return one[p]().then(function (x) { return [p, x[0], x[1]]; }); })).then(function (res) {
      delete S.busy.query;
      res.forEach(function (entry) {
        var d = entry[1], reports = d.results || d.accountResults;
        if (d.ok && reports && reports.length && !reports.some(function (r) { return r.ok; })) {
          d.ok = false;
          d.message = "本次查询失败，已保留上次数据";
        }
      });
      var good = res.filter(function (x) { return x[1].ok; });
      var cancelled = res.filter(function (x) { return x[1].cancelled; });
      var bad = res.filter(function (x) { return !x[1].ok && !x[1].cancelled; });
      if (good.length) {
        if (S.view === v) resetLocal();
        good.forEach(function (x) { S.range[x[0]] = { from: r.from, to: r.to }; S.dirty[x[0]] = false; });
      }
      var msg = (good.length ? "查完了：" + good.map(function (x) { return PLAT[x[0]] + " " + x[2] + " 辆"; }).join("，") + "。" : "")
        + (cancelled.length ? "已中止：" + cancelled.map(function (x) { return PLAT[x[0]]; }).join("、") + "。" : "")
        + bad.map(function (x) { return PLAT[x[0]] + "没查到：" + (x[1].message || "原因不明").split("\n")[0]; }).join("；");
      say(msg || "查询结束。", bad.length > 0);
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
  function move(id, flag) {
    var v = find(id);
    if (!v || !v.x.canSend) return;
    S.moved[id] = { flag: flag, bucket: v.x.bucket };
    S.sel[id] = true; S.open = id;
    render();
    say(v.x.plate + " 已确认并勾选。");
  }
  function toggle(arr, v) { var i = arr.indexOf(v); if (i >= 0) arr.splice(i, 1); else arr.push(v); }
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
    open: function (v, el) { if (el.getAttribute("data-kind") === "dir") openPath(v, true); else { S.open = v; render(); } },
    file: function (v) { openPath(v, false); },
    dir: function (v) { openPath(v, true); },
    reread: function () { refresh().then(function () { say(corrupt() ? "又读了一次，发送记录还是读不出来，发送保持停止。" : S.ovErr ? "又读了一次，还是读不出来。" : "已刷新。", corrupt() || S.ovErr); }); },
    sync: function () {
      S.busy.sync = 1; drawChrome();
      var bg = S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate;
      (bg ? api("/api/v2/sync-bg-state", {}) : Promise.resolve({ ok: true })).then(function (d) {
        delete S.busy.sync;
        if (d.ok) { clearSelection(); S.drafts = {}; S.annto = null; }
        return refresh().then(function () { say(d.ok ? "已换成最新结果。" : d.message, !d.ok); });
      });
    },
    restore: function (v) {
      if (corrupt()) { restore(v); return; }
      ask("恢复到这一份备份？", "这份备份之后发过的车会变回“没发过”，可能会被重发。现在的发送记录是好的，一般不需要恢复。", "恢复", true).then(function (y) { if (y) restore(v); });
    },

    range: function (v) { var k = S.view; S.range[k] = { from: v, to: dayAgo(0) }; S.dirty[k] = true; render(); },
    query: function (v) { query(v); },
    confirm: openConfirm,
    unedit: function (v) { delete S.drafts[v]; render(); },
    copy: function (v) {
      var x = find(v), t = x ? textOf(x.x) : "";
      if (!navigator.clipboard) { say("浏览器不允许复制，请在框里手动选中复制。", true); return; }
      navigator.clipboard.writeText(t).then(function () { say("消息已复制。"); }, function () { say("浏览器不允许复制，请在框里手动选中复制。", true); });
    },
    mvEarly: function (v) {
      var item = find(v);
      if (item && item.x.platform === "annto" && item.x.isHeld && item.x.canSend && !item.x.isUncertain) move(v, "early");
    },
    mvRepost: function (v) { move(v, "repost"); },
    mvResend: function (v) { move(v, "resend"); },
    mvBack: function (v) { delete S.moved[v]; delete S.sel[v]; S.open = v; render(); },
    toAlias: function (v) {
      var x = find(v);
      S.rule = { scope: "all", city: x && /客户$/.test(x.x.destination) ? x.x.destination.replace(/客户$/, "") : "" };
      S.rulePv = null; S.setTab = "alias"; go("settings");
    },
    got: function (v) { var x = find(v).x; resolve(x.platform, x.key, "mark_sent").then(function (ok) { if (ok) { S.open = v; render(); } }); },
    notGot: function (v) { var x = find(v).x; resolve(x.platform, x.key, "allow_retry").then(function (ok) { var y = find(v); if (ok && y) { S.open = v; render(); } }); },

    cfTo: function (v) { S.cf.ack = false; S.cf.personal = v === "me"; render(); },
    drop: function (v) {
      var p = v.split("-"), c = cardAt(v);
      c.keys.forEach(function (k) { S.sel[c.platform + "::" + k] = false; });
      S.cf.groups[+p[0]].cards.splice(+p[1], 1);
      S.cf.groups = S.cf.groups.filter(function (g) { return g.cards.length; });
      render();
    },
    send: doSend,
    cfGot: function (v) { var c = cardAt(v); resolve(c.platform, c.primaryKey, "mark_sent", c.attempt).then(function (ok) { if (ok) { c.out = "sent"; render(); } }); },
    cfNot: function (v) { var c = cardAt(v); resolve(c.platform, c.primaryKey, "allow_retry", c.attempt).then(function (ok) { if (ok) { c.out = "back"; render(); } }); },
    logGot: function (v) { var a = byId(S.records.attempts, v); resolve(a.platform, a.unit_key, "mark_sent", a.id); },
    logNot: function (v) { var a = byId(S.records.attempts, v); resolve(a.platform, a.unit_key, "allow_retry", a.id); },

    sub: function (v) { S.sub[S.view] = v; clearSelection(); render(); },
    acc: function (v) { if (!S.busy.query) { S.acc[S.view] = v; resetLocal(); render(); } },
    more: function (v) { S.more[v] = !S.more[v]; render(); },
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
    afSt: function (v) { toggle(S.af.statuses, v); S.dirty.annto = true; render(); },
    afSite: function (v) { toggle(S.af.sites, v); S.dirty.annto = true; render(); },
    afClear: function () { S.af = { statuses: ["40"], sites: [], plate: "", batchKey: S.af.batchKey, batchValue: "", includePending: true }; S.dirty.annto = true; render(); },

    setTab: function (v) { S.setTab = v; say(""); if (S.view !== "settings") { go("settings"); return; } render(); if (v === "alias" && !S.rules) loadRules(); },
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
      S.busy.check = 1; S.progOpen = true; render();
      attachSSE(jobId, b.platform ? "检测账号登录状态…" : "并发检测 7 个账号登录状态（同站串行）…", "accounts");
      api("/api/v2/accounts/check", b).then(function (d) {
        delete S.busy.check;
        if (d.cancelled) say("已中止账号检测。");
        else if (d.ok) {
          var a = (d.accounts || []).filter(function (x) { return !b.platform || (x.platform === b.platform && x.key === b.key); }), bad = a.filter(needLogin);
          say("检测完成：" + (bad.length ? bad.map(accName).join("、") + "要登录。" : a.length === 1 ? accName(a[0]) + "正常。" : "全部正常。"), bad.length);
        } else done(d);
        refresh();
      });
    },

    rtAdd: function () { routes().push({ groupName: "", platform: "annto", words: "", chatId: "", isDefault: false }); S.rtDirty = true; render(); },
    rtDel: function (v) { routes().splice(+v, 1); S.rtDirty = true; render(); },
    rtUndo: function () { S.routes = null; S.rtDirty = false; render(); },
    rtSave: function () {
      var seen = {}, bad = "";
      var out = routes().map(function (r) {
        var n = r.groupName.trim();
        if (!n) bad = "有一个群没填名字。"; else if (seen[n]) bad = "“" + n + "”写了两次，群名不能重复。";
        seen[n] = 1;
        return { groupName: n, platform: r.platform, sites: words(r.words), chatId: String(r.chatId || "").trim(), isDefault: !!r.isDefault, boundAt: r.boundAt || "" };
      });
      if (bad) { say(bad, true); return; }
      saveConfig({ wecom: { routes: out } }, []);
    },
    savePush: function () {
      var d = S.config.dailyPush, mode = fv("dpMode", d.mode || "interval"), n = Number(fv("dpEvery", d.intervalMinutes || 120));
      if (mode === "interval" && !(n >= 5 && n <= 1440)) { say("间隔要在 5 到 1440 分钟之间。", true); return; }
      saveConfig({ dailyPush: { enabled: !!fv("dpOn", !!d.enabled), mode: mode, intervalMinutes: n, time: fv("dpTime", d.time || "06:30"), range: fv("dpRange", d.range), statusCodes: words(fv("dpStatus", (d.statusCodes || []).join(","))), includePending: !!fv("dpPending",d.includePending !== false), notifyWhenEmpty: !!fv("dpEmpty", d.notifyWhenEmpty !== false) } },
        ["dpOn", "dpMode", "dpEvery", "dpTime", "dpRange", "dpStatus", "dpPending", "dpEmpty"]);
    },
    savePushHg: function () {
      var d = S.hengan.config.dailyPush, t = words(fv("hpTimes", (d.times || []).join("、")));
      if (!t.length || t.length > 4 || t.some(function (x) { return !/^([01]?\d|2[0-3]):[0-5]\d$/.test(x); })) { say("时间要写成 14:00 这样，1 到 4 个，用顿号隔开。", true); return; }
      api("/api/hengan/config", { dailyPush: { enabled: !!fv("hpOn", !!d.enabled), times: t, notifyWhenEmpty: !!fv("hpEmpty", !!d.notifyWhenEmpty) } }).then(function (r) {
        if (done(r, "已保存。")) ["hpOn", "hpTimes", "hpEmpty"].forEach(function (k) { delete S.form[k]; });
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

    ruleNew: function () { S.rule = { scope: "all" }; S.rulePv = null; render(); $("rl-name").focus(); },
    ruleEdit: function (v) { S.rule = JSON.parse(JSON.stringify(byId(S.rules.custom, v))); S.rulePv = null; render(); $("rl-name").focus(); },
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
    if (el && !el.disabled) A[el.getAttribute("data-a")](el.getAttribute("data-v"), el);
  });

  // ==================== 输入框和勾选 ====================
  function onField(el) {
    var f = el.getAttribute("data-f"), v = el.value, id = el.getAttribute("data-v");
    if (f === "msg") {
      var x = find(id).x;
      if (v === (x.messageText || "")) delete S.drafts[id]; else S.drafts[id] = v;
      var on = S.drafts[id] != null;
      $("msgReset").hidden = !on;
      $("msgNote").textContent = on ? "已手改，只影响这次发送，不改 Excel" : "可以直接改字。换行按手机端显示处理过";
      return;
    }
    if (f === "card") {
      var c = cardAt(id);
      c.text = v;
      if (!c.merged) { if (v === c.base) delete S.drafts[c.id]; else S.drafts[c.id] = v; }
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
    if (["q","logistics","locationFilter","loadFilter","historyFilter"].includes(f)) { S[f] = v; clearSelection(); render(); return; }
    var p = f.split(".");
    S[p[0]][p[1]] = v;
    if (f.indexOf("af.") === 0) { S.dirty.annto = true; render(); }
  }
  function onInput(e) {
    var el = e.target;
    if (el.hasAttribute("data-f")) {
      if (e.isComposing) return;      // 拼音还没选字时不重画，否则打不了中文
      if (el.type === "date" || el.tagName === "SELECT") return;
      onField(el);
    } else if (el.hasAttribute("data-form")) S.form[el.getAttribute("data-form")] = el.type === "checkbox" ? el.checked : el.value;
    else if (el.hasAttribute("data-rt")) {
      routes()[+el.getAttribute("data-rt")][el.getAttribute("data-k")] = el.type === "checkbox" ? el.checked : el.value;
      if (!S.rtDirty) { S.rtDirty = true; if (!e.isComposing) render(); }
    } else if (el.hasAttribute("data-rule")) {
      S.rule[el.getAttribute("data-rule")] = el.value;
      if (S.rulePv && !e.isComposing) { S.rulePv = null; render(); }     // 改了条件就要重新预览
    }
  }
  document.addEventListener("paste", function (e) {
    if (e.target.id !== "q" || !e.clipboardData) return;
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
    if (c === "pick") { S.sel[v] = el.checked; if (!el.checked) delete S.moved[v]; render(); }
    else if (c === "page") {
      var p = S.view;
      paginate(p, filteredTrips(p).rows).rows.forEach(function (r) { delete S.moved[tripId(p,r)]; if (!r._stale) S.sel[tripId(p,r)] = el.checked; });
      render();
    }
    else if (c === "ack") { S.cf.ack = el.checked; render(); }
    else if (c === "afPend") { S.af.includePending = el.checked; S.dirty.annto = true; render(); }
    else if (c === "initPlat") { S.init.plats[v] = el.checked; render(); }
    else if (el.hasAttribute("data-f") && (el.type === "date" || el.tagName === "SELECT")) onField(el);
    else if (el.hasAttribute("data-draw")) render();
  });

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
  if (VIEWS.indexOf(h0) >= 0) S.view = h0;
  drawChrome();
  refresh();
  recoverRunningJobs();
})();
