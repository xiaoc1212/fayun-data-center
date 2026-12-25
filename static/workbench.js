(function () {
  "use strict";

  // ==================== 状态 ====================
  var S = {
    view: "todo",            // todo | confirm | annto | hengan | konka | records | settings
    ov: null,                // 总览 /api/v2/overview
    ovErr: "",
    annto: null, hengan: null, konka: null,
    config: null, meta: null, records: null, rules: null,

    tab: "ready",            // ready | check | wait | sent | show
    plat: "all",
    q: "",
    open: "",                // 右侧正在看的车
    sel: {},                 // id -> true/false；没有记录时按默认
    moved: {},               // id -> {flag, bucket}：人工放进“可发送”的车
    drafts: {},              // id -> 手改过的消息
    fmt: "compact",          // compact | block

    range: {},               // 每个页面自己的日期
    dirty: {},               // 改了日期还没查
    af: { statuses: [], sites: [], plate: "", batchKey: "", batchValue: "", includePending: true },
    hf: { stages: [] },
    more: { annto: true },   // 安得联网拉取范围默认常驻展开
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
  var TAB = { ready: "可发送", check: "需核对", wait: "等待中", sent: "已发送", show: "只展示" };
  var VIEWS = ["todo", "annto", "hengan", "konka", "records", "settings"];
  var HELD_KEY = "console.held";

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
  function has(hay, q) {
    q = String(q || "").trim().toLowerCase();
    return !q || hay.filter(Boolean).join(" ").toLowerCase().indexOf(q) >= 0;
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
  function refresh() {
    return Promise.all([
      api("/api/v2/overview"), api("/api/config"), api("/api/meta"), api("/api/state"),
      api("/api/hengan/state"), api("/api/konka/state"), api("/api/v2/records")
    ]).then(function (r) {
      S.pending = false;
      if (r[0].ok) { S.ov = r[0]; S.ovErr = ""; guardHeld(S.ov, r[3]); }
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
      // 后台定时推送会改写这份结果；正在看的手动查询结果先不换，由“同步最新结果”来换
      var bg = S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate;
      if (!(bg && S.annto && r[3].trigger !== "console")) S.annto = okState(r[3], S.annto);
      S.hengan = okState(r[4], S.hengan);
      S.konka = okState(r[5], S.konka);
      if (r[6].ok) S.records = r[6];
      dropStale();
      if (S.ov && S.ov.ledger.corrupt) {
        S.sel = {}; S.moved = {};
        if (S.tab === "ready") S.tab = "check";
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

  // 防误发：手动发过一辆车后，后端会丢掉其他车的“没齐套”标记。
  // 同一次查询里只要看到过没齐套，重新查询之前就一直当作没齐套。
  function guardHeld(ov, st) {
    var at = ov.platformMeta.annto.exportedAt, mem = null;
    try { mem = JSON.parse(localStorage.getItem(HELD_KEY) || "null"); } catch (e) { mem = null; }
    var first = !mem || mem.at !== at;
    if (first) mem = { at: at, ids: {} };
    var list = ov.items.filter(function (x) { return x.platform === "annto"; });
    var sentAfter = first && at && list.some(function (x) { return x.sentAt && x.sentAt >= at; });
    list.forEach(function (x) {
      if (x.isHeld && !x.isResend) { mem.ids[x.id] = { r: x.heldReason, p: x.heldPending }; return; }
      if (x.isResend || x.isUncertain || x.isRepost) return;
      var m = mem.ids[x.id];
      if (!m) {     // 换了浏览器、没见过标记时：这辆车还有没发车的 CP 单，就当没齐套；手动发过车的，再看同一司机的单
        var ls = String(x.messageText || "").split("\n");
        var open = uniq(cps(x.orderNo).filter(function (c) { return ls.indexOf(c) >= 0; })
          .concat(((sentAfter && st && st.detailRows) || []).filter(function (d) {
            return !d["日期"] && (d["车牌号"] === x.plate || (x.driver && d["司机名字"] === x.driver && d["电话"] === x.phone));
          }).map(function (d) { return d["cp单号"]; })));
        if (open.length) m = mem.ids[x.id] = { r: "还有 CP 单没有发车时间", p: open };
      }
      if (!m) return;
      x.bucket = "waiting"; x.isHeld = true; x.defaultChecked = false;
      x.heldReason = m.r; x.heldPending = m.p || [];
      x.explain = (x.explain || []).filter(function (e) { return e.title !== "齐套与状态"; })
        .concat([{ title: "齐套扣留", detail: m.r + (x.heldPending.length ? "：" + x.heldPending.join("、") : "") }]);
    });
    try { localStorage.setItem(HELD_KEY, JSON.stringify(mem)); } catch (e) { /* 存不了就只在本页生效 */ }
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
      guardHeld(d);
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
      if (g === "ready") tag = { resend: "重发", early: "没齐套，提前发", repost: "补发" }[flag] || tag;
      if (g === "check") tag = bad ? "不知道发没发过" : x.isUncertain ? "结果不明" : x.isRepost ? "车牌改了" : "简称要核对";
      var red = flag === "resend" || flag === "early";
      var why;
      if (g === "ready") why = flag === "resend" ? "重发，" + mdhm(x.sentAt) + " 发过" : flag === "early" ? "没齐套，手动提前发"
        : x.targetChatId ? "发到" + x.targetGroup : x.targetGroup + "还没绑定，发不出去";
      else if (g === "sent") why = (x.sentAt ? mdhm(x.sentAt) + " " : "") + "已发" + (x.targetGroup ? "，" + x.targetGroup : "");
      else if (g === "show") why = x.heldReason || "只展示，不发群";
      else if (g === "wait") why = x.heldReason || "还没发车";
      else why = bad ? "发送记录读不出来" : x.isUncertain ? "要到群里看有没有收到" : x.isRepost ? "发过之后在途车牌变了" : "收货仓没有简称";
      var can = g === "ready" && x.canSend && !bad;
      return { x: x, id: x.id, g: g, flag: flag, red: red, tag: tag, why: why, can: can,
        whyBad: red ? "bad-t" : g === "check" || (g === "ready" && !x.targetChatId) ? "warn-t" : "s",
        sel: can && (S.sel[x.id] !== undefined ? S.sel[x.id] : !!(x.defaultChecked || mv)) };
    });
  }
  function visible(all) {
    return all.filter(function (v) {
      var x = v.x;
      return (S.plat === "all" || x.platform === S.plat) &&
        has([x.plate, x.inTransitPlate, x.driver, x.phone, x.site, x.destination, x.orderNo, x.address, x.accountName], S.q);
    });
  }
  function find(id) { return items().filter(function (v) { return v.id === id; })[0]; }

  // 分段：只在段落之间加空行，一个字都不改
  function layout(text, plate) {
    if (S.fmt !== "block") return text;
    var ls = String(text || "").split("\n"), p = ls.indexOf(plate);
    if (!plate || p < 0 || ls.indexOf("") >= 0) return text;
    var cut = {}, addr = false;
    cut[p] = cut[p + 3] = 1;
    ls.forEach(function (l, i) {
      if (/^毛重 /.test(l)) cut[i + 1] = 1;
      if (/^地址：/.test(l) && !addr) { cut[i] = 1; addr = true; }
    });
    return ls.map(function (l, i) { return (i && cut[i] ? "\n" : "") + l; }).join("\n");
  }
  function textOf(x) { return S.drafts[x.id] != null ? S.drafts[x.id] : layout(x.messageText || "", x.plate); }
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
    if (g.bad.length) {
      var one = g.bad.length === 1 ? g.bad[0] : null, wait = one && one.loginState === "waiting";
      h += '<div class="strip" role="alert"><span><b>数据不完整：' + esc(g.bad.map(accName).join("、")) + "要登录。</b> "
        + (one ? "这个账号" : "这些账号") + "的车没有查到" + (g.bad.length < accsOf(p).length ? "，其他账号不受影响。" : "。") + "</span>"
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
    var cur = S.view === "confirm" ? "todo" : S.view;
    [].forEach.call(document.querySelectorAll(".nv"), function (b) {
      if (b.getAttribute("data-v") === cur) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    document.title = (S.view === "confirm" ? "发送前核对" : { todo: "待处理", records: "记录与 Excel", settings: "设置" }[cur] || PLAT[cur]) + " · 发运操作台";
    if (corrupt()) pill("pillReady", "已停发", "stop");
    else pill("pillReady", S.ov ? items().filter(function (v) { return v.g === "ready"; }).length + " 辆可发" : "");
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
    page.innerHTML = { todo: vTodo, confirm: vConfirm, annto: vAnnto, hengan: vHengan, konka: vKonka, records: vRecords, settings: vSettings }[S.view]();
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
    S.view = v; S.q = "";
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
    var cls = /待到车|待装车|未发/.test(t) ? "pending" : /抵达|待签收|完成/.test(t) ? "done" : /在途/.test(t) ? "transit" : "";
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
    return '<input id="q" class="in" type="search" aria-label="在结果中搜索" placeholder="' + esc(placeholder || "搜司机、车牌、单号、地址") + '" value="' + esc(S.q) + '" data-f="q" style="width:220px;min-width:160px">';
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
    var d = String(m.at).slice(0, 10) === dayAgo(0) ? hm(m.at) : mdhm(m.at);
    return d + " 查过 " + md(m.start) + (m.start !== m.end ? " 至 " + md(m.end) : "") + " 的车";
  }
  function subtitle(v) {
    if (v !== "todo") return whenText(metaOf(v));
    var t = ["annto", "hengan", "konka"].map(function (p) { return [PLAT[p], whenText(metaOf(p))]; });
    if (t[0][1] === t[1][1] && t[1][1] === t[2][1]) return t[0][1];
    return t.map(function (x) { return x[0] + " " + x[1]; }).join("；");
  }
  function validateQuery(v) {
    var r = rangeOf(v === "init" ? "todo" : v);
    if (!r.from || !r.to) return { error: "当前条件不成立：请选择开始日期和结束日期。", warn: "" };
    if (r.from > r.to) return { error: "当前条件不成立：开始日期（" + r.from + "）不能晚于结束日期（" + r.to + "），请重新选择。", warn: "" };
    var days = Math.round((new Date(r.to + "T00:00:00") - new Date(r.from + "T00:00:00")) / 86400000) + 1;
    var lim = MAXDAY[v] || 60;
    if (days > lim) return { error: "当前条件不成立：日期跨度 " + days + " 天超过了上限（" + lim + " 天），请缩小范围。", warn: "" };
    if (v === "annto") {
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
  function head(v) {
    var r = rangeOf(v), t = dayAgo(0), cur = r.to === t ? r.from : "";
    var pre = [[t, "今天"], [dayAgo(2), "近 3 天"], [dayAgo(6), "近 7 天"]];
    var days = [15, 30, 60, 90, 120].filter(function (d) { return d <= MAXDAY[v]; });
    var busy = S.busy.query, chk = validateQuery(v);
    return '<header class="head"><div class="ttl"><h1>' + (v === "todo" ? "待处理" : PLAT[v]) + '</h1><span class="s">' + esc(subtitle(v)) + "</span></div>"
      + '<div class="row">' + seg("range", pre, cur, "日期")
      + '<select class="in" id="days" aria-label="更多天数" data-f="days"><option value="">更多天数</option>' + days.map(function (d) {
        return '<option value="' + d + '"' + (cur === dayAgo(d - 1) ? " selected" : "") + ">近 " + d + " 天</option>";
      }).join("") + "</select>"
      + '<input class="in" type="date" id="from" aria-label="开始日期" data-f="from" value="' + r.from + '"><span>至</span><input class="in" type="date" id="to" aria-label="结束日期" data-f="to" value="' + r.to + '">'
      + '<button class="b1" data-a="query" data-v="' + v + '"' + (busy || chk.error ? " disabled" : "") + ">"
      + (busy ? "联网查询中…" : v === "todo" ? "联网查询全部平台" : "联网查询" + PLAT[v]) + "</button>"
      + (busy ? '<button class="b-stop" data-a="cancelJobs" data-v="' + esc(v === "todo" ? "" : v) + '">中止查询</button>'
        : '<button class="b" data-a="clearView" data-v="' + esc(v) + '">清空当前数据</button>') + "</div></header>"
      + (chk.error ? '<div class="cond-err" role="alert">' + esc(chk.error) + "</div>" : "")
      + (!chk.error && chk.warn ? '<div class="cond-warn">' + esc(chk.warn) + "</div>" : "")
      + (!chk.error && S.dirty[v] ? '<p class="s">日期已修改，点右上角蓝色「联网查询」后才会重新从线上拉取数据。</p>' : "")
      + gapStrip(v === "todo" ? "all" : v);
  }

  // ==================== 待处理 ====================
  function vTodo() {
    if (S.ovErr) {
      return head("todo") + '<div class="stop" role="alert"><div><b>待处理读不出来</b><div class="brk">后端返回：' + esc(S.ovErr)
        + '。现在不能发送，左侧的平台明细还可以看。</div></div><button class="b" data-a="reread">再读一次</button></div>';
    }
    if (!S.ov) return '<p class="blank">正在读取数据…</p>';
    var all = items(), vis = visible(all), list = vis.filter(function (v) { return v.g === S.tab; });
    var picked = vis.filter(function (v) { return v.sel; });
    var hidden = all.filter(function (v) { return v.sel; }).length - picked.length;
    var cur = list.filter(function (v) { return v.id === S.open; })[0] || list[0];
    var nG = uniq(picked.map(function (v) { return v.x.targetGroup; })).length;

    var h = head("todo") + '<div class="split"><section class="card list"><div class="tabs">'
      + Object.keys(TAB).map(function (g) {
        var n = vis.filter(function (v) { return v.g === g; }).length;
        return '<button data-a="tab" data-v="' + g + '" aria-pressed="' + (S.tab === g) + '"' + (g === "check" && n ? ' class="some"' : "") + "><span>" + TAB[g] + "</span><span>" + n + "</span></button>";
      }).join("") + "</div>"
      + '<div class="bar">' + seg("plat", [["all", "全部"], ["annto", "安得"], ["hengan", "恒安"], ["konka", "康佳 / 新飞"]], S.plat, "平台")
      + '<div class="row">' + search("在结果中搜车牌、司机、单号、地址") + '<button class="b-local" data-a="localFilter">在结果中筛选</button>' + (S.q || S.plat !== "all" ? '<button class="b" data-a="localReset">重置筛选</button>' : "") + "</div></div>";
    if (S.tab === "ready") {
      h += '<div class="bar sel"><div class="row" style="gap:4px 14px"><b>已选 ' + picked.length + " 辆，发到 " + nG + ' 个群</b>'
        + '<button class="lk" data-a="selAll">选中当前列表</button><button class="lk" data-a="selNone">全部不选</button>'
        + (hidden ? '<span class="warn-t">另有 ' + hidden + " 辆已勾选但不在当前筛选里，这次不会发。</span>" : "") + "</div>"
        + '<button class="b1" data-a="confirm"' + (picked.length && !S.busy.preview ? "" : " disabled") + ">核对并发送</button></div>";
    }
    var hint = { check: corrupt() ? "发送记录恢复之前，这些车都不能勾选，也不能发。" : "这些车要人看一眼才能发。点开一辆，右边写明了要核对什么。",
      wait: "条件没满足，先不发。满足后重新查询，会自动进入“可发送”。", sent: "已经发过，不会自动再发。", show: "康佳和新飞现在只查看，不发群。" }[S.tab];
    if (hint) h += '<p class="s hint">' + hint + "</p>";
    var heads = [['<span class="sr">选择</span>', 5], ["车牌 / 司机", 18], ["平台 / 发货地", 19], ["发车", 10],
      [S.tab === "ready" ? "去向 / 发到" : S.tab === "sent" ? "去向 / 发送时间" : "去向 / 原因", 24], ["台数", 8, 1], ["方数", 9, 1], ["吨", 7, 1]];
    var pg = paginate("todo", list);
    if (pg.rows.length) h += table("todo", 580, heads, pg.rows.map(function (v) {
      var x = v.x;
      return '<tr data-a="open" data-v="' + esc(v.id) + '"' + (cur === v ? ' class="on"' : "") + "><td>"
        + (v.can ? '<input type="checkbox" data-c="pick" data-v="' + esc(v.id) + '" id="p-' + esc(v.id) + '"' + (v.sel ? " checked" : "") + ' aria-label="选择 ' + esc(x.plate) + '">' : "")
        + '</td><td><button class="pl" data-a="open" data-v="' + esc(v.id) + '">' + esc(x.plate || "没有车牌") + '</button><div class="s">' + esc(x.driver || "没有司机") + "</div></td>"
        + "<td>" + esc(x.site) + '<div class="s">' + esc(x.platform === "annto" ? "安得" + x.accountName : x.platform === "konka" ? x.accountName : "恒安") + "</div></td>"
        + '<td class="w">' + (esc(hm(x.time)) || "没发车") + '<div class="s">' + esc(md(x.time)) + "</div></td>"
        + "<td>" + esc(x.destination) + '<div class="' + v.whyBad + '" style="font-size:12px">' + esc(v.why) + "</div></td>"
        + '<td class="n">' + num(x.qty, 0) + '</td><td class="n">' + num(x.volume) + '</td><td class="n">' + num(x.gross) + "</td></tr>";
    })) + pagerHtml("todo", pg);
    else h += '<p class="blank">' + (S.q || S.plat !== "all" ? "当前筛选条件下没有匹配的车，点「重置筛选」恢复查看全部。" : S.tab === "check" ? "没有需要核对的车。"
      : S.tab === "ready" ? (corrupt() ? "已停止发送，恢复发送记录后再看。" : "没有可发送的车。") : "这里没有车。") + "</p>";
    return h + '</section><aside class="card side" aria-label="车辆详情">' + (cur ? vSide(cur) : '<p style="color:#56626A">点一辆车，看消息原文和原因。</p>') + "</aside></div>";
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
      acts = actBtn("mvRepost", v.id, "车牌对，放进可发送");
    } else if (v.g === "check") {
      alert = "收货仓没有对上简称，消息里写成了“" + x.destination + "”。可以直接在下面改文字。";
      acts = actBtn("mvOk", v.id, "这样写可以，放进可发送") + actBtn("toAlias", v.id, "去补简称规则");
    } else if (v.g === "wait" && x.platform === "annto") {
      alert = (x.heldReason || "还没齐套") + (x.heldPending && x.heldPending.length ? "：" + x.heldPending.join("、") : "") + "。";
      acts = x.canSend ? actBtn("mvEarly", v.id, "不等了，提前发") : "";
    } else if (v.g === "wait") alert = (x.heldReason || "还没发车，发车后才能发") + "。";
    else if (v.g === "sent") {
      alert = (x.sentAt ? mdhm(x.sentAt) + " " : "") + "已发到" + x.targetGroup + "。";
      acts = x.canSend ? actBtn("mvResend", v.id, "要重发这辆") : "";
    } else if (v.flag) {
      alert = v.flag === "resend" ? "这次是重发，发送前要再确认一次。" : v.flag === "early" ? "还没齐套，提前发，发送前要再确认一次。" : v.flag === "repost" ? "车牌改过，这次是补发。" : "";
      if (alert) acts = actBtn("mvBack", v.id, "放回原来的分组");
    }

    var h = '<div class="col"><div class="row between"><span class="pl plate">' + esc(x.plate || "没有车牌") + '</span><span class="tag ' + (v.red ? "red" : v.g) + '">' + v.tag + "</span></div>";
    if (alert) h += '<div class="alert"><span class="brk">' + esc(alert) + "</span>" + (acts ? '<div class="row">' + acts + "</div>" : "") + "</div>";
    if (v.g !== "show") {
      var t = textOf(x), edited = S.drafts[v.id] != null, lock = bad || v.g === "sent";
      h += '<div class="col" style="gap:8px"><div class="row between"><label for="msg" class="b7">群里会看到的消息</label>'
        + '<div class="sg">' + [["compact", "紧凑"], ["block", "分段"]].map(function (f) {
          return '<button data-a="fmt" data-v="' + f[0] + '" aria-pressed="' + (S.fmt === f[0]) + '"' + (edited ? " disabled" : "") + ">" + f[1] + "</button>";
        }).join("") + "</div></div>"
        + '<textarea id="msg" class="box" data-f="msg" data-v="' + esc(v.id) + '" rows="' + lines(t) + '"' + (lock ? " readonly" : "") + ">" + esc(t) + "</textarea>"
        + '<div class="row between"><span class="s" id="msgNote">' + (bad ? "发送已停止，恢复记录后才能改" : v.g === "sent" ? "按现在的数据排的消息，要改请先点“要重发这辆”" : edited ? "已手改，只影响这次发送，不改 Excel" : "可以直接改字。换行按手机端显示处理过")
        + '</span><span class="row"><button class="lk" id="msgReset" data-a="unedit" data-v="' + esc(v.id) + '"' + (edited ? "" : " hidden") + '>恢复原文</button><button class="lk" data-a="copy" data-v="' + esc(v.id) + '">复制</button></span></div></div>';
    }
    var why = (x.explain || []).map(function (e) { return [e.title, e.detail]; });
    if (v.g === "show") why = why.concat([["司机", [x.driver, x.phone].filter(Boolean).join(" ")], ["单号", x.orderNo], ["收货地址", x.address], ["发群", "目标群和消息格式还没定，现在只看不发"]]);
    else why.push(["发到", x.routeWarn || x.targetGroup]);
    h += '<div><h2 style="margin-bottom:6px;font-size:14px">为什么是这样</h2><dl class="why">' + why.map(function (e) {
      return "<dt>" + esc(e[0]) + "</dt><dd>" + esc(e[1] || "没有") + "</dd>";
    }).join("") + "</dl></div>";
    if (!bad && x.canSend && (v.g === "ready" || v.g === "check" || v.g === "wait")) {
      h += '<div class="row">' + meTarget() + '<button class="b" data-a="sendMe" data-v="' + esc(v.id) + '"' + (S.busy.me ? " disabled" : "") + ">" + (S.busy.me ? "发送中…" : "先发给自己看") + "</button></div>";
    }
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
    var picked = visible(items()).filter(function (v) { return v.sel; });
    if (!picked.length) return;
    S.busy.preview = 1; render();
    api("/api/v2/send-preview", { items: picked.map(function (v) { return { platform: v.x.platform, key: v.x.key }; }) }).then(function (d) {
      delete S.busy.preview;
      if (!d.ok) { done(d); render(); return; }
      var by = {};
      items().forEach(function (v) { by[v.id] = v; });
      d.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var mine = c.keys.map(function (k) { return by[c.platform + "::" + k]; }).filter(Boolean);
          c.base = layout(c.text || "", c.plate);
          c.merged = c.keys.length > 1;
          var draft = mine.filter(function (v) { return S.drafts[v.id] != null; })[0];
          c.lost = c.merged && !!draft;                          // 合并成一条后，单张单的手改不能直接套用
          c.text = !c.merged && draft ? S.drafts[draft.id] : c.base;
          c.isHeld = c.isHeld || mine.some(function (v) { return v.x.isHeld; });
          c.extra = mine.filter(function (v) { return !v.sel; }).length;     // 同一辆车没勾选的单，后端会合并进来
          c.sentAt = mine.map(function (v) { return v.x.sentAt; }).filter(Boolean)[0] || "";
        });
      });
      S.cf = { groups: d.groups, test: d.testMode, ack: false, personal: false, done: false, busy: false };
      S.toast = null; drawToast();
      go("confirm");
    });
  }
  function cfCards() { return S.cf.groups.reduce(function (a, g) { return a.concat(g.cards); }, []); }
  function flagOf(c) {
    return [c.isResend ? "重发" + (c.sentAt ? "，" + mdhm(c.sentAt) + " 发过" : "") : "", c.isHeld ? "没齐套，提前发" : "", c.isUncertain ? "上次结果不明" : "",
      c.extra ? "带上了没勾选的 " + c.extra + " 张单" : ""].filter(Boolean).join("；");
  }
  function cantSend() {
    var cs = cfCards();
    return S.cf.busy || !cs.length || corrupt() || cs.some(function (c) { return !c.text.trim(); })
      || (!S.cf.personal && !S.cf.ack && cs.some(flagOf)) || (S.cf.personal && !meNow());
  }
  function vConfirm() {
    var f = S.cf;
    if (!f) { S.view = "todo"; return vTodo(); }
    var cs = cfCards(), n = cs.length, nF = cs.filter(flagOf).length;
    var unk = cs.filter(function (c) { return c.out === "unknown"; }).length, fail = cs.filter(function (c) { return c.out === "fail"; }).length;
    var title = !f.done ? "核对 " + n + " 条消息，" + (f.personal ? "发给个人" : "发到 " + f.groups.length + " 个群")
      : f.personal ? (fail ? "没有全部发给个人" : "已发给个人") : [unk ? unk + " 条结果不明" : "", fail ? fail + " 条没发出去" : ""].filter(Boolean).join("，") || "全部送达";
    var h = '<header class="head"><div><button class="lk" data-a="go" data-v="todo"' + (f.busy ? " disabled" : "") + ">返回待处理</button><h1>" + title + "</h1></div>";
    if (!f.done && n) {
      h += '<div class="row" style="gap:10px 16px">' + seg("cfTo", [["group", "发到群"], ["me", "发给个人"]], f.personal ? "me" : "group", "发送方式") + (f.personal ? meTarget() : "")
        + (nF && !f.personal ? '<label class="ck red"><input type="checkbox" data-c="ack" id="ack"' + (f.ack ? " checked" : "") + ">我确认要发标红的 " + nF + " 辆</label>" : "")
        + '<button class="b1 big" id="cfGo" data-a="send"' + (cantSend() ? " disabled" : "") + ">" + (f.busy ? "发送中…" : (f.personal ? "发给个人 " : "确认发送 ") + n + " 条") + "</button></div>";
    } else if (f.done && f.files && f.files.length) {
      h += '<div class="row">' + f.files.map(function (e) { return '<button class="b1" data-a="file" data-v="' + esc(e.file_path) + '">打开' + PLAT[e.platform] + " Excel</button>"; }).join("")
        + '<button class="b" data-a="dir" data-v="' + esc(f.files[0].file_path) + '">打开所在目录</button></div>';
    }
    h += "</header>";
    if (f.note) h += '<div class="strip' + (unk || fail ? "" : " info") + '"><span class="brk">' + esc(f.note) + "</span></div>";
    else if (f.busy) h += '<div class="strip info"><span>一条一条发，每条隔几秒。发完会在这里显示每辆车的结果，请先不要关掉页面。</span></div>';
    else if (f.personal) h += '<div class="strip info"><span>发给个人不算已发送，也不写 Excel；安得和恒安均支持带上手改后的文字。</span></div>';
    else if (f.test) h += '<div class="strip info"><span>现在是测试模式，确认后也不会往群里发。</span></div>';
    if (!n) return h + '<p class="card blank">没有要发的车了，返回待处理重新选。</p>';

    return h + '<div class="gps">' + f.groups.map(function (g, gi) {
      if (!g.cards.length) return "";
      var k = g.cards.length;
      return '<section class="card pad" style="flex:' + k + " 1 " + (k > 2 ? 900 : k * 300) + 'px"><h2>' + esc(g.groupName) + '<span class="s">' + k + " 条</span></h2>"
        + (g.chatId || f.personal || f.done ? "" : '<p class="warn-t" style="margin:-6px 0 12px">' + esc(g.routeWarn || "这个群还没绑定") + "</p>")
        + '<div class="cards">' + g.cards.map(function (c, ci) {
          var fl = flagOf(c), red = !f.done && !f.personal && fl, id = gi + "-" + ci;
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
        jobId: jobId,
        items: cs.map(function (c) { return { platform: c.platform, keys: c.keys, primaryKey: c.primaryKey, text: c.text }; }),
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

  // ==================== 平台明细 ====================
  function itemFor(id) { return S.ov ? items().filter(function (v) { return v.id === id; })[0] : null; }
  function statusCell(v, txt) {
    return '<td><span class="st ' + (v ? (v.red ? "red" : v.g) : "") + '">' + esc(v ? v.tag : txt) + "</span></td>";
  }
  function plateBtn(v, plate) {
    return v ? '<button class="lk pl" data-a="jump" data-v="' + esc(v.id) + '">' + esc(plate || "没有车牌") + "</button>" : '<span class="pl">' + esc(plate || "没有车牌") + "</span>";
  }
  function xlsBtns(p) {
    var r = S.records, e = r && (r.exports || []).filter(function (x) { return x.platform === p && x.exists; })[0];
    return '<button class="b" data-a="file" data-v="' + esc(e ? e.file_path : "") + '"' + (e ? "" : " disabled") + ">打开最近的 Excel</button>"
      + '<button class="b" data-a="open" data-kind="dir" data-v="' + esc(r ? r.exportDirs[p] : "") + '"' + (r ? "" : " disabled") + ">打开目录</button>";
  }
  function platBar(p, subs, accs, label, xls) {
    var on = p === "annto" ? (S.af.statuses.length + S.af.sites.length + (S.af.plate ? 1 : 0) + (S.af.batchValue ? 1 : 0) + (!S.af.includePending ? 1 : 0)) : 0;
    return '<div class="bar"><div class="row" style="gap:8px 12px">' + (subs ? vseg("sub", subs, S.sub[p]) + '<span class="vdiv" aria-hidden="true"></span>' : "")
      + seg("acc", accs, S.acc[p], label) + "</div>"
      + '<div class="row">' + (p === "annto" ? '<button class="b" data-a="more" data-v="annto" aria-expanded="' + !!S.more.annto + '">' + (S.more.annto ? "收起联网范围" : "展开联网范围") + (on ? "（" + on + "）" : "") + "</button>" : "")
      + (xls ? xlsBtns(p) : "") + "</div></div>";
  }
  function wait() {
    return '<p class="blank">' + (!S.ov && !S.ovErr ? "正在读取数据…" : corrupt() ? "发送记录恢复后再看这里。" : "这部分没有读到，请刷新页面再试。") + "</p>";
  }
  function none(st, rawTotal, hasLocal) {
    if (!st || st.empty) return '<p class="blank">还没查过，请选好日期和联网条件，点右上角蓝色「联网查询」。</p>';
    if (rawTotal > 0 && hasLocal) {
      return '<div class="blank"><p>线上共查回 <b>' + rawTotal + '</b> 条记录，但被当前「在结果中筛选」条件过滤后剩 0 条。</p><div style="margin-top:10px"><button class="b" data-a="localReset">重置本地筛选</button></div></div>';
    }
    return '<p class="blank">当前日期和联网条件下，线上没有查到符合的数据；请调整日期或清空上方联网条件后重新查询。</p>';
  }

  function anntoAcc(r) { return r._accountName || (r._accountId === "zhilian" ? "智链" : "青佳"); }
  function anntoStatusOf(r) { return String(r._status || "").trim() || (r["日期"] ? "在途/已发车" : "未发车"); }
  function vAnnto() {
    var st = S.annto, m = S.meta || {}, car = S.sub.annto === "car";
    if (!st) return head("annto") + wait();
    var rawRows = st.summaryRows || [], rawDet = st.detailRows || [];
    var hasLocal = !!(S.q || S.acc.annto !== "all");
    var ok = function (r) {
      if (S.acc.annto !== "all" && (r._accountId || "main") !== S.acc.annto) return false;
      return has([r["车牌号"], r._ocrPlate, r["司机名字"], r["电话"], r["服务平台"], r["cp单号"], r["收货地址"], r._status, anntoAcc(r)], S.q);
    };
    var by = {};
    items().forEach(function (v) { by[v.id] = v; });
    var rows = rawRows.filter(ok), det = rawDet.filter(ok);
    var h = head("annto") + '<section class="card">';
    // 区块 1：安得联网拉取范围（全页唯一的单据状态/服务平台条件区，默认常驻展开）
    if (S.more.annto) {
      h += '<div class="cond-box"><div class="cond-hd"><div><b>联网拉取范围</b> <span class="s">（选好后点右上角蓝色「联网查询安得」向线上拉数据；不选默认拉全量）</span></div>'
        + '<div class="row"><label class="ck"><input type="checkbox" data-c="afPend"' + (S.af.includePending ? " checked" : "") + '><span>含未发车单据</span></label><button class="lk" data-a="afClear">清空联网条件</button></div></div>'
        + multi("afSt", (m.statuses || []).map(function (x) { return [x.code, x.name]; }), S.af.statuses, "单据状态")
        + ((m.sites || []).length ? multi("afSite", m.sites.map(function (x) { return [x.code, x.name]; }), S.af.sites, "服务平台") : "")
        + '<div class="row"><span class="sg-lbl">精确条件：</span><input class="in" id="afPlate" data-f="af.plate" aria-label="完整车牌" placeholder="完整车牌，可填多个" value="' + esc(S.af.plate) + '" style="width:190px">'
        + '<select class="in" id="afKey" data-f="af.batchKey" aria-label="单号类型">' + (m.batchKeys || []).map(function (x) { return '<option value="' + esc(x.key) + '"' + (S.af.batchKey === x.key ? " selected" : "") + ">" + esc(x.label) + "</option>"; }).join("") + "</select>"
        + '<input class="in" id="afNo" data-f="af.batchValue" aria-label="批量单号" placeholder="批量单号，最多 100 个" value="' + esc(S.af.batchValue) + '" style="width:210px"></div>'
        + '<span class="s"><b class="warn-t">提示：</b>只查部分单据状态或平台时无法判断是否齐套；若要发群，建议不限范围查全量，再在下方搜司机或平台。</span></div>';
    }
    // 区块 2：视图切换 + 账号切换 + 在当前结果中本地秒筛（与上方条件零重复）
    h += platBar("annto", [["car", "按车汇总"], ["cp", "按 CP 明细"]], [["all", "全部"], ["main", "青佳"], ["zhilian", "智链"]], "账号", true);
    h += '<div class="local-bar"><div class="row"><span class="sg-lbl">在结果中查找：</span>'
      + search("搜司机、车牌、单号、服务平台、状态、地址")
      + '<button class="b-local" data-a="localFilter">在结果中筛选</button>'
      + (hasLocal ? '<button class="b" data-a="localReset">重置筛选</button>' : "")
      + '<span class="s">仅在当前已拉回的 ' + (car ? rawRows.length + " 辆车" : rawDet.length + " 张单") + ' 中本地 0 秒筛选，不重新联网</span></div></div>';

    if ((st.filters || []).length) h += '<p class="hint s">上次联网查询限定了：' + esc(st.filters.join("；")) + "</p>";
    if (st.trigger && st.trigger !== "console" && S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate) h += '<p class="hint s">这张表是后台查到的结果，“待处理”里还是你上次手动查的。点上面的“同步最新结果”可以统一。</p>';
    var pg = paginate(car ? "annto" : "anntoCp", car ? rows : det);
    if (car && pg.rows.length) h += table("annto", 1120, [["发送状态", 8], ["单据状态", 8], ["账号", 5], ["发车", 8], ["服务平台", 11], ["装货车牌 / 在途车牌", 11], ["司机 / 电话", 10], ["去向 / 收货地址", 17], ["台数", 5, 1], ["体积", 6, 1], ["毛重", 5, 1], ["CP 单号", 6]],
      pg.rows.map(function (r) {
        var v = by["annto::" + r._key], p = r._ocrPlate || r["车牌号"];
        return "<tr>" + statusCell(v, r._sent ? "已发送" : r._held ? "等待中" : "没发过") + "<td>" + docBadge(anntoStatusOf(r)) + "</td><td>" + esc(anntoAcc(r)) + '</td><td class="w">' + (r["日期"] ? esc(mdhm(r["日期"])) : "没发车")
          + "</td><td>" + esc(r["服务平台"]) + ((r._whNames || []).length ? '<div class="s">' + r._whNames.length + "装</div>" : "") + "</td><td>" + plateBtn(v, p)
          + (p !== r["车牌号"] ? '<div class="s w">在途 ' + esc(r["车牌号"]) + "</div>" : "") + "</td><td>" + esc(r["司机名字"]) + '<div class="s">' + esc(r["电话"]) + "</div></td><td>"
          + (v ? esc(v.x.destination) : "") + '<div class="s">' + esc(r["收货地址"]) + '</div></td><td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["体积"], 4) + '</td><td class="n">' + num(r["毛重"], 3)
          + "</td><td>" + cps(r["cp单号"]).map(function (c) { return "<div>" + esc(c) + "</div>"; }).join("") + "</td></tr>";
      })) + pagerHtml("annto", pg);
    else if (!car && pg.rows.length) h += table("anntoCp", 1060, [["CP 单号", 11], ["单据状态", 8], ["账号", 5], ["确认时间", 10], ["车牌", 9], ["服务平台", 12], ["司机", 8], ["台数", 5, 1], ["体积", 7, 1], ["毛重", 5, 1], ["收货地址", 20]],
      pg.rows.map(function (r) {
        return "<tr><td>" + esc(r["cp单号"]) + "</td><td>" + docBadge(r._status || (r["日期"] ? "在途" : "未发车")) + "</td><td>" + esc(anntoAcc(r)) + '</td><td class="w">' + (r["日期"] ? esc(mdhm(r["日期"])) : '<span class="warn-t">还没发车</span>') + '</td><td class="pl">' + esc(r["车牌号"]) + "</td><td>" + esc(r["服务平台"])
          + "</td><td>" + esc(r["司机名字"]) + '</td><td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["体积"], 4) + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + esc(r["收货地址"]) + "</td></tr>";
      })) + pagerHtml("anntoCp", pg);
    else h += none(st, car ? rawRows.length : rawDet.length, hasLocal);
    var t = car ? rows : det, ex = (st.excelOnlySites || []).join("、");
    return h + '<div class="foot"><b>筛选合计：' + t.length + (car ? " 辆，" : " 张单，") + num(sum(t, "台数"), 0) + " 台，" + num(sum(t, "体积"), 4) + " 方，" + num(sum(t, "毛重"), 3) + " 吨</b>"
      + (ex ? "<span class=\"s\">" + esc(ex) + "的车只存 Excel，不在这里显示。</span>" : "") + "</div></section>";
  }

  var BASES = [["shandong", "山东"], ["shangyu", "上虞"], ["wuhu", "芜湖"]];
  function stageOf(r) {
    var t = String(r._logiState || "");
    return /离场|卸货/.test(t) ? "left" : /在途|到达|排队/.test(t) ? "transit" : "dispatch";
  }
  function diff(on, plan, real, d) {
    if (!on || plan == null) return "";
    return Math.abs(Number(plan) - Number(real)) > 0.005 ? '<div class="warn-t" style="font-size:12px">开单 ' + num(plan, d) + "</div>" : '<div class="s">与开单一致</div>';
  }
  function vHengan() {
    var st = S.hengan, sub = S.sub.hengan, f = S.hf;
    if (!st) return head("hengan") + wait();
    var rawSum = st.summaryRows || [];
    var base = (BASES.filter(function (b) { return b[0] === S.acc.hengan; })[0] || [])[1];
    var hasLocal = !!(S.q || S.acc.hengan !== "all" || f.stages.length);
    var inBase = function (r) { return !base || String(r["服务平台"] || "").indexOf(base) >= 0; };
    var rows = rawSum.filter(function (r) {
      return inBase(r) && (!f.stages.length || f.stages.indexOf(stageOf(r)) >= 0)
        && has([r["车牌号"], r["司机名字"], r["电话"], r["cp单号"], r["收货地址"], r["服务平台"], r._logiState].concat((r._customers || []).map(function (c) { return c.name; })), S.q);
    });
    var keys = {}, by = {};
    rows.forEach(function (r) { keys[r._key] = 1; });
    items().forEach(function (v) { by[v.id] = v; });
    var comp = (st.compositionRows || []).filter(function (r) { return keys[r._tripKey]; });
    var cust = (st.customerRows || []).filter(function (r) { return (r._trips || []).some(function (k) { return keys[k]; }); });
    var h = head("hengan") + '<section class="card">';
    // 恒安固定联网查全部已登录基地，全页只有唯一一排「基地：」和唯一一个「在结果中查找」搜索框，绝不重复混淆
    h += platBar("hengan", [["car", "按车汇总"], ["comp", "订单构成"], ["cust", "按客户汇总"]], [["all", "全部"]].concat(BASES), "基地", true);
    h += '<div class="local-bar"><div class="row" style="gap:8px 16px">' + multi("hfStage", [["dispatch", "派车"], ["transit", "在途"], ["left", "离场"]], f.stages, "物流阶段")
      + '<span class="vdiv" aria-hidden="true"></span><span class="sg-lbl">在结果中查找：</span>' + search("搜车牌、司机、客户、单号、收货地址")
      + '<button class="b-local" data-a="localFilter">在结果中筛选</button>'
      + (hasLocal ? '<button class="b" data-a="localReset">重置筛选</button>' : "") + "</div></div>";

    var pgCar = paginate("hengan", rows), pgComp = paginate("comp", comp), pgCust = paginate("cust", cust);
    if (sub === "car" && pgCar.rows.length) h += table("hengan", 1060, [["发送状态", 9], ["物流状态", 7], ["发车", 9], ["基地", 8], ["车牌", 9], ["司机 / 电话", 10], ["送货客户 / 收货地址", 19], ["件数（实装）", 7, 1], ["方数（实装）", 8, 1], ["毛重", 5, 1], ["派车单号", 9]],
      pgCar.rows.map(function (r) {
        var v = by["hengan::" + r._key];
        return "<tr>" + statusCell(v, r._sent ? "已发送" : r._sendable && !r._held ? "没发过" : "等待中") + "<td>" + docBadge(r._logiState) + '</td><td class="w">' + (r._hasDeparture ? esc(mdhm(r["日期"])) : "没发车") + "</td><td>" + esc(r["服务平台"]) + "</td><td>" + plateBtn(v, r["车牌号"])
          + "</td><td>" + esc(r["司机名字"] || "没有司机") + '<div class="s">' + esc(r["电话"]) + "</div></td><td>" + (r._customers || []).map(function (c) { return "<div>" + esc(c.name) + " " + num(c.vol, 4) + "方</div>"; }).join("")
          + '<div class="s">' + esc(r["收货地址"]) + '</div></td><td class="n">' + num(r["台数"], 0) + diff(r._hasReal, r["开单台数"], r["台数"], 0) + '</td><td class="n">' + num(r["体积"], 4) + diff(r._hasReal, r["开单体积"], r["体积"], 4)
          + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + cps(r["cp单号"]).map(function (c) { return "<div>" + esc(c) + "</div>"; }).join("") + "</td></tr>";
      })) + pagerHtml("hengan", pgCar);
    else if (sub === "comp" && pgComp.rows.length) h += table("comp", 1000, [["车牌", 10], ["基地", 9], ["发车", 10], ["司机", 8], ["送货客户", 16], ["件数（实装）", 8, 1], ["方数（实装）", 9, 1], ["毛重", 6, 1], ["派车单号", 9], ["收货地址", 15]],
      pgComp.rows.map(function (r) {
        return '<tr><td class="pl">' + esc(r["车牌号"]) + "</td><td>" + esc(r["服务平台"]) + '</td><td class="w">' + esc(mdhm(r["日期"])) + "</td><td>" + esc(r["司机名字"]) + "</td><td>" + esc(r["构成"]) + (r["客户原名"] !== r["构成"] ? '<div class="s">' + esc(r["客户原名"]) + "</div>" : "")
          + '</td><td class="n">' + num(r["台数"], 0) + diff(r._hasReal, r["开单台数"], r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + diff(r._hasReal, r["开单方数"], r["方数"], 4) + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + cps(r["派车单号"]).map(function (c) { return "<div>" + esc(c) + "</div>"; }).join("") + "</td><td>" + esc(r["收货地址"]) + "</td></tr>";
      })) + pagerHtml("comp", pgComp);
    else if (sub === "cust" && pgCust.rows.length) h += table("cust", 860, [["送货客户", 20], ["发货基地", 17], ["车次", 8, 1], ["件数（实装）", 10, 1], ["方数（实装）", 11, 1], ["毛重", 8, 1], ["最近发车", 10], ["车牌", 16]],
      pgCust.rows.map(function (r) {
        return "<tr><td>" + esc(r["客户"]) + "</td><td>" + esc(r["服务平台"]) + '</td><td class="n">' + esc(r["车次"]) + '</td><td class="n">' + num(r["台数"], 0) + diff(r._hasReal, r["开单台数"], r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + diff(r._hasReal, r["开单方数"], r["方数"], 4)
          + '</td><td class="n">' + num(r["毛重"], 3) + '</td><td class="w">' + esc(mdhm(r["最近发车"])) + "</td><td>" + esc(r["车牌号"]) + "</td></tr>";
      })) + pagerHtml("cust", pgCust);
    else h += none(st, rawSum.length, hasLocal);
    return h + '<div class="foot"><b>筛选合计：' + rows.length + " 辆，" + num(sum(rows, "台数"), 0) + " 件，" + num(sum(rows, "体积"), 4) + " 方，" + num(sum(rows, "毛重"), 3) + ' 吨</b><span class="s">数量用回填的实装量，没回填时用开单量。'
      + (sub === "cust" ? "按客户汇总只算已发车或司机已进厂的车。" : "") + "</span></div></section>";
  }

  function vKonka() {
    var st = S.konka;
    if (!st) return head("konka") + wait();
    var hasLocal = !!(S.q || S.acc.konka !== "all");
    var h = head("konka") + '<section class="card">';
    // 康佳/新飞联网固定查两个账号，全页只留唯一一排「账号：」+ 搜索框，零重复
    h += '<div class="bar">' + seg("acc", [["all", "全部"], ["konka", "康佳"], ["xinfei", "新飞"]], S.acc.konka, "账号")
      + '<div class="row"><span class="sg-lbl">在结果中查找：</span>' + search("搜司机、车牌、单号、地址")
      + '<button class="b-local" data-a="localFilter">在结果中筛选</button>' + (hasLocal ? '<button class="b" data-a="localReset">重置筛选</button>' : "") + "</div></div>";
    [["konka", "康佳", "发车", "有发车时间，按发车时间归日期"], ["xinfei", "新飞", "装车 / 建单时间", "系统里没有发车时间，是否发车要人工确认"]].forEach(function (k) {
      if (S.acc.konka !== "all" && S.acc.konka !== k[0]) return;
      var raw = (st.rows || []).filter(function (r) { return r._account === k[0]; });
      var rows = raw.filter(function (r) {
        return has([r["车牌号"], r["换车前车牌"], r["司机名字"], r["电话"], r["发货仓库"], r["单号"]].concat((r["客户"] || []).map(function (c) { return c["客户"] + " " + c["地址"]; })), S.q);
      });
      var pg = paginate("kk" + k[0], rows);
      h += '<div style="padding:14px 0 6px"><div class="ttl" style="padding:0 14px 6px"><h2>' + k[1] + '</h2><span class="s">' + rows.length + " 辆，" + num(sum(rows, "台数"), 0) + " 台，" + num(sum(rows, "体积")) + " 方，" + num(sum(rows, "重量"), 3) + " 吨。" + k[3] + "</span></div>";
      h += pg.rows.length ? table("kk" + k[0], 1060, [["是否发车", 13], [k[2], 9], ["车牌", 9], ["司机 / 电话", 10], ["发货仓库 / 单号", 13], ["客户与收货地址", 20], ["品类", 7], ["台数", 7, 1], ["方数", 6, 1], ["吨", 6, 1]],
        pg.rows.map(function (r) {
          var dep = r._stage === "departed", plan = r["计划台数"];
          return '<tr><td><span class="st ' + (dep ? "sent" : "check") + '">' + (dep ? "已发车" : "待人工确认") + '</span><div class="s">' + esc([r["系统状态"], r._note].filter(Boolean).join("，")) + '</div></td><td class="w">' + esc(mdhm(r["发车时间"] || r["装车时间"] || r["建单时间"]))
            + (dep && r["装车时间"] ? '<div class="s">装车 ' + esc(mdhm(r["装车时间"])) + "</div>" : "") + '</td><td><span class="pl">' + esc(r["车牌号"] || "没有车牌") + "</span>" + (r["换车前车牌"] ? '<div class="s w">原来 ' + esc(r["换车前车牌"]) + "</div>" : "")
            + "</td><td>" + esc(r["司机名字"]) + '<div class="s">' + esc(r["电话"]) + "</div></td><td>" + esc(r["发货仓库"]) + '<div class="s">' + esc(r["单号"]) + "</div></td><td>" + ((r["客户"] || []).map(function (c) { return "<div>" + esc(c["客户"]) + '<div class="s">' + esc(c["地址"]) + "</div></div>"; }).join("") || '<span class="s">没有运单地址</span>')
            + "</td><td>" + esc((r["品类"] || []).join("、")) + '</td><td class="n">' + num(r["台数"], 0) + (plan && plan !== r["台数"] ? '<div class="warn-t" style="font-size:12px">计划 ' + num(plan, 0) + "</div>" : "") + '</td><td class="n">' + num(r["体积"]) + '</td><td class="n">' + num(r["重量"], 3) + "</td></tr>";
        })) + pagerHtml("kk" + k[0], pg) : none(st, raw.length, hasLocal);
      h += "</div>";
    });
    return h + '<div class="foot"><span class="s">两个账号分开登录、分开查，现在只展示不发群。</span></div></section>';
  }

  // ==================== 记录与 Excel ====================
  var OUT = { sent: ["sent", "已送达"], failed: ["red", "没发出去"], uncertain: ["check", "结果不明"], sending: ["", "发送中"], confirmed_sent: ["sent", "人工确认已发"], confirmed_retry: ["", "群里没收到，已放回"] };
  function size(n) { return n > 1048576 ? num(n / 1048576, 1) + " MB" : Math.max(1, Math.round((n || 0) / 1024)) + " KB"; }
  function vRecords() {
    var r = S.records, h = '<header class="head"><h1>记录与 Excel</h1><button class="b" data-a="reread">刷新</button></header>';
    if (!r) return h + wait();
    var ex = r.exports || [], at = r.attempts || [], last = ex.filter(function (e) { return e.exists; })[0];
    h += '<section class="card pad row between"><div class="brk"><div class="s">最近一次导出</div><div style="font-size:17px;font-weight:600">' + (last ? esc(last.fileName) : "还没有导出过")
      + '</div><div class="s">' + (last ? esc(PLAT[last.platform]) + "，" + esc(mdhm(last.created_at)) : "发送成功后会自动生成 Excel。") + '</div></div><div class="row">'
      + (last ? '<button class="b1" data-a="file" data-v="' + esc(last.file_path) + '">打开这份 Excel</button>' : "")
      + '<button class="b" data-a="open" data-kind="dir" data-v="' + esc(r.exportDirs.annto) + '">打开安得目录</button><button class="b" data-a="open" data-kind="dir" data-v="' + esc(r.exportDirs.hengan) + '">打开恒安目录</button></div></section>';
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
  function vSettings() {
    var tabs = [["acc", "账号"], ["grp", "群"], ["push", "定时推送"], ["alias", "仓库简称"], ["bot", "机器人与口令"], ["init", "切换初始化"], ["data", "备份与迁移"]];
    return '<header class="head"><h1>设置</h1><span class="s">' + (S.ov ? "版本 " + esc(S.ov.version) + "，" : "") + '<a href="/legacy" target="_blank" rel="noopener">打开旧版页面</a></span></header>' + seg("setTab", tabs, S.setTab)
      + { acc: sAcc, grp: sGrp, push: sPush, alias: sAlias, bot: sBot, init: sInit, data: sData }[S.setTab]();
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
      var g = gaps(p);
      g.bad.forEach(function (a) { miss.push(accName(a) + "没登录"); });
      g.errs.forEach(function (e) { miss.push(e); });
    });
    var h = '<section class="card pad col" style="gap:16px;max-width:900px"><div><h2 style="font-size:17px;margin-bottom:4px">切换初始化</h2><div>换到这台电脑接管时用一次：把之前已经发车的记为“已发”，不发群。这样启用后不会把旧车再发一遍。</div></div>';
    var gapBox = miss.length ? '<div class="alert"><span><b>有车会漏标：</b>' + esc(miss.join("；")) + '。这些账号的旧车现在标不上，启用后可能会重发。请先登录并重新查询。</span><div class="row"><button class="b" data-a="setTab" data-v="acc">去登录</button></div></div>' : "";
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
      h += '<div class="done">' + esc(I.msg) + '</div><div class="row">' + (I.snap ? '<button class="b" data-a="initUndo"' + (S.busy.restore ? " disabled" : "") + ">撤销这次标记</button>" : "") + '<button class="b" data-a="go" data-v="todo">去待处理看看</button></div>';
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
    var plats = v === "todo" ? ["annto", "hengan", "konka"] : v === "init" ? ["annto", "hengan"] : [v];
    var r = rangeOf(v === "init" ? "todo" : v);
    var chk = validateQuery(v === "init" ? "todo" : v);
    if (chk.error) { say(chk.error, true); return; }
    closeAllFinishedJobs();
    S.busy.query = 1; S.progOpen = true; render();
    var one = {
      annto: function () {
        var jobId = makeJobId("annto");
        attachSSE(jobId, "联网查询安得（" + r.from + " ~ " + r.to + "）", "annto");
        var b = { start: r.from, end: r.to, includePending: v === "annto" ? !!S.af.includePending : true, sendToWecom: false, jobId: jobId };
        if (v === "annto") {       // 筛选条件只在安得页查询时带上；从待处理查一律查全，否则看不出齐套
          if (S.af.statuses.length) b.dispatchStatus = b.statusCodes = S.af.statuses;
          if (S.af.sites.length) b.siteCodes = b.sites = S.af.sites;
          if (S.af.plate.trim()) b.vehicleCards = S.af.plate.trim();
          if (S.af.batchValue.trim()) { b.batchValue = S.af.batchValue.trim(); b.batchKey = S.af.batchKey || (((S.meta || {}).batchKeys || [])[0] || {}).key; }
        }
        return api("/api/export", b).then(function (d) { return [d, (d.summaryRows || []).length]; });
      },
      hengan: function () {
        var jobId = makeJobId("hengan");
        attachSSE(jobId, "联网查询恒安（" + r.from + " ~ " + r.to + "）", "hengan");
        return api("/api/hengan/query", { start: r.from, end: r.to, bases: [], force: true, jobId: jobId }).then(function (d) { return [d, (d.summaryRows || []).length]; });
      },
      konka: function () {
        var jobId = makeJobId("konka");
        attachSSE(jobId, "联网查询康佳 / 新飞（" + r.from + " ~ " + r.to + "）", "konka");
        return api("/api/konka/query", { start: r.from, end: r.to, accounts: ["konka", "xinfei"], jobId: jobId }).then(function (d) { return [d, (d.rows || []).length]; });
      }
    };
    Promise.all(plats.map(function (p) { return one[p]().then(function (x) { return [p, x[0], x[1]]; }); })).then(function (res) {
      delete S.busy.query;
      var good = res.filter(function (x) { return x[1].ok; });
      var cancelled = res.filter(function (x) { return x[1].cancelled; });
      var bad = res.filter(function (x) { return !x[1].ok && !x[1].cancelled; });
      if (good.length) { resetPages(); S.dirty[v] = false; good.forEach(function (x) { S.range[x[0]] = { from: r.from, to: r.to }; S.dirty[x[0]] = false; }); }
      var msg = (good.length ? "查完了：" + good.map(function (x) { return PLAT[x[0]] + " " + x[2] + " 辆"; }).join("，") + "。" : "")
        + (cancelled.length ? "已中止：" + cancelled.map(function (x) { return PLAT[x[0]]; }).join("、") + "。" : "")
        + bad.map(function (x) { return PLAT[x[0]] + "没查到：" + (x[1].message || "原因不明").split("\n")[0]; }).join("；");
      say(msg || "查询结束。", bad.length > 0);
      return refresh();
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
      if (d.ok) S.tab = "sent";
      say(d.ok ? "发送记录已恢复。请先对照群里核对“已发送”，再去发新车。" : d.message || "没有恢复成功", !d.ok);
      return refresh().then(function () { return d.ok; });
    });
  }
  function move(id, flag) {
    var v = find(id);
    if (!v || !v.x.canSend) return;
    S.moved[id] = { flag: flag, bucket: v.x.bucket };
    S.sel[id] = true; S.tab = "ready"; S.open = id;
    render();
    say(v.x.plate + " 已放进“可发送”并勾选，还没有发出。");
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
    tab: function (v) { S.tab = v; S.open = ""; resetPages(); render(); },
    plat: function (v) { S.plat = v; resetPages(); render(); },
    open: function (v, el) { if (el.getAttribute("data-kind") === "dir") openPath(v, true); else { S.open = v; render(); } },
    file: function (v) { openPath(v, false); },
    dir: function (v) { openPath(v, true); },
    jump: function (v) { var x = find(v); if (!x) return; S.plat = "all"; S.tab = x.g; S.open = v; go("todo"); },
    reread: function () { refresh().then(function () { say(corrupt() ? "又读了一次，发送记录还是读不出来，发送保持停止。" : S.ovErr ? "又读了一次，还是读不出来。" : "已刷新。", corrupt() || S.ovErr); }); },
    sync: function () {
      S.busy.sync = 1; drawChrome();
      var bg = S.ov && S.ov.platformMeta.annto.hasBackgroundUpdate;
      (bg ? api("/api/v2/sync-bg-state", {}) : Promise.resolve({ ok: true })).then(function (d) {
        delete S.busy.sync;
        if (d.ok) S.annto = null;
        return refresh().then(function () { say(d.ok ? "已换成最新结果。" : d.message, !d.ok); });
      });
    },
    restore: function (v) {
      if (corrupt()) { restore(v); return; }
      ask("恢复到这一份备份？", "这份备份之后发过的车会变回“没发过”，可能会被重发。现在的发送记录是好的，一般不需要恢复。", "恢复", true).then(function (y) { if (y) restore(v); });
    },

    range: function (v) { var k = S.view; S.range[k] = { from: v, to: dayAgo(0) }; S.dirty[k] = true; render(); },
    query: function (v) { query(v); },
    selAll: function () { visible(items()).forEach(function (v) { if (v.can) S.sel[v.id] = true; }); render(); },
    selNone: function () { items().forEach(function (v) { S.sel[v.id] = false; }); render(); },
    confirm: openConfirm,
    fmt: function (v) { S.fmt = v; try { localStorage.setItem("console.fmt", v); } catch (e) { /* 只在本页生效 */ } render(); },
    unedit: function (v) { delete S.drafts[v]; render(); },
    copy: function (v) {
      var x = find(v), t = x ? textOf(x.x) : "";
      if (!navigator.clipboard) { say("浏览器不允许复制，请在框里手动选中复制。", true); return; }
      navigator.clipboard.writeText(t).then(function () { say("消息已复制。"); }, function () { say("浏览器不允许复制，请在框里手动选中复制。", true); });
    },
    mvOk: function (v) { move(v, "ok"); },
    mvRepost: function (v) { move(v, "repost"); },
    mvEarly: function (v) { move(v, "early"); },
    mvResend: function (v) { move(v, "resend"); },
    mvBack: function (v) { delete S.moved[v]; delete S.sel[v]; var x = find(v); S.tab = x.g; S.open = v; render(); },
    toAlias: function (v) {
      var x = find(v);
      S.rule = { scope: "all", city: x && /客户$/.test(x.x.destination) ? x.x.destination.replace(/客户$/, "") : "" };
      S.rulePv = null; S.setTab = "alias"; go("settings");
    },
    got: function (v) { var x = find(v).x; resolve(x.platform, x.key, "mark_sent").then(function (ok) { if (ok) { S.tab = "sent"; S.open = v; render(); } }); },
    notGot: function (v) { var x = find(v).x; resolve(x.platform, x.key, "allow_retry").then(function (ok) { var y = find(v); if (ok && y) { S.tab = y.g; S.open = v; render(); } }); },
    sendMe: function (v) {
      var x = find(v).x, to = String(meNow()).trim();
      if (!to) { say("先填你的企业微信 userid。", true); return; }
      S.busy.me = 1; render();
      api("/api/v2/send-confirm", { items: [{ platform: x.platform, keys: [x.key], primaryKey: x.key, text: textOf(x) }], personal: true, personalTarget: to }).then(function (d) {
        delete S.busy.me; done(d, "已发到你的企业微信，不算已发送，也不写 Excel。"); render();
      });
    },

    cfTo: function (v) { S.cf.personal = v === "me"; render(); },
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

    sub: function (v) { S.sub[S.view] = v; resetPages(); render(); },
    acc: function (v) { S.acc[S.view] = v; resetPages(); render(); },
    more: function (v) { S.more[v] = !S.more[v]; render(); },
    localFilter: function () { resetPages(); render(); say("已在当前结果中完成本地筛选（未重新联网）。"); },
    localReset: function () {
      S.q = ""; S.plat = "all";
      S.acc[S.view] = "all";
      if (S.view === "hengan") S.hf.stages = [];
      resetPages(); render();
      say("已重置本地筛选条件。");
    },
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
      var plats = v === "todo" ? ["annto", "hengan", "konka"] : [v];
      var label = v === "todo" ? "全部平台" : (PLAT[v] || v);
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
    afSt: function (v) { toggle(S.af.statuses, v); render(); },
    afSite: function (v) { toggle(S.af.sites, v); render(); },
    afClear: function () { S.af = { statuses: [], sites: [], plate: "", batchKey: S.af.batchKey, batchValue: "", includePending: true }; render(); },
    hfStage: function (v) { toggle(S.hf.stages, v); resetPages(); render(); },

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
      saveConfig({ dailyPush: { enabled: !!fv("dpOn", !!d.enabled), mode: mode, intervalMinutes: n, time: fv("dpTime", d.time || "06:30"), range: fv("dpRange", d.range), notifyWhenEmpty: !!fv("dpEmpty", d.notifyWhenEmpty !== false) } },
        ["dpOn", "dpMode", "dpEvery", "dpTime", "dpRange", "dpEmpty"]);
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
      if (v === layout(x.messageText || "", x.plate)) delete S.drafts[id]; else S.drafts[id] = v;
      var on = S.drafts[id] != null;
      $("msgReset").hidden = !on;
      $("msgNote").textContent = on ? "已手改，只影响这次发送，不改 Excel" : "可以直接改字。换行按手机端显示处理过";
      [].forEach.call(document.querySelectorAll('[data-a="fmt"]'), function (b) { b.disabled = on; });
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
    if (f === "q") { S.q = v; resetPages(); render(); return; }
    var p = f.split(".");
    S[p[0]][p[1]] = v;
    if (f.indexOf("hf.") === 0 || f.indexOf("lf.") === 0) { resetPages(); render(); }
    else if (f === "af.plate" || f === "af.batchValue") render();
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
  document.addEventListener("input", onInput);
  document.addEventListener("compositionend", function (e) { onInput({ target: e.target, isComposing: false }); });
  document.addEventListener("change", function (e) {
    var el = e.target, c = el.getAttribute("data-c"), v = el.getAttribute("data-v");
    if (c === "pick") { S.sel[v] = el.checked; S.open = v; render(); }
    else if (c === "ack") { S.cf.ack = el.checked; render(); }
    else if (c === "afPend") { S.af.includePending = el.checked; render(); }
    else if (c === "initPlat") { S.init.plats[v] = el.checked; render(); }
    else if (el.hasAttribute("data-f") && (el.type === "date" || el.tagName === "SELECT")) onField(el);
    else if (el.hasAttribute("data-draw")) render();
  });

  // ==================== 启动 ====================
  try { if (localStorage.getItem("console.fmt") === "block") S.fmt = "block"; } catch (e) { /* 用默认格式 */ }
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
