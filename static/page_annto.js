/* 安得页：普通中心（一行一趟）与芜湖清水（一行一个司机，下面挂 CP）。两页列相同，只是合车时认的对象不同。 */
window.AnntoPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui, VM = window.VM;
  var SITES = ["合肥基干中心", "无锡基干中心", "武汉基干中心", "重庆基干中心", "芜湖基干中心", "滁州服务中心", "潍坊配送中心"];
  var STATUS = ["待到车", "待装车", "在途", "抵达", "待签收", "完成"];
  var SOURCES = ["拍照识别", "固定车牌", "近30天常用", "最大一单"];   // 与 server.PLATE_SOURCES 一致
  // 青佳账号不限中心；这里按业务习惯写明覆盖范围，清水和只写 Excel 的中心以后端配置为准
  var MAIN_SCOPE = "合肥/武汉/重庆/滁州/潍坊/芜湖/无锡自有";

  function siteKey(site) { return String(site || "").replace(/(基干|服务|配送)中心$/, "") || "未知中心"; }
  function siteOptions() {
    var observed = {};
    B.units("annto").forEach(function (u) {
      if (u.page === "normal" && u.site) observed[siteKey(u.site)] = u.site;
    });
    var out = [], seen = {};
    SITES.forEach(function (s) {
      var real = observed[siteKey(s)] || s;
      if (!seen[real]) { seen[real] = 1; out.push(real); }
    });
    Object.keys(observed).forEach(function (k) {
      var real = observed[k];
      if (!seen[real]) { seen[real] = 1; out.push(real); }
    });
    return out;
  }
  function accounts() { return (S.policy && S.policy.anntoAccounts) || [{ key: "main", name: "青佳", sites: [], cities: [] }, { key: "zhilian", name: "智链", sites: ["无锡基干中心"], cities: [] }]; }
  function special() { return (S.policy && S.policy.driverSites) || ["芜湖清水基干中心"]; }
  function when(key) {
    var st = S.annto || {}, hit = (st.scopeResults || st.accountResults || []).find(function (x) { return (x.key || x.id) === key; });
    if (st.empty || !hit) return { when: "尚未获取" };
    if (!hit.ok) return { when: "上次获取失败", warn: true };
    var n = B.units("annto").filter(function (u) { return u.accountId === key; }).length;
    return { when: C.mdhm(hit.updatedAt || st.exportedAt) + " · " + n + " 车" };
  }
  function sources() {
    return accounts().map(function (a) {
      var scope = a.sites.length ? "仅" + esc(a.sites.join("/")) + " · " + a.cities.length + " 城报价"
        : esc(MAIN_SCOPE) + ' · <button class="star" data-a="boardTab" data-v="qingshui" title="切到芜湖清水分页">★' + esc(special().join("/")) + "</button> · "
          + esc(((S.policy && S.policy.excelOnlySites) || ["佛山基干中心"]).join("/")) + "仅导 Excel";
      return Object.assign({ key: a.key, name: a.name, scope: scope }, when(a.key));
    });
  }
  function names(keys) { return accounts().filter(function (a) { return keys.indexOf(a.key) >= 0; }).map(function (a) { return a.name; }); }

  function groupOptions(tab) {
    var rs = (S.config && S.config.wecom && S.config.wecom.routes) || [];
    var out = [], push = function (g) { if (g && out.indexOf(g) < 0) out.push(g); };
    if (tab === "qingshui") {
      special().forEach(function (s) {
        var hit = VM.matchRoute(rs, "annto", s);
        if (hit && hit.route && hit.route.groupName) push(String(hit.route.groupName).trim());
      });
      B.units("annto").forEach(function (u) { if (u.page === "qingshui" && u.group && u.group.name) push(u.group.name); });
      return out.length ? out : ["默认推送群"];
    }
    rs.filter(function (r) { var p = String(r.platform || "").trim(); return !p || p === "*" || p === "annto"; })
      .forEach(function (r) { push(String(r.groupName || "").trim()); });
    B.units("annto").forEach(function (u) { if (u.page === "normal" && u.group && u.group.name) push(u.group.name); });
    return out.length ? out : ["默认推送群"];
  }
  // line 是筛选区的第几行：1 能不能发，2 发货地，3 目标群；同一行里按这里的先后排
  function filterGroups(tab) {
    var qs = tab === "qingshui", gOpts = groupOptions(tab), names = accounts().map(function (a) { return a.name; });
    var mainName = (accounts().find(function (a) { return a.key === "main"; }) || { name: "青佳" }).name, sites = qs ? special() : siteOptions();
    var lock = function (g, on, tip) { return on ? Object.assign(g, { fixed: true, fixedTip: tip }) : g; };
    return [
      { key: "code", line: 1, label: "能不能发", options: ["可发", "未齐套", "齐套未核实", "待补发", "结果不明", "已发送", "未发车"].concat(qs ? ["新旧单混装"] : []), values: function (u) { return [u.label]; } },
      { key: "note", line: 1, label: "需要留意", alert: true, hideZero: true, options: [VM.TAGS.old, VM.TAGS.nomatch].concat(qs ? [] : [VM.TAGS.transit], [VM.TAGS.edited]), values: ui.tags },
      lock({ key: "site", line: 2, label: "发货地", options: sites, values: function (u) { return [u.site || (qs ? sites[0] : "未知中心")]; } }, qs && sites.length <= 1, "本页固定范围"),
      lock({ key: "account", line: 2, label: "所属账号", options: qs ? [mainName] : names, values: function (u) { return [u.account || mainName]; } }, qs, "本页固定范围"),
      lock({ key: "group", line: 3, label: "目标群", options: gOpts, values: function (u) { return [(u.group && u.group.name) || "默认推送群"]; } }, gOpts.length <= 1, "在「分群与模拟」中调整"),
      { key: "status", line: 3, label: "平台状态", hideZero: true, options: STATUS, values: function (u) { return u.statuses.map(VM.statusText); } },
      { key: "basis", line: 3, label: "车牌依据", hideZero: true, options: SOURCES.concat(["平台登记"]), values: function (u) { return u.plateSource ? [u.plateSource] : []; } }
    ];
  }

  // ---------- 规则 ----------
  function rules(tab) {
    var list = ((S.policy && S.policy.rules) || []).filter(function (r) { return r.page === tab && r.card; }), units = B.units("annto").filter(function (u) { return u.page === tab; });
    var count = function (codes) { return units.filter(function (u) { return codes.indexOf(u.code) >= 0; }); };
    var see = function (codes, text) {
      var us = count(codes), labels = us.map(function (u) { return u.label; }).filter(function (x, i, a) { return a.indexOf(x) === i; });
      return us.length ? ui.countLink(tab, "code", labels, text(us.length)) : "";
    };
    var extra = {
      "annto-ready": function () { return see(["held", "unverified"], function (n) { return n + " 车先不发"; }); },
      "qs-ready": function () { return see(["held", "unverified"], function (n) { return n + " 车先不发"; }); },
      "annto-repost": function () { return see(["repost"], function (n) { return n + " 车待补发"; }); },
      "qs-repost": function () { return see(["repost"], function (n) { return n + " 车待补发"; }); },
      "annto-dedupe": function () { return see(["sent"], function (n) { return n + " 车已发送"; }); },
      "qs-mixed": function () { return see(["mixed"], function (n) { return n + " 车待核对"; }); },
      "annto-excel-only": function () {
        var n = (S.annto && S.annto.excelOnlyCount) || 0;
        return n ? ' <button class="lk" data-a="exportExcelOnly"' + (S.busy.exporting ? " disabled" : "") + ">导出本次 " + n + " 车</button>" : " 本次 0 车";
      }
    };
    var qs = tab === "qingshui";
    return { title: qs ? "本页规则<small>只用于" + esc(special().join("、")) + "</small>" : "本页规则", names: list.map(function (r) { return r.title; }),
      html: list.map(function (r, i) { return ui.ruleCard(r, i + 1, extra[r.id] ? extra[r.id]() : "", qs); }).join("") };
  }

  // ---------- 表格 ----------
  // 规则编号标到对应的列头上：先在这里写规则和列的对应，编号按规则清单的顺序取，不写死
  var RULE_COL = { "annto-ready": "whole", "annto-full": "time", "annto-repost": "plate", "annto-dedupe": "no",
    "qs-driver": "driver", "qs-ready": "whole", "qs-plate": "basis", "qs-repost": "plate", "qs-mixed": "code" };
  function columns(tab) {
    var qs = tab === "qingshui", no = {};
    ((S.policy && S.policy.rules) || []).filter(function (r) { return r.page === tab && r.card; }).forEach(function (r, i) { if (RULE_COL[r.id]) no[RULE_COL[r.id]] = i + 1; });
    return {
      rule: no,
      name: { basis: "车牌依据", qty: "台", no: "CP 单号" },
      cap: { time: "平台叫确认时间", basis: "从哪认出来", driver: qs ? "按他合成一车" : "电话", to: "仓库简称 · 详细地址" },
      cells: function (u) {
        var none = !u.keys.length, amount = function (v, d) { return none ? "-" : num(v, d); };
        return {
          time: u.time ? ui.two(esc(C.mdhm(u.time)), u.since && C.md(u.since) !== C.md(u.time) ? esc(C.md(u.since)) + " 起装" : "") : ui.two("未发车", "建单 " + esc(C.md(u.createdAt))),
          plate: ui.two('<span class="pl' + (qs ? "" : " key") + '">' + esc(u.plate || "未定") + "</span>",
            (VM.transitDiffers(u) ? '<span class="warn-t nw">在途 ' + esc(u.transitPlate) + "</span> " : "") + '<span class="only-s">' + basis(u.plateSource) + "</span>"),
          basis: basis(u.plateSource) || "-",
          driver: ui.two('<span class="' + (qs ? "key" : "") + '">' + esc(u.driver || "没有司机") + "</span>", esc(u.phone)),
          to: ui.two(ui.el(u.destination || "-"), '<span class="to1">' + (u.fallbackName ? ui.mini(VM.TAGS.nomatch, "warn") : "") + ui.el(u.address || "") + "</span>"),
          qty: amount(u.qty, 0), volume: ui.two(amount(u.volume, 4)), gross: amount(u.gross, 3)
        };
      },
      sub: function (d) {
        var out = d.counted ? "" : ' <span class="warn-t" title="还没装车，没有计入这一车的合计">未计入</span>';
        return { code: d.sentAt ? ui.mini(C.md(d.sentAt) + " 已发", "red") : "", time: d.time ? esc(C.mdhm(d.time)) : "未发车", plate: '<span class="nw">' + esc(d.plate || "-") + "</span>", basis: '<span class="s">在途车牌</span>',
          to: ui.el([d.dest || "-", d.address].filter(Boolean).join(" · ")), qty: num(d.qty, 0), volume: num(d.volume, 4), gross: d.counted ? num(d.gross, 3) : out };
      }
    };
  }
  function basis(text) { return ui.mini(text, text === SOURCES[0] ? "ok" : ""); }

  // ---------- 详情 ----------
  function plateBox(u) {
    if (u.kind !== "truck" || !u.keys.length) return "";
    var edit = S.plateEdit && S.plateEdit.id === u.id;
    var h = '<div class="plate-box"><div class="row"><span>真实车牌 <b class="pl">' + esc(u.plate || "未定") + '</b></span><span class="s">来自' + esc(u.plateSource || "-") + '</span><span class="grow"></span>'
      + (edit ? "" : '<button class="sb" data-a="plateEdit" data-v="' + esc(u.id) + '">修改固定车牌</button>') + "</div>";
    if (edit) h += '<div class="row"><input id="plateNew" class="in" data-f="plateNew" aria-label="新的固定车牌" placeholder="完整车牌，例如 皖N12345" value="' + esc(S.plateEdit.value) + '">'
      + '<button class="b1" data-a="plateSave"' + (S.busy.plate ? " disabled" : "") + '>保存</button><button class="b" data-a="plateCancel">取消</button></div>'
      + '<p class="s">司机换车时用。保存后立即生效，以后也按它发。有拍照识别的车仍优先用识别结果。</p>';
    else if (u.fixedPlate && u.fixedPlate !== u.plate) h += '<p class="s">固定车牌是 ' + esc(u.fixedPlate) + "，这一车有拍照识别，优先用识别结果。</p>";
    return h + "</div>";
  }
  function paneMore(u) {
    var h = '<div class="h3">单据 ' + u.lines.length + ' 张</div><ul class="lines">' + u.lines.map(function (d) {
      return '<li><span class="nw">' + esc(d.cp) + "</span>" + C.docBadge(d.status) + '<span class="s">' + esc([d.time ? C.mdhm(d.time) : "未发车", d.plate && "在途 " + d.plate,
        num(d.volume, 4) + " 方" + (d.counted ? "" : "，未计入")].filter(Boolean).join(" · ")) + "</span></li>";
    }).join("") + "</ul>";
    return h + '<div class="h3">收货地址</div><p class="s brk">' + esc(u.address || "没有") + '</p><p class="s">' + esc([u.driver, u.phone, u.site, u.account].filter(Boolean).join(" · ")) + "</p>";
  }

  C.actions({
    exportExcelOnly: function () { C.exportKeys("annto", { scope: "excelOnly" }); },
    plateEdit: function (id) { var u = B.find(id); S.plateEdit = { id: id, value: u.fixedPlate || u.plate || "" }; C.render(); document.getElementById("plateNew").select(); },
    plateCancel: function () { S.plateEdit = null; C.render(); },
    plateSave: function () {
      var u = B.find(S.plateEdit.id);
      S.busy.plate = 1; C.render();
      C.api("/api/v2/driver-plate", { site: u.site, driver: u.driver, plate: S.plateEdit.value }).then(function (d) {
        delete S.busy.plate;
        C.say(d.message || (d.ok ? "已保存。" : "没有保存成功"), !d.ok);
        if (!d.ok) { C.render(); return; }
        S.plateEdit = null;
        C.refresh();
      });
    }
  });

  B.register({
    platform: "annto", title: "安得 · 数字化运营平台", url: "https://el.annto.com/#/microLsp/performance/dispatch-order", sourceWord: "账号",
    searchHint: "车牌、司机、电话、单号、仓库、地址",
    tabs: [{ key: "normal", name: "普通中心", unit: "车" }, { key: "qingshui", name: "芜湖清水", unit: "车" }],
    sources: sources,
    fetchLabel: function (keys) { var n = names(keys); return "获取安得（" + (n.length === 1 ? "仅" + n[0] : n.join("+") || "未选账号") + "）"; },
    fetchNote: function (keys) { return keys.indexOf("main") >= 0 || !keys.length ? "一次拉取，同时更新普通中心与芜湖清水" : "只更新无锡报价线路，芜湖清水不变"; },
    groups: function (tab) { return filterGroups(tab); },
    rules: rules,
    columns: columns,
    paneTitle: function (u) { return u.kind === "truck" ? u.driver || "没有司机" : u.plate || "没有车牌"; },
    paneSub: function (u) {
      return u.kind === "truck" ? (u.keys.length ? u.lines.filter(function (x) { return x.counted; }).length + " 张 CP 合成 1 条消息" + (u.since && C.md(u.since) !== C.md(u.time) ? "，" + C.md(u.since) + " 到 " + C.md(u.time) + " 装车" : "") : "还没发车")
        : [u.driver, u.site || "未知中心", u.account].filter(Boolean).join(" · ");
    },
    paneTop: plateBox, paneMore: paneMore
  });
};
