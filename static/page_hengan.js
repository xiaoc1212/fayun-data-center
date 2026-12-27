/* 恒安页：规则区是一条时间带，标出现在处在哪一段、每段有几趟。 */
window.HenganPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui, VM = window.VM;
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
  var AMOUNTS = ["全部实装", "部分实装", "暂用开单"];   // 与 verdicts.py 的 amount 一致
  // line 是筛选区的第几行。一个基地就是一个账号，所以第 2 行只有发货地
  function filterGroups() {
    var gOpts = groupOptions(), one = gOpts.length <= 1;
    return [
      { key: "code", line: 1, label: "能不能发", options: ["可发", "等 " + gate(), "等发车", "等 " + cutoff(), "当日不发", "结果不明", "已发送"], values: function (u) { return [u.label]; } },
      { key: "note", line: 1, label: "需要留意", alert: true, hideZero: true, options: [VM.TAGS.manual, VM.TAGS.partial, VM.TAGS.edited], values: ui.tags },
      { key: "base", line: 2, label: "发货地", options: BASES.map(function (b) { return b[1]; }), values: function (u) { return [fullBase(u.site)]; } },
      { key: "group", line: 3, label: "目标群", options: gOpts, fixed: one, fixedTip: one ? "在「分群与模拟」中调整" : "", values: function (u) { return [(u.group && u.group.name) || "恒安群"]; } },
      { key: "logi", line: 3, label: "平台状态", hideZero: true, options: LOGI, values: function (u) { return u.statuses; } },
      { key: "basis", line: 3, label: "数量依据", hideZero: true, options: AMOUNTS, values: function (u) { return [u.amount]; } }
    ];
  }

  function rules() {
    var units = B.units("hengan"), g = gate(), c = cutoff(), last = lastPush(), clock = C.clock().slice(11, 16), day = C.clock().slice(0, 10);
    var see = function (group, values, test, text) { var n = units.filter(test).length; return n ? ui.countLink("hengan", group, values, text + " " + n + " 趟") : ""; };
    var is = function (code) { return function (u) { return u.code === code; }; };
    var seg = function (on, title, body) { return "<div" + (on ? ' class="now" aria-current="time"' : "") + "><b>" + title + (on ? "<small>现在 " + clock + "</small>" : "") + "</b><span>" + body + "</span></div>"; };
    var late = units.filter(function (u) { return u.manual; }), r = S.range.hengan, live = !r || (r.from <= day && r.to >= day);
    var html = '<div class="tl">' + seg(live && clock < g, g + " 前", "全部等待，等当天加单完成。" + see("code", ["等 " + g], is("before14"), "等待"))
      + seg(live && clock >= g && clock < c, g + " – " + c, "有实际发车时间才能发。" + see("code", ["可发"], is("ready"), "可发") + see("code", ["等发车", "等 " + c], function (u) { return u.code === "departure" || u.code === "wait22"; }, "等发车"))
      + seg(false, c + " 补查", "已发车的补发；仍无司机且未发车，当日不发。" + see("code", ["当日不发"], is("expired"), "不发"))
      + seg(live && clock >= c, last + " 后才发车", (late.length ? '<b class="bad-t">自动推送不会再发，要人工发。</b>' : "自动推送不会再发，要人工发。") + see("note", [VM.TAGS.manual], function (u) { return u.manual; }, "人工处理")) + "</div>";
    var cards = ((S.policy && S.policy.rules) || []).filter(function (x) { return x.page === "hengan" && x.card; });
    return { title: "本页规则<small>先看现在处在哪个时间段</small>", names: [g + " 前等待", "有发车时间才发", c + " 补查", last + " 后人工发"].concat(cards.map(function (x) { return x.title; })),
      html: html + cards.map(function (x, i) { return ui.ruleCard(x, i + 1, "", true); }).join("") };
  }

  function differs(a, b) { return a != null && Math.abs(Number(a) - Number(b)) > 0.005; }
  function amount(text) { return ui.mini(text, text === AMOUNTS[0] ? "ok" : text === AMOUNTS[1] ? "warn" : ""); }
  var RULE_COL = { "hg-trip": "plate", "hg-real": "basis" };
  function columns() {
    var no = {};
    ((S.policy && S.policy.rules) || []).filter(function (x) { return x.page === "hengan" && x.card; }).forEach(function (x, i) { if (RULE_COL[x.id]) no[RULE_COL[x.id]] = i + 1; });
    return {
      rule: no,
      name: { basis: "数量依据", qty: "件", no: "派车单号" },
      cap: { time: "实际离场时间", basis: "实装/开单", from: "目标群", to: "送货客户 · 详细地址" },
      cells: function (u) {
        // 只有一个客户时方数和「方」列重复，不再写一遍
        var dest = u.destination || "-", one = dest.indexOf("、") < 0 ? dest.replace(/ [\d.]+$/, "") : dest;
        return {
          time: u.time ? esc(C.mdhm(u.time)) : ui.two("未发车", "计划 " + esc(C.md(u.planned))),
          plate: '<span class="pl key">' + esc(u.plate) + "</span>", basis: amount(u.amount),
          driver: ui.two(esc(u.driver || "司机待定"), esc(u.phone)), to: ui.two(ui.el(one), ui.el(u.address || u.warehouses.join("、"))),
          qty: ui.two(num(u.qty, 0), differs(u.openQty, u.qty) ? "开 " + num(u.openQty, 0) : ""),
          volume: ui.two(num(u.volume, 4), (differs(u.openVolume, u.volume) ? '<span class="only-m">开 ' + num(u.openVolume, 2) + "</span>" : "") + '<span class="only-s">' + amount(u.amount) + "</span>"),
          gross: num(u.gross, 3)
        };
      },
      sub: function (d) {
        var real = d.realVolume != null;
        return { time: d.time ? esc(C.mdhm(d.time)) : "未发车", basis: '<span class="s">' + (real ? "实装" : "开单") + "</span>",
          qty: num(d.realQty != null ? d.realQty : d.qty, 0), volume: num(real ? d.realVolume : d.volume, 4) };
      }
    };
  }
  function paneMore(u) {
    return '<div class="h3">派车单 ' + u.lines.length + ' 张</div><ul class="lines">' + u.lines.map(function (d) {
      return '<li><span class="nw">' + esc(d.cp) + "</span>" + C.docBadge(d.status) + '<span class="s">' + esc([d.time ? C.mdhm(d.time) + " 发车" : "没有发车时间",
        d.realVolume != null ? "实装 " + num(d.realVolume, 4) + " 方" : "暂用开单 " + num(d.volume, 4) + " 方"].join(" · ")) + "</span></li>";
    }).join("") + '</ul><div class="h3">收货地址</div><p class="s brk">' + esc(u.address || "没有") + '</p><p class="s">' + esc([u.driver || "司机待定", u.phone, u.site].filter(Boolean).join(" · ")) + "</p>";
  }

  B.register({
    platform: "hengan", title: "恒安 · 恒快发", url: "https://hkf.hengan.com/hadc-tenant/transport/dispatch/", sourceWord: "基地",
    searchHint: "车牌、司机、电话、单号、客户、地址",
    tabs: [{ key: "hengan", name: "恒安", unit: "趟" }],
    sources: sources,
    fetchLabel: function (keys) {
      var n = BASES.filter(function (b) { return keys.indexOf(b[0]) >= 0; }).map(function (b) { return b[1]; });
      return "获取恒安（" + (n.length === 1 ? "仅" + n[0] : n.length === BASES.length ? "三个基地" : n.join("+") || "未选基地") + "）";
    },
    fetchNote: function (keys) { return keys.length && keys.length < BASES.length ? "没勾的基地保留上次结果" : "每个基地各取各的，互不影响"; },
    groups: filterGroups,
    rules: rules,
    columns: columns,
    paneTitle: function (u) { return u.plate; },
    paneSub: function (u) { return [u.driver || "司机待定", u.site, u.lines.length > 1 ? u.lines.length + " 张派车单合成 1 趟" : ""].filter(Boolean).join(" · "); },
    paneMore: paneMore
  });
};
