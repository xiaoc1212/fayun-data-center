/* 恒安页：表格、筛选和详情。时间带与晚车提醒在下一步加上。 */
window.HenganPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui;
  var BASES = [["shandong", "山东"], ["shangyu", "上虞"], ["wuhu", "芜湖"]];
  var LOGI = ["已派车", "已到位", "已装车", "在途", "已到达", "场外排队", "卸货中", "已卸货", "已离场"];

  function short(site) { return String(site || "").replace(/基地$/, "") || "未知基地"; }
  function param(id, key, fallback) { var r = B.policy(id); return (r && r.params[key]) || fallback; }
  function gate() { return param("hg-gate", "gate", "14:00"); }
  function cutoff() { return param("hg-late", "cutoff", "22:00"); }
  function sources() {
    var st = S.hengan || {};
    return BASES.map(function (b) {
      var hit = (st.scopeResults || []).find(function (x) { return x.key === b[0]; }), us = B.units("hengan").filter(function (u) { return u.base === b[0]; });
      if (st.empty || !hit) return { key: b[0], name: b[1], when: "还没取过" };
      if (!hit.ok) return { key: b[0], name: b[1], when: "上次没取成功", warn: true };
      return { key: b[0], name: b[1], when: C.mdhm(hit.updatedAt) + " · " + us.length + " 趟" };
    });
  }
  var GROUPS = [
    { key: "code", label: "能不能发", options: ["可发", "等 14:00", "等发车", "等 22:00", "当日不发", "结果不明", "已发送"], values: function (u) { return [u.label]; } },
    { key: "logi", label: "物流状态", options: LOGI, values: function (u) { return u.statuses; } },
    { key: "base", label: "表格只看", options: ["山东", "上虞", "芜湖"], values: function (u) { return [short(u.site)]; } },
    { key: "amount", label: "数量来源", options: ["全部实装", "部分实装", "开单量"], values: function (u) { return [u.amount]; } },
    { key: "note", label: "需要留意", options: ["要人工发", "只走了一部分", "消息已手改"], values: function (u) {
      return [u.manual && "要人工发", u.partial && "只走了一部分", S.drafts[u.id] && "消息已手改"].filter(Boolean);
    } }
  ];

  function rules() {
    var cards = ((S.policy && S.policy.rules) || []).filter(function (x) { return x.page === "hengan" && x.card; });
    return { title: "本页规则", names: cards.map(function (x) { return x.title; }), html: cards.map(function (x) { return ui.ruleCard(x, 0, ""); }).join("") };
  }

  function el(text) { return '<span class="el" title="' + esc(text) + '">' + esc(text) + "</span>"; }
  function differs(a, b) { return a != null && Math.abs(Number(a) - Number(b)) > 0.005; }
  function carTable(rows) {
    return ui.table([[ui.pageBox(rows), 36], ["能不能发", 124], ["发车时间", 74], ["车牌 / 司机", 100], ["基地 → 客户", 0], ["件", 70, 1], ["方", 86, 1], ["吨", 52, 1], ["派车单号", 150]],
      rows.map(function (u) {
        var note = differs(u.openVolume, u.volume) ? "开单 " + num(u.openVolume, 4) : u.amount === "开单量" ? "开单量" : "";
        return ui.row(u, ui.pick(u) + ui.verdict(u) + (u.time ? ui.cell(esc(C.md(u.time)), esc(C.hm(u.time))) : ui.cell("未发车", "计划 " + esc(C.md(u.planned))))
          + ui.cell('<span class="pl">' + esc(u.plate) + "</span>", esc(u.driver || "司机待定")) + ui.cell(el(short(u.site) + " → " + (u.destination || "-")), el(u.warehouses.join("、") || u.address))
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
      return ui.row(u, ui.pick(u) + ui.cell('<span class="pl">' + esc(r["车牌号"]) + "</span>", esc(r["司机名字"])) + "<td>" + esc(short(r["服务平台"])) + "</td>"
        + ui.cell(el(r["构成"]), el(r["收货地址"])) + '<td class="n">' + num(r["台数"], 0) + '</td><td class="n">' + num(r["方数"], 4) + (r._hasReal && differs(r["开单方数"], r["方数"]) ? '<div class="s">开单 ' + num(r["开单方数"], 4) + "</div>" : "")
        + '</td><td class="n">' + num(r["毛重"], 3) + "</td><td>" + ui.orders(String(r["派车单号"] || "").split(/[、,，;；\s]+/).filter(Boolean)) + "</td>");
    }).join(""));
  }
  function custTable(rows) {
    return ui.table([["", 14], ["送货客户", 0], ["发货基地", 120], ["车次", 54, 1], ["件（实装）", 90, 1], ["方（实装）", 100, 1], ["吨", 70, 1], ["最近发车", 100]], rows.map(function (r) {
      return '<tr class="cust" data-a="custSee" data-v="' + esc(r["客户"]) + '"><td></td><td><b>' + esc(r["客户"]) + '</b><div class="s">点这一行，筛出它的车</div></td><td>' + esc(short(r["服务平台"])) + '</td><td class="n">' + r["车次"]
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
      return GROUPS;
    },
    rules: rules,
    table: function (tab, view, rows) { return view === "comp" ? compTable(rows) : view === "cust" ? custTable(rows) : carTable(rows); },
    paneTitle: function (u) { return u.plate; },
    paneSub: function (u) { return [u.driver || "司机待定", u.site, u.lines.length > 1 ? u.lines.length + " 张派车单合成 1 趟" : ""].filter(Boolean).join(" · "); },
    paneMore: paneMore
  });
};
