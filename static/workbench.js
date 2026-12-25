(function () {
  "use strict";

  var state = {
    view: "todo",           // todo | preview | annto | hengan | konka | records | settings
    prevView: "todo",
    todoBucket: "ready",    // ready | review | waiting | sent
    todoPlatform: "all",    // all | annto | hengan | konka
    todoSearch: "",
    activeItemId: "",
    selectedIds: {},        // id -> true
    editedTexts: {},        // id -> custom message string

    overview: null,
    config: null,
    meta: null,
    anntoState: null,
    henganState: null,
    konkaState: null,
    records: null,
    rules: null,
    rulePreview: null,

    // 安得明细筛选
    anntoDays: 1,
    anntoStart: todayStr(),
    anntoEnd: todayStr(),
    anntoAccount: "all",    // all | main | zhilian
    anntoStatuses: ["40"],
    anntoSites: [],
    anntoPlate: "",
    anntoSearch: "",
    anntoTab: "summary",    // summary | detail
    anntoSelected: {},

    // 恒安明细筛选
    hgDays: 1,
    hgStart: todayStr(),
    hgEnd: todayStr(),
    hgBases: ["shandong", "shangyu", "wuhu"],
    hgStages: ["dispatch", "transit", "left"],
    hgSearchPlate: "",
    hgSearchDriver: "",
    hgSearchAddr: "",
    hgSearchNo: "",
    hgTab: "summary",       // summary | composition | customer
    hgSelected: {},

    // 康佳/新飞筛选
    kkDays: 7,
    kkStart: offsetDay(-6),
    kkEnd: todayStr(),
    kkAccount: "all",       // all | konka | xinfei

    // 发送前核对视图
    previewData: null,
    previewRiskConfirmed: false,
    previewPersonal: false,
    previewPersonalTarget: "",

    // 设置子页签
    settingsTab: "accounts", // accounts | init | wecom | rules | schedule
    loginPollTimer: null,
    prevLoginMsg: {},
    busy: {},
  };

  function todayStr() {
    var d = new Date();
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }
  function offsetDay(delta) {
    var d = new Date();
    d.setDate(d.getDate() + delta);
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
  }
  function pad2(n) { return n < 10 ? "0" + n : "" + n; }

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, kind) {
    var wrap = document.getElementById("toastWrap");
    if (!wrap) return;
    var el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 4200);
  }

  function apiGet(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) {
      return r.json().catch(function () { return { ok: false, message: "响应解析失败（HTTP " + r.status + "）" }; });
    });
  }

  function apiPost(url, body) {
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json;charset=UTF-8",
        "X-Console-Request": "1",
      },
      body: JSON.stringify(body || {}),
    }).then(function (r) {
      return r.json().catch(function () { return { ok: false, message: "响应解析失败（HTTP " + r.status + "）" }; });
    });
  }

  function fmtNum(v, digits) {
    var n = Number(v || 0);
    if (!isFinite(n)) return "0";
    return Number(n.toFixed(digits == null ? 2 : digits)).toString();
  }

  // ==================== 数据加载与轮询 ====================
  function refreshAll(silent) {
    return Promise.all([
      apiGet("/api/v2/overview"),
      apiGet("/api/config"),
      apiGet("/api/meta"),
      apiGet("/api/state"),
      apiGet("/api/hengan/state"),
      apiGet("/api/konka/state"),
    ]).then(function (arr) {
      if (arr[0] && arr[0].ok) state.overview = arr[0];
      if (arr[1] && arr[1].ok) state.config = arr[1].config;
      if (arr[2] && arr[2].ok) state.meta = arr[2].meta;
      if (arr[3]) state.anntoState = arr[3];
      if (arr[4]) state.henganState = arr[4];
      if (arr[5]) state.konkaState = arr[5];

      // 账本损坏时默认切到「需核对」并清空勾选
      if (isCorrupt()) {
        state.selectedIds = {};
        state.anntoSelected = {};
        state.hgSelected = {};
        if (state.todoBucket === "ready") state.todoBucket = "review";
      }

      // 默认选中首条车辆便于右侧立刻显示原文
      syncActiveItem();
      renderChrome();
      renderView();
      checkLoginPolling();
      if (!silent) toast("状态已刷新", "ok");
    }).catch(function (err) {
      if (!silent) toast("刷新失败：" + err, "danger");
    });
  }

  function loadRecords() {
    return apiGet("/api/v2/records").then(function (d) {
      if (d && d.ok) state.records = d;
      renderView();
    });
  }

  function loadRules() {
    return apiGet("/api/v2/rules").then(function (d) {
      if (d && d.ok) state.rules = d;
      renderView();
    });
  }

  function isCorrupt() {
    return !!(state.overview && state.overview.ledger && state.overview.ledger.corrupt);
  }

  function checkLoginPolling() {
    var accs = (state.overview && state.overview.accounts) || [];
    var waiting = false;
    accs.forEach(function (a) {
      var k = a.platform + ":" + a.key;
      var prev = state.prevLoginMsg[k] || {};
      if (a.loginState === "waiting") {
        waiting = true;
        if (a.loginMessage && a.loginMessage !== prev.msg) {
          toast(a.name + "：" + a.loginMessage, "warn");
        }
      } else if (prev.state === "waiting" && a.loginState && a.loginState !== "waiting") {
        toast(a.name + "：" + (a.loginMessage || a.loginState), a.loginState === "ok" ? "ok" : "danger");
      }
      state.prevLoginMsg[k] = { state: a.loginState || "", msg: a.loginMessage || "" };
    });
    if (waiting && !state.loginPollTimer) {
      state.loginPollTimer = setTimeout(function () {
        state.loginPollTimer = null;
        apiGet("/api/v2/accounts").then(function (d) {
          if (d && d.ok && state.overview) {
            state.overview.accounts = d.accounts;
            var online = d.accounts.filter(function (x) { return x.status === "online"; }).length;
            state.overview.accountSummary.online = online;
            state.overview.accountSummary.total = d.accounts.length;
            state.overview.accountSummary.issues = d.accounts.filter(function (x) { return x.status !== "online"; });
            renderChrome();
            if (state.view === "settings" && state.settingsTab === "accounts") renderView();
            checkLoginPolling();
          }
        });
      }, 3500);
    }
  }

  // ==================== 侧边栏、顶栏、异常横幅渲染 ====================
  function setNavPill(id, badge) {
    var el = document.getElementById(id);
    if (!el) return;
    if (!badge) {
      el.style.display = "none";
      return;
    }
    el.style.display = "inline-flex";
    el.textContent = badge;
    el.className = "nav-pill " + (badge === "需登录" ? "danger" : "warn");
  }

  function renderChrome() {
    var ov = state.overview;
    if (!ov) return;
    document.getElementById("navVersion").textContent = "v" + (ov.version || "3.79") + " · 统一调度工作台";

    // 侧边栏高亮
    document.querySelectorAll(".nav-item").forEach(function (btn) {
      var v = btn.getAttribute("data-view");
      var active = v === state.view || (state.view === "preview" && v === state.prevView);
      btn.classList.toggle("active", active);
    });

    // 待处理角标
    var c = ov.counts || {};
    var todoN = (c.ready || 0) + (c.review || 0);
    var todoPill = document.getElementById("pillTodoCount");
    todoPill.textContent = String(todoN);
    todoPill.className = "nav-pill " + (c.review > 0 ? "warn" : "count");

    // 账号正常不占字；仅异常时在对应平台右侧显示「需登录」或「快到期」
    var accs = ov.accounts || [];
    function platBadge(p) {
      var list = accs.filter(function (a) { return a.platform === p; });
      if (list.some(function (a) { return a.status === "expired" || a.status === "nologin"; })) return "需登录";
      if (list.some(function (a) { return a.status === "expiring"; })) return "快到期";
      return "";
    }
    setNavPill("pillAnntoStatus", platBadge("annto"));
    setNavPill("pillHenganStatus", platBadge("hengan"));
    setNavPill("pillKonkaStatus", platBadge("konka"));

    var issueCount = accs.filter(function (a) { return a.status !== "online"; }).length;
    setNavPill("pillSettingsStatus", issueCount > 0 ? (issueCount + "待登") : "");

    // 底部测试/正式模式
    var modeBox = document.getElementById("modeBox");
    var modeDot = document.getElementById("modeDot");
    var modeText = document.getElementById("modeText");
    if (ov.testMode) {
      modeBox.className = "mode-box test";
      modeDot.className = "dot warn";
      modeText.textContent = "测试模式 · 不发真实群";
    } else {
      modeBox.className = "mode-box live";
      modeDot.className = "dot ok";
      modeText.textContent = "正式模式 · 允许发送";
    }

    // 账本异常红字横幅
    var cb = document.getElementById("corruptBanner");
    if (ov.ledger && ov.ledger.corrupt) {
      cb.classList.remove("hidden");
      document.getElementById("corruptReason").textContent =
        (ov.ledger.reason || "历史文件不可读") + "。手动发送、定时推送和群口令已全部停发；分不清发没发的车已放入「需核对」并禁用勾选。";
    } else {
      cb.classList.add("hidden");
    }

    // 顶栏标题
    var titles = {
      todo: ["待处理", "先看哪些车能发、哪些需核对、哪些在等待，核对原文后再发"],
      preview: ["发送前核对", "按目标企微群核对每一条消息原文，重发与扣留车已标红提醒"],
      annto: ["安得明细", "青佳 / 智链双账号合并视图 · 保留服务平台、CP 与在途车牌口径"],
      hengan: ["恒安明细", "山东 / 上虞 / 芜湖三基地 · 实装量为主、保留开单差异对比"],
      konka: ["康佳 / 新飞", "同创 TMS 双账号独立只读展示（各自合计，不混表，不发企微群）"],
      records: ["记录与 Excel", "本地归档 Excel 一键打开 · 发送审计与超时结果不明处置"],
      settings: ["设置", "7 个平台账号登录管理 · 切换初始化 · 企微与分群 · 仓库简称规则"],
    };
    var pair = titles[state.view] || titles.todo;
    document.getElementById("pageTitle").textContent = pair[0];
    document.getElementById("pageSub").textContent = pair[1];

    // 顶栏账号健康灯
    var s = ov.accountSummary || { online: 0, total: 7, issues: [] };
    var dotAcc = document.getElementById("dotAccounts");
    var txtAcc = document.getElementById("txtAccounts");
    if (s.online === s.total && s.total > 0) {
      dotAcc.className = "dot ok";
      txtAcc.textContent = "账号 " + s.online + "/" + s.total + " 正常";
    } else {
      dotAcc.className = s.needLogin > 0 ? "dot danger" : "dot warn";
      txtAcc.textContent = "账号 " + s.online + "/" + s.total + " 正常 · " + (s.total - s.online) + " 项需处理";
    }

    // 顶栏企微灯
    var ws = (ov.wecom && ov.wecom.service) || {};
    var dotW = document.getElementById("dotWecom");
    var txtW = document.getElementById("txtWecom");
    if (ov.testMode) {
      dotW.className = "dot warn";
      txtW.textContent = "企微已锁（测试模式）";
    } else if (ws.state === "connected") {
      dotW.className = "dot ok";
      txtW.textContent = "企微长连接在线";
    } else {
      dotW.className = "dot danger";
      txtW.textContent = "企微未连接";
    }

    // 数据不完整提醒条（修复诊断 Bug #3：副账号失效绝不静默）
    var incStrip = document.getElementById("incompleteStrip");
    var pm = ov.platformMeta || {};
    var incMsgs = [];
    if (pm.annto && pm.annto.dataComplete === false && (pm.annto.accountErrors || []).length) {
      incMsgs.push("安得数据不完整：" + pm.annto.accountErrors.join("；"));
    }
    if (pm.hengan && pm.hengan.dataComplete === false && (pm.hengan.errors || []).length) {
      incMsgs.push("恒安部分基地查询失败：" + pm.hengan.errors.join("；"));
    }
    if (pm.konka && pm.konka.dataComplete === false) {
      var kErrs = (pm.konka.results || []).filter(function (x) { return !x.ok; }).map(function (x) { return x.name + "：" + x.message; });
      if (kErrs.length) incMsgs.push("康佳/新飞数据不完整：" + kErrs.join("；"));
    }
    if (incMsgs.length) {
      incStrip.classList.remove("hidden");
      document.getElementById("incompleteText").textContent = incMsgs.join("  |  ");
    } else {
      incStrip.classList.add("hidden");
    }

    // 后台定时更新提醒条
    var bgStrip = document.getElementById("bgUpdateStrip");
    if (pm.annto && pm.annto.hasBackgroundUpdate) {
      bgStrip.classList.remove("hidden");
    } else {
      bgStrip.classList.add("hidden");
    }
  }

  // ==================== 过滤与选中助手（防搜索隐藏行误发） ====================
  function visibleTodoItems() {
    var items = (state.overview && state.overview.items) || [];
    var q = state.todoSearch.trim().toLowerCase();
    return items.filter(function (it) {
      if (it.bucket !== state.todoBucket) return false;
      if (state.todoPlatform !== "all" && it.platform !== state.todoPlatform) return false;
      if (q) {
        var hay = [it.plate, it.inTransitPlate, it.driver, it.site, it.destination, it.orderNo, it.address, it.accountName].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
  }

  function syncActiveItem() {
    var list = visibleTodoItems();
    if (!list.length) {
      state.activeItemId = "";
      return;
    }
    var exists = list.some(function (x) { return x.id === state.activeItemId; });
    if (!exists) state.activeItemId = list[0].id;
  }

  // ==================== 主视图分发 ====================
  function renderView() {
    var root = document.getElementById("pageContent");
    if (!root) return;
    if (state.view === "todo") renderTodo(root);
    else if (state.view === "preview") renderPreview(root);
    else if (state.view === "annto") renderAnnto(root);
    else if (state.view === "hengan") renderHengan(root);
    else if (state.view === "konka") renderKonka(root);
    else if (state.view === "records") renderRecords(root);
    else if (state.view === "settings") renderSettings(root);
    renderActionDock();
  }

  // ==================== 屏 1 / 2：待处理 & 需核对 ====================
  function renderTodo(root) {
    var ov = state.overview;
    if (!ov) {
      root.innerHTML = '<div class="empty-state"><h3>正在加载工作台数据…</h3></div>';
      return;
    }
    var c = ov.counts || {};
    var list = visibleTodoItems();
    syncActiveItem();
    var activeItem = list.find(function (x) { return x.id === state.activeItemId; }) || null;
    var corrupt = isCorrupt();

    // 仅统计当前可见且可发的选中状态
    var sendableVisible = list.filter(function (x) { return x.canSend && !corrupt; });
    var allChecked = sendableVisible.length > 0 && sendableVisible.every(function (x) { return !!state.selectedIds[x.id]; });

    var html = [];
    // 四张按要做的事分组的大卡片
    html.push('<div class="bucket-grid">');
    var buckets = [
      { k: "ready", title: "可发送", num: c.ready || 0, sub: "已就绪的新车，核对后直接发" },
      { k: "review", title: "需核对", num: c.review || 0, sub: "改牌待补发 · 超时不明 · 简称兜底 · 康佳" },
      { k: "waiting", title: "等待中", num: c.waiting || 0, sub: "未齐套扣留 · 未实际发车 · 未到点" },
      { k: "sent", title: "已发送", num: c.sent || 0, sub: "已发出记录（如需补发可点选）" },
    ];
    buckets.forEach(function (b) {
      html.push('<button class="bucket-card ' + b.k + (state.todoBucket === b.k ? " active" : "") + '" data-bucket="' + b.k + '">'
        + '<div class="bucket-top"><span>' + b.title + '</span>'
        + (b.k === "review" && b.num > 0 ? '<span class="badge warn">重点关注</span>' : '')
        + '</div>'
        + '<div class="bucket-num">' + b.num + ' <span style="font-size:13px;font-weight:500;color:var(--muted)">车</span></div>'
        + '<div class="bucket-sub">' + b.sub + '</div>'
        + '</button>');
    });
    html.push('</div>');

    // 主体左右分栏
    html.push('<div class="split-board">');

    // 左列：筛选 + 车辆列表
    html.push('<div class="card">');
    html.push('<div class="filter-bar">');
    html.push('<div class="chip-group">');
    [["all", "全部"], ["annto", "安得"], ["hengan", "恒安"], ["konka", "康佳/新飞"]].forEach(function (p) {
      html.push('<button class="chip-btn' + (state.todoPlatform === p[0] ? " active" : "") + '" data-todo-plat="' + p[0] + '">' + p[1] + '</button>');
    });
    html.push('</div>');
    html.push('<input class="input" id="todoSearchInput" style="flex:1;min-width:170px" placeholder="搜索车牌 / 司机 / 去向 / 单号（隐藏行不进全选）" value="' + esc(state.todoSearch) + '">');
    if (state.todoBucket === "ready" && sendableVisible.length && !corrupt) {
      html.push('<button class="btn sm" id="btnSelectVisible">全选当前 ' + sendableVisible.length + ' 车</button>');
    }
    html.push('<button class="btn sm" id="btnClearTodoSel">清空勾选</button>');
    html.push('</div>');

    if (!list.length) {
      html.push('<div class="empty-state"><h3>当前分组暂无车辆</h3>'
        + '<p>可以在左侧「安得明细 / 恒安明细 / 康佳·新飞」发起查询，或切换上方状态卡片查看。</p></div>');
    } else {
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr>');
      html.push('<th style="width:36px"><input type="checkbox" id="chkTodoAll" ' + (allChecked ? "checked" : "") + (corrupt || !sendableVisible.length ? " disabled" : "") + '></th>');
      html.push('<th>平台</th><th>车牌 / 司机</th><th>去向</th><th>方数 / 台数</th><th>状态</th><th style="width:92px">操作</th>');
      html.push('</tr></thead><tbody>');
      list.forEach(function (it) {
        var checked = !!state.selectedIds[it.id] && it.canSend && !corrupt;
        var isAct = activeItem && activeItem.id === it.id;
        var risk = it.isUncertain || it.isHeld || it.isRepost || corrupt;
        var rowCls = (isAct ? "selected-row " : "") + (risk ? "risk-row" : "");
        var stCls = it.bucket === "ready" ? "ok" : (it.bucket === "sent" ? "neutral" : (it.isUncertain || it.isHeld ? "danger" : "warn"));
        html.push('<tr class="' + rowCls + '" data-item-id="' + esc(it.id) + '">');
        html.push('<td><input type="checkbox" class="chk-todo-row" data-item-id="' + esc(it.id) + '" '
          + (checked ? "checked " : "") + ((!it.canSend || corrupt) ? "disabled" : "") + '></td>');
        html.push('<td><span class="badge ' + esc(it.platform) + '">' + esc(it.platformLabel) + '</span>'
          + '<span class="muted-small">' + esc(it.accountName) + '</span></td>');
        html.push('<td><strong>' + esc(it.plate || "-") + '</strong> · ' + esc(it.driver || "-")
          + '<span class="muted-small">' + esc(it.time || "-") + '</span></td>');
        html.push('<td>' + esc(it.destination || "-")
          + (it.edited ? ' <span class="badge warn">已微调</span>' : '')
          + '<span class="muted-small">' + esc(it.site || "") + '</span></td>');
        html.push('<td><strong>' + fmtNum(it.volume, 2) + '方</strong><span class="muted-small">' + fmtNum(it.qty, 0) + '台 · ' + fmtNum(it.gross, 2) + '吨</span></td>');
        html.push('<td><span class="badge ' + stCls + '">' + esc(it.statusTag) + '</span>'
          + (it.heldReason ? '<span class="diff-small">' + esc(it.heldReason).slice(0, 26) + '</span>' : '') + '</td>');
        html.push('<td>');
        if (it.platform === "annto" && it.isHeld && !corrupt) {
          html.push('<button class="btn sm warn btn-early-send" data-item-id="' + esc(it.id) + '" title="不等未齐套单据，进入核对页二次确认后提前发">提前发</button>');
        } else if (it.platform === "konka") {
          html.push('<span class="muted-small">仅展示</span>');
        } else {
          html.push('<button class="btn sm btn-inspect-row" data-item-id="' + esc(it.id) + '">核对</button>');
        }
        html.push('</td></tr>');
      });
      html.push('</tbody></table></div>');
    }
    html.push('</div>');

    // 右列：所见即所得群消息原文（支持临时手改） + 「为什么这样算」
    html.push('<div class="card inspector-card">');
    if (!activeItem) {
      html.push('<div class="card-head"><h2>群消息原文与规则解释</h2></div>'
        + '<div class="empty-state"><p>点击左侧任意一辆车，在这里核对发群原文、微调文字和计算依据。</p></div>');
    } else {
      var curText = state.editedTexts[activeItem.id] != null ? state.editedTexts[activeItem.id] : (activeItem.messageText || "");
      var isEdited = state.editedTexts[activeItem.id] != null && state.editedTexts[activeItem.id] !== (activeItem.messageText || "");
      html.push('<div class="card-head"><div><h2>' + esc(activeItem.plate || "车辆") + ' · ' + esc(activeItem.driver || "") + '</h2>'
        + '<span class="muted-small">目标群：' + esc(activeItem.targetGroup)
        + (activeItem.routeWarn ? '（' + esc(activeItem.routeWarn) + '）' : '') + '</span></div>'
        + '<div style="display:flex;gap:6px">'
        + (isEdited ? '<button class="btn sm" id="btnResetMsg">恢复默认</button>' : '')
        + '<button class="btn sm" id="btnCopyMsg">复制原文</button>'
        + '</div></div>');

      html.push('<div class="card-body">');
      if (activeItem.isUncertain) {
        html.push('<div class="notice-strip danger" style="margin:0 0 10px">'
          + '<span><strong>上次发送超时，结果不明</strong>：请先去企微群看有没有发出，再选下面一项：</span>'
          + '<div style="display:flex;gap:6px">'
          + '<button class="btn sm primary btn-resolve-unc" data-act="mark_sent" data-plat="' + esc(activeItem.platform) + '" data-key="' + esc(activeItem.key) + '">群里已收到（标已发）</button>'
          + '<button class="btn sm warn btn-resolve-unc" data-act="allow_retry" data-plat="' + esc(activeItem.platform) + '" data-key="' + esc(activeItem.key) + '">群里没收到（允许重发）</button>'
          + '</div></div>');
      }
      html.push('<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">'
        + '<span style="font-size:12.5px;font-weight:600;color:var(--ink-2)">群消息原文（可直接微调后再发）'
        + (isEdited ? ' <span class="badge warn">已手动修改</span>' : '') + '</span>'
        + '<span style="font-size:11.5px;color:var(--muted)">企微发群已开启手机端防吞换行</span></div>');
      html.push('<textarea class="msg-editor" id="inspectorMsgEditor" ' + (activeItem.platform === "konka" ? "readonly" : "") + '>' + esc(curText) + '</textarea>');

      if (activeItem.platform === "annto" && activeItem.isHeld && !corrupt) {
        html.push('<div style="margin-top:10px;display:flex;align-items:center;justify-content:space-between;padding:9px 11px;border-radius:9px;background:var(--warn-bg);border:1px solid #f7d9a7">'
          + '<span style="font-size:12.5px;color:#8c4d03"><strong>该车尚未齐套：</strong>' + esc(activeItem.heldReason || "仍有未装车单据") + '</span>'
          + '<button class="btn sm warn btn-early-send" data-item-id="' + esc(activeItem.id) + '">不等了，提前发</button></div>');
      }

      html.push('<div class="explain-box"><div class="explain-title">为什么这样算</div>');
      (activeItem.explain || []).forEach(function (ex) {
        html.push('<div class="explain-row"><div class="explain-k">' + esc(ex.title) + '</div><div class="explain-v">' + esc(ex.detail) + '</div></div>');
      });
      html.push('</div>');
      html.push('</div>');
    }
    html.push('</div>');
    html.push('</div>');

    root.innerHTML = html.join("");
    bindTodoEvents(activeItem);
  }

  function bindTodoEvents(activeItem) {
    document.querySelectorAll("[data-bucket]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.todoBucket = btn.getAttribute("data-bucket");
        syncActiveItem();
        renderView();
      });
    });
    document.querySelectorAll("[data-todo-plat]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.todoPlatform = btn.getAttribute("data-todo-plat");
        syncActiveItem();
        renderView();
      });
    });
    var si = document.getElementById("todoSearchInput");
    if (si) {
      si.addEventListener("input", function () {
        state.todoSearch = si.value;
        syncActiveItem();
        renderView();
        var el = document.getElementById("todoSearchInput");
        if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
      });
    }
    var chkAll = document.getElementById("chkTodoAll");
    if (chkAll) {
      chkAll.addEventListener("change", function () {
        var vis = visibleTodoItems().filter(function (x) { return x.canSend && !isCorrupt(); });
        vis.forEach(function (x) {
          if (chkAll.checked) state.selectedIds[x.id] = true;
          else delete state.selectedIds[x.id];
        });
        renderView();
      });
    }
    var btnSelVis = document.getElementById("btnSelectVisible");
    if (btnSelVis) {
      btnSelVis.addEventListener("click", function () {
        visibleTodoItems().filter(function (x) { return x.canSend && !isCorrupt(); }).forEach(function (x) {
          state.selectedIds[x.id] = true;
        });
        renderView();
      });
    }
    var btnClr = document.getElementById("btnClearTodoSel");
    if (btnClr) {
      btnClr.addEventListener("click", function () {
        state.selectedIds = {};
        renderView();
      });
    }
    document.querySelectorAll(".chk-todo-row").forEach(function (chk) {
      chk.addEventListener("click", function (e) { e.stopPropagation(); });
      chk.addEventListener("change", function () {
        var id = chk.getAttribute("data-item-id");
        if (chk.checked) state.selectedIds[id] = true;
        else delete state.selectedIds[id];
        renderActionDock();
      });
    });
    document.querySelectorAll("tr[data-item-id]").forEach(function (tr) {
      tr.addEventListener("click", function () {
        state.activeItemId = tr.getAttribute("data-item-id");
        renderView();
      });
    });
    document.querySelectorAll(".btn-inspect-row").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        state.activeItemId = btn.getAttribute("data-item-id");
        renderView();
      });
    });
    document.querySelectorAll(".btn-early-send").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        var id = btn.getAttribute("data-item-id");
        var it = ((state.overview && state.overview.items) || []).find(function (x) { return x.id === id; });
        if (it) openSendPreview([{ platform: it.platform, key: it.key }]);
      });
    });
    document.querySelectorAll(".btn-resolve-unc").forEach(function (btn) {
      btn.addEventListener("click", function () {
        apiPost("/api/v2/ledger/resolve-uncertain", {
          action: btn.getAttribute("data-act"),
          platform: btn.getAttribute("data-plat"),
          key: btn.getAttribute("data-key"),
        }).then(function (d) {
          toast(d.message || "已处理", d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    });
    var ed = document.getElementById("inspectorMsgEditor");
    if (ed && activeItem) {
      ed.addEventListener("input", function () {
        state.editedTexts[activeItem.id] = ed.value;
      });
    }
    var rst = document.getElementById("btnResetMsg");
    if (rst && activeItem) {
      rst.addEventListener("click", function () {
        delete state.editedTexts[activeItem.id];
        renderView();
      });
    }
    var cp = document.getElementById("btnCopyMsg");
    if (cp && activeItem) {
      cp.addEventListener("click", function () {
        var txt = state.editedTexts[activeItem.id] != null ? state.editedTexts[activeItem.id] : (activeItem.messageText || "");
        navigator.clipboard && navigator.clipboard.writeText(txt).then(function () { toast("已复制群消息原文", "ok"); });
      });
    }
  }

  // ==================== 底部吸底操作栏（强制走「发送前核对」） ====================
  function currentCheckedForDock() {
    if (isCorrupt()) return [];
    if (state.view === "todo") {
      // 关键防误发：仅提交当前可见且勾选的车辆，隐藏行绝不混入
      return visibleTodoItems().filter(function (x) { return x.canSend && !!state.selectedIds[x.id]; });
    }
    if (state.view === "annto") {
      var rows = filteredAnntoRows();
      return rows.filter(function (r) { return !!state.anntoSelected[r._key]; }).map(function (r) {
        return {
          id: "annto::" + r._key, platform: "annto", key: r._key,
          isResend: !!r._sent, isHeld: !!r._held, isUncertain: !!r._sendUncertain,
          targetGroup: r._targetGroup || "安得分群",
        };
      });
    }
    if (state.view === "hengan") {
      var hrows = filteredHenganRows();
      return hrows.filter(function (r) { return r._sendable && !!state.hgSelected[r._key]; }).map(function (r) {
        return {
          id: "hengan::" + r._key, platform: "hengan", key: r._key,
          isResend: !!r._sent, isHeld: !!r._held, isUncertain: false,
          targetGroup: "恒安测试",
        };
      });
    }
    return [];
  }

  function renderActionDock() {
    var dock = document.getElementById("actionDock");
    if (!dock) return;
    if (state.view !== "todo" && state.view !== "annto" && state.view !== "hengan") {
      dock.classList.add("hidden");
      return;
    }
    var chosen = currentCheckedForDock();
    if (!chosen.length) {
      dock.classList.add("hidden");
      return;
    }
    dock.classList.remove("hidden");
    var groups = {};
    var resend = 0, held = 0;
    chosen.forEach(function (x) {
      groups[x.targetGroup || "默认群"] = true;
      if (x.isResend) resend++;
      if (x.isHeld) held++;
    });
    var sumHtml = '<span>已选 <strong>' + chosen.length + '</strong> 车</span>'
      + '<span>将发到 <strong>' + Object.keys(groups).length + '</strong> 个群</span>'
      + (resend ? '<span class="badge danger">含重发 ' + resend + ' 车</span>' : '<span>重发 0 车</span>')
      + (held ? '<span class="badge warn">含未齐套提前发 ' + held + ' 车</span>' : '');
    document.getElementById("dockSummary").innerHTML = sumHtml;
    document.getElementById("dockActions").innerHTML =
      '<button class="btn" id="btnDockPersonal">核对并发个人</button>'
      + '<button class="btn primary" id="btnDockPreview">核对并发送 →</button>';

    document.getElementById("btnDockPreview").addEventListener("click", function () {
      openSendPreview(chosen.map(function (x) { return { platform: x.platform, key: x.key }; }), false);
    });
    document.getElementById("btnDockPersonal").addEventListener("click", function () {
      openSendPreview(chosen.map(function (x) { return { platform: x.platform, key: x.key }; }), true);
    });
  }

  function openSendPreview(items, personalMode) {
    if (!items || !items.length) return;
    apiPost("/api/v2/send-preview", { items: items, customMessages: state.editedTexts }).then(function (d) {
      if (!d.ok) {
        toast(d.message || "无法生成发送核对清单", "danger");
        return;
      }
      state.prevView = state.view === "preview" ? state.prevView : state.view;
      state.previewData = d;
      state.previewRiskConfirmed = false;
      state.previewPersonal = !!personalMode;
      var pts = (state.overview && state.overview.wecom && state.overview.wecom.personalTargets) || [];
      if (!state.previewPersonalTarget && pts.length) state.previewPersonalTarget = pts[0].id || "";
      state.view = "preview";
      renderChrome();
      renderView();
    });
  }

  // ==================== 屏 3：发送前核对（按目标群分组） ====================
  function renderPreview(root) {
    var pv = state.previewData;
    if (!pv) {
      state.view = "todo";
      renderChrome();
      renderView();
      return;
    }
    var sum = pv.summary || {};
    var hasRisk = (sum.resendCount || 0) > 0 || (sum.heldCount || 0) > 0 || (sum.uncertainCount || 0) > 0;
    var pts = (state.overview && state.overview.wecom && state.overview.wecom.personalTargets) || [];
    var html = [];

    html.push('<div class="card" style="margin-bottom:14px"><div class="card-body" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">');
    html.push('<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">'
      + '<button class="btn" id="btnBackFromPreview">← 返回修改勾选</button>'
      + '<strong>共 ' + (sum.totalMessages || 0) + ' 条消息 · 发往 ' + (sum.groupCount || 0) + ' 个目标群</strong>'
      + (sum.resendCount ? '<span class="badge danger">重发 ' + sum.resendCount + ' 条</span>' : '')
      + (sum.heldCount ? '<span class="badge danger">未齐套提前发 ' + sum.heldCount + ' 条</span>' : '')
      + (sum.uncertainCount ? '<span class="badge danger">超时不明 ' + sum.uncertainCount + ' 条</span>' : '')
      + (pv.testMode ? '<span class="badge warn">测试模式：真实企微发送已锁定</span>' : '')
      + '</div>');

    html.push('<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">');
    html.push('<label style="font-size:13px;display:inline-flex;align-items:center;gap:5px">'
      + '<input type="checkbox" id="chkPreviewPersonal" ' + (state.previewPersonal ? "checked" : "") + '> 改为发给个人（不改已发记录、不存 Excel）</label>');
    if (state.previewPersonal) {
      if (pts.length) {
        html.push('<select class="select" id="selPersonalTarget">');
        pts.forEach(function (t) {
          html.push('<option value="' + esc(t.id) + '" ' + (state.previewPersonalTarget === t.id ? "selected" : "") + '>' + esc(t.label || t.id) + '</option>');
        });
        html.push('</select>');
      } else {
        html.push('<input class="input" id="inpPersonalTarget" placeholder="输入企微 userid" value="' + esc(state.previewPersonalTarget) + '">');
      }
    }
    html.push('</div></div></div>');

    if (hasRisk) {
      html.push('<div class="notice-strip danger" style="margin:0 0 14px">'
        + '<label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-weight:600">'
        + '<input type="checkbox" id="chkRiskConfirm" ' + (state.previewRiskConfirmed ? "checked" : "") + '>'
        + ' 我已核对下方标红的重发 / 未齐套提前发 / 超时不明车辆，确认仍然发出</label></div>');
    }

    (pv.groups || []).forEach(function (g, gi) {
      html.push('<div class="preview-group">');
      html.push('<div class="preview-group-head">'
        + '<div><strong>目标群：' + esc(g.groupName) + '</strong> <span class="badge neutral">' + g.cards.length + ' 条</span>'
        + (g.routeWarn ? ' <span class="badge warn">' + esc(g.routeWarn) + '</span>' : '') + '</div>'
        + '<span class="muted-small">' + (g.chatId ? ("已绑定 " + esc(g.chatId.slice(-8))) : "未绑定 ChatID（正式发送会被拦截防发错群）") + '</span>'
        + '</div>');
      html.push('<div class="preview-cards">');
      (g.cards || []).forEach(function (card, ci) {
        var risk = card.isResend || card.isHeld || card.isUncertain;
        html.push('<div class="preview-msg-card' + (risk ? " risk" : "") + '">');
        html.push('<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap">'
          + '<div><span class="badge ' + esc(card.platform) + '">' + esc(card.platformLabel) + '</span> '
          + '<strong>' + esc(card.plate) + '</strong> · ' + esc(card.driver) + '</div>'
          + '<div style="display:flex;gap:4px;align-items:center">'
          + (card.isResend ? '<span class="badge danger">重发</span>' : '')
          + (card.isHeld ? '<span class="badge danger">未齐套提前发</span>' : '')
          + (card.isUncertain ? '<span class="badge danger">结果不明</span>' : '')
          + '<button class="btn sm btn-drop-card" data-gi="' + gi + '" data-ci="' + ci + '">移除</button>'
          + '</div></div>');
        if (card.heldReason) {
          html.push('<div style="font-size:12px;color:var(--danger)">扣留原因：' + esc(card.heldReason) + '</div>');
        }
        html.push('<textarea class="pv-card-text" data-gi="' + gi + '" data-ci="' + ci + '">' + esc(card.text) + '</textarea>');
        html.push('</div>');
      });
      html.push('</div></div>');
    });

    html.push('<div style="display:flex;justify-content:flex-end;gap:10px;margin-top:16px">'
      + '<button class="btn" id="btnCancelPreview2">返回</button>'
      + '<button class="btn ' + (hasRisk ? "danger" : "primary") + '" id="btnConfirmSend" '
      + ((hasRisk && !state.previewRiskConfirmed) ? "disabled" : "") + '>'
      + (state.previewPersonal ? "确认发送到个人" : "确认发送到企微群") + '</button></div>');

    root.innerHTML = html.join("");

    document.getElementById("btnBackFromPreview").addEventListener("click", backFromPreview);
    document.getElementById("btnCancelPreview2").addEventListener("click", backFromPreview);
    document.getElementById("chkPreviewPersonal").addEventListener("change", function (e) {
      state.previewPersonal = e.target.checked;
      renderView();
    });
    var selP = document.getElementById("selPersonalTarget");
    if (selP) selP.addEventListener("change", function () { state.previewPersonalTarget = selP.value; });
    var inpP = document.getElementById("inpPersonalTarget");
    if (inpP) inpP.addEventListener("input", function () { state.previewPersonalTarget = inpP.value; });
    var chkR = document.getElementById("chkRiskConfirm");
    if (chkR) {
      chkR.addEventListener("change", function () {
        state.previewRiskConfirmed = chkR.checked;
        document.getElementById("btnConfirmSend").disabled = hasRisk && !state.previewRiskConfirmed;
      });
    }
    document.querySelectorAll(".pv-card-text").forEach(function (ta) {
      ta.addEventListener("input", function () {
        var g = pv.groups[Number(ta.getAttribute("data-gi"))];
        var c = g && g.cards[Number(ta.getAttribute("data-ci"))];
        if (c) {
          c.text = ta.value;
          state.editedTexts[c.id] = ta.value;
        }
      });
    });
    document.querySelectorAll(".btn-drop-card").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var gi = Number(btn.getAttribute("data-gi"));
        var ci = Number(btn.getAttribute("data-ci"));
        pv.groups[gi].cards.splice(ci, 1);
        pv.groups = pv.groups.filter(function (g) { return g.cards.length > 0; });
        if (!pv.groups.length) {
          backFromPreview();
          return;
        }
        renderView();
      });
    });
    document.getElementById("btnConfirmSend").addEventListener("click", function () {
      var sendItems = [];
      (pv.groups || []).forEach(function (g) {
        (g.cards || []).forEach(function (c) {
          sendItems.push({ platform: c.platform, keys: c.keys, primaryKey: c.primaryKey, text: c.text });
        });
      });
      var btn = document.getElementById("btnConfirmSend");
      btn.disabled = true;
      btn.textContent = "发送中…";
      apiPost("/api/v2/send-confirm", {
        items: sendItems,
        personal: state.previewPersonal,
        personalTarget: state.previewPersonalTarget,
      }).then(function (d) {
        toast(d.message || (d.ok ? "发送完成" : "发送未完成"), d.ok ? "ok" : "danger");
        if (d.ok) {
          state.selectedIds = {};
          state.anntoSelected = {};
          state.hgSelected = {};
          backFromPreview();
        } else {
          btn.disabled = false;
          btn.textContent = state.previewPersonal ? "确认发送到个人" : "确认发送到企微群";
        }
        refreshAll(true);
      });
    });
  }

  function backFromPreview() {
    state.view = state.prevView || "todo";
    renderChrome();
    renderView();
  }

  // ==================== 屏 4：安得明细（含青佳/智链账号列） ====================
  function filteredAnntoRows() {
    var st = state.anntoState || {};
    var rows = st.summaryRows || [];
    var q = state.anntoSearch.trim().toLowerCase();
    return rows.filter(function (r) {
      var aid = r._accountId || "main";
      if (state.anntoAccount !== "all" && aid !== state.anntoAccount) return false;
      if (q) {
        var hay = [r["车牌号"], r._ocrPlate, r["司机名字"], r["服务平台"], r["cp单号"], r["收货地址"], r._accountName].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    });
  }

  function renderAnnto(root) {
    var st = state.anntoState || {};
    var rows = filteredAnntoRows();
    var detRows = (st.detailRows || []).filter(function (r) {
      var aid = r._accountId || "main";
      if (state.anntoAccount !== "all" && aid !== state.anntoAccount) return false;
      var q = state.anntoSearch.trim().toLowerCase();
      if (q && [r["车牌号"], r["司机名字"], r["服务平台"], r["cp单号"], r["收货地址"]].join(" ").toLowerCase().indexOf(q) < 0) return false;
      return true;
    });
    var sites = ((state.meta && state.meta.sites) || []).map(function (s) { return typeof s === "string" ? s : (s.name || ""); }).filter(Boolean);
    var corrupt = isCorrupt();

    var html = [];
    html.push('<div class="card" style="margin-bottom:14px"><div class="card-body" style="display:flex;flex-direction:column;gap:10px">');
    // 第一行：账号切换（全部 / 青佳 / 智链） + 快捷日期 + 起止日期 + 查询
    html.push('<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">');
    html.push('<div class="chip-group">');
    [["all", "全部账号"], ["main", "青佳"], ["zhilian", "智链"]].forEach(function (a) {
      html.push('<button class="chip-btn' + (state.anntoAccount === a[0] ? " active" : "") + '" data-an-acc="' + a[0] + '">' + a[1] + '</button>');
    });
    html.push('</div>');
    html.push('<div class="chip-group">');
    [1, 3, 7, 15, 30, 60, 90, 120].forEach(function (d) {
      html.push('<button class="chip-btn' + (state.anntoDays === d ? " active" : "") + '" data-an-days="' + d + '">' + (d === 1 ? "当日" : d + "天") + '</button>');
    });
    html.push('</div>');
    html.push('<input type="date" class="input" id="anStart" value="' + esc(state.anntoStart) + '">');
    html.push('<span>至</span>');
    html.push('<input type="date" class="input" id="anEnd" value="' + esc(state.anntoEnd) + '">');
    html.push('<button class="btn primary" id="btnAnntoQuery" ' + (state.busy.annto ? "disabled" : "") + '>' + (state.busy.annto ? "查询中…" : "查询安得") + '</button>');
    html.push('</div>');

    // 第二行：状态 + 车牌精确筛 + 关键词搜索
    html.push('<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">');
    [["10", "待到车"], ["20", "待装车"], ["40", "在途"], ["50", "抵达"], ["60", "待签收"], ["100", "完成"]].forEach(function (p) {
      var on = state.anntoStatuses.indexOf(p[0]) >= 0;
      html.push('<button class="btn sm' + (on ? " primary" : "") + '" data-an-st="' + p[0] + '">' + p[1] + '</button>');
    });
    html.push('<input class="input" id="anPlate" style="width:170px" placeholder="完整车牌精确筛选" value="' + esc(state.anntoPlate) + '">');
    html.push('<input class="input" id="anSearch" style="flex:1;min-width:160px" placeholder="搜索当前结果（车牌/司机/平台/CP/地址）" value="' + esc(state.anntoSearch) + '">');
    html.push('</div>');
    if (sites.length) {
      html.push('<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap"><span class="muted-small" style="display:inline">服务平台：</span>');
      sites.forEach(function (s) {
        var on = state.anntoSites.indexOf(s) >= 0;
        html.push('<button class="btn sm' + (on ? " primary" : "") + '" data-an-site="' + esc(s) + '">' + esc(s) + '</button>');
      });
      if (state.anntoSites.length) html.push('<button class="btn sm" id="btnClearAnSites">全选平台</button>');
      html.push('</div>');
    }
    html.push('</div></div>');

    // 数据主表卡片
    html.push('<div class="card">');
    html.push('<div class="card-head">');
    html.push('<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">'
      + '<div class="chip-group">'
      + '<button class="chip-btn' + (state.anntoTab === "summary" ? " active" : "") + '" data-an-tab="summary">按车汇总（' + rows.length + '）</button>'
      + '<button class="chip-btn' + (state.anntoTab === "detail" ? " active" : "") + '" data-an-tab="detail">按车明细（' + detRows.length + '）</button>'
      + '</div>'
      + (st.exportedAt ? '<span class="muted-small" style="display:inline">上次查询：' + esc(st.exportedAt) + '</span>' : '')
      + '</div>');
    html.push('<div style="display:flex;gap:6px;align-items:center">'
      + '<button class="btn sm" id="btnAnSelUnsent">仅选未发送</button>'
      + '<button class="btn sm" id="btnAnClearSel">清空勾选</button>'
      + '</div></div>');

    if (state.anntoTab === "summary") {
      if (!rows.length) {
        html.push('<div class="empty-state"><h3>暂无安得数据</h3><p>点击上方「查询安得」获取最新派车单（如账号未登录请先到「设置 → 账号」登录青佳/智链）。</p></div>');
      } else {
        var allChk = rows.length > 0 && rows.every(function (r) { return !!state.anntoSelected[r._key]; });
        html.push('<div class="table-wrap"><table class="data-table"><thead><tr>');
        html.push('<th class="sticky-left" style="width:128px"><input type="checkbox" id="chkAnAll" ' + (allChk ? "checked" : "") + (corrupt ? " disabled" : "") + '> 车牌</th>');
        html.push('<th>账号</th><th>状态</th><th>确认时间</th><th>服务平台</th><th>司机</th><th>台数</th><th>体积(方)</th><th>毛重(吨)</th><th>CP 单号</th><th>收货地址</th>');
        html.push('<th class="sticky-right">操作</th></tr></thead><tbody>');
        rows.forEach(function (r) {
          var accName = r._accountName || (r._accountId === "zhilian" ? "智链" : "青佳");
          var badge = r._sendUncertain ? '<span class="badge danger">超时不明</span>'
            : (r._repost && r._repost.length ? '<span class="badge warn">待补发</span>'
              : (r._sent ? '<span class="badge ok">已发送</span>'
                : (r._held ? '<span class="badge danger">扣留</span>' : '<span class="badge neutral">未发送</span>')));
          var chk = !!state.anntoSelected[r._key] && !corrupt;
          html.push('<tr class="' + (r._held || r._sendUncertain ? "risk-row" : "") + '">');
          html.push('<td class="sticky-left"><label style="display:inline-flex;align-items:center;gap:6px">'
            + '<input type="checkbox" class="chk-an-row" data-k="' + esc(r._key) + '" ' + (chk ? "checked" : "") + (corrupt ? " disabled" : "") + '>'
            + '<strong>' + esc(r._ocrPlate || r["车牌号"] || "-") + '</strong></label>'
            + (r._ocrPlate && r._ocrPlate !== r["车牌号"] ? '<span class="muted-small">在途：' + esc(r["车牌号"]) + '</span>' : '') + '</td>');
          html.push('<td><span class="badge annto">' + esc(accName) + '</span></td>');
          html.push('<td>' + badge + (r._heldReason ? '<span class="diff-small">' + esc(r._heldReason).slice(0, 18) + '</span>' : '') + '</td>');
          html.push('<td class="mono">' + esc(r["日期"] || "-") + '</td>');
          html.push('<td>' + esc(r["服务平台"] || "-") + '</td>');
          html.push('<td>' + esc(r["司机名字"] || "-") + '<span class="muted-small">' + esc(r["电话"] || "") + '</span></td>');
          html.push('<td>' + fmtNum(r["台数"], 0) + '</td>');
          html.push('<td><strong>' + fmtNum(r["体积"], 4) + '</strong></td>');
          html.push('<td>' + fmtNum(r["毛重"], 3) + '</td>');
          html.push('<td class="mono" style="max-width:190px;word-break:break-all">' + esc(r["cp单号"] || "-") + '</td>');
          html.push('<td style="max-width:240px">' + esc(r["收货地址"] || "-") + '</td>');
          html.push('<td class="sticky-right"><button class="btn sm btn-an-preview-one" data-k="' + esc(r._key) + '" ' + (corrupt ? "disabled" : "") + '>'
            + (r._held ? "提前发" : "核对发送") + '</button></td>');
          html.push('</tr>');
        });
        html.push('</tbody></table></div>');
      }
    } else {
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
        + '<th>账号</th><th>日期</th><th>服务平台</th><th>车牌号</th><th>司机</th><th>台数</th><th>体积</th><th>毛重</th><th>CP单号</th><th>收货地址</th></tr></thead><tbody>');
      detRows.forEach(function (r) {
        var accName = r._accountName || (r._accountId === "zhilian" ? "智链" : "青佳");
        html.push('<tr><td><span class="badge annto">' + esc(accName) + '</span></td>'
          + '<td class="mono">' + esc(r["日期"] || "-") + '</td><td>' + esc(r["服务平台"] || "-") + '</td>'
          + '<td><strong>' + esc(r["车牌号"] || "-") + '</strong></td><td>' + esc(r["司机名字"] || "-") + '</td>'
          + '<td>' + fmtNum(r["台数"], 0) + '</td><td>' + fmtNum(r["体积"], 4) + '</td><td>' + fmtNum(r["毛重"], 3) + '</td>'
          + '<td class="mono">' + esc(r["cp单号"] || "-") + '</td><td>' + esc(r["收货地址"] || "-") + '</td></tr>');
      });
      html.push('</tbody></table></div>');
    }
    html.push('</div>');
    root.innerHTML = html.join("");
    bindAnntoEvents();
  }

  function bindAnntoEvents() {
    document.querySelectorAll("[data-an-acc]").forEach(function (b) {
      b.addEventListener("click", function () { state.anntoAccount = b.getAttribute("data-an-acc"); renderView(); });
    });
    document.querySelectorAll("[data-an-days]").forEach(function (b) {
      b.addEventListener("click", function () {
        var d = Number(b.getAttribute("data-an-days"));
        state.anntoDays = d;
        state.anntoEnd = todayStr();
        state.anntoStart = offsetDay(-(d - 1));
        renderView();
      });
    });
    document.getElementById("anStart").addEventListener("change", function (e) { state.anntoStart = e.target.value; state.anntoDays = 0; });
    document.getElementById("anEnd").addEventListener("change", function (e) { state.anntoEnd = e.target.value; state.anntoDays = 0; });
    document.querySelectorAll("[data-an-st]").forEach(function (b) {
      b.addEventListener("click", function () {
        var c = b.getAttribute("data-an-st");
        var i = state.anntoStatuses.indexOf(c);
        if (i >= 0) state.anntoStatuses.splice(i, 1);
        else state.anntoStatuses.push(c);
        renderView();
      });
    });
    document.querySelectorAll("[data-an-site]").forEach(function (b) {
      b.addEventListener("click", function () {
        var s = b.getAttribute("data-an-site");
        var i = state.anntoSites.indexOf(s);
        if (i >= 0) state.anntoSites.splice(i, 1);
        else state.anntoSites.push(s);
        renderView();
      });
    });
    var clrS = document.getElementById("btnClearAnSites");
    if (clrS) clrS.addEventListener("click", function () { state.anntoSites = []; renderView(); });
    document.getElementById("anPlate").addEventListener("input", function (e) { state.anntoPlate = e.target.value; });
    var anSearch = document.getElementById("anSearch");
    anSearch.addEventListener("input", function () {
      state.anntoSearch = anSearch.value;
      renderView();
      var el = document.getElementById("anSearch");
      if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
    });
    document.querySelectorAll("[data-an-tab]").forEach(function (b) {
      b.addEventListener("click", function () { state.anntoTab = b.getAttribute("data-an-tab"); renderView(); });
    });
    document.getElementById("btnAnntoQuery").addEventListener("click", function () {
      state.busy.annto = true;
      renderView();
      apiPost("/api/export", {
        start: state.anntoStart,
        end: state.anntoEnd,
        includePending: true,
        sendToWecom: false,
        statusCodes: state.anntoStatuses,
        sites: state.anntoSites,
        vehicleCards: state.anntoPlate,
      }).then(function (d) {
        state.busy.annto = false;
        if (!d.ok) toast(d.message || "查询安得失败", "danger");
        else toast("安得查询完成：" + ((d.state && d.state.summaryRows) || []).length + " 车", "ok");
        refreshAll(true);
      });
    });
    var chkAll = document.getElementById("chkAnAll");
    if (chkAll) {
      chkAll.addEventListener("change", function () {
        filteredAnntoRows().forEach(function (r) {
          if (chkAll.checked) state.anntoSelected[r._key] = true;
          else delete state.anntoSelected[r._key];
        });
        renderView();
      });
    }
    document.querySelectorAll(".chk-an-row").forEach(function (chk) {
      chk.addEventListener("change", function () {
        var k = chk.getAttribute("data-k");
        if (chk.checked) state.anntoSelected[k] = true;
        else delete state.anntoSelected[k];
        renderActionDock();
      });
    });
    document.getElementById("btnAnSelUnsent").addEventListener("click", function () {
      state.anntoSelected = {};
      filteredAnntoRows().forEach(function (r) {
        if (!r._sent && !r._held) state.anntoSelected[r._key] = true;
      });
      renderView();
    });
    document.getElementById("btnAnClearSel").addEventListener("click", function () {
      state.anntoSelected = {};
      renderView();
    });
    document.querySelectorAll(".btn-an-preview-one").forEach(function (btn) {
      btn.addEventListener("click", function () {
        openSendPreview([{ platform: "annto", key: btn.getAttribute("data-k") }], false);
      });
    });
  }

  // ==================== 屏 5：恒安明细（三基地 + 实装对比 + 三页签） ====================
  function hgStageOf(r) {
    var st = String(r._logiState || "");
    if (st.indexOf("离场") >= 0 || st.indexOf("卸货") >= 0) return "left";
    if (st.indexOf("在途") >= 0 || st.indexOf("到达") >= 0 || st.indexOf("排队") >= 0) return "transit";
    return "dispatch";
  }

  function filteredHenganRows() {
    var st = state.henganState || {};
    var rows = st.summaryRows || [];
    var baseNames = { shandong: "山东", shangyu: "上虞", wuhu: "芜湖" };
    return rows.filter(function (r) {
      var site = String(r["服务平台"] || "");
      var baseOk = state.hgBases.some(function (bk) { return site.indexOf(baseNames[bk] || bk) >= 0; });
      if (!baseOk) return false;
      if (state.hgStages.indexOf(hgStageOf(r)) < 0) return false;
      if (state.hgSearchPlate && String(r["车牌号"] || "").toLowerCase().indexOf(state.hgSearchPlate.trim().toLowerCase()) < 0) return false;
      if (state.hgSearchDriver && String(r["司机名字"] || "").toLowerCase().indexOf(state.hgSearchDriver.trim().toLowerCase()) < 0) return false;
      if (state.hgSearchAddr && String(r["收货地址"] || "").toLowerCase().indexOf(state.hgSearchAddr.trim().toLowerCase()) < 0) return false;
      if (state.hgSearchNo && String(r["cp单号"] || "").toLowerCase().indexOf(state.hgSearchNo.trim().toLowerCase()) < 0) return false;
      return true;
    });
  }

  function renderHengan(root) {
    var st = state.henganState || {};
    var rows = filteredHenganRows();
    var corrupt = isCorrupt();
    var html = [];

    html.push('<div class="card" style="margin-bottom:14px"><div class="card-body" style="display:flex;flex-direction:column;gap:10px">');
    html.push('<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">');
    html.push('<div class="chip-group">');
    [1, 3, 7, 15, 30, 60].forEach(function (d) {
      html.push('<button class="chip-btn' + (state.hgDays === d ? " active" : "") + '" data-hg-days="' + d + '">' + (d === 1 ? "当日" : d + "天") + '</button>');
    });
    html.push('</div>');
    html.push('<input type="date" class="input" id="hgStart" value="' + esc(state.hgStart) + '"><span>至</span>'
      + '<input type="date" class="input" id="hgEnd" value="' + esc(state.hgEnd) + '">');
    [["shandong", "山东"], ["shangyu", "上虞"], ["wuhu", "芜湖"]].forEach(function (b) {
      var on = state.hgBases.indexOf(b[0]) >= 0;
      html.push('<button class="btn sm' + (on ? " primary" : "") + '" data-hg-base="' + b[0] + '">' + b[1] + '</button>');
    });
    [["dispatch", "派车"], ["transit", "在途"], ["left", "离场"]].forEach(function (s) {
      var on = state.hgStages.indexOf(s[0]) >= 0;
      html.push('<button class="btn sm' + (on ? " primary" : "") + '" data-hg-stage="' + s[0] + '">' + s[1] + '</button>');
    });
    html.push('<button class="btn primary" id="btnHgQuery" ' + (state.busy.hengan ? "disabled" : "") + '>' + (state.busy.hengan ? "查询中…" : "查询恒安") + '</button>');
    html.push('</div>');

    html.push('<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'
      + '<input class="input" id="hgPlate" style="width:140px" placeholder="车牌模糊筛" value="' + esc(state.hgSearchPlate) + '">'
      + '<input class="input" id="hgDriver" style="width:130px" placeholder="司机模糊筛" value="' + esc(state.hgSearchDriver) + '">'
      + '<input class="input" id="hgAddr" style="flex:1;min-width:150px" placeholder="收货地址模糊筛" value="' + esc(state.hgSearchAddr) + '">'
      + '<input class="input" id="hgNo" style="width:160px" placeholder="P单号模糊筛" value="' + esc(state.hgSearchNo) + '">'
      + '</div></div></div>');

    html.push('<div class="card"><div class="card-head"><div class="chip-group">'
      + '<button class="chip-btn' + (state.hgTab === "summary" ? " active" : "") + '" data-hg-tab="summary">按车汇总（' + rows.length + '）</button>'
      + '<button class="chip-btn' + (state.hgTab === "composition" ? " active" : "") + '" data-hg-tab="composition">订单构成明细（' + ((st.compositionRows || []).length) + '）</button>'
      + '<button class="chip-btn' + (state.hgTab === "customer" ? " active" : "") + '" data-hg-tab="customer">按送货客户汇总（' + ((st.customerRows || []).length) + '）</button>'
      + '</div><div style="display:flex;gap:6px"><button class="btn sm" id="btnHgSelUnsent">仅选未发可发</button>'
      + '<button class="btn sm" id="btnHgClear">清空勾选</button></div></div>');

    if (state.hgTab === "summary") {
      if (!rows.length) {
        html.push('<div class="empty-state"><h3>暂无恒安数据</h3><p>先在「设置 → 账号」登录山东/上虞/芜湖基地账号，再点上方「查询恒安」。</p></div>');
      } else {
        html.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
          + '<th class="sticky-left">车牌</th><th>基地</th><th>状态</th><th>物流状态</th><th>日期</th><th>司机</th>'
          + '<th>台数(实装)</th><th>方数(实装)</th><th>毛重(吨)</th><th>P单号</th><th>收货地址</th><th class="sticky-right">操作</th></tr></thead><tbody>');
        rows.forEach(function (r) {
          var can = !!r._sendable && !corrupt;
          var chk = can && !!state.hgSelected[r._key];
          var diffVol = r._hasReal && Math.abs(Number(r["体积"] || 0) - Number(r["开单体积"] || 0)) > 0.01;
          var badge = r._sent ? '<span class="badge ok">已发送</span>'
            : (r._held ? '<span class="badge warn">扣留</span>'
              : (r._sendable ? '<span class="badge neutral">可发送</span>' : '<span class="badge neutral">待发车</span>'));
          html.push('<tr>');
          html.push('<td class="sticky-left"><label style="display:inline-flex;align-items:center;gap:6px">'
            + '<input type="checkbox" class="chk-hg-row" data-k="' + esc(r._key) + '" ' + (chk ? "checked" : "") + (!can ? " disabled" : "") + '>'
            + '<strong>' + esc(r["车牌号"] || "-") + '</strong></label></td>');
          html.push('<td><span class="badge hengan">' + esc(r["服务平台"] || "-") + '</span></td>');
          html.push('<td>' + badge + '</td><td>' + esc(r._logiState || "-") + '</td>');
          html.push('<td class="mono">' + esc(r["日期"] || "-") + '</td>');
          html.push('<td>' + esc(r["司机名字"] || "-") + '<span class="muted-small">' + esc(r["电话"] || "") + '</span></td>');
          html.push('<td>' + fmtNum(r["台数"], 0) + (r._hasReal && r["开单台数"] != null && r["台数"] !== r["开单台数"] ? '<span class="diff-small">开单 ' + fmtNum(r["开单台数"], 0) + '</span>' : '') + '</td>');
          html.push('<td><strong>' + fmtNum(r["体积"], 4) + '</strong>' + (diffVol ? '<span class="diff-small">开单 ' + fmtNum(r["开单体积"], 4) + '</span>' : '') + '</td>');
          html.push('<td>' + fmtNum(r["毛重"], 3) + '</td>');
          html.push('<td class="mono">' + esc(r["cp单号"] || "-") + '</td>');
          html.push('<td style="max-width:220px">' + esc(r["收货地址"] || "-") + '</td>');
          html.push('<td class="sticky-right"><button class="btn sm btn-hg-preview" data-k="' + esc(r._key) + '" ' + (!can ? "disabled" : "") + '>核对发送</button></td>');
          html.push('</tr>');
        });
        html.push('</tbody></table></div>');
      }
    } else if (state.hgTab === "composition") {
      var comps = st.compositionRows || [];
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
        + '<th>日期</th><th>基地</th><th>车牌</th><th>司机</th><th>送货客户/仓</th><th>台数</th><th>方数</th><th>毛重</th><th>收货地址</th></tr></thead><tbody>');
      comps.forEach(function (r) {
        html.push('<tr><td class="mono">' + esc(r["日期"] || "-") + '</td><td>' + esc(r["服务平台"] || "-") + '</td>'
          + '<td><strong>' + esc(r["车牌号"] || "-") + '</strong></td><td>' + esc(r["司机名字"] || "-") + '</td>'
          + '<td>' + esc(r["送货客户"] || r["客户"] || "-") + '</td><td>' + fmtNum(r["台数"], 0) + '</td>'
          + '<td>' + fmtNum(r["体积"] != null ? r["体积"] : r["方数"], 4) + '</td><td>' + fmtNum(r["毛重"], 3) + '</td>'
          + '<td>' + esc(r["收货地址"] || "-") + '</td></tr>');
      });
      html.push('</tbody></table></div>');
    } else {
      var custs = st.customerRows || [];
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
        + '<th>送货客户</th><th>基地</th><th>车次</th><th>台数(实装)</th><th>方数(实装)</th><th>毛重(吨)</th><th>收货地址</th></tr></thead><tbody>');
      custs.forEach(function (r) {
        html.push('<tr><td><strong>' + esc(r["客户"] || r["送货客户"] || "-") + '</strong></td><td>' + esc(r["基地"] || r["服务平台"] || "-") + '</td>'
          + '<td>' + esc(r["车次"] || r["trips"] || "-") + '</td><td>' + fmtNum(r["台数"], 0) + '</td>'
          + '<td><strong>' + fmtNum(r["体积"] != null ? r["体积"] : r["方数"], 4) + '</strong></td><td>' + fmtNum(r["毛重"], 3) + '</td>'
          + '<td>' + esc(r["收货地址"] || "-") + '</td></tr>');
      });
      html.push('</tbody></table></div>');
    }
    html.push('</div>');
    root.innerHTML = html.join("");
    bindHenganEvents();
  }

  function bindHenganEvents() {
    document.querySelectorAll("[data-hg-days]").forEach(function (b) {
      b.addEventListener("click", function () {
        var d = Number(b.getAttribute("data-hg-days"));
        state.hgDays = d;
        state.hgEnd = todayStr();
        state.hgStart = offsetDay(-(d - 1));
        renderView();
      });
    });
    document.getElementById("hgStart").addEventListener("change", function (e) { state.hgStart = e.target.value; state.hgDays = 0; });
    document.getElementById("hgEnd").addEventListener("change", function (e) { state.hgEnd = e.target.value; state.hgDays = 0; });
    document.querySelectorAll("[data-hg-base]").forEach(function (b) {
      b.addEventListener("click", function () {
        var k = b.getAttribute("data-hg-base");
        var i = state.hgBases.indexOf(k);
        if (i >= 0) { if (state.hgBases.length > 1) state.hgBases.splice(i, 1); }
        else state.hgBases.push(k);
        renderView();
      });
    });
    document.querySelectorAll("[data-hg-stage]").forEach(function (b) {
      b.addEventListener("click", function () {
        var k = b.getAttribute("data-hg-stage");
        var i = state.hgStages.indexOf(k);
        if (i >= 0) { if (state.hgStages.length > 1) state.hgStages.splice(i, 1); }
        else state.hgStages.push(k);
        renderView();
      });
    });
    [["hgPlate", "hgSearchPlate"], ["hgDriver", "hgSearchDriver"], ["hgAddr", "hgSearchAddr"], ["hgNo", "hgSearchNo"]].forEach(function (p) {
      var el = document.getElementById(p[0]);
      if (el) el.addEventListener("input", function () { state[p[1]] = el.value; renderView(); });
    });
    document.querySelectorAll("[data-hg-tab]").forEach(function (b) {
      b.addEventListener("click", function () { state.hgTab = b.getAttribute("data-hg-tab"); renderView(); });
    });
    document.getElementById("btnHgQuery").addEventListener("click", function () {
      state.busy.hengan = true;
      renderView();
      apiPost("/api/hengan/query", { start: state.hgStart, end: state.hgEnd, bases: state.hgBases, force: true }).then(function (d) {
        state.busy.hengan = false;
        if (!d.ok) toast(d.message || "查询恒安失败", "danger");
        else toast("恒安查询完成：" + ((d.summaryRows) || []).length + " 趟", "ok");
        refreshAll(true);
      });
    });
    document.querySelectorAll(".chk-hg-row").forEach(function (chk) {
      chk.addEventListener("change", function () {
        var k = chk.getAttribute("data-k");
        if (chk.checked) state.hgSelected[k] = true;
        else delete state.hgSelected[k];
        renderActionDock();
      });
    });
    document.getElementById("btnHgSelUnsent").addEventListener("click", function () {
      state.hgSelected = {};
      filteredHenganRows().forEach(function (r) { if (r._sendable && !r._sent && !r._held) state.hgSelected[r._key] = true; });
      renderView();
    });
    document.getElementById("btnHgClear").addEventListener("click", function () { state.hgSelected = {}; renderView(); });
    document.querySelectorAll(".btn-hg-preview").forEach(function (btn) {
      btn.addEventListener("click", function () { openSendPreview([{ platform: "hengan", key: btn.getAttribute("data-k") }], false); });
    });
  }

  // ==================== 屏 6：康佳 / 新飞（全部时上下独立双表，各自合计不混表） ====================
  function renderKonkaTableBlock(title, rows) {
    var totalQty = rows.reduce(function (s, r) { return s + Number(r["台数"] || 0); }, 0);
    var totalVol = rows.reduce(function (s, r) { return s + Number(r["体积"] || 0); }, 0);
    var totalWt = rows.reduce(function (s, r) { return s + Number(r["重量"] || 0); }, 0);
    var h = ['<div class="card" style="margin-bottom:14px">'];
    h.push('<div class="card-head"><div><h2>' + esc(title) + '</h2>'
      + '<span class="muted-small">共 ' + rows.length + ' 车 · 合计 ' + fmtNum(totalQty, 0) + ' 台 / ' + fmtNum(totalVol, 3) + ' 方 / ' + fmtNum(totalWt, 3) + ' 吨</span></div>'
      + '<span class="badge konka">独立账号 · 只读展示</span></div>');
    if (!rows.length) {
      h.push('<div class="empty-state"><p>该账号在当前日期范围内暂无记录。</p></div>');
    } else {
      h.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
        + '<th>状态与判定</th><th>发车/装车时间</th><th>车牌号</th><th>司机</th><th>台数</th><th>体积(方)</th><th>重量(吨)</th><th>品类</th><th>发货仓库</th><th>单号</th><th>客户与地址</th></tr></thead><tbody>');
      rows.forEach(function (r) {
        var custHtml = (r["客户"] || []).map(function (c) {
          return '<div><strong>' + esc(c["客户"] || "-") + '</strong>：' + esc(c["地址"] || "-") + '</div>';
        }).join("") || '<span class="muted-small">无运单地址</span>';
        var stBadge = r._stage === "departed" ? '<span class="badge ok">已发车</span>' : '<span class="badge warn">待人工确认</span>';
        h.push('<tr class="' + (r._stage !== "departed" ? "risk-row" : "") + '">');
        h.push('<td>' + stBadge + '<span class="muted-small">' + esc(r["系统状态"] || "") + '</span>'
          + (r._note ? '<span class="diff-small">' + esc(r._note) + '</span>' : '') + '</td>');
        h.push('<td class="mono">' + esc(r["发车时间"] || r["装车时间"] || r["建单时间"] || "-")
          + (r["装车时间"] && r["发车时间"] ? '<span class="muted-small">装车 ' + esc(r["装车时间"]) + '</span>' : '') + '</td>');
        h.push('<td><strong>' + esc(r["车牌号"] || "-") + '</strong>'
          + (r["换车前车牌"] ? '<span class="muted-small">原牌 ' + esc(r["换车前车牌"]) + '</span>' : '') + '</td>');
        h.push('<td>' + esc(r["司机名字"] || "-") + '<span class="muted-small">' + esc(r["电话"] || "") + '</span></td>');
        h.push('<td>' + fmtNum(r["台数"], 0)
          + (r["计划台数"] && r["计划台数"] !== r["台数"] ? '<span class="diff-small">计划 ' + fmtNum(r["计划台数"], 0) + '</span>' : '') + '</td>');
        h.push('<td><strong>' + fmtNum(r["体积"], 3) + '</strong></td>');
        h.push('<td>' + fmtNum(r["重量"], 3) + '</td>');
        h.push('<td>' + esc((r["品类"] || []).join("、") || "-") + '</td>');
        h.push('<td>' + esc(r["发货仓库"] || "-") + '</td>');
        h.push('<td class="mono">' + esc(r["单号"] || "-") + '</td>');
        h.push('<td style="max-width:260px">' + custHtml + '</td>');
        h.push('</tr>');
      });
      h.push('</tbody></table></div>');
    }
    h.push('</div>');
    return h.join("");
  }

  function renderKonka(root) {
    var st = state.konkaState || {};
    var rows = st.rows || [];
    var html = [];
    html.push('<div class="notice-strip info" style="margin:0 0 14px">'
      + '<span>康佳 / 新飞当前处于<strong>第一阶段只读核对模式</strong>（不能发送企微群，不写正式发群记录）。选「全部」时上下分两张独立表格，各自合计不混表。</span>'
      + '<button class="btn sm" id="btnKkGoLogin">去登录康佳 / 新飞</button></div>');

    html.push('<div class="card" style="margin-bottom:14px"><div class="card-body" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">');
    html.push('<div class="chip-group">');
    [["all", "全部（上下双表）"], ["konka", "仅康佳"], ["xinfei", "仅新飞"]].forEach(function (a) {
      html.push('<button class="chip-btn' + (state.kkAccount === a[0] ? " active" : "") + '" data-kk-acc="' + a[0] + '">' + a[1] + '</button>');
    });
    html.push('</div>');
    html.push('<div class="chip-group">');
    [1, 7, 15, 30, 60].forEach(function (d) {
      html.push('<button class="chip-btn' + (state.kkDays === d ? " active" : "") + '" data-kk-days="' + d + '">' + (d === 1 ? "当日" : d + "天") + '</button>');
    });
    html.push('</div>');
    html.push('<input type="date" class="input" id="kkStart" value="' + esc(state.kkStart) + '"><span>至</span>'
      + '<input type="date" class="input" id="kkEnd" value="' + esc(state.kkEnd) + '">');
    html.push('<button class="btn primary" id="btnKkQuery" ' + (state.busy.konka ? "disabled" : "") + '>' + (state.busy.konka ? "查询中…" : "查询康佳 / 新飞") + '</button>');
    html.push('</div></div>');

    var kkRows = rows.filter(function (r) { return r._account === "konka"; });
    var xfRows = rows.filter(function (r) { return r._account === "xinfei"; });
    if (state.kkAccount === "all" || state.kkAccount === "konka") {
      html.push(renderKonkaTableBlock("康佳账号（独立统计）", kkRows));
    }
    if (state.kkAccount === "all" || state.kkAccount === "xinfei") {
      html.push(renderKonkaTableBlock("新飞账号（独立统计 · 装车量来自订单明细报表）", xfRows));
    }
    root.innerHTML = html.join("");

    document.getElementById("btnKkGoLogin").addEventListener("click", function () {
      state.view = "settings";
      state.settingsTab = "accounts";
      renderChrome();
      renderView();
    });
    document.querySelectorAll("[data-kk-acc]").forEach(function (b) {
      b.addEventListener("click", function () { state.kkAccount = b.getAttribute("data-kk-acc"); renderView(); });
    });
    document.querySelectorAll("[data-kk-days]").forEach(function (b) {
      b.addEventListener("click", function () {
        var d = Number(b.getAttribute("data-kk-days"));
        state.kkDays = d;
        state.kkEnd = todayStr();
        state.kkStart = offsetDay(-(d - 1));
        renderView();
      });
    });
    document.getElementById("kkStart").addEventListener("change", function (e) { state.kkStart = e.target.value; state.kkDays = 0; });
    document.getElementById("kkEnd").addEventListener("change", function (e) { state.kkEnd = e.target.value; state.kkDays = 0; });
    document.getElementById("btnKkQuery").addEventListener("click", function () {
      state.busy.konka = true;
      renderView();
      var accs = state.kkAccount === "all" ? ["konka", "xinfei"] : [state.kkAccount];
      apiPost("/api/konka/query", { start: state.kkStart, end: state.kkEnd, accounts: accs }).then(function (d) {
        state.busy.konka = false;
        if (!d.ok) toast(d.message || "查询康佳/新飞失败", "danger");
        else toast("查询完成：" + ((d.rows) || []).length + " 车", "ok");
        refreshAll(true);
      });
    });
  }

  // ==================== 屏 7：记录与 Excel（一键打开文件/目录） ====================
  function renderRecords(root) {
    if (!state.records) {
      root.innerHTML = '<div class="empty-state"><h3>正在加载记录与导出目录…</h3></div>';
      loadRecords();
      return;
    }
    var rec = state.records;
    var dirs = rec.exportDirs || {};
    var html = [];

    html.push('<div class="card" style="margin-bottom:14px"><div class="card-body" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">'
      + '<div><strong>本地 Excel 归档目录</strong><div class="muted-small">安得：' + esc(dirs.annto || "-") + ' &nbsp;|&nbsp; 恒安：' + esc(dirs.hengan || "-") + '</div></div>'
      + '<div style="display:flex;gap:8px">'
      + '<button class="btn" data-open-path="' + esc(dirs.annto || "") + '">打开安得导出目录</button>'
      + '<button class="btn" data-open-path="' + esc(dirs.hengan || "") + '">打开恒安导出目录</button>'
      + '<button class="btn" id="btnReloadRec">刷新列表</button>'
      + '</div></div></div>');

    html.push('<div class="card" style="margin-bottom:14px"><div class="card-head"><h2>本地 Excel 文件（' + (rec.exports || []).length + '）</h2></div>');
    if (!(rec.exports || []).length) {
      html.push('<div class="empty-state"><p>暂无本地归档 Excel（正式发送发群后会自动生成本轮新发车辆 Excel）。</p></div>');
    } else {
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr><th>时间</th><th>平台</th><th>文件名</th><th>说明</th><th>操作</th></tr></thead><tbody>');
      (rec.exports || []).forEach(function (e) {
        html.push('<tr><td class="mono">' + esc(e.created_at) + '</td>'
          + '<td><span class="badge ' + esc(e.platform) + '">' + (e.platform === "hengan" ? "恒安" : "安得") + '</span></td>'
          + '<td><strong>' + esc(e.fileName) + '</strong><span class="muted-small">' + esc(e.file_path) + '</span></td>'
          + '<td>' + esc(e.summary || "-") + '</td>'
          + '<td style="white-space:nowrap">'
          + '<button class="btn sm primary" data-open-path="' + esc(e.file_path) + '" ' + (!e.exists ? "disabled" : "") + '>打开 Excel</button> '
          + '<button class="btn sm" data-open-dir="' + esc(e.file_path) + '">打开目录</button>'
          + '</td></tr>');
      });
      html.push('</tbody></table></div>');
    }
    html.push('</div>');

    html.push('<div class="card"><div class="card-head"><h2>近期发送审计记录（含发送超时「结果不明」）</h2></div>');
    if (!(rec.attempts || []).length) {
      html.push('<div class="empty-state"><p>暂无发送审计记录。</p></div>');
    } else {
      html.push('<div class="table-wrap"><table class="data-table"><thead><tr><th>时间</th><th>平台</th><th>车牌</th><th>目标群</th><th>状态</th><th>说明 / 处置</th></tr></thead><tbody>');
      (rec.attempts || []).forEach(function (a) {
        var stMap = { sent: ["ok", "已送达"], failed: ["danger", "失败"], uncertain: ["warn", "结果不明"], sending: ["neutral", "发送中"], confirmed_sent: ["ok", "人工确认已发"], confirmed_retry: ["neutral", "已放行重发"] };
        var pair = stMap[a.status] || ["neutral", a.status];
        html.push('<tr><td class="mono">' + esc(a.updated_at || a.created_at) + '</td>'
          + '<td><span class="badge ' + esc(a.platform) + '">' + esc(a.platform) + '</span></td>'
          + '<td><strong>' + esc(a.plate || "-") + '</strong></td><td>' + esc(a.group_name || "-") + '</td>'
          + '<td><span class="badge ' + pair[0] + '">' + pair[1] + '</span></td>'
          + '<td>' + esc(a.error || "正常")
          + (a.status === "uncertain" ? ' <button class="btn sm primary btn-rec-resolve" data-id="' + a.id + '" data-act="mark_sent" data-plat="' + esc(a.platform) + '" data-key="' + esc(a.unit_key) + '">标已发</button> '
            + '<button class="btn sm warn btn-rec-resolve" data-id="' + a.id + '" data-act="allow_retry" data-plat="' + esc(a.platform) + '" data-key="' + esc(a.unit_key) + '">允许重发</button>' : '')
          + '</td></tr>');
      });
      html.push('</tbody></table></div>');
    }
    html.push('</div>');
    root.innerHTML = html.join("");

    document.getElementById("btnReloadRec").addEventListener("click", loadRecords);
    document.querySelectorAll("[data-open-path]").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/open-path", { path: b.getAttribute("data-open-path"), dirOnly: false }).then(function (d) {
          toast(d.message || "操作完成", d.ok ? "ok" : "danger");
        });
      });
    });
    document.querySelectorAll("[data-open-dir]").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/open-path", { path: b.getAttribute("data-open-dir"), dirOnly: true }).then(function (d) {
          toast(d.message || "操作完成", d.ok ? "ok" : "danger");
        });
      });
    });
    document.querySelectorAll(".btn-rec-resolve").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/ledger/resolve-uncertain", {
          attemptId: Number(b.getAttribute("data-id")),
          action: b.getAttribute("data-act"),
          platform: b.getAttribute("data-plat"),
          key: b.getAttribute("data-key"),
        }).then(function (d) {
          toast(d.message || "已处理", d.ok ? "ok" : "danger");
          loadRecords();
          refreshAll(true);
        });
      });
    });
  }

  // ==================== 屏 8 / 9：设置（7账号 / 切换初始化 / 企微与分群 / 仓库简称 / 定时与口令） ====================
  function renderSettings(root) {
    var html = [];
    html.push('<div class="sub-tabs">');
    [
      ["accounts", "账号管理（7个）"],
      ["init", "切换初始化与账本备份"],
      ["wecom", "企微与分群路由"],
      ["rules", "仓库简称规则表"],
      ["schedule", "定时推送与口令"],
    ].forEach(function (t) {
      html.push('<button class="sub-tab' + (state.settingsTab === t[0] ? " active" : "") + '" data-set-tab="' + t[0] + '">' + t[1] + '</button>');
    });
    html.push('</div>');

    if (state.settingsTab === "accounts") html.push(renderSettingsAccounts());
    else if (state.settingsTab === "init") html.push(renderSettingsInit());
    else if (state.settingsTab === "wecom") html.push(renderSettingsWecom());
    else if (state.settingsTab === "rules") html.push(renderSettingsRules());
    else if (state.settingsTab === "schedule") html.push(renderSettingsSchedule());

    root.innerHTML = html.join("");
    document.querySelectorAll("[data-set-tab]").forEach(function (b) {
      b.addEventListener("click", function () {
        state.settingsTab = b.getAttribute("data-set-tab");
        if (state.settingsTab === "rules" && !state.rules) loadRules();
        else renderView();
      });
    });
    bindSettingsEvents();
  }

  function renderSettingsAccounts() {
    var accs = (state.overview && state.overview.accounts) || [];
    var h = ['<div class="card"><div class="card-head"><div><h2>7 个平台账号统一管理</h2>'
      + '<span class="muted-small">每个账号使用各自独立的 Edge 浏览器目录，密码和验证码均由你在弹出的窗口里输入，程序不保存密码</span></div>'
      + '<button class="btn primary" id="btnCheckAllAcc" ' + (state.busy.chkAll ? "disabled" : "") + '>' + (state.busy.chkAll ? "检测中…" : "全部检测（7账号）") + '</button></div>'];
    h.push('<div class="table-wrap"><table class="data-table"><thead><tr>'
      + '<th>平台</th><th>账号</th><th>数据范围</th><th>登录状态</th><th>到期 / 最近校验</th><th>操作</th></tr></thead><tbody>');
    accs.forEach(function (a) {
      var stMap = { online: ["ok", "在线有效"], expiring: ["warn", "快到期"], expired: ["danger", "已过期·需登录"], nologin: ["danger", "未登录"] };
      var pair = stMap[a.status] || ["neutral", a.status];
      var waiting = a.loginState === "waiting";
      h.push('<tr><td><span class="badge ' + esc(a.platform) + '">' + esc(a.platformLabel) + '</span></td>'
        + '<td><strong>' + esc(a.name) + '</strong><span class="muted-small">' + esc(a.fullName) + '</span></td>'
        + '<td>' + esc(a.scopeText || "-") + '</td>'
        + '<td><span class="badge ' + pair[0] + '">' + pair[1] + '</span>'
        + (waiting ? '<span class="diff-small" style="color:var(--warn)">' + esc(a.loginMessage || "等待在窗口中完成登录…") + '</span>'
          : '<span class="muted-small">' + esc(a.detail || "") + '</span>') + '</td>'
        + '<td class="mono">' + esc(a.expireAt || a.checkedAt || "-") + '</td>'
        + '<td style="white-space:nowrap">'
        + '<button class="btn sm primary btn-acc-login" data-plat="' + esc(a.platform) + '" data-key="' + esc(a.key) + '">'
        + (waiting ? "等待登录中…" : (a.status === "online" ? "重新登录" : "打开登录窗口")) + '</button> '
        + '<button class="btn sm btn-acc-check" data-plat="' + esc(a.platform) + '" data-key="' + esc(a.key) + '">检测</button>'
        + '</td></tr>');
    });
    h.push('</tbody></table></div></div>');
    return h.join("");
  }

  function renderSettingsInit() {
    var ld = (state.overview && state.overview.ledger) || {};
    var anN = ((state.anntoState && state.anntoState.summaryRows) || []).length;
    var hgN = ((state.henganState && state.henganState.summaryRows) || []).length;
    var h = [];
    h.push('<div class="card" style="margin-bottom:14px"><div class="card-head"><h2>切换初始化（正式接管新电脑前使用）</h2></div>'
      + '<div class="card-body">'
      + '<p style="margin:0 0 12px;color:var(--ink-2)">当这台新电脑准备接替同事电脑负责自动发群时，先停掉旧电脑，在这里查询一次最近 3 天数据，然后点击下方按钮将历史已发车<strong>一键标为「已发送」（绝不往企微群发任何消息）</strong>，之后开启正式模式就不会重复刷群。</p>'
      + '<div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-bottom:12px">'
      + '<label><input type="checkbox" id="chkInitAnnto" checked> 标记当前已查安得车辆（' + anN + ' 车）</label>'
      + '<label><input type="checkbox" id="chkInitHengan" checked> 标记当前已查恒安趟次（' + hgN + ' 趟）</label>'
      + '</div>'
      + '<button class="btn primary" id="btnRunBaselineInit">执行切换初始化（仅标已发，不发群）</button>'
      + '</div></div>');

    h.push('<div class="card"><div class="card-head"><div><h2>SQLite 安全账本与自动备份</h2>'
      + '<span class="muted-small">账本文件：' + esc(ld.dbPath || "-") + ' · 状态：' + (ld.corrupt ? "已损坏锁定" : "正常") + '</span></div>'
      + '<div style="display:flex;gap:8px">'
      + '<button class="btn" id="btnManualBackup">立即备份</button>'
      + '<button class="btn warn" id="btnManualRestore" ' + (!(ld.backups && ld.backups.length) ? "disabled" : "") + '>从最新备份恢复</button>'
      + '</div></div><div class="card-body">');
    var bks = ld.backups || [];
    if (!bks.length) {
      h.push('<p class="muted-small">暂无历史备份，发送记录更新或点击「立即备份」后会自动滚动保留最近 8 份快照。</p>');
    } else {
      h.push('<div class="table-wrap"><table class="data-table"><thead><tr><th>备份文件</th><th>备份时间</th><th>大小</th><th>操作</th></tr></thead><tbody>');
      bks.forEach(function (b) {
        h.push('<tr><td class="mono"><strong>' + esc(b.name) + '</strong>' + (b.latest ? ' <span class="badge ok">最新</span>' : '') + '</td>'
          + '<td class="mono">' + esc(b.mtime) + '</td><td>' + Math.round((b.size || 0) / 1024) + ' KB</td>'
          + '<td><button class="btn sm warn btn-restore-one" data-bk="' + esc(b.name) + '">用此备份恢复</button></td></tr>');
      });
      h.push('</tbody></table></div>');
    }
    h.push('</div></div>');
    return h.join("");
  }

  function renderSettingsWecom() {
    var cfg = state.config || {};
    var wc = cfg.wecom || {};
    var routes = wc.routes || [];
    var h = ['<div class="card" style="margin-bottom:14px"><div class="card-head"><h2>企业微信连接与导出目录</h2>'
      + '<button class="btn primary" id="btnSaveWecomCfg">保存配置</button></div><div class="card-body">'
      + '<div class="form-grid">'
      + '<div class="field"><label>智能机器人 BotID</label><input class="input" id="cfgBotId" value="' + esc(wc.botId || "") + '" placeholder="长连接 BotID"></div>'
      + '<div class="field"><label>智能机器人 Secret</label><input class="input" id="cfgSecret" type="password" value="" placeholder="' + (wc.hasSecret ? "已配置（留空不改）" : "留空不改") + '"></div>'
      + '<div class="field"><label>备用群机器人 Webhook</label><input class="input" id="cfgWebhook" value="" placeholder="' + (wc.hasWebhook ? "已配置（留空不改）" : "https://qyapi.weixin.qq.com/...") + '"></div>'
      + '<div class="field"><label>本地 Excel 导出目录</label><input class="input" id="cfgExportDir" value="' + esc(cfg.localExportDir || "") + '"></div>'
      + '<div class="field"><label>仅入 Excel 不发群平台（逗号分隔）</label><input class="input" id="cfgExcelOnly" value="' + esc((cfg.excelOnlySites || []).join("，")) + '"></div>'
      + '<div class="field"><label>彻底排除平台（逗号分隔）</label><input class="input" id="cfgExclude" value="' + esc((cfg.excludeSites || []).join("，")) + '"></div>'
      + '</div></div></div>'];

    h.push('<div class="card"><div class="card-head"><div><h2>分群推送规则（支持安得 / 恒安 / 康佳）</h2>'
      + '<span class="muted-small">在目标群内 @机器人 发送「绑定 群名称」可自动写入 ChatID；未绑定不会发错群</span></div>'
      + '<button class="btn sm" id="btnAddRoute">+ 新增分群</button></div><div class="card-body">');
    h.push('<div class="table-wrap"><table class="data-table" id="routesTable"><thead><tr>'
      + '<th>分群名称</th><th>所属平台</th><th>匹配关键词（逗号分隔，*代表全部）</th><th>群 ChatID</th><th>兜底</th><th>删</th></tr></thead><tbody>');
    routes.forEach(function (r, idx) {
      h.push('<tr data-ridx="' + idx + '">'
        + '<td><input class="input rt-name" value="' + esc(r.groupName || "") + '" style="width:130px"></td>'
        + '<td><select class="select rt-plat">'
        + '<option value="annto"' + (r.platform === "annto" ? " selected" : "") + '>安得</option>'
        + '<option value="hengan"' + (r.platform === "hengan" ? " selected" : "") + '>恒安</option>'
        + '<option value="konka"' + (r.platform === "konka" ? " selected" : "") + '>康佳/新飞</option>'
        + '</select></td>'
        + '<td><input class="input rt-sites" value="' + esc((r.sites || []).join("，")) + '" style="width:180px"></td>'
        + '<td><input class="input rt-chat mono" value="' + esc(r.chatId || "") + '" style="width:170px" placeholder="未绑定"></td>'
        + '<td><input type="checkbox" class="rt-def" ' + (r.isDefault ? "checked" : "") + '></td>'
        + '<td><button class="btn sm btn-del-route">删</button></td></tr>');
    });
    h.push('</tbody></table></div></div></div>');
    return h.join("");
  }

  function renderSettingsRules() {
    if (!state.rules) {
      loadRules();
      return '<div class="empty-state"><p>正在加载仓库简称规则表…</p></div>';
    }
    var custom = state.rules.custom || [];
    var bc = state.rules.builtinCounts || {};
    var h = [];
    h.push('<div class="card" style="margin-bottom:14px"><div class="card-head"><div><h2>新增自定义仓库简称规则（优先于内置规则）</h2>'
      + '<span class="muted-small">内置已锁定：芜湖 ' + (bc.wuhu || 0) + ' 条 · 小客户归仓 ' + (bc.hub || 0) + ' 条 · 空调 ' + (bc.ac || 0) + ' 条 · 冰洗 ' + (bc.bingxi || 0) + ' 条</span></div></div>'
      + '<div class="card-body"><div class="form-grid">'
      + '<div class="field"><label>目标简称（必填）</label><input class="input" id="rlName" placeholder="如：贵阳安得"></div>'
      + '<div class="field"><label>限定城市（选填）</label><input class="input" id="rlCity" placeholder="如：贵阳"></div>'
      + '<div class="field"><label>适用平台</label><select class="select" id="rlScope"><option value="all">全部平台</option><option value="wuhu">仅芜湖平台</option></select></div>'
      + '<div class="field"><label>地址任一关键词（逗号分隔）</label><input class="input" id="rlAny" placeholder="如：美安物流园，普洛斯"></div>'
      + '<div class="field"><label>地址必含关键词（选填）</label><input class="input" id="rlAll" placeholder="可选"></div>'
      + '<div class="field"><label>收货客户关键词（选填）</label><input class="input" id="rlRecv" placeholder="如：菜鸟，京东"></div>'
      + '</div><div style="display:flex;gap:8px;margin-top:12px">'
      + '<button class="btn" id="btnRulePreview">先预览会影响当前哪些车</button>'
      + '<button class="btn primary" id="btnRuleSave">保存并立即生效</button>'
      + '</div>');
    if (state.rulePreview) {
      var rp = state.rulePreview;
      h.push('<div class="explain-box" style="margin-top:12px"><div class="explain-title">影响预览：当前已查安得车辆中共影响 ' + (rp.affectedCount || 0) + ' 条</div>');
      if (!(rp.affected || []).length) {
        h.push('<div class="muted-small">当前已查询车辆中没有简称会发生变化。</div>');
      } else {
        (rp.affected || []).forEach(function (a) {
          h.push('<div class="explain-row"><div class="explain-k">' + esc(a.plate) + '</div><div class="explain-v">' + esc(a.before) + ' → <strong>' + esc(a.after) + '</strong>（' + esc(a.addr) + '）</div></div>');
        });
      }
      h.push('</div>');
    }
    h.push('</div></div>');

    h.push('<div class="card"><div class="card-head"><h2>自定义仓库简称规则列表（' + custom.length + '）</h2></div>');
    if (!custom.length) {
      h.push('<div class="empty-state"><p>尚未添加自定义规则，当前完全使用 v3.79 内置对照表。</p></div>');
    } else {
      h.push('<div class="table-wrap"><table class="data-table"><thead><tr><th>简称</th><th>城市</th><th>范围</th><th>地址任一关键词</th><th>必含</th><th>客户关键词</th><th>操作</th></tr></thead><tbody>');
      custom.forEach(function (r) {
        h.push('<tr><td><strong>' + esc(r.name) + '</strong></td><td>' + esc(r.city || "全部") + '</td><td>' + (r.scope === "wuhu" ? "仅芜湖" : "全部") + '</td>'
          + '<td>' + esc(r.any_kw || "-") + '</td><td>' + esc(r.all_kw || "-") + '</td><td>' + esc(r.recv_kw || "-") + '</td>'
          + '<td><button class="btn sm danger btn-del-rule" data-rid="' + r.id + '">删除</button></td></tr>');
      });
      h.push('</tbody></table></div>');
    }
    h.push('</div>');
    return h.join("");
  }

  function renderSettingsSchedule() {
    var dp = (state.config && state.config.dailyPush) || {};
    var h = ['<div class="card" style="margin-bottom:14px"><div class="card-head"><h2>定时推送与空回执（测试模式下总闸已锁停）</h2>'
      + '<button class="btn primary" id="btnSaveSched">保存定时设置</button></div><div class="card-body">'
      + '<div class="form-grid">'
      + '<div class="field"><label><input type="checkbox" id="dpEnabled" ' + (dp.enabled ? "checked" : "") + '> 启用安得定时推送（正式模式生效）</label></div>'
      + '<div class="field"><label>间隔分钟</label><input class="input" type="number" id="dpInterval" value="' + esc(dp.intervalMinutes || 120) + '"></div>'
      + '<div class="field"><label>统计范围</label><select class="select" id="dpRange">'
      + '<option value="today"' + (dp.range === "today" ? " selected" : "") + '>今日</option>'
      + '<option value="yesterday"' + (dp.range === "yesterday" ? " selected" : "") + '>昨日</option>'
      + '<option value="last3d"' + (dp.range === "last3d" ? " selected" : "") + '>近3天</option>'
      + '<option value="last7d"' + (dp.range === "last7d" ? " selected" : "") + '>近7天</option>'
      + '</select></div>'
      + '<div class="field"><label><input type="checkbox" id="dpNotifyEmpty" ' + (dp.notifyWhenEmpty !== false ? "checked" : "") + '> 无新车时向已绑定分群发回执（数据不全时自动改发「本轮数据不完整」）</label></div>'
      + '</div></div></div>'];

    h.push('<div class="card"><div class="card-head"><h2>企微口令模拟测试</h2></div><div class="card-body">'
      + '<div style="display:flex;gap:8px;flex-wrap:wrap">'
      + '<input class="input" id="cmdTestInput" style="flex:1;min-width:240px" placeholder="例如：状态 / 分群 / 帮助 / 导出">'
      + '<button class="btn primary" id="btnRunCmdTest">执行口令测试</button></div>'
      + '<pre id="cmdTestOut" style="margin:10px 0 0;padding:10px;background:#f7f9fd;border-radius:8px;white-space:pre-wrap;font-size:12.5px;display:none"></pre>'
      + '</div></div>');
    return h.join("");
  }

  function bindSettingsEvents() {
    var chkAll = document.getElementById("btnCheckAllAcc");
    if (chkAll) {
      chkAll.addEventListener("click", function () {
        state.busy.chkAll = true;
        renderView();
        apiPost("/api/v2/accounts/check", {}).then(function (d) {
          state.busy.chkAll = false;
          toast(d.ok ? "7 个账号检测完成" : (d.message || "检测失败"), d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    }
    document.querySelectorAll(".btn-acc-login").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/accounts/login", { platform: b.getAttribute("data-plat"), key: b.getAttribute("data-key") }).then(function (d) {
          toast(d.message || "已启动登录窗口", d.ok ? "warn" : "danger");
          refreshAll(true);
        });
      });
    });
    document.querySelectorAll(".btn-acc-check").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/accounts/check", { platform: b.getAttribute("data-plat"), key: b.getAttribute("data-key") }).then(function (d) {
          toast(d.ok ? "账号检测完成" : (d.message || "检测失败"), d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    });

    var btnInit = document.getElementById("btnRunBaselineInit");
    if (btnInit) {
      btnInit.addEventListener("click", function () {
        var plats = [];
        if (document.getElementById("chkInitAnnto").checked) plats.push("annto");
        if (document.getElementById("chkInitHengan").checked) plats.push("hengan");
        if (!plats.length) { toast("请至少勾选一个平台", "warn"); return; }
        apiPost("/api/v2/ledger/baseline-init", { platforms: plats }).then(function (d) {
          toast(d.message || "已完成切换初始化", d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    }
    var btnBk = document.getElementById("btnManualBackup");
    if (btnBk) {
      btnBk.addEventListener("click", function () {
        apiPost("/api/v2/ledger/backup", {}).then(function (d) {
          toast(d.message || "备份完成", d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    }
    var btnRs = document.getElementById("btnManualRestore");
    if (btnRs) {
      btnRs.addEventListener("click", function () { restoreBackup(""); });
    }
    document.querySelectorAll(".btn-restore-one").forEach(function (b) {
      b.addEventListener("click", function () { restoreBackup(b.getAttribute("data-bk")); });
    });

    var btnAddRt = document.getElementById("btnAddRoute");
    if (btnAddRt) {
      btnAddRt.addEventListener("click", function () {
        if (!state.config) return;
        state.config.wecom.routes = state.config.wecom.routes || [];
        state.config.wecom.routes.push({ groupName: "新分群", platform: "konka", sites: ["*"], chatId: "", isDefault: false });
        renderView();
      });
    }
    document.querySelectorAll(".btn-del-route").forEach(function (b) {
      b.addEventListener("click", function () {
        var tr = b.closest("tr");
        if (tr) tr.parentNode.removeChild(tr);
      });
    });
    var btnSaveW = document.getElementById("btnSaveWecomCfg");
    if (btnSaveW) {
      btnSaveW.addEventListener("click", function () {
        var routes = [];
        document.querySelectorAll("#routesTable tbody tr").forEach(function (tr) {
          routes.push({
            groupName: tr.querySelector(".rt-name").value.trim(),
            platform: tr.querySelector(".rt-plat").value,
            sites: tr.querySelector(".rt-sites").value.split(/[,，、\s]+/).filter(Boolean),
            chatId: tr.querySelector(".rt-chat").value.trim(),
            isDefault: tr.querySelector(".rt-def").checked,
          });
        });
        var payload = {
          localExportDir: document.getElementById("cfgExportDir").value.trim(),
          excelOnlySites: document.getElementById("cfgExcelOnly").value.split(/[,，、\s]+/).filter(Boolean),
          excludeSites: document.getElementById("cfgExclude").value.split(/[,，、\s]+/).filter(Boolean),
          wecom: {
            botId: document.getElementById("cfgBotId").value.trim(),
            routes: routes,
          },
        };
        var sec = document.getElementById("cfgSecret").value.trim();
        var wh = document.getElementById("cfgWebhook").value.trim();
        if (sec) payload.wecom.secret = sec;
        if (wh) payload.wecom.webhookUrl = wh;
        apiPost("/api/config", payload).then(function (d) {
          toast(d.ok ? "配置已保存" : (d.message || "保存失败"), d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    }

    var btnRulePv = document.getElementById("btnRulePreview");
    if (btnRulePv) {
      btnRulePv.addEventListener("click", function () {
        apiPost("/api/v2/rules/preview", readRuleForm()).then(function (d) {
          if (!d.ok) { toast(d.message || "预览失败", "danger"); return; }
          state.rulePreview = d;
          renderView();
        });
      });
    }
    var btnRuleSv = document.getElementById("btnRuleSave");
    if (btnRuleSv) {
      btnRuleSv.addEventListener("click", function () {
        apiPost("/api/v2/rules/save", readRuleForm()).then(function (d) {
          if (!d.ok) { toast(d.message || "保存失败", "danger"); return; }
          toast(d.message || "已保存", "ok");
          state.rulePreview = null;
          loadRules();
          refreshAll(true);
        });
      });
    }
    document.querySelectorAll(".btn-del-rule").forEach(function (b) {
      b.addEventListener("click", function () {
        apiPost("/api/v2/rules/delete", { id: Number(b.getAttribute("data-rid")) }).then(function (d) {
          toast(d.message || "已删除", d.ok ? "ok" : "danger");
          loadRules();
          refreshAll(true);
        });
      });
    });

    var btnSched = document.getElementById("btnSaveSched");
    if (btnSched) {
      btnSched.addEventListener("click", function () {
        apiPost("/api/config", {
          dailyPush: {
            enabled: document.getElementById("dpEnabled").checked,
            mode: "interval",
            intervalMinutes: Number(document.getElementById("dpInterval").value || 120),
            range: document.getElementById("dpRange").value,
            notifyWhenEmpty: document.getElementById("dpNotifyEmpty").checked,
          },
        }).then(function (d) {
          toast(d.ok ? "定时设置已保存" : (d.message || "保存失败"), d.ok ? "ok" : "danger");
          refreshAll(true);
        });
      });
    }
    var btnCmd = document.getElementById("btnRunCmdTest");
    if (btnCmd) {
      btnCmd.addEventListener("click", function () {
        apiPost("/api/command", { text: document.getElementById("cmdTestInput").value.trim() }).then(function (d) {
          var pre = document.getElementById("cmdTestOut");
          pre.style.display = "block";
          pre.textContent = d.reply || d.message || JSON.stringify(d);
        });
      });
    }
  }

  function readRuleForm() {
    return {
      name: document.getElementById("rlName").value.trim(),
      city: document.getElementById("rlCity").value.trim(),
      scope: document.getElementById("rlScope").value,
      any_kw: document.getElementById("rlAny").value.trim(),
      all_kw: document.getElementById("rlAll").value.trim(),
      recv_kw: document.getElementById("rlRecv").value.trim(),
      enabled: true,
    };
  }

  function restoreBackup(name) {
    apiPost("/api/v2/ledger/restore", { backup: name || "" }).then(function (d) {
      toast(d.message || (d.ok ? "已恢复" : "恢复失败"), d.ok ? "ok" : "danger");
      refreshAll(true);
    });
  }

  // ==================== 全局按钮绑定与启动 ====================
  document.querySelectorAll(".nav-item").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var v = btn.getAttribute("data-view");
      state.view = v;
      renderChrome();
      if (v === "records") loadRecords();
      else if (v === "settings" && state.settingsTab === "rules") loadRules();
      else renderView();
    });
  });

  document.getElementById("chipAccounts").addEventListener("click", function () {
    state.view = "settings";
    state.settingsTab = "accounts";
    renderChrome();
    renderView();
  });
  document.getElementById("chipWecom").addEventListener("click", function () {
    state.view = "settings";
    state.settingsTab = "wecom";
    renderChrome();
    renderView();
  });
  document.getElementById("btnGoAccounts").addEventListener("click", function () {
    state.view = "settings";
    state.settingsTab = "accounts";
    renderChrome();
    renderView();
  });
  document.getElementById("btnGlobalRefresh").addEventListener("click", function () {
    refreshAll(false);
  });
  document.getElementById("btnRestoreFromBanner").addEventListener("click", function () {
    restoreBackup("");
  });
  document.getElementById("btnSyncBg").addEventListener("click", function () {
    apiPost("/api/v2/sync-bg-state", {}).then(function (d) {
      toast(d.ok ? "已同步后台最新查询结果" : "同步失败", d.ok ? "ok" : "danger");
      refreshAll(true);
    });
  });

  refreshAll(true);
})();
