/* 恒安页：规则区是一条时间带，标出现在处在哪一段、每段有几趟。 */
window.HenganPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui;
  var BASES = [["shandong", "山东基地"], ["shangyu", "上虞基地"], ["wuhu", "芜湖基地"]];
  var LOGI = ["已派车", "已到位", "已装车", "在途", "已到达", "场外排队", "卸货中", "已卸货", "已离场"];

  function fullBase(site) { return String(site || "").trim() || "未知基地"; }
  function param(id, key, fallback) { var r = B.policy(id); return (r && r.params[key]) || fallback; }
  function gate() { return param("hg-gate", "gate", "14:00"); }
  function cutoff() { return param("hg-late", "cutoff", "22:00"); }
  function lastPush() { var t = S.hengan && S.hengan.config && S.hengan.config.dailyPush.times; return t && t.length ? t[t.length - 1] : cutoff(); }
  function sources() {
    var st = S.hengan || {}, clock = C.clock().slice(0, 16), today = clock.slice(0, 10);
    return BASES.map(function (b) {
      var hit = (st.scopeResults || []).find(function (x) { return x.key === b[0]; }), us = B.units("hengan").filter(function (u) { return u.base === b[0]; });
      if (st.empty || !hit) return { key: b[0], name: b[1], when: "尚未获取" };
      if (!hit.ok) return { key: b[0], name: b[1], when: "上次获取失败", warn: true };
      // 门槛按获取那一刻判定；过点以后要重新获取，不能在页面上直接放行
      var old = us.some(function (u) { return u.refetch; }) || (hit.updatedAt.slice(0, 10) === today && hit.updatedAt.slice(0, 16) < today + " " + gate() && clock >= today + " " + gate());
      return { key: b[0], name: b[1], warn: old, when: C.mdhm(hit.updatedAt) + " · " + us.length + " 趟" + (old ? "，已过 " + gate() + " 请重取" : "") };
    });
  }
  function groupOptions() {
    var rs = (S.config && S.config.wecom && S.config.wecom.routes) || [];
    var out = [], push = function (g) { if (g && out.indexOf(g) < 0) out.push(g); };
    rs.filter(function (r) { var p = String(r.platform || "").trim(); return !p || p === "*" || p === "hengan"; })
      .forEach(function (r) { push(String(r.groupName || "").trim()); });
    B.units("hengan").forEach(function (u) { if (u.group && u.group.name) push(u.group.name); });
    return out.length ? out : ["恒安群"];
  }
  var GROUPS = [
    { key: "code", label: "能不能发", options: ["可发", "等 14:00", "等发车", "等 22:00", "当日不发", "结果不明", "已发送"], values: function (u) { return [u.label]; } },
    { key: "base", label: "发货基地", options: ["山东基地", "上虞基地", "芜湖基地"], values: function (u) { return [fullBase(u.site)]; } },
    { key: "logi", label: "物流状态", more: true, hideZero: true, options: LOGI, values: function (u) { return u.statuses; } },
    { key: "amount", label: "数量来源", more: true, hideZero: true, options: ["全部实装", "部分实装", "开单量"], values: function (u) { return [u.amount]; } },
    { key: "note", label: "需要留意", more: true, alert: true, hideZero: true, options: ["要人工发", "只走了一部分", "消息已手改"], values: function (u) {
      return [u.manual && "要人工发", u.partial && "只走了一部分", S.drafts[u.id] && "消息已手改"].filter(Boolean);
    } }
  ];

  function rules() {
    var units = B.units("hengan"), g = gate(), c = cutoff(), last = lastPush(), clock = C.clock().slice(11, 16), day = C.clock().slice(0, 10);
    var see = function (group, values, test, text) { var n = units.filter(test).length; return n ? ui.countLink("hengan", group, values, text + " " + n + " 趟") : ""; };
    var is = function (code) { return function (u) { return u.code === code; }; };
    var seg = function (on, title, body) { return "<div" + (on ? ' class="now" aria-current="time"' : "") + "><b>" + title + (on ? "<small>现在 " + clock + "</small>" : "") + "</b><span>" + body + "</span></div>"; };
    var late = units.filter(function (u) { return u.manual; }), r = S.range.hengan, live = !r || (r.from <= day && r.to >= day);
    var html = '<div class="tl">' + seg(live && clock < g, g + " 前", "全部等待，等当天加单完成。" + see("code", ["等 " + g], is("before14"), "等待"))
      + seg(live && clock >= g && clock < c, g + " – " + c, "有实际发车时间才能发。" + see("code", ["可发"], is("ready"), "可发") + see("code", ["等发车", "等 " + c], function (u) { return u.code === "departure" || u.code === "wait22"; }, "等发车"))
      + seg(false, c + " 补查", "已发车的补发；仍无司机且未发车，当日不发。" + see("code", ["当日不发"], is("expired"), "不发"))
      + seg(live && clock >= c, last + " 后才发车", (late.length ? '<b class="bad-t">自动推送不会再发，要人工发。</b>' : "自动推送不会再发，要人工发。") + see("note", ["要人工发"], function (u) { return u.manual; }, "人工处理")) + "</div>";
    var cards = ((S.policy && S.policy.rules) || []).filter(function (x) { return x.page === "hengan" && x.card; });
    return { title: "发送时间", names: [g + " 前等待", "有发车时间才发", c + " 补查", last + " 后人工发"].concat(cards.map(function (x) { return x.title; })),
      html: html + cards.map(function (x) { return ui.ruleCard(x, 0, ""); }).join("") };
  }

  function el(text) { return '<span class="el" title="' + esc(text) + '">' + esc(text) + "</span>"; }
  function differs(a, b) { return a != null && Math.abs(Number(a) - Number(b)) > 0.005; }
  function carTable(rows) {
    return ui.table([[ui.pageBox(rows), 36], ["能不能发", 124], ["发车时间", 74], ["车牌 / 司机", 100], ["基地 → 客户", 0], ["件", 70, 1], ["方", 86, 1], ["吨", 52, 1], ["派车单号", 150]],
      rows.map(function (u) {
        var note = differs(u.openVolume, u.volume) ? "开单 " + num(u.openVolume, 4) : u.amount === "开单量" ? "开单量" : "";
        return ui.row(u, ui.pick(u) + ui.verdict(u) + (u.time ? ui.cell(esc(C.md(u.time)), esc(C.hm(u.time))) : ui.cell("未发车", "计划 " + esc(C.md(u.planned))))
          + ui.cell('<span class="pl">' + esc(u.plate) + "</span>", esc(u.driver || "司机待定")) + ui.cell(el(fullBase(u.site) + " → " + (u.destination || "-")), el(((u.group && u.group.name) ? "发往 " + u.group.name + " · " : "") + (u.warehouses.join("、") || u.address || "")))
          + '<td class="n">' + num(u.qty, 0) + (differs(u.openQty, u.qty) ? '<div class="s">开单 ' + num(u.openQty, 0) + "</div>" : "") + '</td><td class="n">' + num(u.volume, 4)
          + (note ? '<div class="s">' + note + "</div>" : "") + '</td><td class="n">' + num(u.gross, 3) + "</td><td>" + ui.orders(u.orderNos) + "</td>", u.partial ? "part" : "");
      }).join(""));
  }
  function composition(list) {
    var by = {};
    list.forEach(function (u) { by[u.keys[0]] = u; });
    return ((S.hengan && S.hengan.compositionRows) || []).filter(function (r) { return by[r._tripKey]; }).map(function (r) { return { unit: by[r._tripKey], r: r }; });
  }
  function compTable(rows) {
    return ui.table([["", 36], ["车牌 / 司机", 104], ["基地", 62], ["送货客户", 0], ["件（实装）", 74, 1], ["方（实装）", 88, 1], ["吨", 56, 1], ["派车单号", 150]], rows.map(function (x) {
      var r = x.r, u = x.unit;
      return ui.row(u, ui.pick(u) + ui.cell('<span class="pl">' + esc(r["车牌号"]) + "</span>", esc(r["司机名字"])) + "<td>" + esc(fullBase(r["服务平台"])) + "</td>"
        + ui.cell(el(r["构成"]), el(r["收货地址"])) + '<td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + (r._hasReal && differs(r["开单方数"], r["方数"]) ? '<div class="s">开单 ' + num(r["开单方数"], 4) + "</div>" : "")
        + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + ui.orders(String(r["派车单号"] || "").split(/[、,，;；\s]+/).filter(Boolean)) + "</td>");
    }).join(""));
  }
  function custTable(rows) {
    return ui.table([["", 14], ["送货客户", 0], ["发货基地", 120], ["车次", 54, 1], ["件（实装）", 90, 1], ["方（实装）", 100, 1], ["吨", 70, 1], ["最近发车", 100]], rows.map(function (r) {
      return '<tr class="cust" data-a="custSee" data-v="' + esc(r["客户"]) + '"><td></td><td><b>' + esc(r["客户"]) + '</b><div class="s">点这一行，筛出它的车</div></td><td>' + esc(fullBase(r["服务平台"])) + '</td><td class="n">' + r["车次"]
        + '</td><td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + '</td><td class="n">' + num(r["毛重"], 3) + '</td><td class="nw">' + esc(C.mdhm(r["最近发车"])) + "</td></tr>";
    }).join(""));
  }
  function paneMore(u) {
    return '<div class="h3">派车单 ' + u.lines.length + ' 张</div><ul class="lines">' + u.lines.map(function (d) {
      return '<li><span class="nw">' + esc(d.cp) + "</span>" + C.docBadge(d.status) + '<span class="s">' + esc([d.time ? C.mdhm(d.time) + " 发车" : "没有发车时间",
        d.realVolume != null ? "实装 " + num(d.realVolume, 4) + " 方" : "开单 " + num(d.volume, 4) + " 方"].join(" · ")) + "</span></li>";
    }).join("") + '</ul><div class="h3">收货地址</div><p class="s brk">' + esc(u.address || "没有") + '</p><p class="s">' + esc([u.driver || "司机待定", u.phone, u.site].filter(Boolean).join(" · ")) + "</p>";
  }
  C.actions({ custSee: function (name) { var s = B.stateOf("hengan"); s.view.hengan = "car"; s.q.hengan = name; C.resetPages(); C.render(); } });

  B.register({
    platform: "hengan", title: "恒安 · 恒快发", url: "https://hkf.hengan.com/hadc-tenant/transport/dispatch/", sourceWord: "基地",
    searchHint: "车牌、司机、电话、单号、客户、地址",
    tabs: [{ key: "hengan", name: "恒安", unit: "趟" }],
    views: { hengan: [["car", "按车"], ["comp", "订单构成"], ["cust", "客户汇总"]] },
    flat: { comp: composition, cust: function (list) { return C.customerTotals(composition(list).map(function (x) { return x.r; })); } },
    sources: sources,
    fetchLabel: function (keys) {
      var n = BASES.filter(function (b) { return keys.indexOf(b[0]) >= 0; }).map(function (b) { return b[1]; });
      return "获取恒安（" + (n.length === 1 ? "仅" + n[0] : n.length === BASES.length ? "三个基地" : n.join("+") || "未选基地") + "）";
    },
    fetchNote: function (keys) { return keys.length && keys.length < BASES.length ? "没勾的基地保留上次结果" : "每个基地各取各的，互不影响"; },
    groups: function () {
      GROUPS[0].options[1] = "等 " + gate(); GROUPS[0].options[3] = "等 " + cutoff();
      var gOpts = groupOptions();
      var grp = {
        key: "group", label: "目标群", options: gOpts,
        fixed: gOpts.length <= 1, fixedTip: gOpts.length <= 1 ? "在「分群与模拟」中调整" : "",
        values: function (u) { return [(u.group && u.group.name) || "恒安群"]; }
      };
      return GROUPS.slice(0, 2).concat([grp], GROUPS.slice(2));
    },
    rules: rules,
    table: function (tab, view, rows) { return view === "comp" ? compTable(rows) : view === "cust" ? custTable(rows) : carTable(rows); },
    paneTitle: function (u) { return u.plate; },
    paneSub: function (u) { return [u.driver || "司机待定", u.site, u.lines.length > 1 ? u.lines.length + " 张派车单合成 1 趟" : ""].filter(Boolean).join(" · "); },
    paneMore: paneMore
  });
};
