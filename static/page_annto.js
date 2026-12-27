/* 安得页：普通中心（一行一趟）与芜湖清水（一行一个司机，下面挂 CP）。 */
window.AnntoPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui, VM = window.VM;
  var SITES = ["合肥基干中心", "无锡基干中心", "武汉基干中心", "重庆基干中心", "芜湖基干中心", "滁州服务中心", "潍坊配送中心"];
  var STATUS = ["待到车", "待装车", "在途", "抵达", "待签收", "完成"];
  var SOURCES = ["装货识别", "已固定车号", "30 天最多", "最大体积"];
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
    if (st.empty || !hit) return { when: "还没取过" };
    if (!hit.ok) return { when: "上次没取成功", warn: true };
    var n = B.units("annto").filter(function (u) { return u.accountId === key; }).length;
    return { when: C.mdhm(hit.updatedAt || st.exportedAt) + " · " + n + " 辆" };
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

  function groupOptions() {
    var rs = (S.config && S.config.wecom && S.config.wecom.routes) || [];
    return rs.filter(function (r) { var p = String(r.platform || "").trim(); return !p || p === "*" || p === "annto"; })
      .map(function (r) { return String(r.groupName || "").trim(); }).filter(Boolean);
  }
  function filterGroups(tab) {
    var g = { key: "group", label: "目标群", options: groupOptions(), values: function (u) { return [(u.group && u.group.name) || "未分配群"]; } };
    var base = (GROUPS[tab] || []).map(function (item) {
      return item.key === "site" ? Object.assign({}, item, { options: siteOptions() }) : item;
    });
    return [base[0], g].concat(base.slice(1));
  }

  var NOTES = { key: "note", label: "需要留意", options: ["含已发的单", "简称未命中", "装货与在途车牌不同", "消息已手改"], values: function (u) {
    return [u.hasSent && "含已发的单", u.fallbackName && "简称未命中",
      u.page === "normal" && u.transitPlate && u.plate !== u.transitPlate && "装货与在途车牌不同", S.drafts[u.id] && "消息已手改"].filter(Boolean);
  } };
  var GROUPS = {
    normal: [
      { key: "code", label: "能不能发", options: ["可发", "未齐套", "齐套未核实", "待补发", "结果不明", "已发送", "未发车"], values: function (u) { return [u.label]; } },
      { key: "site", label: "服务平台", options: SITES, values: function (u) { return [u.site || "未知中心"]; } },
      { key: "status", label: "单据状态", options: STATUS, values: function (u) { return u.statuses.map(function (x) { return x === "30" ? "未发车(30)" : x; }); } },
      { key: "account", label: "所属账号", options: ["青佳", "智链"], values: function (u) { return [u.account]; } },
      NOTES
    ],
    qingshui: [
      { key: "code", label: "能不能发", options: ["可发", "没装完", "装齐未核实", "待补发", "结果不明", "已发送", "未发车", "含已发旧单"], values: function (u) { return [u.label]; } },
      { key: "source", label: "车牌来源", options: SOURCES, values: function (u) { return u.plateSource ? [u.plateSource] : []; } },
      Object.assign({}, NOTES, { options: ["含已发的单", "简称未命中", "消息已手改"] })
    ]
  };

  // ---------- 规则 ----------
  function rules(tab) {
    var list = ((S.policy && S.policy.rules) || []).filter(function (r) { return r.page === tab && r.card; }), units = B.units("annto").filter(function (u) { return u.page === tab; });
    var count = function (codes) { return units.filter(function (u) { return codes.indexOf(u.code) >= 0; }); };
    var see = function (codes, text) {
      var us = count(codes), labels = us.map(function (u) { return u.label; }).filter(function (x, i, a) { return a.indexOf(x) === i; });
      return us.length ? ui.countLink(tab, "code", labels, text(us.length)) : "";
    };
    var extra = {
      "annto-ready": function () { return see(["held", "unverified"], function (n) { return n + " 辆没放行"; }); },
      "qs-ready": function () { return see(["held", "unverified"], function (n) { return n + " 车没放行"; }); },
      "annto-repost": function () { return see(["repost"], function (n) { return n + " 辆待补发"; }); },
      "qs-repost": function () { return see(["repost"], function (n) { return n + " 车待补发"; }); },
      "annto-dedupe": function () { return see(["sent"], function (n) { return n + " 辆已发"; }); },
      "qs-mixed": function () { return see(["mixed"], function (n) { return n + " 车待核对"; }); },
      "annto-excel-only": function () {
        var n = (S.annto && S.annto.excelOnlyCount) || 0;
        return n ? ' <button class="lk" data-a="exportExcelOnly"' + (S.busy.exporting ? " disabled" : "") + ">导出本次 " + n + " 辆</button>" : " 本次 0 辆";
      }
    };
    return { title: tab === "qingshui" ? "清水规则" : "本页规则", names: list.map(function (r) { return r.title; }),
      html: list.map(function (r, i) { return ui.ruleCard(r, tab === "qingshui" ? i + 1 : 0, extra[r.id] ? extra[r.id]() : ""); }).join("") };
  }

  // ---------- 表格 ----------
  function amounts(u) { return '<td class="n">' + num(u.qty, 0) + '</td><td class="n">' + num(u.volume, 4) + '</td><td class="n">' + num(u.gross, 3) + "</td>"; }
  function el(text) { return '<span class="el" title="' + esc(text) + '">' + esc(text) + "</span>"; }
  function carTable(rows) {
    return ui.table([[ui.pageBox(rows), 36], ["能不能发", 116], ["确认时间", 62], ["车牌 / 司机", 104], ["服务平台 → 收货仓", 0], ["台", 46, 1], ["方", 76, 1], ["吨", 52, 1], ["CP 单号", 156]],
      rows.map(function (u) {
        var transit = u.transitPlate && u.transitPlate !== u.plate ? "在途 " + esc(u.transitPlate) : "";
        return ui.row(u, ui.pick(u) + ui.verdict(u)
          + (u.time ? ui.cell(esc(C.md(u.time)), esc(C.hm(u.time))) : ui.cell("未发车", "建单 " + esc(C.md(u.createdAt))))
          + ui.cell('<span class="pl">' + esc(u.plate || "没有车牌") + "</span>", esc(u.driver) + (transit ? '<div class="nw">' + transit + "</div>" : ""))
          + ui.cell(el((u.site || "未知中心") + " → " + (u.destination || "-")), el(((u.group && u.group.name) ? "发往 " + u.group.name + " · " : "") + (u.address || ""))) + amounts(u)
          + "<td>" + ui.orders(u.orderNos) + "</td>", u.kind === "pending" ? "dim" : "");
      }).join(""));
  }
  function cpTable(rows) {
    return ui.table([["", 36], ["CP 单号", 160], ["单据状态", 72], ["确认时间", 88], ["车牌 / 司机", 104], ["服务平台 → 收货仓", 0], ["台", 46, 1], ["方", 76, 1], ["吨", 52, 1]],
      rows.map(function (x) {
        var u = x.unit, d = x.line;
        return ui.row(u, ui.pick(u) + '<td><span class="nw">' + esc(d.cp) + "</span></td><td>" + C.docBadge(d.status) + '</td><td class="nw">' + esc(d.time ? C.mdhm(d.time) : "未发车") + "</td>"
          + ui.cell('<span class="pl">' + esc(d.plate || "-") + "</span>", esc(u.driver)) + ui.cell(el((u.site || "未知中心") + " → " + (d.dest || "-")), el(d.address)) + amounts(d));
      }).join(""));
  }
  function truckTable(rows) {
    var fold = B.stateOf("annto").fold;
    return ui.table([[ui.pageBox(rows), 36], ["能不能发", 122], ["司机", 104], ["真实车牌", 104], ["装齐", 78], ["收货仓", 0], ["台", 50, 1], ["方", 80, 1], ["吨", 50, 1]],
      rows.map(function (u) {
        var open = VM.unfolded(u, fold), n = u.lines.length;
        var main = ui.row(u, ui.pick(u) + ui.verdict(u) + ui.cell('<b class="drv">' + esc(u.driver || "没有司机") + "</b>", esc(u.phone))
          + ui.cell('<span class="pl">' + esc(u.plate || "未定") + "</span>", esc(u.plateSource || "发车后确定"))
          + ui.cell("<b>" + (u.code === "unverified" ? "?" : u.readyCount) + " / " + u.totalCount + "</b>",
            n ? '<button class="lk nw" data-a="foldOne" data-v="' + esc(u.id) + '" aria-expanded="' + open + '">' + (open ? "收起 CP ▴" : n + " 张 CP ▾") + "</button>" : "")
          + ui.cell(el(u.destination || "-"), el(((u.group && u.group.name) ? "发往 " + u.group.name + " · " : "") + (u.address || ""))) + (u.keys.length ? amounts(u) : '<td class="n">-</td><td class="n">-</td><td class="n">-</td>'),
          "truck" + (u.hasSent ? " old" : ""));
        return main + (open ? u.lines.map(function (d) {
          var out = d.counted ? "" : ' class="n out" title="还没装车，没有计入这一车的合计"', cls = d.counted ? ' class="n"' : out;
          return '<tr data-row="' + esc(u.id) + '" class="cp' + (S.open === u.id ? " open" : "") + '"><td class="pickcell"></td><td colspan="2"><span class="nw">└ ' + esc(d.cp) + "</span>"
            + (d.sentAt ? '<span class="mini red">' + esc(C.md(d.sentAt)) + " 已发</span>" : "") + '</td><td class="nw">' + (d.plate ? "在途 " + esc(d.plate) : "没有车牌") + "</td><td>"
            + '<span class="' + (d.ready ? "" : "warn-t b7") + '">' + esc(d.status) + "</span></td><td>" + el((d.dest || "-") + " · " + (d.time ? C.mdhm(d.time) : "建单 " + C.mdhm(d.createdAt)))
            + "</td><td" + cls + ">" + num(d.qty, 0) + "</td><td" + cls + ">" + num(d.volume, 4) + "</td><td" + (d.counted ? cls : ' class="s nw"') + ">" + (d.counted ? num(d.gross, 3) : "未计入") + "</td></tr>";
        }).join("") : "");
      }).join(""), { cls: "tree" });
  }

  // ---------- 详情 ----------
  function plateBox(u) {
    if (u.kind !== "truck" || !u.keys.length) return "";
    var edit = S.plateEdit && S.plateEdit.id === u.id;
    var h = '<div class="plate-box"><div class="row"><span>真实车牌 <b class="pl">' + esc(u.plate || "未定") + '</b></span><span class="s">来自' + esc(u.plateSource || "-") + '</span><span class="grow"></span>'
      + (edit ? "" : '<button class="sb" data-a="plateEdit" data-v="' + esc(u.id) + '">修改固定车牌</button>') + "</div>";
    if (edit) h += '<div class="row"><input id="plateNew" class="in" data-f="plateNew" aria-label="新的固定车牌" placeholder="完整车牌，例如 皖N12345" value="' + esc(S.plateEdit.value) + '">'
      + '<button class="b1" data-a="plateSave"' + (S.busy.plate ? " disabled" : "") + '>保存</button><button class="b" data-a="plateCancel">取消</button></div>'
      + '<p class="s">司机换车时用。保存后立即生效，以后也按它发。有装货识别的车仍优先用识别结果。</p>';
    else if (u.fixedPlate && u.fixedPlate !== u.plate) h += '<p class="s">固定车牌是 ' + esc(u.fixedPlate) + "，这一车有装货识别，优先用识别结果。</p>";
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
    tabs: [{ key: "normal", name: "普通中心", unit: "辆" }, { key: "qingshui", name: "芜湖清水", unit: "车" }],
    views: { normal: [["car", "按车"], ["cp", "订单明细"]], qingshui: [["car", "按司机"]] },
    flat: { cp: function (list) { return list.reduce(function (a, u) { return a.concat(u.lines.map(function (x) { return { unit: u, line: x }; })); }, []); } },
    sources: sources,
    fetchLabel: function (keys) { var n = names(keys); return "获取安得（" + (n.length === 1 ? "仅" + n[0] : n.join("+") || "未选账号") + "）"; },
    fetchNote: function (keys) { return keys.indexOf("main") >= 0 || !keys.length ? "一次拉取，同时更新普通中心与芜湖清水" : "只更新无锡报价线路，芜湖清水不变"; },
    groups: function (tab) { return filterGroups(tab); },
    rules: rules,
    tools: function (s) {
      return s.tab === "qingshui" ? '<button class="sb" data-a="foldAll" data-v="open">全部展开 CP</button><button class="sb" data-a="foldAll" data-v="close">全部收起 CP</button><span class="s">数据来自青佳</span>' : "";
    },
    table: function (tab, view, rows) { return tab === "qingshui" ? truckTable(rows) : view === "cp" ? cpTable(rows) : carTable(rows); },
    paneTitle: function (u) { return u.kind === "truck" ? u.driver || "没有司机" : u.plate || "没有车牌"; },
    paneSub: function (u) {
      return u.kind === "truck" ? (u.keys.length ? u.lines.filter(function (x) { return x.counted; }).length + " 张 CP 合成 1 条消息" + (u.since && C.md(u.since) !== C.md(u.time) ? "，" + C.md(u.since) + " 到 " + C.md(u.time) + " 装车" : "") : "还没发车")
        : [u.driver, u.site || "未知中心", u.account].filter(Boolean).join(" · ");
    },
    paneTop: plateBox, paneMore: paneMore
  });
};
